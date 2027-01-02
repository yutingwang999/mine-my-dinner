"""The main agent's diner tool: `change_diners` changes who eats on the current plan. The diner
card confirms the people (its interrupt pauses the turn); code then applies the new people to
the plan (`condition_change`): unlocked dishes that break their rules leave, and the meal
target moves with the headcount only while it came from the defaults (dish counts design,
decision 5); counts the user states with the people build it as `make_plan` would. Gaps and surplus show against the
target. The agent fills them, or makes the meal again when most of the plan had to change.
Counts that contradict each other change nothing."""

from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, tool
from langgraph.types import Command
from sqlalchemy import select

from minemydinner.agent.change_rules import COUNT_GROUP, carry_unstated
from minemydinner.agent.change_text import open_conflict_ids
from minemydinner.agent.default_table import DefaultTable, load_default_table
from minemydinner.agent.diner_change import must_change, people_constraints, remakes
from minemydinner.agent.edits import locked_ids
from minemydinner.agent.graph import PERSISTENT_KEYS, live_plan
from minemydinner.agent.labels import current_table
from minemydinner.agent.main import schemas
from minemydinner.agent.main.candidates import NO_OTHER_DISH_NOTE, REMOVED_MARK_NOTE
from minemydinner.agent.main.conditions import ConditionChange, condition_change
from minemydinner.agent.main.counts import (
    HeadcountChange,
    MealTarget,
    apply_count_change,
    current_target,
    target_from_spec,
)
from minemydinner.agent.main.plan_counts import present_counts, states_counts
from minemydinner.agent.main.state import MainDeps
from minemydinner.agent.main.tool_message import has_dishes, no_plan_command, tool_message
from minemydinner.agent.main.tools_conditions import condition_payload, condition_update
from minemydinner.agent.main.tools_plan import conversation, moved_allergen_fields
from minemydinner.agent.request import (
    ParsedRequest,
    apply_defaults,
    request_problem,
)
from minemydinner.models import DietaryRule

CHANGE_DINERS = "change_diners"


def _adopt_labels(labels: dict | None) -> None:
    """Give the active label scope the labels the diner card gave out (a new guest's), so
    the rules of the new people are named as the card named them."""
    table = current_table()
    if table is None or not labels:
        return
    for key, label in (labels.get("labels") or {}).items():
        table.labels.setdefault(key, label)
    for key, name in (labels.get("names") or {}).items():
        table.names.setdefault(key, name)


def changed_request(base: dict, people: dict, headcount: int) -> dict:
    """The plan's request with the new headcount. The counts the people facts state replace
    the whole count group (checked for a contradiction by `condition_change`); the target's
    counts then replace them (`planned_request`)."""
    request = {**base, "headcount": headcount}
    if states_counts(people):
        request.update({name: people.get(name) for name in COUNT_GROUP})
    return request


def _new_target(
    target: MealTarget,
    old: int,
    request: dict,
    people: dict,
    present: dict,
    table: DefaultTable,
) -> tuple[MealTarget, bool]:
    """The target after a diner change, and whether the defaults moved its counts. With no
    count in the people facts, the headcount moves the target while it came from the defaults
    (decision 5). Counts stated with the people build the target as `make_plan` does for the
    same words: `apply_defaults` on the changed `request` with the user's table (a total from
    the headcount for a side named alone, the bounds, unstated categories 0), then
    `target_from_spec`. A contradictory request keeps the moved target: `condition_change`
    reports it (`request_problem`, as `make_plan`'s gate)."""
    new = int(request["headcount"])
    moved = apply_count_change(target, HeadcountChange(old=old, new=new), present, table)
    if not states_counts(people):
        return moved, (moved.dishes, moved.soups) != (target.dishes, target.soups)
    parsed = ParsedRequest.model_validate(request)
    if request_problem(parsed, exact_sides_below_total=False, table=table):
        return moved, False
    spec, _, _, _ = apply_defaults(parsed, headcount=new, table=table)
    return target_from_spec(spec.model_dump(), from_defaults=False), False


def _remake_advised(plan: dict, change: ConditionChange) -> bool:
    """More than half of the plan had to change (`remakes`): its rule breakers, removed or
    kept, and the dishes and soups the new target drops (the plan's counts above it). As the
    workflow's people turn, only when some dish is unlocked: with every dish locked a remake
    would change nothing. `plan` is the live plan (`live_plan`), as `condition_change` judges
    it."""
    recipes = plan["recipes"]
    ids = [r["id"] for r in recipes]
    breaking = {d.recipe_id: d.reason for d in [*change.removed, *change.kept_conflicts]}
    present = present_counts(recipes)
    kept = {"dishes": change.target.dishes, "soups": change.target.soups}
    must = must_change(breaking, present, kept, {r["id"]: r["dish_type"] for r in recipes})
    # A locked dish removed for an allergy of this change counts in `must` as any breaker
    # does, but it is still locked here: it does not make a remake possible by itself.
    locked = locked_ids(plan) - open_conflict_ids(plan)
    return remakes(len(ids), must) and any(i not in locked for i in ids)


