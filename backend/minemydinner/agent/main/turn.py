"""The main agent's turn middleware: the turn's record and fields at its start, the offered
allergies' scope and the label context around every model and tool call, the context block,
buttons run in code, solo tools, and the end of the turn (the card on the final reply, the
guarantee check and the fixed limit reply)."""

import dataclasses
import threading
import uuid
from collections.abc import Callable
from typing import Any

from langchain.agents.middleware import (
    AgentMiddleware,
    ExtendedModelResponse,
    ModelRequest,
    ModelResponse,
)
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.config import get_config
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.runtime import Runtime
from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.agent.card_text import NEXT_ACTION_ORDER, is_zh
from minemydinner.agent.change_text import carried_overrides
from minemydinner.agent.edits import find_conflicts, locked_ids
from minemydinner.agent.graph import PERSISTENT_KEYS, GraphDeps, reply_card
from minemydinner.agent.labels import LabelContext, LabelTable, labels_scope, load_label_context
from minemydinner.agent.main.context import context_block, eater_constraints, self_diner_id
from minemydinner.agent.main.offered import offered_scope
from minemydinner.agent.main.state import merge_labels
from minemydinner.agent.main.tool_message import has_dishes
from minemydinner.agent.main.tools import MAIN_TOOLS_VERSION
from minemydinner.agent.main.tools_action import not_applicable
from minemydinner.agent.main.tools_button import APPLY_BUTTON, BUTTON_CALL_PREFIX, pressed
from minemydinner.agent.main.tools_change import CHANGE_PLAN
from minemydinner.agent.main.tools_conditions import CHANGE_CONDITIONS
from minemydinner.agent.main.tools_counts import CHANGE_COUNTS
from minemydinner.agent.main.tools_diners import CHANGE_DINERS
from minemydinner.agent.main.tools_memory import (
    MEMORY_TOOL_NAMES,
    OFFER_ALLERGY,
    SAVE_RULE,
    user_index,
)
from minemydinner.agent.main.tools_plan import MAKE_PLAN, SAVE_PLAN
from minemydinner.agent.plan_card import meal_constraints
from minemydinner.agent.request import MAIN_PROMPT_VERSION
from minemydinner.llm.client import map_strings
from minemydinner.memory.apply import memory_rule_targets
from minemydinner.models import MemoryWrite, Recipe
from minemydinner.planning.context import diner_codes, load_planning_context
from minemydinner.planning.validate import PlanSpec, validate_plan
from minemydinner.settings import app_today, get_settings

