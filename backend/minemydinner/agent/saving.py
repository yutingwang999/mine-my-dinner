"""Saving a plan (plan 3c spec 6.1): one `meal_plans` row per meal, overwritten on a later
save, with one `meal_plan_items` row per dish."""

import hashlib
import json
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from minemydinner.models import MealPlan, MealPlanItem, ShoppingList
from minemydinner.planning.shopping import ShoppingDraft


def card_fingerprint(card: dict) -> str:
    """The dishes in order and the overrides: two cards with the same ones are the same plan."""
    overrides = (card.get("edit") or {}).get("overrides") or []
    return json.dumps(
        [
            [r["id"] for r in card.get("recipes") or []],
            sorted(json.dumps(o, sort_keys=True) for o in overrides),
        ],
        sort_keys=True,
    )


def same_people(card: dict, other: dict) -> bool:
    """Whether two cards are for the same people (headcount and diners line). A card with the
    saved fingerprint is the saved plan's version only for the same people: a people turn can
    keep the dishes for another company."""
    return card.get("headcount") == other.get("headcount") and card.get("diners") == other.get(
        "diners"
    )


def card_version(card: dict) -> str:
    """The card's version token: a short hash of its fingerprint. The client echoes it on a save
    or a dish edit, which is refused as `stale_card` when the card changed since (plan 3c
    spec 6.1, two tabs)."""
    return hashlib.sha256(card_fingerprint(card).encode()).hexdigest()[:16]


def saved_constraints(values: dict) -> dict:
    """The meal's constraints as saved: guest rules stay anonymous, no names."""
    constraints = values.get("constraints") or {}
    return {
        "headcount": constraints.get("headcount"),
        "diner_ids": list(constraints.get("diner_ids") or []),
        "guest_rules": list(constraints.get("guest_rules") or []),
        "unconfirmed_diners": constraints.get("unconfirmed_diners") or 0,
        "meal_avoid": list(constraints.get("meal_avoid") or []),
    }


def strip_diner(constraints: dict, edits: list, diner_id: int) -> tuple[dict, list]:
    """A saved plan without a deleted friend (spec 6.9): their id leaves `diner_ids`, their
    meal rules leave `guest_rules`, and the edit log keeps each entry's action, dish and time
    but drops the overrides of their rules. The headcount stays. Returns new objects."""
    key = f"diner:{diner_id}"
    stripped = {
        **constraints,
        "diner_ids": [i for i in constraints.get("diner_ids") or [] if i != diner_id],
        "guest_rules": [
            rule for rule in constraints.get("guest_rules") or [] if rule.get("diner_key") != key
        ],
    }
    log = []
    for entry in edits:
        if "overrides" in entry:
            kept = [o for o in entry["overrides"] or [] if o.get("diner_key") != key]
            entry = {**entry, "overrides": kept}
        log.append(dict(entry))
    return stripped, log


def write_saved_plan(
    session: Session, thread_id: str, values: dict, card: dict, plan_id: int | None
) -> int:
    """Insert the plan, or replace the row `plan_id` names (a row that is gone gets a new one).
    Flushes; the caller's session commits."""
    constraints = saved_constraints(values)
    edits = list((card.get("edit") or {}).get("log") or [])
    plan = session.get(MealPlan, plan_id) if plan_id is not None else None
    if plan is None:
        plan = MealPlan(
            thread_id=thread_id,
            constraints=constraints,
            edits=edits,
            confirmed_at=datetime.now(timezone.utc),
        )
        session.add(plan)
    else:
        plan.constraints = constraints
        plan.edits = edits
        plan.confirmed_at = datetime.now(timezone.utc)
        session.execute(delete(MealPlanItem).where(MealPlanItem.plan_id == plan.id))
    session.flush()
    for recipe in card["recipes"]:
        session.add(
            MealPlanItem(
                plan_id=plan.id,
                recipe_id=recipe["id"],
                recipe_title=recipe["title"],
                servings=recipe.get("servings"),
            )
        )
    session.flush()
    session.refresh(plan)
    return plan.id


def list_view(session: Session, plan_id: int) -> dict | None:
    """A saved plan's list as the client gets it, or None when the plan or its list is gone:
    `saved_at` is the plan's last save, `titles` its dishes in order, `rev` the list's
    revision, which a list write sends back."""
    plan = session.get(MealPlan, plan_id)
    row = session.scalar(select(ShoppingList).where(ShoppingList.plan_id == plan_id))
    if plan is None or row is None:
        return None
    draft = ShoppingDraft.model_validate(row.items).model_dump(mode="json")
    titles = session.scalars(
        select(MealPlanItem.recipe_title)
        .where(MealPlanItem.plan_id == plan_id)
        .order_by(MealPlanItem.id)
    )
    return {
        "plan_id": plan_id,
        "confirmed": row.confirmed,
        "ever_confirmed": row.ever_confirmed,
        "rev": row.rev,
        "saved_at": plan.confirmed_at.isoformat(),
        "titles": list(titles),
        **draft,
    }
