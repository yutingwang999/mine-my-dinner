"""The block of facts the main agent sees at the start of every turn: today's date, the reply
locale, the request style, the current plan with its locked dishes and its counts against the
meal target, and who eats. Diners are named by their "Diner N" labels, never by name."""

from collections.abc import Callable
from datetime import date

from langgraph.store.base import BaseStore
from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.agent.card_text import is_zh
from minemydinner.agent.diners import SettledDiners, constraints_from
from minemydinner.agent.edits import locked_ids
from minemydinner.agent.labels import LabelTable, current_table
from minemydinner.agent.main.counts import count_view, current_target
from minemydinner.agent.plan_card import meal_constraints
from minemydinner.agent.main.offered import current_offered_thread, offered_rules
from minemydinner.agent.request import get_request_style
from minemydinner.memory.extraction import RecentDish, recent_dishes, rule_view, self_rules
from minemydinner.memory.store import list_taste_preferences
from minemydinner.models import Diner, Ingredient
from minemydinner.planning.composition import SPLIT_CATEGORIES
from minemydinner.planning.dish_memory import dish_ratings, read_memory
from minemydinner.planning.context import (
    MEAL_CODE,
    MEAL_KEY,
    MealConstraints,
    RuleRef,
    diner_codes,
    load_planning_context,
)
from minemydinner.settings import get_settings
from minemydinner.text_lines import one_line


def self_diner_id(session: Session) -> int | None:
    return session.scalars(select(Diner.id).where(Diner.is_self.is_(True))).first()


def label_table(session: Session, values: dict) -> LabelTable:
    """The thread's label table, with the user as "Diner 1": the active label scope's table
    inside a model or tool call (so every label given out there is kept), else one built
    from the state."""
    active = current_table()
    if active is not None:
        return active
    return LabelTable.from_state(values.get("diner_labels"), self_diner_id(session))


# How an unknown-allergen conflict (diner key "*", every diner) is named to the model.
EVERY_DINER_CODE = "all diners"


def conflict_code(
    session: Session, values: dict, diner_key: str | None, unknown: bool = False
) -> str:
    """Who a conflict belongs to, as the model sees it: "This meal" for this meal's own
    avoidance, "all diners" for unknown allergens, else the diner's "Diner N" label, never a
    name. The label comes from `label_table`: inside a tool call that is the active label
    scope, so a label given out here is kept; outside one, a label new to the state is not."""
    if diner_key == MEAL_KEY:
        return MEAL_CODE
    if unknown:
        return EVERY_DINER_CODE
    return label_table(session, values).label_for(diner_key)


def eater_constraints(values: dict) -> MealConstraints | None:
    """Who eats, once the diners are settled: the meal's constraints, else those of the
    settled diners. None before the diners are settled."""
    settled = values.get("settled_diners")
    if not settled:
        return None
    if values.get("constraints"):
        return meal_constraints(values)
    return constraints_from(SettledDiners.from_state(settled))


def rule_text(
    session: Session,
    locale: str,
    allergen: str | None = None,
    ingredient_id: int | None = None,
    text: str | None = None,
) -> str:
    """A rule's target as the plan card words it: the allergen, the ingredient's name, or the
    rule's own text."""
    if allergen is not None:
        return allergen
    if ingredient_id is not None:
        row = session.execute(
            select(Ingredient.name_zh, Ingredient.name_en).where(Ingredient.id == ingredient_id)
        ).first()
        if row is not None:
            first, second = (row.name_zh, row.name_en) if is_zh(locale) else (
                row.name_en, row.name_zh
            )
            return first or second or ""
    return text or ""


