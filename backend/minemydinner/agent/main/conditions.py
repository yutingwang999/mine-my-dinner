"""A change of conditions on the current plan, in code (plan 2a): mode, time limit, must and
prefer use, this meal's avoidances, and who eats. The counts are the meal target's
(agent/main/counts.py), given by the caller: a rule change never changes them. Shared by the
main agent's `change_conditions`, `change_diners` and `apply_button`.

The steps follow the workflow's `build_change` (agent/graph.py) without its frame and picker:
the new request, the problem check, the spec with its fix-ups, the meal-avoid categories, the
constraints, then the plan's dishes validated against them. Unlocked dishes that now break a
diner rule, this meal's avoidance or have unknown allergens leave the plan; locked dishes (added
by hand or kept against a rule) stay as open conflicts, except that a diner change also removes
one that breaks an allergy coming with it (`_diner_change_allergy_breakers`). Stock, cookware and time problems are
warnings only. The agent fills any gap and removes any surplus, from the candidates and
surplus dishes listed. Nothing here writes state."""

from typing import Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.agent.card_text import next_actions, unmet_for_user
from minemydinner.agent.change_rules import stated_conditions
from minemydinner.agent.change_step import conditions_changed
from minemydinner.agent.default_table import load_default_table
from minemydinner.agent.change_text import (
    carried_overrides,
    deleted_note,
    kept_locked,
    must_unmet_names,
    open_conflict_ids,
    revision_defaults,
)
from minemydinner.agent.edits import Conflict, find_conflicts, locked_ids, revised_card
from minemydinner.agent.follow_up import FollowUpReading, request_after, stated_avoid_categories
from minemydinner.agent.frame import RULE_BREAKS, breaking_from
from minemydinner.agent.graph import live_plan, reply_card
from minemydinner.agent.main.candidates import (
    CategoryCandidates,
    refill_candidates,
    surplus_dishes,
)
from minemydinner.agent.main.context import EVERY_DINER_CODE, conflict_code, rule_text
from minemydinner.agent.main.counts import (
    MealTarget,
    count_view,
    planned_request,
    spec_with_target,
)
from minemydinner.agent.plan_card import meal_constraints, with_meal_avoid
from minemydinner.agent.request import ParsedRequest, request_problem
from minemydinner.llm.client import LLMClient
from minemydinner.models import DietaryRule
from minemydinner.planning.composition import count_categories
from minemydinner.planning.context import MEAL_KEY, load_planning_context
from minemydinner.planning.validate import Finding, PlanSpec, validate_plan

# The findings shown as warnings: stock (fridge-only), cookware and the time limit.
WARNING_CODES = ("H1", "H3", "H6")
# The findings no button can resolve on a kept plan: a conflict of a locked dish (H2) and a
# dish not in the library (H5). They never reach the card's next actions.
_NO_BUTTON_CODES = ("H2", "H5")
# The people fields of the constraints: a change in any of them is a change of who eats.
_PEOPLE_FIELDS = ("diner_ids", "headcount", "unconfirmed_diners")


class RemovedDish(BaseModel):
    """A plan dish that breaks a rule: removed, or kept because it is locked."""

    recipe_id: int
    title: str
    reason: Literal["diner_rule", "meal_avoid"]
    # Who and what, by label only: "Diner 2: peanuts", "This meal: 牛肉".
    rule: str


class ConditionChange(BaseModel):
    request: dict
    spec: dict
    constraints: dict
    defaults_used: list
    # The new card; None when nothing changed or the request is contradictory.
    card: dict | None = None
    # Without a card, `removed` is empty and `kept_conflicts` still names the locked dishes
    # that break a rule.
    removed: list[RemovedDish] = Field(default_factory=list)
    kept_conflicts: list[RemovedDish] = Field(default_factory=list)
    # The meal target the spec's counts come from.
    target: MealTarget
    # Stock, cookware and time problems of the dishes left, in `unmet_for_user` words.
    warnings: list[str] = Field(default_factory=list)
    # The counts the tool result shows (`count_view`): the target, the present counts, and the
    # gaps and surplus of the dishes left against the target. Code removes no surplus dish:
    # the agent does (`change_plan`) or asks which. Empty when no card was made.
    view: dict = Field(default_factory=dict)
    # The refill candidates of the view's gaps and the dishes of its surplus (candidates.py).
    candidates: dict[str, CategoryCandidates] = Field(default_factory=dict)
    surplus_dishes: list[dict] = Field(default_factory=list)
    must_unmet: list[str] = Field(default_factory=list)
    # The `request_problem` code of a contradictory request.
    problem: str | None = None


