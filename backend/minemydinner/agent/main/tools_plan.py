"""The main agent's plan tools: `make_plan` runs the plan flow for a whole new meal, and
`save_plan` saves the newest card as the save button does."""

from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import BaseTool, tool
from langgraph.types import Command

from minemydinner.agent.graph import PERSISTENT_KEYS
from minemydinner.agent.main.counts import (
    MealTarget,
    count_view,
    planned_request,
    target_from_spec,
)
from minemydinner.agent.main import schemas
from minemydinner.agent.main.plan_counts import states_counts
from minemydinner.agent.main.state import MainDeps
from minemydinner.agent.main.tool_message import tool_message
from minemydinner.agent.main.tools_read import diner_conflicts
from minemydinner.agent.planner_memory import newest_user_words
from minemydinner.agent.saving_flow import save_newest


MAKE_PLAN = "make_plan"
SAVE_PLAN = "save_plan"


def conversation(messages: list) -> list:
    """The user's messages and the agent's final replies, without tool calls and results."""
    return [
        m
        for m in messages
        if isinstance(m, HumanMessage) or (isinstance(m, AIMessage) and not m.tool_calls)
    ]


def favourites_fields(deps: MainDeps, output: dict) -> dict[str, Any]:
    """What the result says of the favourites switch, from the run's outcome: the favourites
    left out by tonight's conditions (`favourites_left_out`, title and reason; a rule's also
    names the diners and rules, by label), without those past the cap; or `favourites_none`
    when no favourite was found for tonight's dish types. Nothing when the switch is off or
    no shortlist was built."""
    outcome = output.get("favourites_outcome")
    if outcome is None or outcome["added"] is None:
        # The switch is off, or no shortlist was built: nothing to say.
        return {}
    if not outcome["added"] and not outcome["left_out"]:
        return {"favourites_none": True}
    shown = [item for item in outcome["left_out"] if item["reason"] != "over_cap"]
    left_out: list[dict[str, Any]] = [
        {"title": item["title"], "reason": item["reason"]} for item in shown
    ]
    if any(item["reason"] == "rule" for item in shown):
        with deps.session_factory() as session:
            for entry, item in zip(left_out, shown, strict=True):
                if item["reason"] == "rule":
                    entry["diners"] = diner_conflicts(session, output, item["detail"])
    return {"favourites_left_out": left_out} if left_out else {}


def _plan_status(card: dict) -> str:
    if not card.get("recipes"):
        return "no_plan"
    return "planned" if card.get("passed") else "closest"


@tool(
    MAKE_PLAN,
    description=(
        "Plan a whole new meal with the planner. Call it alone, never beside another tool. "
        "brief: what the user wants, in your words, quoting the user. The brief also says how "
        "this meal uses the user's memory (ratings, notes, preferences) when the user's words "
        "bear on it, for example when today's wish differs from a stored preference. "
        "request: only what the user stated; leave the rest null, code fills defaults and "
        "lists them in "
        'defaults_used. Returns {"status": "needs_answers", "fields", "problem"} when the '
        "user must answer first (ask in your reply), or the plan: status planned, closest "
        "(some rules not met) or no_plan, the dishes, the planner's note, unmet rules, "
        "reasons (shortfalls that stopped planning), missing ingredients and the defaults "
        "used. not_on_allergen_list (only when there are any): stated allergies that are not "
        "on the fixed allergen list; they are avoided as foods instead. With favourites set: "
        "favourites_left_out lists the user's favourites that this meal's conditions leave "
        "out, each with its title and reason (a rule's also names the diners and rules); the "
        "reply need not name them. favourites_none true: no favourite was found for this "
        "meal's dish types (the user may have favourites of other dish types only)."
    ),
)
def make_plan_tool(
    brief: str, request: schemas.PlanRequest, runtime: ToolRuntime[MainDeps]
) -> Command:
    # The diner card's total starts from the headcount this request states.
    return plan_meal(
        runtime,
        request.model_dump(),
        request.headcount,
        brief=brief,
        words=newest_user_words(runtime.state["messages"]),
        payload_extra=moved_allergen_fields(request),
    )


def moved_allergen_fields(request: schemas.ParsedRequest) -> dict[str, Any]:
    """What the result says of stated allergens outside the fixed list, only when any."""
    names = schemas.moved_allergen_names(request)
    return {"not_on_allergen_list": names} if names else {}