# The reply when a limit ended the turn before the agent wrote one.
LIMIT_REPLY = {
    "zh": "这次没处理完，请换个说法再试一次。",
    "en": "I couldn't finish that. Please try saying it another way.",
}
# The reply when the turn's plan failed the guarantee check and was put back.
GUARANTEE_REPLY = {
    "zh": "这次的改动没有通过检查，方案保持原样。",
    "en": "That change did not pass the checks, so the plan stays as it was.",
}
# Tools that raise interrupts: they run alone among non-memory calls. A memory call may run
# beside one: a resume never runs a sibling twice, and if one is ever run again (a crash before
# its result is saved), it writes nothing.
# `change_plan` raises one only with `confirm` (`is_solo_call`).
SOLO_TOOLS = {MAKE_PLAN, CHANGE_DINERS, APPLY_BUTTON}
# The memory tools that write a rule or allergy line: the line may fix the current plan
# (`tools_memory._fix_plan`), and a plan made or changed after it must follow it. Of one model
# message the first of them runs, and the message's other plan-writing and solo calls do not.
RULE_TOOLS = frozenset({SAVE_RULE, OFFER_ALLERGY})
# Tools that write the plan (`current_plan`, `plan_versions`, `turn_card`, which have no
# reducer): one model message runs at most one of them.
PLAN_WRITING_TOOLS = {
    MAKE_PLAN,
    CHANGE_PLAN,
    CHANGE_CONDITIONS,
    CHANGE_COUNTS,
    CHANGE_DINERS,
    APPLY_BUTTON,
    *RULE_TOOLS,
}
# The calls a rule call refuses in its model message: they write or save the plan, so they
# must see the plan the rule fixed. `save_plan` writes the plan too when its recheck finds a
# conflict, and must never save a dish the rule removes.
WAITS_FOR_RULE = frozenset({*PLAN_WRITING_TOOLS, *SOLO_TOOLS, SAVE_PLAN})
# The result of a call in `WAITS_FOR_RULE` beside a rule call: the agent calls it again in
# its next message, when the rule counts.
MEMORY_FIRST_REPLY = "Not run: call this after the memory tools have returned."
OMITTED_TOOL_RESULT = "[earlier tool result omitted]"
# The states of the turn's rule lines whose conflicts the guarantee check never exempts as
# "open before the turn": a rule the turn wrote or an allergy it offered.
TURN_RULE_STATES = ("applied", "offered")
# The thread's keys a failed guarantee check puts back. The reply cards stay (the turn's card
# is never attached), and so does the label table, which only grows: numbers already sent to
# a model this turn keep their meaning.
TURN_SNAPSHOT_KEYS = tuple(
    key for key in PERSISTENT_KEYS if key not in ("reply_plans", "diner_labels")
)
# The text ModelCallLimitMiddleware ends a run with; the end of the turn replaces it.
_LIBRARY_LIMIT_PREFIX = "Model call limits exceeded"
# The result of a tool call a limit stopped before it ran.
_NOT_RUN_ENDED = "Not run: the turn ended."
# The result sent for a tool call whose question the user left for a new message.
NOT_RUN_NEW_MESSAGE = "Not run: the user sent a new message instead of answering."
# The graph node of `FinishTurnMiddleware.after_agent`: its update carries the final reply and
# the turn's card, and a card written from outside the turn (a hand edit) is written as it.
AGENT_FINISH_NODE = "FinishTurnMiddleware.after_agent"


def _text(locale: str, texts: dict[str, str]) -> str:
    return texts["zh"] if is_zh(locale) else texts["en"]


def _locale(state: dict) -> str:
    return state.get("locale") or "en"


def _thread_id() -> str:
    """The thread id of the graph run this is called in."""
    return get_config()["configurable"]["thread_id"]


def _labels(deps: GraphDeps, state: dict) -> tuple[LabelTable, LabelContext]:
    """The thread's label table, with the user as "Diner 1", and its label context."""
    with deps.session_factory() as session:
        table = LabelTable.from_state(state.get("diner_labels"), self_diner_id(session))
        ctx = load_label_context(session, table, _locale(state))
    return table, ctx


def _open_conflicts(session: Session, values: dict, ids: list[int]) -> set[tuple]:
    """The (recipe id, `Conflict.key()`) of the plan's H2 conflicts no override of the plan
    covers, for its dishes `ids` that are in the library."""
    plan = values["current_plan"]
    ctx = load_planning_context(session, meal_constraints(values))
    result = validate_plan(
        session, ctx, PlanSpec.model_validate(plan["spec"]), ids, carried_overrides(plan, ids)
    )
    found = find_conflicts(session, values, result.violations, _locale(values))
    return {(c.recipe_id, c.key()) for c in found}


def _library_ids(session: Session, plan: dict | None) -> tuple[list[int], list[int]]:
    """The plan's dish ids, and those of them in the library."""
    ids = [recipe["id"] for recipe in (plan or {}).get("recipes") or []]
    if not ids:
        return [], []
    found = set(session.scalars(select(Recipe.id).where(Recipe.id.in_(ids))))
    return ids, [recipe_id for recipe_id in ids if recipe_id in found]


def _rule_target(key: tuple) -> tuple:
    """The rule target of a `Conflict.key()`, in the shape of `memory_rule_targets`:
    allergen, ingredient id, folded text."""
    _, _, _, allergen, ingredient_id, text = key
    return (allergen, ingredient_id, text.strip().casefold() if text else None)