def _plan_lines(session: Session, values: dict, locale: str) -> list[str]:
    plan = values.get("current_plan")
    recipes = (plan or {}).get("recipes") or []
    if not recipes:
        return ["none"]
    hand_added = set(plan.get("locked") or [])
    locked = locked_ids(plan)
    kept: dict[int, list[str]] = {}
    for override in (plan.get("edit") or {}).get("overrides", []):
        if override.get("unknown_allergens"):
            rule = "unchecked allergens"
        else:
            rule = rule_text(
                session,
                locale,
                override.get("allergen"),
                override.get("ingredient_id"),
                override.get("text"),
            )
        kept.setdefault(override["recipe_id"], []).append(rule)
    ratings = dish_ratings(session, [recipe["id"] for recipe in recipes])
    lines = []
    for recipe in recipes:
        rated = f", rated {ratings[recipe['id']]}" if recipe["id"] in ratings else ""
        line = f"- {recipe['id']} {recipe['title']} ({recipe['dish_type']}{rated})"
        if recipe["id"] in locked:
            if recipe["id"] in hand_added:
                line += " [locked: hand-added]"
            for rule in dict.fromkeys(kept.get(recipe["id"], [])):
                line += f" [locked: kept against {rule}]"
        lines.append(line)
    return lines


def _counts_text(counts: dict) -> str:
    """Counts as "name n, name n"; a stated side shows its bound: "meat_dishes 2 (exact)"."""
    parts = []
    for name, n in counts.items():
        if name.endswith("_bound"):
            continue
        bound = counts.get(name.replace("_dishes", "_bound")) if name in SPLIT_CATEGORIES else None
        parts.append(f"{name} {n} ({bound})" if bound else f"{name} {n}")
    return ", ".join(parts) or "none"


def _count_lines(values: dict) -> list[str]:
    """The meal's target next to the plan (dish counts design, "What the agent sees"): the
    target, whether it came from the default table, the plan's present counts, and its gaps
    and surplus against the target. No line without a plan with dishes."""
    plan = values.get("current_plan")
    recipes = (plan or {}).get("recipes") or []
    if not recipes:
        return []
    target = current_target(values)
    view = count_view(target, plan["spec"], [r["dish_type"] for r in recipes])
    line = f"Counts: target {_counts_text(view['target'])}"
    if view["target_from_defaults"]:
        line += " (from the default table)"
    line += f"; present {_counts_text(view['present'])}"
    if view["count_gaps"]:
        line += f"; gaps {_counts_text(view['count_gaps'])}"
    if view["count_surplus"]:
        line += f"; surplus {_counts_text(view['count_surplus'])}"
    return [line]


def _eater_lines(session: Session, values: dict, locale: str) -> list[str]:
    constraints = eater_constraints(values)
    if constraints is None:
        return ["not settled"]
    ctx = load_planning_context(session, constraints)
    codes = diner_codes(constraints, label_table(session, values))
    rules: dict[str, list[str]] = {key: [] for key in codes}
    for item in ctx.rules:
        rules.setdefault(item.diner_key, []).append(_rule_line(session, locale, item))
    return [
        f"- {codes.get(key, key)}: {'; '.join(items) if items else 'no rules'}"
        for key, items in rules.items()
    ]


def _rule_line(session: Session, locale: str, item: RuleRef) -> str:
    target = rule_text(session, locale, item.allergen, item.ingredient_id, item.text)
    return f"{item.rule_type} {target}"


# The memory part of the block (rules, preferences, recent dishes, notes) stays within this many
# characters: past it, whole note lines are left out from the end, then preference lines.
MEMORY_BLOCK_MAX_CHARS = 6000
OFFERED_MARK = "(offered, not yet confirmed)"
# In place of the preferences or the notes when the Store cannot be read (A3).
UNAVAILABLE = "unavailable this time"


def _rules_line(session: Session, locale: str) -> str:
    """The user's own rules: the saved ones, then the allergies offered in this thread that wait
    for the user's answer (marked). They are also among the "Who eats" rules of Diner 1 while
    the diners are settled; this line is where the user's rules are named as such."""
    shown = [f"{view.rule_type} {view.shown}" for view in (
        rule_view(rule, locale) for rule in self_rules(session)
    )]
    thread_id = current_offered_thread()
    if thread_id is not None:
        for item in offered_rules(session, thread_id):
            target = rule_text(session, locale, item.allergen, item.ingredient_id, item.text)
            shown.append(f"{item.rule_type} {target} {OFFERED_MARK}")
    return f"My rules: {'; '.join(shown)}" if shown else "My rules: none"


