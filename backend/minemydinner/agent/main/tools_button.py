"""The main agent's button tool: `apply_button` runs a plan card's next-action button, or
"plan again", in code. `ButtonMiddleware` calls it in place of the turn's first model call, so
no model reads the fixed message first. As the workflow's `route_intent`: a button on a card
that kept its plan (or left parts unfinished) revises the current plan (`condition_change`);
any other button, and "plan again", plans a new meal through make_plan's path. Every button
counts from the meal target (dish counts design, decision 7)."""

from langchain.tools import ToolRuntime
from langchain_core.messages import HumanMessage
from langchain_core.tools import BaseTool, tool
from langgraph.types import Command

from minemydinner.agent.actions import COUNT_ACTIONS, action_of
from minemydinner.agent.default_table import load_default_table
from minemydinner.agent.graph import REPLAN_BUTTON, _button_card, button_request, live_plan
from minemydinner.agent.main.conditions import condition_change
from minemydinner.agent.main.counts import (
    CountProblem,
    FewerDishes,
    MealTarget,
    RelaxSplit,
    apply_count_change,
    current_target,
)
from minemydinner.agent.main.state import MainDeps
from minemydinner.agent.main.tool_message import tool_message
from minemydinner.agent.main.tools_conditions import condition_payload, condition_update
from minemydinner.agent.main.tools_plan import plan_meal
from minemydinner.agent.request import REPLAN_MESSAGE
from minemydinner.planning.composition import count_categories

APPLY_BUTTON = "apply_button"
# The id prefix of the call `ButtonMiddleware` makes. A call without it is the model's own,
# which never runs the button: the turn's button already ran once.
BUTTON_CALL_PREFIX = "button-"
# The `button` of "plan again", in the tool's result and the plan flow's input.
REPLAN = REPLAN_BUTTON


def pressed(state: dict) -> str | None:
    """The fixed message the turn's newest user message is: a button's action, `REPLAN`, or
    None. As the workflow (`_reuses_parse`, `_is_action_message`), only on a thread that holds
    a request: as a thread's first message the text is the model's to read."""
    if state.get("request") is None:
        return None
    user = next((m for m in reversed(state["messages"]) if isinstance(m, HumanMessage)), None)
    if user is None or not isinstance(user.content, str):
        return None
    text = user.content.strip()
    if text in REPLAN_MESSAGE.values():
        return REPLAN
    return action_of(text)


def _counts_of(target: MealTarget) -> dict:
    return target.model_dump(exclude={"from_defaults"})


def _count_op(action: str) -> FewerDishes | RelaxSplit:
    return FewerDishes() if action == "fewer_dishes" else RelaxSplit()


@tool(
    APPLY_BUTTON,
    description=(
        "Code runs this for the plan card's buttons and the plan-again message; never call it "
        "yourself. Its result has the shape of change_conditions (the button changed the "
        "current plan) or make_plan (it planned a new meal), with the button's name; "
        "unchanged when the button changed nothing (a one-dish meal cannot lose a dish); "
        "problem when the counts cannot change so; no_card when no card had a button to "
        "press, or when you called it."
    ),
)
def apply_button_tool(runtime: ToolRuntime[MainDeps]) -> Command:
    """The buttons count from the meal target (dish counts design, decision 7 and "Who calls
    it"). "Plan again" plans the current target. A count button (`COUNT_ACTIONS`) changes the
    target (`apply_count_change`); on a card that kept its plan it revises that plan with the
    new target, and on a fresh card it plans the meal again from it. Any other button keeps
    its routing (`button_request`) and plans or revises with the current target. Only the
    non-count fields of `button_request`'s request are used: its count rebase is the
    workflow's, and the target replaces the request's counts (`planned_request`)."""
    state = runtime.state
    if not (runtime.tool_call_id or "").startswith(BUTTON_CALL_PREFIX):
        return Command(update={"messages": [tool_message(runtime, {"status": "no_card"})]})
    action = pressed(state)
    if action == REPLAN:
        # "Plan again": the thread's request as it is, with no parse, and its target.
        return plan_meal(
            runtime,
            dict(state["request"]),
            None,
            target=current_target(state),
            flow_extra={"button": REPLAN},
            payload_extra={"button": REPLAN},
        )
    card = _button_card(state) if action is not None else None
    if card is None or card.get("request") is None:
        return Command(update={"messages": [tool_message(runtime, {"status": "no_card"})]})
    revises, request = button_request(state, card, action)
    request.pop("counts_stated_now", None)
    plan = state.get("current_plan")
    target = current_target(state)
    if action in COUNT_ACTIONS:
        # A count button revises only a card that kept its plan (design "Who calls it").
        revises = bool(card.get("plan_kept")) and plan is not None
    if revises and not plan.get("recipes"):
        # A kept card over a plan with no dish: nothing to change (as `change_conditions`).
        payload = {"status": "no_plan", "button": action}
        return Command(update={"messages": [tool_message(runtime, payload)]})
    if action in COUNT_ACTIONS:
        with runtime.context.session_factory() as session:
            dishes = live_plan(session, plan)[0]["recipes"] if plan else []
            present = count_categories(r["dish_type"] for r in dishes)
            try:
                moved = apply_count_change(
                    target, _count_op(action), present, load_default_table(session)
                )
            except CountProblem as problem:
                payload = {"status": "problem", "problem": problem.code, "button": action}
                return Command(update={"messages": [tool_message(runtime, payload)]})
        if _counts_of(moved) == _counts_of(target):
            # No count moved ("少做一道菜" on a one-dish meal): nothing changes, not even
            # `from_defaults`, and the result says so.
            payload = {"status": "unchanged", "button": action}
            return Command(update={"messages": [tool_message(runtime, payload)]})
        target = moved
    if not revises:
        # The flow reads the turn as a button's (`button`): the request is complete, so its
        # gate asks nothing (spec 5.5).
        return plan_meal(
            runtime,
            request,
            None,
            target=target,
            flow_extra={"button": action},
            payload_extra={"button": action},
        )
    with runtime.context.session_factory() as session:
        change = condition_change(
            session,
            dict(state),
            request=request,
            target=target,
            locale=state.get("locale") or "en",
        )
    message = tool_message(runtime, {**condition_payload(change), "button": action})
    if change.card is None:
        return Command(update={"messages": [message]})
    return Command(update={**condition_update(state, change), "messages": [message]})


BUTTON_TOOLS: list[BaseTool] = [apply_button_tool]