def _cleared_conditions(spec: PlanSpec, base: dict, request: dict) -> PlanSpec:
    """The conditions the request takes back, which `revision_spec` never clears (a null or
    an empty list states nothing): a time limit the base had and the request drops, and
    must-use names it empties. As `build_change`'s clear_time_limit and no_longer_must_use
    fix-ups for a reading, and `spec_changes` for the drop_time_limit and relax_named
    buttons.

    It applies to every button request, compared with the plan's request, not only to those
    two buttons: it differs from `spec_changes` only when the card's request is not the plan's
    (a kept card whose request already dropped the limit or the names), and then the spec
    follows the card's request."""
    updates: dict = {}
    if base.get("time_limit_min") is not None and request.get("time_limit_min") is None:
        updates["time_limit_min"] = None
    for name in ("must_use", "all_use"):
        if (base.get(name) or []) != (request.get(name) or []):
            updates[name] = list(request.get(name) or [])
    return spec.model_copy(update=updates) if updates else spec


def _rule_words(session: Session, values: dict, findings: list[Finding], locale: str) -> str:
    """The rules a dish breaks, by label (`conflict_code`): "Diner 1: peanuts; This meal:
    beef". The labels are kept only inside a tool call's active label scope, so the callers
    are tools."""
    parts: list[str] = []
    for finding in findings:
        detail = finding.detail
        if "unknown" in detail:
            text = f"{EVERY_DINER_CODE}: unknown allergens ({', '.join(detail['unknown'])})"
        else:
            who = conflict_code(session, values, detail.get("diner_key"))
            target = rule_text(
                session, locale, detail.get("allergen"), detail.get("ingredient_id"),
                detail.get("text"),
            )
            text = f"{who}: {target}"
        if text not in parts:
            parts.append(text)
    return "; ".join(parts)


def _diner_change_allergy_breakers(
    session: Session,
    before: dict,
    after: dict,
    saved_before: set[int],
    h2: dict[int, list[Finding]],
) -> set[int]:
    """The dishes that break an allergy that comes with a diner change, from the constraints
    `before` to those `after`: a saved allergy (a profile row) of a diner who joins, and an
    allergy the diner card just confirmed for anyone eating, either saved to a profile (a row
    not among `saved_before`, the ids of the allergy rows before the card) or kept as a rule
    of the meal (new in `after`). An allergy only offered in the thread is none of these. `h2` holds no finding a plan override covers, so a conflict the
    user confirmed removes nothing."""

    def key(rule: dict) -> tuple:
        return tuple(rule.get(k) for k in ("diner_key", "allergen", "ingredient_id", "text"))

    def meal_allergies(constraints: dict) -> set[tuple]:
        rules = constraints.get("guest_rules") or []
        return {key(r) for r in rules if r["rule_type"] == "allergy"}

    allergies = meal_allergies(after) - meal_allergies(before)
    joining = set(after["diner_ids"]) - set(before["diner_ids"])
    rows = session.scalars(
        select(DietaryRule).where(
            DietaryRule.diner_id.in_(after["diner_ids"]), DietaryRule.rule_type == "allergy"
        )
    )
    allergies |= {
        (f"diner:{row.diner_id}", row.allergen, row.ingredient_id, row.text)
        for row in rows
        if row.diner_id in joining or row.id not in saved_before
    }
    return {
        recipe_id
        for recipe_id, findings in h2.items()
        if any(
            f.detail.get("rule_type") == "allergy" and key(f.detail) in allergies
            for f in findings
        )
    }


def button_actions(card: dict, violations: list[Finding]) -> list[str]:
    """The next actions of a card the agent changed, from its validation: only what a button
    can act on. A card with no dishes offers none: the agent asks or refills, and a button
    has nothing to revise. A locked dish's open conflict (H2) would offer shopping or fewer
    dishes, which cannot resolve it, and no button adds a dish to the library (H5)."""
    if not card.get("recipes"):
        return []
    codes = [v.code for v in violations if v.code not in _NO_BUTTON_CODES]
    return next_actions(card["spec"], [], list(dict.fromkeys(codes)))


def _same_people(before: dict, after: dict) -> bool:
    def people(data: dict) -> tuple:
        rules = [r for r in data.get("guest_rules") or [] if r["diner_key"] != MEAL_KEY]
        return (*(data.get(name) for name in _PEOPLE_FIELDS), rules)

    return people(before) == people(after)


