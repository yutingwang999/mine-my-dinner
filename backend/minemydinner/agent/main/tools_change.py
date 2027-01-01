"""The main agent's change tool: `change_plan` edits the current plan by dish ids, and with
`confirm` it asks the user to confirm the conflicts of the dishes the change adds. Only the
user's answer to that question grants an override; the agent can never grant one."""

from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.messages import HumanMessage
from langchain_core.tools import BaseTool, tool
from langgraph.types import Command, interrupt
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.agent.edits import Conflict
from minemydinner.agent.main.candidates import NO_OTHER_DISH_NOTE, REMOVED_MARK_NOTE
from minemydinner.agent.main.changes import (
    AgentChange,
    ChangeOutcome,
    ReplacePair,
    apply_agent_change,
)
from minemydinner.agent.main.context import conflict_code, rule_text
from minemydinner.agent.main.state import MainDeps
from minemydinner.agent.main.tool_message import has_dishes, no_plan_command, tool_message
from minemydinner.agent.main.tools_conditions import refill_payload
from minemydinner.agent.plan_card import meal_constraints
from minemydinner.models import Recipe
from minemydinner.planning.context import load_planning_context

CHANGE_PLAN = "change_plan"
# The key of the resume value that confirms conflicts: {"confirm": [Conflict dumps]}, the
# conflicts the user saw and confirmed.
CONFIRM = "confirm"

_ARGS_TEXT = (
    "remove: ids of dishes you drop yourself (the meal still asks for them: a gap to fill). "
    'user_removes: ids the user asked to drop ("去掉 X", "X 不要了"); each is removed and '
    "the meal asks for one dish fewer. add: ids of library dishes to add. replace: "
    '[{"out": id in the plan, "in": library id}], each new dish in the old one\'s place. '
    "quote: the user's own words from this message, copied exactly; a locked dish is "
    "removed only with them. On a fridge-only meal (stated or default) a dish you choose "
    "that misses stock is refused not_in_stock, and under a stated time limit one that runs "
    "over it is refused over_time_limit; quote also lets a dish through when the user's words "
    "in this message name that dish (its title, a near name or a short name), never for a dish "
    "you chose yourself to meet a wish; the dish then breaks that condition (it is listed in "
    "problems: tell the user). One quote covers every dish of the call, so add a dish you "
    "chose in a separate call without quote. You cannot add past the target or change a stated "
    "meat/vegetable split (refused past_target or breaks_split; on a free split, a removal the "
    "user asked for binds that side): ask the user, then use "
    "change_counts. Each refused entry names the dish (title) and the facts of its reason."
)


def turn_user_text(state: dict) -> str:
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
    diner = conflict_code(
        session, state, conflict.diner_key, unknown=conflict.kind == "unknown_allergens"
    )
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
            turn_user_text(state),
            state.get("locale") or "en",
            client=runtime.context.client,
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
            **outcome.view,
        }
        return Command(update={"messages": [tool_message(runtime, payload)]})
    card = outcome.plan
    if card is None:
        payload = {
            "status": "unchanged",
            "refused": outcome.refused,
            **outcome.view,
            **refill_payload(outcome.candidates, outcome.surplus_dishes),
        }
        return Command(update={"messages": [tool_message(runtime, payload)]})
    payload = {
        "status": "changed",
        "dishes": [
            {"id": r["id"], "title": r["title"], "dish_type": r["dish_type"]}
            for r in card["recipes"]
        ],
        "refused": outcome.refused,
        "problems": outcome.problems,
        **outcome.view,
        **refill_payload(outcome.candidates, outcome.surplus_dishes),
    }
    versions = [*(runtime.state.get("plan_versions") or []), card]
    update = {
        "current_plan": card,
        "plan_versions": versions,
        "turn_card": card,
        "meal_target": card["meal_target"],
        "messages": [tool_message(runtime, payload)],
    }
    if outcome.target_changed:
        # The spec and request the plan is built from follow the new target.
        update.update(spec=card["spec"], plan_request=card["request"])
    return Command(update=update)


def _confirmed(answer: Any) -> list[Conflict] | None:
    """The conflicts a resume value confirms; None for a decline (any other value)."""
    if not isinstance(answer, dict) or not isinstance(answer.get(CONFIRM), list):
        return None
    try:
        return [Conflict.model_validate(item) for item in answer[CONFIRM]]
    except ValidationError:
        return None


@tool(
    CHANGE_PLAN,
    description=(
        "Change the current plan by dish ids. " + _ARGS_TEXT + " Returns status changed "
        "(the dishes now, refused dishes with reasons, and problems: rules the plan no longer "
        "meets), unchanged (everything refused), no_plan, or needs_confirmation: a dish to "
        "add breaks a diner's rule or has unknown allergens. Then nothing changed; if the "
        "user wants the dish, call again with the same arguments and confirm true: the user "
        "sees the conflicts and confirms or declines, and the result is as above, or "
        "status declined (nothing changed). A call with confirm true runs alone. A changed or "
        "unchanged result carries candidates for each gap (fitting dishes per missing "
        "category; " + NO_OTHER_DISH_NOTE + ") and surplus_dishes. " + REMOVED_MARK_NOTE
    ),
)
def change_plan_tool(
    runtime: ToolRuntime[MainDeps],
    remove: list[int] | None = None,
    add: list[int] | None = None,
    replace: list[ReplacePair] | None = None,
    quote: str = "",
    user_removes: list[int] | None = None,
    confirm: bool = False,
) -> Command:
    if not has_dishes(runtime.state.get("current_plan")):
        return no_plan_command(runtime)
    change = AgentChange(
        remove=remove or [],
        add=add or [],
        replace=replace or [],
        quote=quote,
        user_removes=user_removes or [],
    )
    outcome, shown, titles = _change(runtime, change, [])
    if not confirm or not outcome.needs_confirmation:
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
            update={"messages": [tool_message(runtime, {"status": "declined"})]}
        )
    # Only the conflicts the user saw and confirmed are granted, compared by key. On resume the
    # change is computed again; a conflict that appeared since the question (a rule added in
    # another tab) is not among them, so the result asks again and nothing changes.
    return _result(runtime, *_change(runtime, change, confirmed)[:2])


CHANGE_TOOLS: list[BaseTool] = [change_plan_tool]