def check_guarantees(
    session: Session,
    values: dict,
    before: dict | None = None,
    new_rules: set[tuple] | frozenset[tuple] = frozenset(),
) -> list[str]:
    """The guarantees the current plan breaks: "not_in_library" when a dish is not a library
    recipe, "unconfirmed_rule" when a dish breaks a rule no override of the plan covers.
    With `before` (the thread's keys at the turn's start) that has a plan, a conflict does not
    count when (a) the same conflict of the same dish was open in the plan then (judged with
    the keys of `before`) and its rule's target is not in `new_rules` (the targets of the
    rules this turn wrote or offered: the turn had to fix those), or (b) the dish was on that
    plan and is locked in this one (added by hand or covered by an override): the turn kept
    it. Without a plan before, every dish counts."""
    ids, live = _library_ids(session, values.get("current_plan"))
    if not ids:
        return []
    problems = []
    if len(live) != len(ids):
        problems.append("not_in_library")
    found = _open_conflicts(session, values, live)
    if found and before is not None and before.get("current_plan"):
        earlier = {**values, **before}
        earlier_ids, earlier_live = _library_ids(session, earlier["current_plan"])
        if earlier_live:
            found -= {
                item
                for item in _open_conflicts(session, earlier, earlier_live)
                if _rule_target(item[1]) not in new_rules
            }
        kept = set(earlier_ids) & locked_ids(values["current_plan"])
        found = {item for item in found if item[0] not in kept}
    if found:
        problems.append("unconfirmed_rule")
    return problems


def _turn_decisions(session: Session, thread_id: str, index: int) -> list[dict]:
    """The decisions of the `MemoryWrite` row of the thread and a user message index."""
    rows = session.scalars(
        select(MemoryWrite.decisions).where(
            MemoryWrite.thread_id == thread_id, MemoryWrite.user_index == index
        )
    )
    return [line for decisions in rows for line in decisions]


def turn_rule_targets(session: Session, thread_id: str, messages: list) -> set[tuple]:
    """The targets of the rules this turn wrote (`applied`) or offered (`offered`), from the
    turn's `MemoryWrite` row (the row of the thread and the turn's user message index)."""
    written = [
        line
        for line in _turn_decisions(session, thread_id, user_index(messages))
        if line.get("state") in TURN_RULE_STATES
    ]
    return memory_rule_targets(written)


def is_solo_call(call: dict) -> bool:
    """Whether a tool call can raise an interrupt, so it runs alone (`SOLO_TOOLS`)."""
    if call["name"] == CHANGE_PLAN:
        # Any truthy `confirm` (even the string "false") counts: err toward running it alone.
        return bool((call.get("args") or {}).get("confirm"))
    return call["name"] in SOLO_TOOLS


def _with_actions(card: dict, actions: list[str]) -> dict:
    """A copy of `card` that also offers `actions`, all in the button order; an action outside
    it goes last."""
    offered = dict.fromkeys([*(card.get("next_actions") or []), *actions])
    rank = {action: index for index, action in enumerate(NEXT_ACTION_ORDER)}
    return {**card, "next_actions": sorted(offered, key=lambda a: rank.get(a, len(rank)))}


def _current_copy(state: dict) -> dict | None:
    """The current plan as a reply card that kept its plan, with the thread's request, so a
    button pressed on it revises this plan (`button_request`); None without dishes."""
    plan = state.get("current_plan")
    if not has_dishes(plan):
        return None
    request = state.get("plan_request") or state.get("request")
    return reply_card(plan, request, plan_kept=True)


