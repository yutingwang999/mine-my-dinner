"""The main agent's diner tool: `change_diners` changes who eats on the current plan. The diner
card confirms the people (its interrupt pauses the turn); code then applies the new people to
the plan (`condition_change`): unlocked dishes that break their rules leave, and the counts the
new headcount moves show as gaps. The agent fills them, or makes the meal again when most of
the plan had to change."""

from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, tool
from langgraph.types import Command

from minemydinner.agent.change_rules import COUNT_GROUP, carry_unstated, owed_counts
from minemydinner.agent.change_text import open_conflict_ids
from minemydinner.agent.diner_change import moved_counts, must_change, people_constraints, remakes
from minemydinner.agent.edits import locked_ids
from minemydinner.agent.graph import PERSISTENT_KEYS, live_plan
from minemydinner.agent.labels import current_table
from minemydinner.agent.main.conditions import ConditionChange, condition_change
from minemydinner.agent.main.state import MainDeps
from minemydinner.agent.main.tool_message import tool_message
from minemydinner.agent.main.tools_conditions import condition_payload, condition_update
from minemydinner.agent.main.tools_plan import conversation
from minemydinner.agent.request import COUNT_FIELDS, ParsedRequest
from minemydinner.planning.composition import SPLIT_CATEGORIES, count_categories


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


def changed_request(base: dict, people: dict, headcount: int, moved: dict[str, int]) -> dict:
    """The plan's request with the new headcount. The counts the people facts state replace
    the whole count group; otherwise the counts the headcount moved do. Either binds as
    counts stated now; with neither, the plan keeps its own counts."""
    request = {**base, "headcount": headcount}
    if any(people.get(name) is not None for name in COUNT_FIELDS):
        counts = {name: people.get(name) for name in COUNT_GROUP}
    else:
        counts = dict(moved)
    request["counts_stated_now"] = bool(counts)
    if counts:
        for name in COUNT_GROUP:
            request[name] = [] if name == "range_fields" else None
        request.update(counts)
    return request


def with_meal_counts(request: dict, spec: dict) -> dict:
    """The request with the full counts of the meal: the counts of the change's spec (the
    plan's own counts and the ones it owes, with the headcount's moved counts on top), the
    sides as the spec binds them. `changed_request` writes only the moved counts, which bind
    the change; a request kept with only them would plan, on "plan again", only what moved
    (two to three people: one soup and no dish)."""
    counts = {name: spec.get(name) for name in (*COUNT_FIELDS, "meat_bound", "vegetable_bound")}
    sides = [counts[name] for name in SPLIT_CATEGORIES]
    exact = all(counts[b] in (None, "exact") for b in ("meat_bound", "vegetable_bound"))
    if None not in sides and exact and sum(sides) < counts["dishes"]:
        # Two exact sides below the total are read as minimums (`ranges_for`); written so,
        # a new plan from this request asks no contradiction question.
        counts.update(meat_bound="at_least", vegetable_bound="at_least")
    return {**request, **counts, "range_fields": []}


def _remake_advised(plan: dict, change: ConditionChange, moved: dict[str, int]) -> bool:
    """More than half of the plan had to change (`remakes`): its rule breakers, removed or
    kept, and the dishes the moved counts drop. As the workflow's people turn, only when some
    dish is unlocked: with every dish locked a remake would change nothing. `plan` is the live
    plan (`live_plan`), as `condition_change` judges it."""
    recipes = plan["recipes"]
    ids = [r["id"] for r in recipes]
    breaking = {d.recipe_id: d.reason for d in [*change.removed, *change.kept_conflicts]}
    present = count_categories(r["dish_type"] for r in recipes)
    must = must_change(breaking, present, moved, {r["id"]: r["dish_type"] for r in recipes})
    locked = locked_ids(plan) - open_conflict_ids(plan)
    return remakes(len(ids), must) and any(i not in locked for i in ids)


@tool(
    "change_diners",
    description=(
        "Change who eats on the current plan: people join or leave, the headcount changes, "
        "or someone's allergies or avoided foods are stated. Call it alone, never beside "
        "another tool. people: only the people facts the user stated (headcount, "
        "others_mentioned, guests, friend_rules, self_rules); counts only when the user "
        "states them. The user confirms the people on a card first. Returns skipped (the "
        "user skipped the card; nothing changed); changed with removed and kept_conflicts "
        "(dishes that break the new people's rules, each with the rule), count_gaps "
        "(category: how many dishes the plan now lacks, the new headcount included; fill "
        "them with change_plan), must_unmet, warnings, headcount (before and after) and "
        "remake_advised (most of the plan had to change: consider make_plan for a new meal, "
        "or ask the user); unchanged; unclear with the problem; or no_plan."
    ),
)
def change_diners_tool(people: ParsedRequest, runtime: ToolRuntime[MainDeps]) -> Command:
    deps = runtime.context
    state = runtime.state
    plan = state.get("current_plan")
    if not plan or not plan.get("recipes"):
        return Command(update={"messages": [tool_message(runtime, {"status": "no_plan"})]})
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
    # The card's interrupt pauses the turn here; on resume the tool runs again from the
    # start and the flow resumes from its own checkpoint.
    output = deps.diner_flow.invoke(flow_input)
    asked = {"questions": output.get("questions"), "diner_labels": output.get("diner_labels")}
    if output.get("diners_skipped"):
        message = tool_message(runtime, {"status": "skipped"})
        return Command(update={**asked, "messages": [message]})

    settled = output["settled_diners"]
    old = int(state["constraints"]["headcount"])
    people_set = people_constraints(settled, state["constraints"])
    new = int(people_set["headcount"])
    with deps.session_factory() as session:
        # Without the dishes deleted from the library, as `condition_change` and the
        # workflow's people turn count them.
        live, _ = live_plan(session, plan)
        present = count_categories(r["dish_type"] for r in live["recipes"])
        # The headcount moves the counts the plan asks for: the dishes present and the ones
        # it still owes from an earlier change (`owed_counts`), so a move never drops them.
        owed = owed_counts(live)
        wanted = {name: n + owed.get(name, 0) for name, n in present.items()}
        states_counts = any(stated.get(name) is not None for name in COUNT_FIELDS)
        moved = {} if states_counts else moved_counts(old, new, wanted)
        request = changed_request(base, stated, new, moved)
        _adopt_labels(output.get("diner_labels"))
        change = condition_change(
            session, dict(state), request=request, people_set=people_set, locale=locale
        )
    payload = {**condition_payload(change), "headcount": {"before": old, "after": new}}
    update: dict[str, Any] = {**asked, "settled_diners": settled}
    if change.card is None:
        # The confirmed people stand even when the plan does not change, so the constraints
        # and the plan's request never split from `settled_diners`.
        update.update(constraints=change.constraints, plan_request={**base, "headcount": new})
    else:
        payload["remake_advised"] = _remake_advised(live, change, moved)
        update.update(condition_update(state, change))
        # `counts_stated_now` says what this call's people facts stated; it is not kept with
        # the plan's request (the card keeps its request as built).
        kept = {k: v for k, v in change.request.items() if k != "counts_stated_now"}
        if moved:
            # The moved counts alone are not the meal: the plan's request keeps them all.
            # The card's own request (`change.card["request"]`) deliberately keeps only the
            # moved counts that bound the change; its buttons read the card's spec for a
            # missing total. Change both together, or neither.
            kept = with_meal_counts(kept, change.spec)
        update.update(request=kept, plan_request=kept)
    return Command(update={**update, "messages": [tool_message(runtime, payload)]})


DINER_TOOLS: list[BaseTool] = [change_diners_tool]
