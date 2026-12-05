"""From extracted memory items to decisions (spec 6.3-6.5): which dish, what is written, what
is only offered, and the `memory_writes` row that records it all for undo.

The only model call is the given matcher's, for a dish name that matches no single title
(spec 6.4). Ratings and rules are written to the database, notes and preferences to
the Store.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from langgraph.store.base import BaseStore
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from minemydinner.agent.diners import same_target
from minemydinner.agent.labels import is_cjk
from minemydinner.api.recipe_match import title_contains
from minemydinner.constants import ALLERGENS, DIET_WORDS
from minemydinner.extraction.normalize import match_ingredient
from minemydinner.llm.client import StructuredResult
from minemydinner.memory.extraction import (
    ALLERGEN_NAMES_ZH,
    MEMORY_PROMPT_VERSION,
    LabelledNote,
    MemoryContext,
    MemoryExtraction,
    NoteItem,
    PreferenceItem,
    RatingItem,
    RecentDish,
    RuleItem,
)
from minemydinner.memory.matching import (
    MATCH_MIN_SCORE,
    MATCH_PROMPT_VERSION,
    MATCH_TOP_K,
    Matcher,
    dictionary_aliases,
    rank_dishes,
    similar_recipes,
)
from minemydinner.memory.store import (
    add_note,
    add_taste_preference,
    get_note,
    list_notes,
    list_taste_preferences,
    note_complaint,
    replace_note,
    replace_taste_preference,
    restate_taste_preference,
)
from minemydinner.models import DietaryRule, Ingredient, MemoryWrite, Rating, Recipe
from minemydinner.seed import ensure_self_diner

# Words that point at a dish without naming it. The prompt asks for an empty dish then; these
# catch a model that copies the user's words instead.
DEICTIC_DISHES = frozenset(
    {
        "这个", "这个菜", "这道", "这道菜", "这菜", "那个", "那个菜", "那道", "那道菜",
        "这顿", "这顿饭", "那顿", "那顿饭", "昨天那顿", "昨天那顿饭", "今天这顿", "今天的菜",
        "this", "this dish", "that", "that dish", "it", "this meal", "that meal", "the dish",
        "the meal",
    }
)

# A listed dish (card or recent) is a candidate for a name it shares this much with (the
# matching score, `rank_dishes`), or whose title contains the name. Lower than
# MATCH_MIN_SCORE for a Chinese name, so "鸡蛋" reaches 番茄炒蛋 (one shared character of
# a short name); a Latin-script name keeps MATCH_MIN_SCORE, as letters overlap far more.
LISTED_MIN_SCORE = 0.3

RULE_TYPES = {"restriction": "dietary restriction", "dislike": "dislike"}
# Rule strength: a rule is covered by an equal-target rule of the same or a stronger type.
STRENGTH = {"dislike": 0, "dietary restriction": 1, "allergy": 2}


class TitleMatches(BaseModel):
    """What the library holds for a dish name: the one recipe it names (a single exact title
    only), or else the candidates for the matching model (containing titles or similar ones,
    ranked, at most MATCH_TOP_K)."""

    single: RecentDish | None
    candidates: list[RecentDish]


Library = Callable[[str], TitleMatches]


class DishResolution(BaseModel):
    kind: Literal["one", "choose", "none"]
    recipe: RecentDish | None = None
    candidates: list[RecentDish] = []
    # The user's name for the dish, when the matching model chose the recipe for it.
    matched_from: str | None = None
    # The model that matched it.
    match_model: str | None = None
    # The candidates are the conversation card's dishes (not recent plans' or library ones).
    on_card: bool = False
    # The candidates that are dishes of the conversation's card, when only some are (a name's
    # listed hits beside library titles).
    card_ids: list[int] = []


@dataclass(frozen=True)
class MemoryTurn:
    write_id: int
    user_index: int
    decisions: list[dict[str, Any]]
    # The extraction's `only_memory` (spec 6.3, added 2026-12-03); the graph's gate reads it.
    only_memory: bool = False
    # Plan card dishes the memory touches, `{recipe_id, title, reason}`; filled by the memory
    # job after the writes, only on a memory-only turn.
    conflicts: list[dict[str, Any]] = field(default_factory=list)


# ---- which dish ----


def library_titles(session: Session, aliases: dict[str, str] | None = None) -> Library:
    """Library recipes by title (spec 6.4): exactly one exact title (case folded) is the
    recipe. Otherwise the exact titles, or the titles containing the name, are the candidates,
    ranked by the matching score, even a single one (a containing title is never written
    without the matching model being sure or the user choosing); none makes the similar
    titles the candidates. Containing is `title_has_name`. `aliases` are the dictionary's
    (read when first needed if not given)."""

    def find(name: str) -> TitleMatches:
        nonlocal aliases
        name = name.strip()
        columns = select(Recipe.id, Recipe.title).order_by(Recipe.id)
        same = func.lower(Recipe.title) == func.lower(name)
        exact = _dishes(session.execute(columns.where(same)).all())
        if len(exact) == 1:
            return TitleMatches(single=exact[0], candidates=[])
        matches = exact
        if not matches:
            matches = _dishes(session.execute(columns.where(title_contains(name))).all())
            matches = [dish for dish in matches if title_has_name(name, dish.title)]
        if aliases is None:
            aliases = dictionary_aliases(session)
        if matches:
            ranked = [dish for _, dish in rank_dishes(name, matches, aliases)][:MATCH_TOP_K]
        else:
            ranked = similar_recipes(session, name, aliases)
        return TitleMatches(single=None, candidates=ranked)

    return find


def _dishes(rows) -> list[RecentDish]:
    return [RecentDish(recipe_id=row.id, title=row.title, saved_on=None) for row in rows]


def title_has_name(name: str, title: str) -> bool:
    """Whether the title contains the dish name, case folded. A name with any Chinese
    character is plain containment (Chinese has no word boundaries). A Latin-script name must
    be whole words, so "egg" is in "Egg Fried Rice" and "Scrambled Eggs" (a plural "s" or "es"
    counts) but not in "Garlic Eggplant"."""
    key = name.strip().casefold()
    if any(is_cjk(char) for char in key):
        return key in title.casefold()
    pattern = rf"(?<![^\W_]){re.escape(key)}(?:e?s)?(?![^\W_])"
    return re.search(pattern, title.casefold()) is not None


def _pick(dishes: list[RecentDish], on_card: bool) -> DishResolution:
    if len(dishes) == 1:
        return DishResolution(kind="one", recipe=dishes[0])
    if dishes:
        return DishResolution(kind="choose", candidates=dishes, on_card=on_card)
    return DishResolution(kind="none")


def listed_hits(
    name: str, listed: Sequence[RecentDish], aliases: dict[str, str]
) -> list[RecentDish]:
    """The listed dishes the name may mean, scored as retrieval scores titles (the
    dictionary's aliases, character overlap), best first, at most MATCH_TOP_K: those scoring
    at least LISTED_MIN_SCORE (MATCH_MIN_SCORE for a name with no Chinese character), or
    whose title contains the name."""
    bar = LISTED_MIN_SCORE if any(is_cjk(char) for char in name) else MATCH_MIN_SCORE
    hits = [
        dish
        for score, dish in rank_dishes(name, listed, aliases)
        if score >= bar or title_has_name(name, dish.title)
    ]
    return hits[:MATCH_TOP_K]


LIBRARY_RESERVED = 2


def _by_name(
    name: str,
    library: Library,
    matcher: Matcher | None,
    listed: list[RecentDish],
    card_ids: set[int],
) -> DishResolution:
    """A single exact title, else the matching model over the candidates: the listed dishes
    the name fits (goal 4 of the memory_v3 design), then the library's containing or similar
    titles (spec 6.4: only after the plain title match finds no single exact recipe), at most
    MATCH_TOP_K in all; no candidates is not found, without a model call. Without a matcher,
    or when the model is unsure, names an id outside the candidates, or fails, the user
    chooses; a candidate on the conversation's card (`card_ids`) is offered as a card dish,
    with no saved date."""
    found = library(name)
    if found.single is not None:
        return DishResolution(kind="one", recipe=found.single)
    ids = {dish.recipe_id for dish in listed}
    unlisted = [dish for dish in found.candidates if dish.recipe_id not in ids]
    # Up to LIBRARY_RESERVED slots stay for library titles, so weak listed hits cannot crowd
    # out the titles that contain the name.
    listed_room = MATCH_TOP_K - min(len(unlisted), LIBRARY_RESERVED)
    candidates = [*listed[:listed_room], *unlisted][:MATCH_TOP_K]
    candidates = [
        dish.model_copy(update={"saved_on": None}) if dish.recipe_id in card_ids else dish
        for dish in candidates
    ]
    if not candidates:
        return DishResolution(kind="none")
    on_card = [dish.recipe_id for dish in candidates if dish.recipe_id in card_ids]
    choose = DishResolution(kind="choose", candidates=candidates, card_ids=on_card)
    answer = matcher(name, candidates) if matcher is not None else None
    if answer is None or not answer.parsed.sure:
        return choose
    if answer.parsed.recipe_id is None:
        return DishResolution(kind="none")
    chosen = next((dish for dish in candidates if dish.recipe_id == answer.parsed.recipe_id), None)
    if chosen is None:
        return choose
    return DishResolution(
        kind="one", recipe=chosen, matched_from=name, match_model=answer.model_name
    )


def resolve_dish(
    dish: str,
    recipe_id: int | None,
    context: MemoryContext,
    library: Library,
    matcher: Matcher | None = None,
    aliases: dict[str, str] | None = None,
) -> DishResolution:
    """Spec 6.4: a listed recipe id, else the library by name (only one exact title is the
    recipe; otherwise the matching model over the listed dishes the name fits, then the
    containing or similar titles), else (no usable name) the conversation's card or the
    recent dishes. `aliases` are the dictionary's, for scoring the listed dishes (none when
    not given)."""
    listed: dict[int, RecentDish] = {}
    for item in (*context.recent, *context.conversation_dishes):
        listed.setdefault(item.recipe_id, item)
    if recipe_id is not None and recipe_id in listed:
        return DishResolution(kind="one", recipe=listed[recipe_id])
    name = dish.strip()
    if name and name.casefold() not in DEICTIC_DISHES:
        hits = listed_hits(name, list(listed.values()), aliases or {})
        card_ids = {item.recipe_id for item in context.conversation_dishes}
        return _by_name(name, library, matcher, hits, card_ids)
    if context.conversation_dishes:
        card = [dish.model_copy(update={"saved_on": None}) for dish in context.conversation_dishes]
        return _pick(card, on_card=True)
    return _pick(list(context.recent), on_card=False)


# ---- decisions ----


@dataclass(frozen=True)
class NoteAction:
    """What a note item does once its label is checked: `target` is the listed note it acts
    on (None for an add)."""

    action: Literal["add", "same", "replaces"]
    target: LabelledNote | None = None


ADD = NoteAction("add")


def note_actions(
    items: Sequence[tuple[NoteItem, int | None]],
    dish_notes: dict[int, list[LabelledNote]],
) -> list[NoteAction]:
    """The effective action of each note item of one message, in order, from the items with
    the recipe id each resolved to (None when it resolved to no single dish) and the
    context's labelled notes. Pure: no Store or database access (the memory evaluation runs
    it too). A `same` or `replaces` keeps its target only when the label is one of that
    dish's labels in the context; an unknown label or another dish's label is an add. The
    first item acting on a label wins; a later one on the same label is an add, so no note
    is lost. Whether the note still holds the shown text is checked when writing."""
    claimed: set[str] = set()
    actions: list[NoteAction] = []
    for item, recipe_id in items:
        label = (item.target or "").strip()
        shown = dish_notes.get(recipe_id, []) if recipe_id is not None else []
        target = next((note for note in shown if note.label == label), None)
        if item.action == "add" or target is None or target.label in claimed:
            actions.append(ADD)
            continue
        claimed.add(target.label)
        actions.append(NoteAction(item.action, target))
    return actions


def _dish_decision(
    session: Session,
    store: BaseStore,
    item: RatingItem | NoteItem,
    found: DishResolution,
    write_id: int,
    note_action: NoteAction,
) -> dict[str, Any]:
    if found.kind == "none":
        return {"kind": item.type, "state": "not_found", "dish": item.dish.strip()}
    if found.kind == "choose":
        # The user's pick is written as an add (`lines.choose_line`): a note's action and
        # target are not kept, its complaint marker is.
        return {
            "kind": item.type,
            "state": "choose",
            **item.model_dump(exclude={"type", "recipe_id", "action", "target"}),
            "candidates": [
                {
                    "recipe_id": dish.recipe_id,
                    "title": dish.title,
                    "saved_on": dish.saved_on.isoformat() if dish.saved_on else None,
                    "on_card": found.on_card or dish.recipe_id in found.card_ids,
                }
                for dish in found.candidates
            ],
        }
    recipe = found.recipe
    assert recipe is not None
    if isinstance(item, RatingItem):
        decision = apply_rating(session, recipe, item.score)
    else:
        decision = apply_note(store, recipe, item.text, write_id, item.complaint, note_action)
    if found.matched_from is not None:
        decision["said"] = found.matched_from
        decision["match"] = {"prompt_version": MATCH_PROMPT_VERSION, "model": found.match_model}
    return decision


def apply_rating(session: Session, recipe: RecentDish, score: int) -> dict[str, Any]:
    rating = session.get(Rating, recipe.recipe_id)
    previous = rating.score if rating is not None else None
    if rating is None:
        session.add(Rating(recipe_id=recipe.recipe_id, score=score))
    else:
        rating.score = score
    session.flush()
    return {
        "kind": "rating",
        "state": "applied",
        "recipe_id": recipe.recipe_id,
        "title": recipe.title,
        "score": score,
        "previous": previous,
    }


def apply_note(
    store: BaseStore,
    recipe: RecentDish,
    text: str,
    write_id: int | None,
    complaint: bool | None,
    note_action: NoteAction = ADD,
) -> dict[str, Any]:
    """Write one note. A target that no longer holds the text the context showed (edited or
    deleted since) makes the item an add. `same` writes nothing (state `known`, the existing
    note's key and text). `replaces` changes the target's text and marker in place, keeping
    the old ones for undo; a replacing text equal to a note the dish has is `known`, as an
    equal add is. An add equal to an existing note is `known`. `complaint` None stores no
    marker."""
    text = text.strip()
    decision: dict[str, Any] = {
        "kind": "note",
        "state": "applied",
        "action": "add",
        "recipe_id": recipe.recipe_id,
        "title": recipe.title,
        "text": text,
        "complaint": complaint,
        "note_key": None,
    }
    target = note_action.target
    current = get_note(store, recipe.recipe_id, target.key) if target is not None else None
    if target is None or current is None or current.text != target.text:
        note_action = ADD
    # A missing target is an add (as above): the branches below fall through to it.
    if note_action.action == "same" and current is not None:
        # The stored note's marker (None when it has none), as its text and key are.
        return {**decision, "state": "known", "action": "same", "text": current.text,
                "complaint": note_complaint(store, recipe.recipe_id, current.key),
                "note_key": current.key}
    if note_action.action == "replaces" and current is not None:
        if any(_same_text(note.text, text) for note in list_notes(store, recipe.recipe_id)):
            return {**decision, "state": "known"}
        previous = replace_note(store, recipe.recipe_id, current.key, text, complaint)
        if previous is not None:  # else the target vanished meanwhile: an add
            return {
                **decision,
                "action": "replaces",
                "note_key": current.key,
                "replaced_text": previous["text"],
                "replaced_complaint": previous.get("complaint"),
                # Whether the old note had a marker at all: an undo restores its absence too.
                "replaced_marked": "complaint" in previous,
            }
    note = add_note(store, recipe.recipe_id, text, "chat", write_id, complaint)
    if note is None:
        return {**decision, "state": "known"}
    return {**decision, "note_key": note.key}


def _same_text(left: str, right: str) -> bool:
    return left.strip().casefold() == right.strip().casefold()


def _preference_decision(
    store: BaseStore, item: PreferenceItem, write_id: int
) -> dict[str, Any]:
    """An unknown or replaced target is an add. An add or a replaces whose text equals an
    active preference restates that preference instead (no duplicate; the target is left
    alone)."""
    text = item.text.strip()
    active = list_taste_preferences(store)
    target = next((p for p in active if item.action != "add" and p.key == item.target), None)
    action = item.action if target is not None else "add"
    if action in ("add", "replaces"):
        equal = next((p for p in active if _same_text(p.text, text)), None)
        if equal is not None:
            target, action = equal, "same"
    decision: dict[str, Any] = {
        "kind": "preference",
        "state": "applied",
        "action": action,
        "text": text,
        "key": None,
        "replaced_key": None,
        "replaced_text": None,
        "previous_confirmed_at": None,
    }
    if action == "same":
        assert target is not None
        restate_taste_preference(store, target.key)
        decision.update(
            text=target.text,
            key=target.key,
            previous_confirmed_at=target.confirmed_at.isoformat(),
        )
    elif action == "replaces":
        assert target is not None
        new = replace_taste_preference(store, target.key, text, write_id)
        assert new is not None
        decision.update(key=new.key, replaced_key=target.key, replaced_text=target.text)
    else:
        decision["key"] = add_taste_preference(store, text, write_id).key
    return decision


def _ingredient_shown(entry: Ingredient, food: str) -> str:
    """The dictionary name in the language the food was said in, as the diner card shows it."""
    if any(is_cjk(char) for char in food) or not entry.name_en:
        return entry.name_zh
    return entry.name_en


def allergen_for(food: str) -> str | None:
    """The listed allergen the food names, by its English value or its Chinese name."""
    key = food.strip().casefold()
    return next(
        (allergen for allergen in ALLERGENS if key in (allergen, ALLERGEN_NAMES_ZH[allergen])),
        None,
    )


def strongest_equal(candidate: DietaryRule, saved: list[DietaryRule]) -> DietaryRule | None:
    """The strongest saved rule about the same thing as `candidate`, whatever its type."""
    equal = [rule for rule in saved if same_target(candidate, rule)]
    return max(equal, key=lambda rule: STRENGTH[rule.rule_type], default=None)


def covers(existing: DietaryRule | None, rule_type: str) -> bool:
    """An existing rule makes a new one known when it is at least as strong."""
    return existing is not None and STRENGTH[existing.rule_type] >= STRENGTH[rule_type]


def _allergy_decision(
    session: Session, food: str, saved: list[DietaryRule]
) -> dict[str, Any]:
    """Never written: offered for the user to confirm, unless an equal-target rule at least
    as strong exists. An allergy names a listed allergen or a dictionary entry; any other food
    can only be offered as a text restriction. A weaker equal-target rule is named on the
    offer (`existing_rule_id`, `existing_rule_type`): confirming upgrades it in place."""
    allergen = allergen_for(food)
    entry = match_ingredient(session, food) if allergen is None else None
    if allergen is not None:
        target: dict[str, Any] = {"target": "allergen", "allergen": allergen}
        candidate = DietaryRule(rule_type="allergy", allergen=allergen)
    elif entry is not None:
        target = {
            "target": "ingredient",
            "ingredient_id": entry.id,
            "ingredient_name": _ingredient_shown(entry, food),
        }
        candidate = DietaryRule(rule_type="allergy", ingredient_id=entry.id)
    else:
        target = {"target": "text"}
        candidate = DietaryRule(rule_type="dietary restriction", text=food)
    existing = strongest_equal(candidate, saved)
    return {
        "kind": "allergy",
        "state": "known" if covers(existing, candidate.rule_type) else "offered",
        "food": food,
        **target,
        "existing_rule_id": existing.id if existing is not None else None,
        "existing_rule_type": existing.rule_type if existing is not None else None,
    }


RULE_STATES = ("offered", "confirmed", "applied", "known")


def memory_rule_targets(decisions: list[dict]) -> set[tuple[str | None, int | None, str | None]]:
    """The targets of a turn's rule and allergy decisions the memory line holds (offered,
    confirmed, applied or known; a declined offer does not), in the shape of the diner card's
    `_target`: allergen, ingredient id, folded text."""
    targets: set[tuple[str | None, int | None, str | None]] = set()
    for decision in decisions:
        if decision.get("state") not in RULE_STATES:
            continue
        kind = decision.get("kind")
        if kind == "allergy":
            text = decision.get("food") if decision.get("target") == "text" else None
            targets.add((decision.get("allergen"), decision.get("ingredient_id"), _folded(text)))
        elif kind == "rule":
            targets.add((None, decision.get("ingredient_id"), _folded(decision.get("text"))))
    return targets


def _folded(text: str | None) -> str | None:
    return text.strip().casefold() if text else None


def _rule_decision(
    session: Session, item: RuleItem, saved: list[DietaryRule], diner_id: int
) -> dict[str, Any]:
    """A restriction or dislike: known when an equal-target rule at least as strong exists;
    a restriction over an equal-target dislike upgrades that rule in place; else a new rule."""
    food = item.food.strip()
    if food.casefold() in {word.casefold() for word in DIET_WORDS}:
        return {"kind": "diet_word", "state": "hint", "food": food}
    if item.kind == "allergy":
        return _allergy_decision(session, food, saved)
    entry = match_ingredient(session, food)
    candidate = DietaryRule(
        diner_id=diner_id,
        rule_type=RULE_TYPES[item.kind],
        ingredient_id=entry.id if entry is not None else None,
        text=None if entry is not None else food,
    )
    decision: dict[str, Any] = {
        "kind": "rule",
        "state": "known",
        "rule_id": None,
        "rule_type": candidate.rule_type,
        "ingredient_id": candidate.ingredient_id,
        "text": candidate.text,
        "shown": _ingredient_shown(entry, food) if entry is not None else food,
        "upgraded_from": None,
    }
    existing = strongest_equal(candidate, saved)
    if covers(existing, candidate.rule_type):
        return decision
    if existing is not None:
        previous = existing.rule_type
        existing.rule_type = candidate.rule_type
        session.flush()
        upgraded = {"state": "applied", "rule_id": existing.id, "upgraded_from": previous}
        return {**decision, **upgraded}
    session.add(candidate)
    session.flush()
    saved.append(candidate)
    return {**decision, "state": "applied", "rule_id": candidate.id}


def apply_extraction(
    session: Session,
    store: BaseStore,
    thread_id: str,
    user_index: int,
    text: str,
    locale: str,
    result: StructuredResult[MemoryExtraction],
    context: MemoryContext,
    matcher: Matcher | None = None,
) -> MemoryTurn | None:
    """Apply one message's items, one decision per item in order, and record them in a
    `memory_writes` row. None, and no row, when there are no items. Commits the session.

    The row is flushed first only for its id (the Store values carry it); it is committed
    with the database writes at the end, so a failed write (database or Store) rolls the row
    back and no row claims a write that did not happen. `matcher` picks the dish a name that
    matches no single title means (spec 6.4); without one, such a dish is the user's choice."""
    items = result.parsed.items
    if not items:
        return None
    try:
        row = MemoryWrite(
            thread_id=thread_id,
            user_index=user_index,
            message=text,
            locale=locale,
            prompt_version=MEMORY_PROMPT_VERSION,
            model=result.model_name,
            extraction=result.parsed.model_dump(mode="json"),
            decisions=[],
        )
        session.add(row)
        session.flush()
        dish_items = {
            index: item
            for index, item in enumerate(items)
            if isinstance(item, RatingItem | NoteItem)
        }
        aliases = dictionary_aliases(session) if dish_items else {}
        library = library_titles(session, aliases)
        # Every dish first (the matching calls), then the notes' labels, then the writes in
        # the items' order.
        found = {
            index: resolve_dish(item.dish, item.recipe_id, context, library, matcher, aliases)
            for index, item in dish_items.items()
        }
        notes = [(index, item) for index, item in dish_items.items() if isinstance(item, NoteItem)]
        resolved = [(item, _single_id(found[index])) for index, item in notes]
        checked = note_actions(resolved, context.dish_notes)
        actions = dict(zip([index for index, _ in notes], checked, strict=True))
        rules: tuple[int, list[DietaryRule]] | None = None
        decisions: list[dict[str, Any]] = []
        for index, item in enumerate(items):
            if isinstance(item, RatingItem | NoteItem):
                decisions.append(
                    _dish_decision(
                        session, store, item, found[index], row.id, actions.get(index, ADD)
                    )
                )
            elif isinstance(item, PreferenceItem):
                decisions.append(_preference_decision(store, item, row.id))
            else:
                if rules is None:
                    me = ensure_self_diner(session)
                    saved = list(
                        session.scalars(select(DietaryRule).where(DietaryRule.diner_id == me.id))
                    )
                    rules = (me.id, saved)
                decisions.append(_rule_decision(session, item, rules[1], rules[0]))
        row.decisions = decisions
        session.commit()
    except Exception:
        session.rollback()
        raise
    return MemoryTurn(
        write_id=row.id,
        user_index=user_index,
        decisions=decisions,
        only_memory=result.parsed.only_memory,
    )


def _single_id(found: DishResolution) -> int | None:
    return found.recipe.recipe_id if found.kind == "one" and found.recipe else None


def client_memory(write: MemoryWrite) -> dict[str, Any]:
    """The memory item the chat shows under the user's message: one line per decision."""
    return {
        "type": "memory",
        "write_id": write.id,
        "user_index": write.user_index,
        "lines": [{**decision, "index": index} for index, decision in enumerate(write.decisions)],
    }