def plan_meal(
    runtime: ToolRuntime[MainDeps],
    request: dict,
    headcount: int | None,
    *,
    brief: str | None = None,
    words: str | None = None,
    target: MealTarget | None = None,
    flow_extra: dict[str, Any] | None = None,
    payload_extra: dict[str, Any] | None = None,
) -> Command:
    """Run the plan flow for a whole new meal from `request` (a ParsedRequest dump): the tool
    body of `make_plan`, shared with `apply_button`. `headcount` is the one the request states
    (the diner card's total starts from it); `brief` is recorded when given; `flow_extra` adds
    to the flow's input and `payload_extra` to the result the model reads.

    The meal target (dish counts design, "Who calls it"): a request that states no count on a
    thread whose target the user stated plans that target again ("重新规划一下"); a target from
    the defaults is derived from the defaults again. The plan's target is then the held one,
    or the planned spec's counts, from the defaults when the request stated no count. A plan
    returned short keeps its target; the shortfall shows as a gap.

    `target` (a button's, or "plan again"'s) is planned whatever counts the request states:
    the request's count group is replaced by it (`planned_request`)."""
    deps = runtime.context
    state = runtime.state
    if target is not None:
        request = planned_request(request, target)
        held = None if target.from_defaults else target
    else:
        held = state.get("meal_target")
        held = MealTarget.model_validate(held) if held is not None else None
        if held is not None and held.from_defaults:
            held = None
        if held is not None and not states_counts(request):
            request = planned_request(request, held)
        else:
            held = None
    stated = states_counts(request)
    flow_input = {
        # First, so this call's request replaces the thread's stored one (a persistent key).
        **{key: state.get(key) for key in PERSISTENT_KEYS},
        "messages": conversation(state["messages"]),
        "locale": state.get("locale") or "en",
        "request": request,
        "parsed_headcount": headcount,
        "planner_words": words,
        "planner_brief": brief,
        # Set by the run's opening when the favourites switch is on; cleared here, so a
        # result never reads an earlier run's.
        "favourites_outcome": None,
        **(flow_extra or {}),
    }
    # The flow's interrupts (style question, diner card) pause the turn here; on resume the
    # tool runs again from the start and the flow resumes from its own checkpoint.
    output = deps.plan_flow.invoke(flow_input)
    run_id = state.get("turn_run_id")
    if run_id is not None and brief is not None:
        # Recorded after the flow, so a resumed run records it once; the record keeps the
        # form sent to models (nicknames replaced).
        deps.recorder.add_event(run_id, {"kind": "brief", "text": deps.client.prepare_text(brief)})
    extra = payload_extra or {}
    gate = output.get("plan_gate")
    if gate is not None:
        payload = {
            "status": "needs_answers",
            "fields": gate["fields"],
            "problem": gate.get("problem"),
            **extra,
        }
        return Command(
            update={
                "asked_question": output.get("asked_question"),
                "messages": [tool_message(runtime, payload)],
            }
        )
    card = output["current_plan"]
    spec = output.get("spec") or card.get("spec")
    target = held or target_from_spec(spec, from_defaults=not stated)
    target_dump = target.model_dump(mode="json")
    versions = list(output.get("plan_versions") or [])
    # Every flow run that ends without a gate ends in `present_plan`, which appends its card
    # as the newest version: the card and that version carry the same target.
    if not versions or versions[-1] != card:
        raise RuntimeError("plan flow: the presented card is not the newest version")
    # `new_meal`: the removals before this card were of another meal (`refill_marks`).
    card = {**card, "meal_target": target_dump, "new_meal": True}
    versions[-1] = card
    dish_types = [r["dish_type"] for r in card.get("recipes") or []]
    note = next((m for m in reversed(output["messages"]) if isinstance(m, AIMessage)), None)
    payload = {
        "status": _plan_status(card),
        "dishes": [
            {"id": r["id"], "title": r["title"], "dish_type": r["dish_type"]}
            for r in card.get("recipes") or []
        ],
        "planner_note": note.text if note is not None else "",
        # Why the plan falls short: the rules not met, and the shortfalls that stopped it
        # before planning, so the reply can name the real cause.
        "unmet": [entry["text"] for entry in card.get("unmet") or []],
        "reasons": [
            {key: reason.get(key) for key in ("text", "category", "needed", "available")}
            for reason in card.get("reasons") or []
        ],
        "missing": card.get("missing") or {},
        "defaults_used": output.get("defaults_used") or [],
        **count_view(target, spec, dish_types),
        **favourites_fields(deps, output),
        **extra,
    }
    update = {key: output.get(key) for key in PERSISTENT_KEYS if key != "reply_plans"}
    update.update(current_plan=card, plan_versions=versions, meal_target=target_dump)
    # The question for this request is settled: the next new meal under "ask first" is asked
    # again.
    update["asked_question"] = False
    return Command(
        update={**update, "turn_card": card, "messages": [tool_message(runtime, payload)]}
    )


@tool(
    SAVE_PLAN,
    description=(
        "Save the newest plan card as the meal's plan, as the card's save button does. "
        'Returns {"status": ...}: saved; already (saved and unchanged); blocked (a dish has '
        "an open conflict with a rule); nothing (no card with dishes); not_shown_yet (the "
        "plan was made or changed in this turn; the user has not seen it)."
    ),
)
def save_plan_tool(runtime: ToolRuntime[MainDeps]) -> Command:
    deps = runtime.context
    state = runtime.state
    if state.get("turn_card") is not None:
        # The turn's new card reaches reply_plans only at the end of the turn: saving now
        # would save an older card. Only a plan the user has seen is saved.
        return Command(
            update={"messages": [tool_message(runtime, {"status": "not_shown_yet"})]}
        )
    locale = state.get("locale") or "en"
    thread_id = runtime.config["configurable"]["thread_id"]
    with deps.session_factory() as session:
        outcome = save_newest(session, thread_id, dict(state), locale, skip_saved=True)
        if outcome.status == "saved":
            session.commit()
    return Command(
        update={
            **outcome.update,
            # Named, so the stream reports the save (`saved`, `card_updated`) from it.
            "messages": [tool_message(runtime, {"status": outcome.status}, SAVE_PLAN)],
        }
    )


PLAN_TOOLS: list[BaseTool] = [make_plan_tool, save_plan_tool]