class TurnStartMiddleware(AgentMiddleware):
    """Starts the turn's planning record and resets the turn's fields."""

    def __init__(self, deps: GraphDeps) -> None:
        super().__init__()
        self.deps = deps

    def before_agent(self, state: dict, runtime: Runtime) -> dict[str, Any]:
        messages = state["messages"]
        user = next((m for m in reversed(messages) if isinstance(m, HumanMessage)), None)
        table, ctx = _labels(self.deps, state)
        with labels_scope(ctx):
            # The record keeps the form sent to models: nicknames replaced.
            text = self.deps.client.prepare_text(user.text) if user is not None else ""
        open_run = state.get("turn_run_id")
        if open_run is not None:
            # A turn left at a question the user did not answer never reached its end: its
            # record is closed as failed (a finished record is left as it is).
            self.deps.recorder.fail(open_run, 0)
        settled = state.get("settled_diners") or {}
        run_id = self.deps.recorder.start(
            thread_id=_thread_id(),
            request={"messages": [text], "locale": _locale(state)},
            defaults_used=[],
            prompt_version=MAIN_PROMPT_VERSION,
            tools_version=MAIN_TOOLS_VERSION,
            has_temporary_guests=bool(settled.get("guest_names")),
        )
        constraints = eater_constraints(state)
        if constraints is not None:
            # Every diner of the meal gets a label now, in the meal's order, so the context
            # block and every tool name each diner the same way all turn.
            diner_codes(constraints, table)
        update: dict[str, Any] = {
            "turn_start": len(messages),
            "turn_card": None,
            "turn_actions": None,
            "turn_run_id": run_id,
            "turn_before": {key: state.get(key) for key in TURN_SNAPSHOT_KEYS},
        }
        labels = table.to_state()
        if labels != state.get("diner_labels"):
            update["diner_labels"] = labels
        return update


class OfferedMiddleware(AgentMiddleware):
    """Runs every model and tool call inside the thread's `offered_scope`, so the allergies
    the agent offered in this thread count in every rule check (the planner's sub-flow and
    its pool threads included: they copy the context)."""

    def wrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]
    ) -> ModelResponse | ExtendedModelResponse:
        with offered_scope(_thread_id()):
            return handler(request)

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command],
    ) -> ToolMessage | Command:
        with offered_scope(_thread_id()):
            return handler(request)


class LabelsMiddleware(AgentMiddleware):
    """Runs every model and tool call inside the thread's label context, so saved nicknames
    are replaced in what models see. A table that grew is written back to the state."""

    def __init__(self, deps: GraphDeps) -> None:
        super().__init__()
        self.deps = deps

    def wrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]
    ) -> ModelResponse | ExtendedModelResponse:
        table, ctx = _labels(self.deps, request.state)
        with labels_scope(ctx):
            response = handler(request)
        labels = table.to_state()
        if labels == request.state.get("diner_labels"):
            return response
        if isinstance(response, AIMessage):
            response = ModelResponse(result=[response])
        return ExtendedModelResponse(
            model_response=response, command=Command(update={"diner_labels": labels})
        )

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command],
    ) -> ToolMessage | Command:
        table, ctx = _labels(self.deps, request.state)
        with labels_scope(ctx):
            result = handler(request)
        labels = table.to_state()
        if labels == request.state.get("diner_labels"):
            return result
        # A label given out in the call is kept, so later calls name the diner the same way.
        if isinstance(result, ToolMessage):
            return Command(update={"messages": [result], "diner_labels": labels})
        if isinstance(result, Command) and isinstance(result.update, dict):
            merged = merge_labels(result.update.get("diner_labels"), labels)
            return dataclasses.replace(
                result, update={**result.update, "diner_labels": merged}
            )
        return result


def answer_open_tool_calls(messages: list) -> list:
    """`messages` with a "not run" result right after each model message for every one of its
    tool calls that has none. A new message sent while a question was pending starts a new
    run, which drops the waiting call (and its siblings) unanswered; model APIs refuse a
    history like that. Only the request is changed, never the stored history."""
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    repaired: list = []
    for message in messages:
        repaired.append(message)
        if isinstance(message, AIMessage):
            repaired += [
                ToolMessage(NOT_RUN_NEW_MESSAGE, tool_call_id=c["id"], name=c["name"])
                for c in message.tool_calls
                if c["id"] not in answered
            ]
    return repaired


# How many turn run ids the context middleware remembers having recorded a memory read
# failure for; past it the oldest is forgotten (a turn long gone).
RECORDED_TURNS_MAX = 1024


