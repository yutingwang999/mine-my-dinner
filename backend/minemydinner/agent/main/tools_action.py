"""The main agent's action tool: `offer_action` shows a button under this turn's reply. The
agent decides when; code only notes the action, and the end of the turn adds it to the reply's
card (`FinishTurnMiddleware`). No plan is changed and no plan version is made."""

from typing import Literal

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, tool
from langgraph.types import Command

from minemydinner.agent.main.state import MainDeps
from minemydinner.agent.main.tool_message import has_dishes, no_plan_command, tool_message

OFFER_ACTION = "offer_action"


@tool(
    OFFER_ACTION,
    description=(
        "Show a button under your reply. action: import_recipes, the button that opens the "
        "recipe import page, for a dish the user named that the library does not have; dish: "
        "that dish's name as the user said it. The plan is not changed. no_plan when the "
        "current plan has no dishes: nothing is shown."
    ),
)
def offer_action_tool(
    runtime: ToolRuntime[MainDeps], action: Literal["import_recipes"], dish: str
) -> Command:
    if not has_dishes(runtime.state.get("current_plan")):
        return no_plan_command(runtime)
    payload = {"status": "offered", "action": action, "dish": dish}
    return Command(
        update={"turn_actions": [action], "messages": [tool_message(runtime, payload)]}
    )


ACTION_TOOLS: list[BaseTool] = [offer_action_tool]
