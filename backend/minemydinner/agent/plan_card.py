"""The plan card's builder, shared by the planning graph's `present_plan` and manual edits,
and the meal constraints of a thread's state."""

from dataclasses import asdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.agent.card_text import next_actions, unmet_for_user
from minemydinner.agent.request import ParsedRequest
from minemydinner.agent.saving import card_version
from minemydinner.constants import CATEGORIES
from minemydinner.extraction.normalize import match_ingredient
from minemydinner.models import Diner, Ingredient, Recipe
from minemydinner.planning.context import MEAL_KEY, MealConstraints, PlanningContext, RuleRef
from minemydinner.planning.stock import compute_missing, missing_cookware


def meal_constraints(values: dict) -> MealConstraints:
    """The meal constraints of a thread's state, for `load_planning_context`."""
    data = values["constraints"]
    return MealConstraints(
        diner_ids=tuple(data["diner_ids"]),
        guest_rules=tuple(RuleRef(**rule) for rule in data.get("guest_rules") or []),
        unconfirmed_diners=data["unconfirmed_diners"],
        meal_avoid=tuple(data.get("meal_avoid") or ()),
        own_plan_id=values.get("saved_plan_id"),
    )


# Card fields kept for the server only: the request the card was built from (its
# `friend_rules` codes are diner labels such as "Diner 2", which are never shown), whether a
# revision kept the plan and that turn's words (`wish_words`). Next-action buttons read them
# from the stored state (plan 3b-1b). `meal_avoid` (this meal's one-meal avoidance, which a
# later revision reads) and its words' categories (`meal_avoid_categories`) are not shown by
# the client either, nor are a change's `unfinished`
# parts (plan 3b-2 spec 5.5: a button on the card re-runs them; they hold the user's words),
# nor the counts an agent-engine card still owes (`count_owed`, agent/change_rules.py).
SERVER_ONLY_CARD_FIELDS = (
    "request",
    "plan_kept",
    "wish_words",
    "meal_avoid",
    "meal_avoid_categories",
    "unfinished",
    "count_owed",
)


def client_card(card: dict[str, Any] | None) -> dict[str, Any] | None:
    """The card as the client receives it: without the server-only fields, with its version
    token (`card_version`), which a save or a dish edit sends back."""
    if card is None:
        return None
    shown = {key: value for key, value in card.items() if key not in SERVER_ONLY_CARD_FIELDS}
    return {**shown, "version": card_version(card)}


def _group_ingredient_ids(session: Session, category: str) -> list[int]:
    """Every dictionary entry of `category`, and their children, in id order."""
    ids = set(session.scalars(select(Ingredient.id).where(Ingredient.category == category)))
    if ids:
        ids |= set(session.scalars(select(Ingredient.id).where(Ingredient.parent_id.in_(ids))))
    return sorted(ids)


def _is_one_food(session: Session, word: str) -> bool:
    """Whether `word` is itself one dictionary food (names, aliases, personal aliases). Such a
    word gets no category: its children are covered through the ingredient hierarchy, and a
    category the reader stated for it would leave out a whole kind of food (plan 3b-3a spec
    5.3, fact check). Group words such as 肉 or 海鲜 match no entry and keep theirs."""
    return bool(word) and match_ingredient(session, word) is not None


def meal_rules(session: Session, names: list[str], categories: dict[str, str]) -> list[RuleRef]:
    """This meal's own rules for a one-meal avoidance (plan 3b-1b spec 5.4), all "dietary
    restriction" under MEAL_KEY. A word with a category in `categories` (one of CATEGORIES; the
    reader or the parse states it, plan 3b-3a spec 5.3, plan 3b-3b spec 5.2)
    gives one ingredient rule per entry of that category; another name gives the ingredient the
    dictionary matches (personal aliases included) or else a text rule, as a stated restriction
    becomes. A category outside CATEGORIES is ignored, so the word is matched as one food."""
    rules: list[RuleRef] = []

    def add(rule: RuleRef) -> None:
        if rule not in rules:
            rules.append(rule)

    for raw in names:
        name = raw.strip()
        if not name:
            continue
        one_food = _is_one_food(session, name)
        category = None if one_food else categories.get(name)
        if category not in CATEGORIES:
            category = None
        group = _group_ingredient_ids(session, category) if category else []
        for ingredient_id in group:
            add(RuleRef(MEAL_KEY, "dietary restriction", None, ingredient_id, None))
        if group:
            continue
        entry = match_ingredient(session, name)
        add(
            RuleRef(MEAL_KEY, "dietary restriction", None, entry.id, None)
            if entry is not None
            else RuleRef(MEAL_KEY, "dietary restriction", None, None, name)
        )
    return rules


