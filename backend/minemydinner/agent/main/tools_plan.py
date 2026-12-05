"""The main agent's plan tools: `make_plan` runs the plan flow for a whole new meal, and
`save_plan` saves the newest card as the save button does."""

import json
from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool, tool
from langgraph.types import Command

from minemydinner.agent.graph import PERSISTENT_KEYS
from minemydinner.agent.main.state import MainDeps
from minemydinner.agent.main.tools_change import CHANGE_TOOLS
from minemydinner.agent.main.tools_read import READ_TOOLS
from minemydinner.agent.request import ParsedRequest
from minemydinner.agent.saving_flow import save_newest
from minemydinner.planning.tools import tools_version


SAVE_PLAN = "save_plan"


def _tool_message(
    runtime: ToolRuntime, payload: dict[str, Any], name: str | None = None
) -> ToolMessage:
    return ToolMessage(
        json.dumps(payload, ensure_ascii=False), tool_call_id=runtime.tool_call_id, name=name
    )


def conversation(messages: list) -> list:
    """The user's messages and the agent's final replies, without tool calls and results."""
    return [
        m
        for m in messages
        if isinstance(m, HumanMessage) or (isinstance(m, AIMessage) and not m.tool_calls)
    ]


def _plan_status(card: dict) -> str:
    if not card.get("recipes"):
        return "no_plan"
    return "planned" if card.get("passed") else "closest"


@tool(
    "make_plan",
    description=(
        "Plan a whole new meal with the planner. Call it alone, never beside another tool. "
        "brief: what the user wants, in your words, quoting the user. request: only what the "
        "user stated; leave the rest null, code fills defaults and lists them in "
        'defaults_used. Returns {"status": "needs_answers", "fields", "problem"} when the '
        "user must answer first (ask in your reply), or the plan: status planned, closest "
        "(some rules not met) or no_plan, the dishes, the planner's note, unmet rules, "
        "reasons (shortfalls that stopped planning), missing ingredients and the defaults "
        "used."
    ),
)
def make_plan_tool(brief: str, request: ParsedRequest, runtime: ToolRuntime[MainDeps]) -> Command:
    deps = runtime.context
    state = runtime.state
    flow_input = {
        # First, so this call's request replaces the thread's stored one (a persistent key).
        **{key: state.get(key) for key in PERSISTENT_KEYS},
        "messages": conversation(state["messages"]),
        "locale": state.get("locale") or "en",
        "request": request.model_dump(),
        # The diner card's total starts from the headcount this request states.
        "parsed_headcount": request.headcount,
    }
    # The flow's interrupts (style question, diner card) pause the turn here; on resume the
    # tool runs again from the start and the flow resumes from its own checkpoint.
    output = deps.plan_flow.invoke(flow_input)
    run_id = state.get("turn_run_id")
    if run_id is not None:
        # Recorded after the flow, so a resumed run records it once; the record keeps the
        # form sent to models (nicknames replaced).
        deps.recorder.add_event(run_id, {"kind": "brief", "text": deps.client.prepare_text(brief)})
    gate = output.get("plan_gate")
    if gate is not None:
        payload = {
            "status": "needs_answers",
            "fields": gate["fields"],
            "problem": gate.get("problem"),
        }
        return Command(
            update={
                "asked_question": output.get("asked_question"),
                "messages": [_tool_message(runtime, payload)],
            }
        )
    card = output["current_plan"]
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
    }
    update = {key: output.get(key) for key in PERSISTENT_KEYS if key != "reply_plans"}
    # The question for this request is settled: the next new meal under "ask first" is asked
    # again.
    update["asked_question"] = False
    return Command(
        update={**update, "turn_card": card, "messages": [_tool_message(runtime, payload)]}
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
            update={"messages": [_tool_message(runtime, {"status": "not_shown_yet"})]}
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
            "messages": [_tool_message(runtime, {"status": outcome.status}, SAVE_PLAN)],
        }
    )


PLAN_TOOLS: list[BaseTool] = [make_plan_tool, save_plan_tool]
# The main agent's model-facing tool surface.
MAIN_TOOLS_VERSION = tools_version(READ_TOOLS + PLAN_TOOLS + CHANGE_TOOLS, [])
