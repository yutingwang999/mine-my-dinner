"""A change of the current plan by dish ids, as the main agent's change tools make it.

Code checks every change: added dishes must be library recipes, a locked dish leaves only
with the user's own words, and a dish with a conflict enters only with the user's
confirmation (design guarantee 1), recorded as the same `H2Override` a hand-added dish gets.
A change that applies is a new model version of the plan (not `edited`), with the request the
plan was built from, `plan_kept` (a button on it revises this plan) and its next actions."""

from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.agent.card_text import unmet_for_user
from minemydinner.agent.change_rules import COUNT_OWED, owed_after
from minemydinner.agent.change_text import carried_overrides, kept_locked
from minemydinner.agent.edits import (
    Conflict,
    _check,
    _conflicts,
    _log_override,
    _now,
    locked_ids,
    revised_card,
)
from minemydinner.agent.graph import _reply_card
from minemydinner.agent.main.conditions import button_actions
from minemydinner.models import Recipe
from minemydinner.planning.context import PlanningContext
from minemydinner.planning.validate import PlanSpec, validate_plan


class ReplacePair(BaseModel):
    """One dish replaced by another, in its place."""

    model_config = ConfigDict(populate_by_name=True)

    out: int
    in_: int = Field(alias="in")


class AgentChange(BaseModel):
    remove: list[int] = Field(default_factory=list)
    add: list[int] = Field(default_factory=list)
    replace: list[ReplacePair] = Field(default_factory=list)
    # The user's own words from this turn that ask to remove a locked dish.
    quote: str = ""


@dataclass
class ChangeOutcome:
    # The new card; None when nothing changed or the change needs confirmation first.
    plan: dict | None
    needs_confirmation: list[Conflict] = field(default_factory=list)
    # {"id", "reason"} per dish left as it is.
    refused: list[dict] = field(default_factory=list)
    # The validation findings the card shows (H2 and H5 aside).
    problems: list[str] = field(default_factory=list)


def _quote_ok(quote: str, words: str) -> bool:
    return bool(quote.strip()) and quote in words


def apply_agent_change(
    session: Session,
    ctx: PlanningContext,
    values: dict,
    change: AgentChange,
    confirmed: list[Conflict],
    words: str,
    locale: str,
) -> ChangeOutcome:
    """Apply `change` to `values["current_plan"]`. Refused dishes are left as they are; a
    conflict of an added dish not in `confirmed` stops the whole change (nothing applies).
    Otherwise the card is a new model version, indexed as the next entry of `plan_versions`;
    the caller appends it and writes the state."""
    plan = values["current_plan"]
    ids = [r["id"] for r in plan["recipes"]]
    locked = locked_ids(plan)
    known = set(
        session.scalars(
            select(Recipe.id).where(Recipe.id.in_([*change.add, *(p.in_ for p in change.replace)]))
        )
    )
    refused: list[dict] = []
    log: list[dict] = []

    def removable(recipe_id: int) -> bool:
        if recipe_id not in ids:
            refused.append({"id": recipe_id, "reason": "not_in_plan"})
            return False
        if recipe_id in locked and not _quote_ok(change.quote, words):
            refused.append({"id": recipe_id, "reason": "locked_without_quote"})
            return False
        return True

    def addable(recipe_id: int) -> bool:
        if recipe_id not in known:
            refused.append({"id": recipe_id, "reason": "not_in_library"})
            return False
        if recipe_id in ids:
            refused.append({"id": recipe_id, "reason": "already_in_plan"})
            return False
        return True

    added: list[int] = []
    for pair in change.replace:
        # A pair applies whole or not at all.
        if removable(pair.out) and addable(pair.in_):
            ids[ids.index(pair.out)] = pair.in_
            added.append(pair.in_)
            log += [
                {"action": "remove", "recipe_id": pair.out, "at": _now()},
                {"action": "add", "recipe_id": pair.in_, "at": _now()},
            ]
    for recipe_id in change.remove:
        if removable(recipe_id):
            ids.remove(recipe_id)
            log.append({"action": "remove", "recipe_id": recipe_id, "at": _now()})
    for recipe_id in change.add:
        if addable(recipe_id):
            ids.append(recipe_id)
            added.append(recipe_id)
            log.append({"action": "add", "recipe_id": recipe_id, "at": _now()})

    if ids == [r["id"] for r in plan["recipes"]]:
        return ChangeOutcome(plan=None, refused=refused)

    checked = {**values, "spec": plan["spec"]}
    titles = {r["id"]: r["title"] for r in plan["recipes"]}
    overrides = carried_overrides(plan, ids)
    live, overrides, _, result = _check(session, ctx, checked, ids, overrides, titles)
    asked = [
        c
        for c in _conflicts(session, checked, result.violations, locale)
        if c.recipe_id in added
    ]
    confirmed_keys = {c.key() for c in confirmed}
    if any(c.key() not in confirmed_keys for c in asked):
        # Every conflict of the added dishes is listed, so one confirmation covers them all.
        return ChangeOutcome(plan=None, needs_confirmation=asked, refused=refused)

    granted = [c.override() for c in asked]
    if granted:
        overrides = [*overrides, *granted]
        spec = PlanSpec.model_validate(plan["spec"])
        result = validate_plan(session, ctx, spec, live, overrides)
        for entry in log:
            if entry["action"] == "add":
                entry["overrides"] = [
                    _log_override(o) for o in granted if o.recipe_id == entry["recipe_id"]
                ]
    with_override = {c.recipe_id for c in asked}
    card = revised_card(
        session,
        ctx,
        checked,
        recipe_ids=live,
        result=result,
        overrides=overrides,
        locked=[*kept_locked(plan, live), *(i for i in live if i in with_override)],
        index=len(values.get("plan_versions") or []),
        locale=locale,
    )
    # The edit log keeps what the change did and the overrides the user granted.
    card["edit"]["log"] = log
    card = _reply_card(card, values.get("plan_request"), plan_kept=True)
    card["next_actions"] = button_actions(card["spec"], result.violations)
    # What the plan still owes from an earlier change of conditions: an added dish fills it, a
    # dish removed here (by the user's wish) never adds to it.
    owed = owed_after(
        plan.get(COUNT_OWED), card["spec"], [r["dish_type"] for r in card["recipes"]]
    )
    if owed:
        card[COUNT_OWED] = owed
    dish_titles = {r["id"]: r["title"] for r in card["recipes"]}
    problems = [
        unmet_for_user(v.model_dump(), dish_titles, locale)
        for v in result.violations
        if v.code not in ("H2", "H5")
    ]
    return ChangeOutcome(plan=card, refused=refused, problems=problems)