def parsed_categories(parsed: ParsedRequest) -> dict[str, str]:
    """The categories the parse states for its `meal_avoid` words (plan 3b-3b spec 5.2): word
    to category, for each `avoid_groups` entry whose word (stripped) is in `meal_avoid`. The
    category itself is checked in `with_meal_avoid`; an entry for another word is ignored."""
    words = {word.strip() for word in parsed.meal_avoid}
    return {
        group.word.strip(): group.category
        for group in parsed.avoid_groups
        if group.word.strip() in words
    }


def unmatched_avoid_words(session: Session, parsed: ParsedRequest) -> list[str]:
    """The words of the parse's `meal_avoid` that get no category in CATEGORIES from
    `parsed_categories` and match no dictionary entry (`match_ingredient`, personal aliases
    included): a text rule would leave out only dishes whose ingredient names contain them
    (plan 3b-3b spec 5.2). In `meal_avoid` order, each word once."""
    categories = parsed_categories(parsed)
    found: list[str] = []
    for raw in parsed.meal_avoid:
        word = raw.strip()
        if not word or word in found or categories.get(word) in CATEGORIES:
            continue
        if match_ingredient(session, word) is None:
            found.append(word)
    return found


def text_rule_words(constraints: dict) -> list[str]:
    """The words of this meal's rules that are text rules (matched no dictionary entry and
    gave no category), as the reply states them."""
    words = [
        rule["text"]
        for rule in constraints.get("guest_rules") or []
        if rule["diner_key"] == MEAL_KEY and rule.get("ingredient_id") is None and rule.get("text")
    ]
    return list(dict.fromkeys(words))


def with_meal_avoid(
    session: Session, constraints: dict, names: list[str], categories: dict[str, str] | None = None
) -> dict:
    """The state's constraints with this meal's own rules replaced by those of `names`; the
    names are kept as `meal_avoid`, which the plan card carries so a later revision knows the
    plan's wish. A person's rules are untouched.

    Each word's category (`meal_avoid_categories`, plan 3b-3a spec 5.3) is merged across
    turns: a category stated in `categories` (one of CATEGORIES) replaces the stored one; a
    word with none stated keeps its stored one; a word no longer in `names` loses its entry. A
    word that is itself one dictionary food keeps no category, stated or stored."""
    kept = [r for r in constraints.get("guest_rules") or [] if r["diner_key"] != MEAL_KEY]
    names = [name for name in dict.fromkeys(n.strip() for n in names) if name]
    stored = constraints.get("meal_avoid_categories") or {}
    stated = {
        word.strip(): category
        for word, category in (categories or {}).items()
        if category in CATEGORIES
    }
    merged = {
        name: stated.get(name) or stored[name]
        for name in names
        if (stated.get(name) or stored.get(name) in CATEGORIES)
        and not _is_one_food(session, name)
    }
    return {
        **constraints,
        "guest_rules": [*kept, *(asdict(rule) for rule in meal_rules(session, names, merged))],
        "meal_avoid": names,
        "meal_avoid_categories": merged,
    }