def _recent_lines(dishes: list[RecentDish], ratings: dict[int, int]) -> list[str]:
    if not dishes:
        return ["Recent saved dishes: none"]
    lines = ["Recent saved dishes:"]
    for dish in dishes:
        facts = [f"saved {dish.saved_on.isoformat()}"] if dish.saved_on else []
        if dish.recipe_id in ratings:
            facts.append(f"rated {ratings[dish.recipe_id]}")
        tail = f" ({', '.join(facts)})" if facts else ""
        lines.append(f"- {dish.recipe_id} {dish.title}{tail}")
    return lines


def _note_lines(
    session: Session, store: BaseStore, values: dict
) -> list[tuple[str, int]] | None:
    """One line per listed dish that has notes, with the number of its notes. The listing and
    the labels are the memory tools' own (`listed_dishes`, `dish_labels`), so a label shown
    here is the label `save_note` resolves. None when the Store cannot be read."""
    # Imported here: tools_memory imports conditions and tools_conditions, and both import
    # this module at their top (context -> tools_memory -> conditions -> context).
    from minemydinner.agent.main.tools_memory import dish_labels, listed_dishes

    dishes = listed_dishes(session, values)
    labelled = read_memory(lambda: dish_labels(store, dishes))
    if labelled is None:
        return None
    lines = []
    shown: set[int] = set()
    for dish in dishes:
        notes = labelled.get(dish.recipe_id)
        if dish.recipe_id in shown or not notes:
            continue
        shown.add(dish.recipe_id)
        body = "; ".join(f"{note.label} {one_line(note.text)}" for note in notes)
        lines.append((f"- {dish.recipe_id} {one_line(dish.title)}: {body}", len(notes)))
    return lines


def _memory_lines(
    session: Session, store: BaseStore, values: dict, locale: str
) -> tuple[list[str], bool]:
    """The memory lines, and whether a Store read failed (its list then reads "unavailable
    this time"). Only the Store reads are guarded: a session error still fails the build."""
    rules = _rules_line(session, locale)
    # Only the Store call is guarded; the formatting stays outside, so its bugs fail loudly.
    read = read_memory(lambda: list_taste_preferences(store))
    preferences = (
        None if read is None else [f"- {item.key}: {one_line(item.text)}" for item in read]
    )
    dishes = recent_dishes(session, get_settings())
    recent = _recent_lines(dishes, dish_ratings(session, [dish.recipe_id for dish in dishes]))
    notes = _note_lines(session, store, values)
    left_out = {"preferences": 0, "notes": 0}

    def build() -> list[str]:
        lines = [rules]
        if preferences is None:
            lines.append(f"Preferences: {UNAVAILABLE}")
        elif preferences:
            lines += ["Preferences:", *preferences]
        else:
            lines.append("Preferences: none")
        if left_out["preferences"]:
            lines.append(f"(… {left_out['preferences']} preferences left out)")
        lines += recent
        if notes is None:
            lines.append(f"Notes: {UNAVAILABLE}")
        elif notes or left_out["notes"]:
            lines.append("Notes:")
            lines += [line for line, _ in notes]
            if left_out["notes"]:
                lines.append(f"(… {left_out['notes']} notes left out)")
        else:
            lines.append("Notes: none")
        return lines

    def size() -> int:
        return len("\n".join(build()))

    while size() > MEMORY_BLOCK_MAX_CHARS and notes:
        left_out["notes"] += notes.pop()[1]
    while size() > MEMORY_BLOCK_MAX_CHARS and preferences:
        preferences.pop()
        left_out["preferences"] += 1
    return build(), preferences is None or notes is None


def context_block(
    session: Session,
    store: BaseStore,
    values: dict,
    locale: str,
    today: date,
    on_memory_unavailable: Callable[[], None] | None = None,
) -> str:
    """The block. `on_memory_unavailable` is called once when a Store read failed."""
    style = get_request_style(session) or "not set"
    # Built in the order they are shown, as before, so labels are given out in that order.
    head = [
        f"Today: {today.isoformat()} ({today.strftime('%A')})",
        f"Reply locale: {locale}",
        f"Request style: {style}",
        "Current plan:",
        *_plan_lines(session, values, locale),
        *_count_lines(values),
        "Who eats:",
        *_eater_lines(session, values, locale),
    ]
    memory, unavailable = _memory_lines(session, store, values, locale)
    if unavailable and on_memory_unavailable is not None:
        on_memory_unavailable()
    return "\n".join([*head, *memory])