def condition_change(
    session: Session,
    values: dict,
    *,
    reading: FollowUpReading | None = None,
    request: dict | None = None,
    target: MealTarget,
    people_set: dict | None = None,
    locale: str,
    mark_kept: bool = False,
    client: LLMClient | None = None,
    saved_allergies_before: set[int] | None = None,
) -> ConditionChange:
    """Change the conditions of `values["current_plan"]`. A `reading` is applied to
    `values["plan_request"]` (`request_after`; its `meal_avoid` is the whole new list, so the
    caller passes every avoidance that stays); a `request` (a button's) is used as is. Exactly
    one is given. `people_set` replaces `values["constraints"]` as the people the constraints
    are built on (a diner change). Removed and kept dishes name their rules by "Diner N"
    label from the active label scope, so call it inside a tool.

    The spec's counts come from `target` alone; the request's own counts are checked for a
    contradiction (`request_problem`) and then replaced by the target's (`planned_request`),
    so the card's request plans the target again.

    On a contradictory request the outcome has no card and keeps the plan's spec, but its
    constraints are built from `people_set` when given (as `build_change`'s unclear exit: a
    confirmed diner set stands), with the plan's meal avoidance. `change_diners` does not use
    them: it saves nothing then.

    The card is a new model version (indexed as the next entry of `plan_versions`) with the
    dishes left, the new spec, request and meal avoidance, `plan_kept` (a button on it revises
    this plan) and next actions from its validation. The caller writes the state.

    `mark_kept` (a rule tool: a new rule against the plan): a locked dish stays locked even
    when it already has an open conflict, and a card is made when a kept dish has a conflict
    the plan's card does not show yet, so the card marks it open (`edit.conflicts`, as every
    revised card does). A plan whose card already shows them is left unchanged.

    `client` ranks the refill candidates by the request's query; without one, by text.

    `saved_allergies_before` (given on a diner change: the ids of the saved allergy rows
    before the diner card): a locked dish that breaks an allergy coming with the change is
    removed too (`_diner_change_allergy_breakers`). The workflow's people turn
    (`frame.build_frame`) replaces a locked dish for any diner rule it breaks; here a dietary
    restriction, unknown allergens and an allergy only offered keep the dish as an open
    conflict."""
    if (reading is None) == (request is None):
        raise ValueError("Give exactly one of reading and request")
    base = values.get("plan_request") or {}
    plan, deleted = live_plan(session, values["current_plan"])
    people = people_set if people_set is not None else values["constraints"]
    if reading is not None:
        present = count_categories(r["dish_type"] for r in plan["recipes"])["dishes"]
        new_request = request_after(base, reading, present)
    else:
        new_request = dict(request)

    def outcome(**fields) -> ConditionChange:
        kept = values["constraints"]
        if people_set is not None and "constraints" not in fields:
            kept = with_meal_avoid(
                session,
                people_set,
                list(plan.get("meal_avoid") or []),
                plan.get("meal_avoid_categories"),
            )
        return ConditionChange(
            **{
                "request": new_request,
                "spec": plan["spec"],
                "target": target,
                "constraints": kept,
                "defaults_used": list(plan.get("defaults_used") or []),
                **fields,
            }
        )

    problem = request_problem(
        ParsedRequest.model_validate(new_request),
        exact_sides_below_total=False,
        table=load_default_table(session),
    )
    if problem:
        return outcome(problem=problem)
    # The request's counts are the target's from here on (none while it came from the
    # defaults, so planning it again takes the defaults).
    new_request = planned_request(new_request, target)
    try:
        spec = PlanSpec.model_validate(
            {**plan["spec"], **stated_conditions(base, new_request)}
        )
        spec = _cleared_conditions(spec, base, new_request)
        spec = PlanSpec.model_validate(spec_with_target(spec.model_dump(), target))
    except ValidationError:
        return outcome(problem="invalid_counts")

    if reading is None:
        # An empty list never clears the plan's avoidance on a button's request.
        meal_avoid = list(new_request.get("meal_avoid") or plan.get("meal_avoid") or [])
        avoid_categories = {
            **(plan.get("meal_avoid_categories") or {}),
            **(new_request.get("meal_avoid_categories") or {}),
        }
    else:
        meal_avoid = list(new_request.get("meal_avoid") or [])
        avoid_categories = {
            **(plan.get("meal_avoid_categories") or {}),
            **stated_avoid_categories(reading),
        }
        # Carried with the request, so a button on the card still knows this turn's.
        new_request["meal_avoid_categories"] = {
            word: category
            for word, category in avoid_categories.items()
            if word in {name.strip() for name in meal_avoid}
        }
    constraints = with_meal_avoid(session, people, meal_avoid, avoid_categories)
    defaults_used = revision_defaults(plan.get("defaults_used") or [], plan["spec"], spec)

    ids = [r["id"] for r in plan["recipes"]]
    ctx = load_planning_context(
        session,
        meal_constraints(
            {"constraints": constraints, "saved_plan_id": values.get("saved_plan_id")}
        ),
    )
    found = validate_plan(session, ctx, spec, ids, carried_overrides(plan, ids))
    breaking = breaking_from(found)
    # As `build_change`: a dish with a conflict the user never confirmed is not locked
    # (unless `mark_kept`: a rule tool keeps a hand-added dish it is asking about).
    locked = locked_ids(plan) if mark_kept else locked_ids(plan) - open_conflict_ids(plan)
    titles = {r["id"]: r["title"] for r in plan["recipes"]}
    types = {r["id"]: r["dish_type"] for r in plan["recipes"]}
    h2: dict[int, list[Finding]] = {}
    for finding in found.violations:
        if finding.code == "H2" and finding.recipe_id is not None:
            h2.setdefault(finding.recipe_id, []).append(finding)
    if saved_allergies_before is not None:
        locked = locked - _diner_change_allergy_breakers(
            session, values["constraints"], constraints, saved_allergies_before, h2
        )

    def breaker(recipe_id: int) -> RemovedDish:
        return RemovedDish(
            recipe_id=recipe_id,
            title=titles.get(recipe_id, ""),
            reason=breaking[recipe_id],
            rule=_rule_words(session, values, h2.get(recipe_id, []), locale),
        )

    rule_breakers = [i for i in ids if breaking.get(i) in RULE_BREAKS]
    removed = [breaker(i) for i in rule_breakers if i not in locked]
    kept_conflicts = [breaker(i) for i in rule_breakers if i in locked]
    gone = {d.recipe_id for d in removed}
    left = [i for i in ids if i not in gone]

    # The same target as the plan's card: no count changed (the spec's counts are the
    # target's).
    unchanged = (
        not deleted
        and not removed
        and plan.get("meal_target") == target.model_dump(mode="json")
        and not conditions_changed(plan, spec.model_dump(), constraints["meal_avoid"])
        and constraints["meal_avoid_categories"] == (plan.get("meal_avoid_categories") or {})
        and _same_people(values["constraints"], constraints)
    )
    fields = {
        "spec": spec.model_dump(),
        "constraints": constraints,
        "defaults_used": defaults_used,
    }
    if unchanged and mark_kept and kept_conflicts:
        # A kept dish's conflict the card does not show yet needs a card that marks it.
        shown = {
            Conflict.model_validate(c).key()
            for c in (plan.get("edit") or {}).get("conflicts", [])
        }
        kept_ids = {d.recipe_id for d in kept_conflicts}
        wanted = {
            c.key()
            for c in find_conflicts(session, values, found.violations, locale)
            if c.recipe_id in kept_ids
        }
        unchanged = wanted <= shown
    if unchanged:
        # No card; the locked breakers are still named (a new rule's caller shows them).
        return outcome(**fields, kept_conflicts=kept_conflicts)

    overrides = carried_overrides(plan, left)
    result = validate_plan(session, ctx, spec, left, overrides) if gone else found
    card_values = {**values, **fields}
    card = revised_card(
        session,
        ctx,
        card_values,
        recipe_ids=left,
        result=result,
        overrides=overrides,
        locked=kept_locked(plan, left),
        index=len(values.get("plan_versions") or []),
        locale=locale,
    )
    card["notes"] = deleted_note(values["current_plan"], deleted)
    card = reply_card(card, new_request, plan_kept=True)
    card["next_actions"] = button_actions(card, result.violations)
    card["meal_target"] = target.model_dump(mode="json")
    view = count_view(target, card["spec"], [types[i] for i in left])
    return outcome(
        **fields,
        card=card,
        removed=removed,
        kept_conflicts=kept_conflicts,
        warnings=[
            unmet_for_user(v.model_dump(), titles, locale)
            for v in result.violations
            if v.code in WARNING_CODES
        ],
        view=view,
        # `ids` holds the dishes left and the ones removed.
        candidates=refill_candidates(
            session, client, ctx, card["spec"], new_request, view["count_gaps"], ids
        ),
        surplus_dishes=surplus_dishes(card, view["count_surplus"]),
        must_unmet=sorted(must_unmet_names(result.violations)),
    )