class ContextMiddleware(AgentMiddleware):
    """Sends the model the context block after the system prompt. The block is rebuilt for
    every call and never stored; tool results of earlier turns are sent as a placeholder, and
    a tool call left without a result gets one (`answer_open_tool_calls`). When the block's
    memory read fails, the turn's run gets one `memory_unavailable` event, however many
    model calls the turn makes."""

    def __init__(self, deps: GraphDeps) -> None:
        super().__init__()
        self.deps = deps
        # The turn run ids already given the event, oldest first (a dict as an ordered set).
        # Threads' turns run in parallel, so the ids are read and written under a lock.
        self._recorded: dict[int, None] = {}
        self._recorded_lock = threading.Lock()

    def _memory_unavailable(self, run_id: int | None) -> None:
        if run_id is None:
            return
        with self._recorded_lock:
            if run_id in self._recorded:
                return
            self._recorded[run_id] = None
            if len(self._recorded) > RECORDED_TURNS_MAX:
                del self._recorded[next(iter(self._recorded))]
        self.deps.recorder.add_event(
            run_id, {"kind": "memory_unavailable", "where": "context_block"}
        )

    def wrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]
    ) -> ModelResponse:
        state = request.state
        earlier = {m.id for m in state["messages"][: state.get("turn_start", 0)]}
        messages = [
            m.model_copy(update={"content": OMITTED_TOOL_RESULT})
            if isinstance(m, ToolMessage) and m.id in earlier
            else m
            for m in answer_open_tool_calls(request.messages)
        ]
        unavailable = False

        def failed() -> None:
            nonlocal unavailable
            unavailable = True

        with self.deps.session_factory() as session:
            block = context_block(
                session,
                request.runtime.context.store,
                state,
                _locale(state),
                app_today(get_settings()),
                on_memory_unavailable=failed,
            )
        if unavailable:
            # Recorded once the block's session is closed: the recorder opens its own.
            self._memory_unavailable(state.get("turn_run_id"))
        return handler(request.override(messages=[SystemMessage(block), *messages]))


class ButtonMiddleware(AgentMiddleware):
    """A plan card's button or "plan again" runs in code (`pressed`): while the turn has no
    tool result yet, the model call is replaced by a call of `apply_button`, and no model is
    called. The model is called after the tool, for the reply."""

    def wrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]
    ) -> ModelResponse:
        state = request.state
        turn = state["messages"][state.get("turn_start", 0) :]
        if pressed(state) is None or any(isinstance(m, ToolMessage) for m in turn):
            return handler(request)
        call = {
            "name": APPLY_BUTTON,
            "args": {},
            "id": f"{BUTTON_CALL_PREFIX}{state.get('turn_run_id')}",
            "type": "tool_call",
        }
        return ModelResponse(result=[AIMessage("", tool_calls=[call])])


class SoloToolMiddleware(AgentMiddleware):
    """The order of one model message's calls, which run in parallel on one state snapshot.

    - A rule call (`RULE_TOOLS`) goes first: the message's first rule call runs, and its other
      plan-writing, solo and `save_plan` calls (other rule calls included; `WAITS_FOR_RULE`)
      are not run, so a plan is never made, changed or saved on a snapshot the rule has not
      fixed.
    - Otherwise, a solo call (`is_solo_call`) runs alone among the non-memory calls: the
      message's other non-memory calls are not run. Of the calls in `PLAN_WRITING_TOOLS`
      only the first runs, so two tools never write the plan in the same step.
    - The other memory calls (ratings, notes, preferences, which touch no plan) are never
      refused: their writes are serialized and idempotent per call id (`tools_memory`)."""

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command],
    ) -> ToolMessage | Command:
        call = request.tool_call
        message = next(
            (
                m
                for m in reversed(request.state["messages"])
                if isinstance(m, AIMessage) and any(c["id"] == call["id"] for c in m.tool_calls)
            ),
            None,
        )
        if message is not None and len(message.tool_calls) > 1:
            rule = next((c for c in message.tool_calls if c["name"] in RULE_TOOLS), None)
            if rule is not None:
                if rule["id"] != call["id"] and call["name"] in WAITS_FOR_RULE:
                    return ToolMessage(
                        MEMORY_FIRST_REPLY, tool_call_id=call["id"], name=call["name"]
                    )
                return handler(request)
            if call["name"] in MEMORY_TOOL_NAMES:
                return handler(request)
            solo = next((c for c in message.tool_calls if is_solo_call(c)), None)
            if solo is not None and solo["id"] != call["id"]:
                return ToolMessage(
                    f"Not run: {solo['name']} must be called alone. Call this again after it.",
                    tool_call_id=call["id"],
                    name=call["name"],
                )
            # A solo call wins: it runs, and every other call is refused above.
            writer = next(
                (c for c in message.tool_calls if c["name"] in PLAN_WRITING_TOOLS), None
            )
            if (
                solo is None
                and writer is not None
                and call["name"] in PLAN_WRITING_TOOLS
                and writer["id"] != call["id"]
            ):
                return ToolMessage(
                    f"Not run: call this after {writer['name']} has returned.",
                    tool_call_id=call["id"],
                    name=call["name"],
                )
        return handler(request)


