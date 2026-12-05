"""The main agent's change tools: `change_plan` edits the current plan by dish ids, and
`confirm_conflicts` asks the user to confirm the conflicts of the dishes a change adds.
Only the user's answer to that question grants an override; the agent can never grant one."""

import json
from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import BaseTool, tool
from langgraph.types import Command, interrupt
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.agent.edits import Conflict
from minemydinner.agent.main.changes import (
    AgentChange,
    ChangeOutcome,
    ReplacePair,
    apply_agent_change,
)
from minemydinner.agent.main.context import label_table, rule_text
from minemydinner.agent.main.state import MainDeps
from minemydinner.agent.plan_card import meal_constraints
from minemydinner.models import Recipe
from minemydinner.planning.context import MEAL_CODE, MEAL_KEY, load_planning_context

# How an unknown-allergen conflict (diner key "*", every diner) is named to the model.
EVERY_DINER_CODE = "all diners"
# The key of the resume value that confirms conflicts: {"confirm": [Conflict dumps]}, the
# conflicts the user saw and confirmed.
CONFIRM = "confirm"

_ARGS_TEXT = (
    "remove: ids of dishes to drop. add: ids of library dishes to add. replace: "
    '[{"out": id in the plan, "in": library id}], each new dish in the old one\'s place. '
    "quote: the user's own words from this message that ask to drop a locked dish; a "
    "locked dish is removed only with them."
)


def _tool_message(runtime: ToolRuntime, payload: dict[str, Any]) -> ToolMessage:
    return ToolMessage(
        json.dumps(payload, ensure_ascii=False), tool_call_id=runtime.tool_call_id
    )


def turn_words(state: dict) -> str:
    """This turn's user text: the user's messages that started the turn."""
    before = state["messages"][: state.get("turn_start", 0)]
    words: list[str] = []
    for message in reversed(before):
        if not isinstance(message, HumanMessage):
            break
        words.insert(0, message.text)
    return "\n".join(words)


def _model_conflict(session: Session, state: dict, conflict: Conflict) -> dict:
    """A conflict as the model sees it: the diner's label, never a name."""
    if conflict.diner_key == MEAL_KEY:
        diner = MEAL_CODE
    elif conflict.kind == "unknown_allergens":
        diner = EVERY_DINER_CODE
    else:
        diner = label_table(session, state).label_for(conflict.diner_key)
    locale = state.get("locale") or "en"
    return {
        "recipe_id": conflict.recipe_id,
        "diner": diner,
        "kind": conflict.kind,
        "rule": rule_text(
            session, locale, conflict.allergen, conflict.ingredient_id, conflict.text
        ),
        "allergen": conflict.allergen,
        "rule_type": conflict.rule_type,
        "lines": conflict.lines,
    }


def _change(
    runtime: ToolRuntime[MainDeps], change: AgentChange, confirmed: list[Conflict]
) -> tuple[ChangeOutcome, list[dict], dict[int, str]]:
    """Run the change in a read-only session. Returns the outcome, the conflicts to confirm
    as the model sees them, and the titles of the dishes they are on."""
    state = runtime.state
    with runtime.context.session_factory() as session:
        ctx = load_planning_context(session, meal_constraints(state))
        outcome = apply_agent_change(
            session,
            ctx,
            dict(state),
            change,
            confirmed,
            turn_words(state),
            state.get("locale") or "en",
        )
        shown = [_model_conflict(session, state, c) for c in outcome.needs_confirmation]
        ids = {c.recipe_id for c in outcome.needs_confirmation}
        titles = dict(
            session.execute(select(Recipe.id, Recipe.title).where(Recipe.id.in_(ids))).all()
        )
    return outcome, shown, titles