def diners_line(session: Session, settled: dict | None, constraints: dict) -> tuple[list, int]:
    """The plan card's diners line: the user, then saved friends, then guests, by display
    name (shown to the user only, never sent to a model), and the unmatched people count.
    Without a settled set the user alone eats; the others are unconfirmed. A user who
    deselected themselves on the card is left off."""
    self_row = session.scalar(select(Diner).where(Diner.is_self))
    me = {"name": None, "is_self": True, "guest": False}
    if settled is None:
        return [me], int(constraints.get("unconfirmed_diners") or 0)
    settled_ids = settled.get("diner_ids") or []
    # Without a self row the card could not offer deselecting the user.
    eats = self_row is None or self_row.id in settled_ids
    diners = [me] if eats else []
    ids = [i for i in settled_ids if self_row is None or i != self_row.id]
    rows = session.execute(select(Diner.id, Diner.display_name).where(Diner.id.in_(ids)))
    names = {row.id: row.display_name for row in rows}
    diners += [
        {"name": names[i], "is_self": False, "guest": False} for i in ids if i in names
    ]
    diners += [
        {"name": name, "is_self": False, "guest": True}
        for name in (settled.get("guest_names") or {}).values()
    ]
    return diners, int(settled.get("others") or 0)


def card_base(state_values: dict, session: Session) -> dict:
    """The plan card's keys that do not depend on the dishes, from a thread's state."""
    notes = state_values.get("search_notes") or {}
    diners, others = diners_line(
        session, state_values.get("settled_diners"), state_values["constraints"]
    )
    return {
        "defaults_used": state_values["defaults_used"],
        "spec": state_values["spec"],
        "headcount": state_values["constraints"]["headcount"],
        "left_out_unknown_allergens": notes.get("left_out_unknown_allergens", []),
        "left_out_details": notes.get("left_out_details", []),
        "semantic_paused": notes.get("semantic_paused", False),
        "diners": diners,
        "others": others,
        # What the diner card's answer said about them: "none" (no limits), "unsure", or
        # None (not asked, or no card).
        "others_answer": (state_values.get("settled_diners") or {}).get("others_answer"),
        "reasons": [],
        # This meal's one-meal avoidance (plan 3b-1b spec 5.4), the base a revision carries.
        "meal_avoid": list(state_values["constraints"].get("meal_avoid") or []),
        # The categories of its words (plan 3b-3a spec 5.3), restored with it when a change
        # keeps the plan.
        "meal_avoid_categories": dict(
            state_values["constraints"].get("meal_avoid_categories") or {}
        ),
    }


def build_dishes_card(
    session: Session,
    ctx: PlanningContext,
    *,
    recipe_ids: list[int],
    validation: dict,
    base: dict,
    locale: str,
) -> dict:
    """The plan card for a set of dishes and its validation result (a dumped
    `ValidationResult`): recipes, what is missing, warnings, servings notes, and, when the
    validation failed, the unmet findings and next actions. `base` keys are copied as is."""
    rows = {r.id: r for r in session.scalars(select(Recipe).where(Recipe.id.in_(recipe_ids)))}
    missing = compute_missing(session, ctx, recipe_ids)
    cookware = missing_cookware(session, ctx, recipe_ids)
    recipes = [
        {
            "id": r.id,
            "title": r.title,
            "dish_type": r.dish_type,
            "time_min": r.time_min,
            "time_source": r.time_source,
            "servings": r.servings,
        }
        for r in (rows[i] for i in recipe_ids)
    ]
    headcount = base["headcount"]
    titles = {r["id"]: r["title"] for r in recipes}
    plan: dict[str, Any] = {
        "recipes": recipes,
        "missing": {str(i): [line.name for line in lines] for i, lines in missing.items() if lines},
        "missing_cookware": {
            str(i): [name for _, name in items] for i, items in cookware.items() if items
        },
        "warnings": validation["warnings"],
        "servings_notes": [
            {"recipe_id": r["id"], "servings": r["servings"], "headcount": headcount}
            for r in recipes
            if r["servings"] is not None and r["servings"] != headcount
        ],
        "unmet": [],
        "next_actions": [],
        **base,
        "passed": bool(validation["passed"]),
    }
    if not validation["passed"]:
        plan["unmet"] = [
            {
                "code": v["code"],
                "recipe_id": v["recipe_id"],
                "text": unmet_for_user(v, titles, locale),
            }
            for v in validation["violations"]
        ]
        plan["next_actions"] = next_actions(
            base["spec"], [], [v["code"] for v in validation["violations"]]
        )
    return plan