def _library_limit(message: Any) -> bool:
    return (
        isinstance(message, AIMessage)
        and isinstance(message.content, str)
        and message.content.startswith(_LIBRARY_LIMIT_PREFIX)
    )


class FinishTurnMiddleware(AgentMiddleware):
    """The end of the turn. A turn a limit ended gets the fixed limit reply; a plan that fails
    the guarantee check is put back and the reply says so; the turn's card (with the actions
    the turn offered) is attached to the final reply; the turn's record is finished."""

    def __init__(self, deps: GraphDeps) -> None:
        super().__init__()
        self.deps = deps

    def after_agent(self, state: dict, runtime: Runtime) -> dict[str, Any]:
        locale = _locale(state)
        run_id = state["turn_run_id"]
        recorder = self.deps.recorder
        last = state["messages"][-1]
        added: list = []
        limited = not isinstance(last, AIMessage) or bool(last.tool_calls) or _library_limit(last)
        if limited:
            if isinstance(last, AIMessage) and last.tool_calls:
                # A limit stopped the turn before these calls ran: each gets a result, so the
                # history stays valid for the next turn's model calls.
                added += [
                    ToolMessage(_NOT_RUN_ENDED, tool_call_id=c["id"], name=c["name"])
                    for c in last.tool_calls
                ]
            # The library's limit message is replaced in place (same id).
            reply_id = last.id if _library_limit(last) else str(uuid.uuid4())
            reply = AIMessage(_text(locale, LIMIT_REPLY), id=reply_id)
            recorder.add_event(run_id, {"kind": "limit"})
        else:
            # The state's messages always have ids (add_messages gives each one).
            reply = last
        update: dict[str, Any] = {}
        card = state.get("turn_card")
        before = state.get("turn_before") or {}
        problems: list[str] = []
        if state.get("current_plan") != before.get("current_plan"):
            # An offered allergy counts in the check as a saved one does.
            with offered_scope(_thread_id()), self.deps.session_factory() as session:
                new_rules = turn_rule_targets(session, _thread_id(), state["messages"])
                problems = check_guarantees(session, state, before, new_rules)
        if problems:
            update.update({key: before.get(key) for key in TURN_SNAPSHOT_KEYS})
            update["turn_card"] = None
            card = None
            recorder.add_event(run_id, {"kind": "guarantee", "problems": problems})
            reply = reply.model_copy(update={"content": _text(locale, GUARANTEE_REPLY)})
        elif state.get("turn_actions") and not limited:
            # On the turn's card, else on a copy of the current plan (no new plan version).
            # A limit reply says the turn did not finish: no card of it offers anything.
            shown = card if card is not None else _current_copy(state)
            if has_dishes(shown):
                # A later step of the turn may have lifted what a button would lift.
                actions = [
                    a for a in state["turn_actions"] if not_applicable(shown["spec"], a) is None
                ]
                if actions:
                    card = _with_actions(shown, actions)
        if card is not None:
            update["reply_plans"] = {**(state.get("reply_plans") or {}), reply.id: card}
        passed = not limited and not problems
        _, ctx = _labels(self.deps, state)
        with labels_scope(ctx):
            # The record keeps the replaced form; the state keeps the restored one.
            final_plan = map_strings(card, self.deps.client.prepare_text) if card else None
        recorder.finish(
            run_id, retries=0, first_passed=passed, final_passed=passed, final_plan=final_plan
        )
        return {**update, "messages": [*added, reply]}