def _result(
    runtime: ToolRuntime[MainDeps], outcome: ChangeOutcome, shown: list[dict]
) -> Command:
    """The tool's result: the conflicts to confirm (nothing changed), or the change applied."""
    if outcome.needs_confirmation:
        payload = {
            "status": "needs_confirmation",
            "conflicts": shown,
            "refused": outcome.refused,
        }
        return Command(update={"messages": [_tool_message(runtime, payload)]})
    card = outcome.plan
    if card is None:
        payload = {"status": "unchanged", "refused": outcome.refused}
        return Command(update={"messages": [_tool_message(runtime, payload)]})
    payload = {
        "status": "changed",
        "dishes": [
            {"id": r["id"], "title": r["title"], "dish_type": r["dish_type"]}
            for r in card["recipes"]
        ],
        "refused": outcome.refused,
        "problems": outcome.problems,
    }
    versions = [*(runtime.state.get("plan_versions") or []), card]
    return Command(
        update={
            "current_plan": card,
            "plan_versions": versions,
            "turn_card": card,
            "messages": [_tool_message(runtime, payload)],
        }
    )


def _no_plan(runtime: ToolRuntime[MainDeps]) -> Command | None:
    plan = runtime.state.get("current_plan")
    if plan and plan.get("recipes"):
        return None
    return Command(update={"messages": [_tool_message(runtime, {"status": "no_plan"})]})


def _confirmed(answer: Any) -> list[Conflict] | None:
    """The conflicts a resume value confirms; None for a decline (any other value)."""
    if not isinstance(answer, dict) or not isinstance(answer.get(CONFIRM), list):
        return None
    try:
        return [Conflict.model_validate(item) for item in answer[CONFIRM]]
    except ValidationError:
        return None


@tool(
    "change_plan",
    description=(
        "Change the current plan by dish ids. " + _ARGS_TEXT + " Returns status changed "
        "(the dishes now, refused ids with reasons, and problems: rules the plan no longer "
        "meets), unchanged (everything refused), no_plan, or needs_confirmation: a dish to "
        "add breaks a diner's rule or has unknown allergens. Then nothing changed; ask with "
        "confirm_conflicts and the same arguments if the user wants the dish."
    ),
)
def change_plan_tool(
    runtime: ToolRuntime[MainDeps],
    remove: list[int] | None = None,
    add: list[int] | None = None,
    replace: list[ReplacePair] | None = None,
    quote: str = "",
) -> Command:
    stopped = _no_plan(runtime)
    if stopped is not None:
        return stopped
    change = AgentChange(remove=remove or [], add=add or [], replace=replace or [], quote=quote)
    outcome, shown, _ = _change(runtime, change, [])
    return _result(runtime, outcome, shown)


@tool(
    "confirm_conflicts",
    description=(
        "Make a change whose added dishes break a diner's rule or have unknown allergens, "
        "after asking the user: the user sees the conflicts and confirms or declines. Call "
        "it alone, only when the user wants the dish. " + _ARGS_TEXT + " Returns the "
        'result of change_plan, or {"status": "declined"} when the user declined (nothing '
        "changed)."
    ),
)
def confirm_conflicts_tool(
    runtime: ToolRuntime[MainDeps],
    remove: list[int] | None = None,
    add: list[int] | None = None,
    replace: list[ReplacePair] | None = None,
    quote: str = "",
) -> Command:
    stopped = _no_plan(runtime)
    if stopped is not None:
        return stopped
    change = AgentChange(remove=remove or [], add=add or [], replace=replace or [], quote=quote)
    outcome, shown, titles = _change(runtime, change, [])
    if not outcome.needs_confirmation:
        return _result(runtime, outcome, shown)
    asked = outcome.needs_confirmation
    # Raised before any write: on resume the tool runs again from the start, so it writes
    # once. The user sees the diners' names, as on the card's own confirmation.
    answer = interrupt(
        {
            "kind": "confirm_conflicts",
            "conflicts": [c.model_dump() for c in asked],
            "titles": titles,
        }
    )
    confirmed = _confirmed(answer)
    if confirmed is None:
        return Command(
            update={"messages": [_tool_message(runtime, {"status": "declined"})]}
        )
    # Only the conflicts the user saw and confirmed are granted, compared by key. On resume the
    # change is computed again; a conflict that appeared since the question (a rule added in
    # another tab) is not among them, so the result asks again and nothing changes.
    return _result(runtime, *_change(runtime, change, confirmed)[:2])


CHANGE_TOOLS: list[BaseTool] = [change_plan_tool, confirm_conflicts_tool]