@tool(
    CHANGE_DINERS,
    description=(
        "Change who eats on the current plan: people join or leave, the headcount changes, "
        "or another person's allergies or avoided foods are stated. Call it alone, never "
        "beside another tool. people: only the people facts the user stated (headcount, "
        "others_mentioned, guests, friend_rules; self_rules holds only the user's own diet "
        "words); counts only when the user states them. The user confirms the people on a card "
        "first. Returns skipped (the user skipped the card; nothing changed); changed with "
        "removed and kept_conflicts "
        "(dishes that break the new people's rules, each with the rule; a saved allergy of "
        "someone joining or an allergy confirmed on this card removes even a dish added by "
        "hand), target, present, "
        "count_gaps (category: how many dishes the plan now lacks; fill them with "
        "change_plan), count_surplus, candidates (with gaps: fitting dishes per missing "
        "category; " + NO_OTHER_DISH_NOTE + ") and surplus_dishes, must_unmet, warnings, "
        "headcount (before and after), "
        "defaults_moved (only when the default counts for the new headcount moved the "
        "target: tell the user) and remake_advised (most of the plan had to change: "
        "consider make_plan for a new meal, or ask the user); unchanged; unclear with the "
        "problem (the stated counts contradict each other; the plan, counts and diners are "
        "unchanged, though what the user ticked to save on the card stays saved; ask the "
        "user); or "
        "no_plan. not_on_allergen_list (only when there are any): stated allergies that are "
        "not on the fixed allergen list; they are avoided as foods instead. "
        "meal_avoid_not_used (only when there is any): foods of people.meal_avoid, which this "
        "tool does not use; what this meal leaves out goes to change_conditions. " + REMOVED_MARK_NOTE
    ),
)
def change_diners_tool(people: schemas.ParsedRequest, runtime: ToolRuntime[MainDeps]) -> Command:
    deps = runtime.context
    state = runtime.state
    plan = state.get("current_plan")
    if not has_dishes(plan):
        return no_plan_command(runtime)
    locale = state.get("locale") or "en"
    base = state.get("plan_request") or {}
    stated = people.model_dump()
    flow_input = {
        **{key: state.get(key) for key in PERSISTENT_KEYS},
        "messages": conversation(state["messages"]),
        "locale": locale,
        "request": carry_unstated(stated, base),
        # The card's total starts from the headcount the people facts state.
        "parsed_headcount": people.headcount,
        # A people turn on a plan with dishes: the card takes its follow-up shape.
        "reading": {"kind": "people"},
    }
    # This meal's avoidances belong to `change_conditions`: the result says they were not used.
    unused = {"meal_avoid_not_used": list(people.meal_avoid)} if people.meal_avoid else {}
    # Read before the card saves anything (on resume this runs again, ahead of the save), so
    # an allergy the card saves is told from one saved before.
    with deps.session_factory() as session:
        saved_before = set(
            session.scalars(select(DietaryRule.id).where(DietaryRule.rule_type == "allergy"))
        )
    # The card's interrupt pauses the turn here; on resume the tool runs again from the
    # start and the flow resumes from its own checkpoint.
    output = deps.diner_flow.invoke(flow_input)
    asked = {"questions": output.get("questions"), "diner_labels": output.get("diner_labels")}
    if output.get("diners_skipped"):
        message = tool_message(runtime, {"status": "skipped", **unused})
        return Command(update={**asked, "messages": [message]})

    settled = output["settled_diners"]
    old = int(state["constraints"]["headcount"])
    people_set = people_constraints(settled, state["constraints"])
    new = int(people_set["headcount"])
    with deps.session_factory() as session:
        # Without the dishes deleted from the library, as `condition_change` and the
        # workflow's people turn count them.
        live, _ = live_plan(session, plan)
        present = present_counts(live["recipes"])
        request = changed_request(base, stated, new)
        target, defaults_moved = _new_target(
            current_target(state), old, request, stated, present, load_default_table(session)
        )
        _adopt_labels(output.get("diner_labels"))
        change = condition_change(
            session,
            dict(state),
            request=request,
            target=target,
            people_set=people_set,
            locale=locale,
            client=deps.client,
            saved_allergies_before=saved_before,
        )
    if change.problem is not None:
        # Nothing is saved: the constraints, settled diners and plan stay as they were.
        message = tool_message(runtime, {**condition_payload(change), **unused})
        return Command(update={**asked, "messages": [message]})
    payload = {
        **condition_payload(change),
        "headcount": {"before": old, "after": new},
        **moved_allergen_fields(people),
        **unused,
    }
    update: dict[str, Any] = {**asked, "settled_diners": settled}
    if change.card is None:
        # The confirmed people stand when the plan does not change, so the constraints
        # and the plan's request never split from `settled_diners`.
        update.update(constraints=change.constraints, plan_request={**base, "headcount": new})
    else:
        if defaults_moved:
            # The defaults moved the target: the agent says so (decision 5).
            payload["defaults_moved"] = True
        payload["remake_advised"] = _remake_advised(live, change)
        update.update(condition_update(state, change))
        # The card's request holds the target's counts (`planned_request`), so "plan again"
        # plans the target. `counts_stated_now` is not kept with the plan's request.
        kept = {k: v for k, v in change.request.items() if k != "counts_stated_now"}
        update.update(request=kept, plan_request=kept)
    return Command(update={**update, "messages": [tool_message(runtime, payload)]})


DINER_TOOLS: list[BaseTool] = [change_diners_tool]
