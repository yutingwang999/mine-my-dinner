"""The block of facts the main agent sees at the start of every turn: today's date, the reply
locale, the request style, the current plan with its locked dishes and its counts against the
meal target, and who eats. Diners are named by their "Diner N" labels, never by name."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.agent.card_text import is_zh
from minemydinner.agent.diners import SettledDiners, constraints_from
from minemydinner.agent.edits import locked_ids
from minemydinner.agent.labels import LabelTable, current_table
from minemydinner.agent.main.counts import count_view, current_target
from minemydinner.agent.plan_card import meal_constraints
from minemydinner.agent.request import get_request_style
from minemydinner.models import Diner, Ingredient
from minemydinner.planning.composition import SPLIT_CATEGORIES
from minemydinner.planning.context import (
    MEAL_CODE,
    MEAL_KEY,
    MealConstraints,
    RuleRef,
    diner_codes,
    load_planning_context,
)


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
    lines = []
    for recipe in recipes:
        line = f"- {recipe['id']} {recipe['title']} ({recipe['dish_type']})"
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


def context_block(session: Session, values: dict, locale: str, today: date) -> str:
    style = get_request_style(session) or "not set"
    return "\n".join(
        [
            f"Today: {today.isoformat()} ({today.strftime('%A')})",
            f"Reply locale: {locale}",
            f"Request style: {style}",
            "Current plan:",
            *_plan_lines(session, values, locale),
            *_count_lines(values),
            "Who eats:",
            *_eater_lines(session, values, locale),
        ]
    )
