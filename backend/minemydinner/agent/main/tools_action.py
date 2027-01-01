"""The main agent's action tool: `offer_action` shows a button under this turn's reply. The
agent decides when; code checks that a condition button applies to the current plan and notes
the action, and the end of the turn adds it to the reply's card (`FinishTurnMiddleware`). No
plan is changed and no plan version is made."""

from typing import Literal

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, tool
from langgraph.types import Command

from minemydinner.agent.card_text import meal_total, states_split
from minemydinner.agent.main.state import MainDeps
from minemydinner.agent.main.tool_message import has_dishes, no_plan_command, tool_message

OFFER_ACTION = "offer_action"
IMPORT_RECIPES = "import_recipes"


def not_applicable(spec: dict, action: str) -> str | None:
    """Why the condition button `action` does not apply to `spec`, or None when it does
    (`import_recipes` always does). Checked when the button is offered, and again on the
    card it is shown on, which a later step of the turn may have changed."""
    if action == "switch_to_shopping" and spec.get("mode") != "fridge_only":
        return "the plan is not limited to the fridge"
    if action == "drop_time_limit" and spec.get("time_limit_min") is None:
        return "the plan has no time limit"
    if action == "relax_split" and not states_split(spec):
        return "the plan states no meat or vegetable count"
    if action == "fewer_dishes" and meal_total(spec) <= 1:
        return "the meal has only one dish"
    if action == "relax_named" and not (spec.get("must_use") or spec.get("all_use")):
        return "the plan has no ingredient that must be used"
    return None


@tool(
    OFFER_ACTION,
    description=(
        "Show a button under your reply. The plan is not changed until the user presses it. "
        "Offer a condition button after a refused change or an unmet wish whose facts name "
        "the condition. action: switch_to_shopping, allow buying ingredients (a dish refused "
        "as not_in_stock, or a fridge meal that falls short); drop_time_limit (a dish refused "
        "as over_time_limit); relax_split, any mix of meat and vegetable dishes (a side "
        "count that cannot be met); fewer_dishes, one dish fewer (the meal cannot be "
        "filled); relax_named, no longer require the named ingredients (no dish can use "
        "them); import_recipes, the button that opens the recipe import page, for a dish "
        "the user named that the library does not have. dish: only for import_recipes, "
        "that dish's name as the user said it. not_applicable: the button does not fit the "
        "current plan. no_plan: the current plan has no dishes. problem: import_recipes "
        "without dish. Only offered shows a button."
    ),
)
def offer_action_tool(
    runtime: ToolRuntime[MainDeps],
    action: Literal[
        "import_recipes",
        "switch_to_shopping",
        "drop_time_limit",
        "relax_split",
        "fewer_dishes",
        "relax_named",
    ],
    dish: str | None = None,
) -> Command:
    plan = runtime.state.get("current_plan")
    if not has_dishes(plan):
        return no_plan_command(runtime)
    payload = {"status": "offered", "action": action}
    if action == IMPORT_RECIPES:
        if not (dish or "").strip():
            problem = {"status": "problem", "problem": "dish_required", "action": action}
            return Command(update={"messages": [tool_message(runtime, problem)]})
        payload["dish"] = dish
    else:
        reason = not_applicable(plan["spec"], action)
        if reason is not None:
            refused = {"status": "not_applicable", "action": action, "reason": reason}
            return Command(update={"messages": [tool_message(runtime, refused)]})
    return Command(
        update={"turn_actions": [action], "messages": [tool_message(runtime, payload)]}
    )


ACTION_TOOLS: list[BaseTool] = [offer_action_tool]
