"""Chat API: threads, streamed planning turns, and resumable questions.

The graph and its checkpointer are synchronous, so the stream is a sync generator that
Starlette iterates in a threadpool.
"""

import json
import logging
import threading
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph.state import CompiledStateGraph
from langgraph.store.base import BaseStore
from langgraph.types import Command
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.agent.conversations import record_activity
from minemydinner.agent.diners import CardOutOfDate, DinerAnswer
from minemydinner.agent.edits import Conflict, EditError, newest_reply_id
from minemydinner.agent.graph import GraphDeps, build_graph
from minemydinner.agent.main.engine import build_main_graph, main_context
from minemydinner.agent.main.state import MainDeps
from minemydinner.agent.main.tools_plan import SAVE_PLAN
from minemydinner.agent.main.turn import AGENT_FINISH_NODE
from minemydinner.agent.plan_card import client_card
from minemydinner.agent.records import PlanningRecorder
from minemydinner.agent.request import ACTION_MESSAGES, REPLAN_MESSAGE
from minemydinner.agent.saving import card_fingerprint, list_view, same_people
from minemydinner.api.deps import ApiError, get_llm_client
from minemydinner.api.thread_locks import LOCK_WAIT_SECONDS, acquire_thread, release_thread
from minemydinner.db import SessionFactory, get_session
from minemydinner.llm.client import AllModelsFailed
from minemydinner.memory.apply import MemoryTurn, client_memory
from minemydinner.memory.turns import MemoryTurns, memory_job
from minemydinner.models import MemoryWrite
from minemydinner.settings import get_settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/chat")

SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}

# Top-level graph nodes and the progress step each one reports when it finishes.
NODE_STEPS = {
    "parse_request": "parse",
    "load_context": "context",
    "check_feasibility": "context",
    "validate_plan": "check",
    "present_plan": "present",
    # The change path (plan 3b-2): the frame, the picker (its searches report "search"),
    # then the reply.
    "build_change": "context",
    "pick_dishes": "check",
    "present_change": "present",
}
# The nodes whose update carries `retries` when they send the run back for another attempt.
RETRY_NODES = ("validate_plan",)
# Planner tool names and the step each one reports.
TOOL_STEPS = {
    "get_inventory": "context",
    "get_preferences": "context",
    "search_recipes": "search",
    "get_recipe": "search",
    "compute_missing": "check",
    "check_cookware": "check",
    "validate_plan": "check",
}
# The main agent's nodes and the progress step each one reports when it finishes.
AGENT_NODE_STEPS = {"model": "context", "tools": "check"}
# The node a hand edit of each engine's card is written as.
CARD_NODES = {"workflow": "present_plan", "agent": AGENT_FINISH_NODE}
# The `token` event is reserved: this slice never emits it, because its model calls are
# structured output or the planner's tool loop. Streaming it later needs the "messages"
# stream mode.


@dataclass
class ChatRuntime:
    graph: CompiledStateGraph
    recorder: PlanningRecorder
    # The memory extraction beside each typed message (T1.6 spec 6.3): its jobs (shared with
    # the graph's `other` node), the Store, and the model client and sessions the jobs use.
    # Without `memory_turns` no message is extracted (tests that do not cover memory).
    memory_turns: MemoryTurns | None = None
    store: BaseStore | None = None
    client: Any = None
    session_factory: Any = None
    # The main agent (the "agent" engine) and its runtime context, built from `graph_deps` on
    # first use, on the same checkpointer as `graph`.
    main_graph: CompiledStateGraph | None = None
    main_deps: MainDeps | None = None
    graph_deps: GraphDeps | None = None


_MAIN_BUILD_LOCK = threading.Lock()


def main_engine(runtime: ChatRuntime) -> tuple[CompiledStateGraph, MainDeps]:
    """The main agent graph and its context, built on first use."""
    if runtime.main_graph is None or runtime.main_deps is None:
        with _MAIN_BUILD_LOCK:
            if runtime.main_graph is None or runtime.main_deps is None:
                if runtime.graph_deps is None:
                    raise RuntimeError("The chat runtime cannot build the main agent")
                if runtime.store is None:
                    raise RuntimeError("The main agent needs the memory Store")
                runtime.main_deps = main_context(runtime.graph_deps, runtime.store)
                runtime.main_graph = build_main_graph(
                    runtime.graph_deps, runtime.graph.checkpointer
                )
    return runtime.main_graph, runtime.main_deps


def thread_engine(checkpointer, thread_id: str) -> str:
    """The engine that owns the thread: the one its checkpoint names, or "workflow" for a
    thread created before the switch (or with no checkpoint)."""
    saved = checkpointer.get_tuple({"configurable": {"thread_id": thread_id}})
    if saved is None:
        return "workflow"
    return saved.checkpoint["channel_values"].get("engine") or "workflow"


def graph_for(runtime: ChatRuntime, thread_id: str) -> tuple[CompiledStateGraph, dict]:
    """The thread's graph and the extra keyword arguments its runs take."""
    if thread_engine(runtime.graph.checkpointer, _thread_key(_config(thread_id))) == "agent":
        graph, deps = main_engine(runtime)
        return graph, {"context": deps}
    return runtime.graph, {}


def card_writer(runtime: ChatRuntime, thread_id: str) -> tuple[CompiledStateGraph, str]:
    """The thread's graph and the node a change of its plan card is written as, so the
    thread's next step stays the end."""
    key = _thread_key(_config(thread_id))
    engine = thread_engine(runtime.graph.checkpointer, key)
    graph = main_engine(runtime)[0] if engine == "agent" else runtime.graph
    return graph, CARD_NODES[engine]


def get_chat_runtime(request: Request) -> ChatRuntime:
    """The app's graph, built once on the app's checkpointer."""
    runtime = getattr(request.app.state, "chat_runtime", None)
    if runtime is None:
        recorder = PlanningRecorder(SessionFactory)
        client = get_llm_client()
        # Its job pool lives as long as the runtime; a late job may still write its row.
        turns = MemoryTurns()
        deps = GraphDeps(SessionFactory, client, recorder, memory_turns=turns)
        runtime = ChatRuntime(
            build_graph(deps, request.app.state.checkpointer),
            recorder,
            memory_turns=turns,
            store=request.app.state.store,
            client=client,
            session_factory=SessionFactory,
            graph_deps=deps,
        )
        request.app.state.chat_runtime = runtime
    return runtime


RuntimeDep = Annotated[ChatRuntime, Depends(get_chat_runtime)]
SessionDep = Annotated[Session, Depends(get_session)]


class MessageBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    locale: Literal["zh", "en"]


class ConflictConfirmation(BaseModel):
    """The answer that confirms a `confirm_conflicts` question: the conflicts it showed."""

    confirm: list[Conflict] = Field(max_length=100)


class ResumeBody(BaseModel):
    # Text or null answers a question (null skips it); the diner card answers with an object,
    # and the conflict question with its conflicts confirmed (null declines).
    value: Annotated[str, Field(max_length=4000)] | DinerAnswer | ConflictConfirmation | None = (
        None
    )
    locale: Literal["zh", "en"]


# The answer type of each pending question kind; any other kind is answered with text.
ANSWER_TYPES: dict[str | None, type] = {
    "diners": DinerAnswer,
    "confirm_conflicts": ConflictConfirmation,
}


def _config(thread_id: str) -> dict[str, Any]:
    try:
        parsed = uuid.UUID(thread_id)
    except ValueError:
        raise ApiError(404, "thread_not_found") from None
    return {"configurable": {"thread_id": str(parsed)}}


def _snapshot(runtime: ChatRuntime, thread_id: str):
    """The thread's state, or 404 when it has no checkpoint."""
    config = _config(thread_id)
    graph, _ = graph_for(runtime, thread_id)
    state = graph.get_state(config)
    if not state.config["configurable"].get("checkpoint_id"):
        raise ApiError(404, "thread_not_found")
    return config, state


def _pending(state) -> list:
    return list(state.interrupts)


def edit_refusal(state) -> str | None:
    """Why the newest plan card cannot be edited now, or None when it can: `no_plan` when no
    reply has a plan (a new thread, too, whose first step is still ahead), `thread_busy`
    while a run or a question is pending (the saved state's next steps and interrupts tell,
    so a failed or disconnected run counts until the next message)."""
    try:
        newest_reply_id(state.values)
    except EditError as error:
        return error.code
    if state.next or _pending(state):
        return "thread_busy"
    return None


def event(name: str, data: dict[str, Any]) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


def _visible_messages(messages: list) -> list[dict[str, str]]:
    shown = []
    for message in messages:
        if not isinstance(message.content, str) or not message.content:
            continue
        if isinstance(message, HumanMessage):
            shown.append({"role": "user", "text": message.content})
        elif isinstance(message, AIMessage) and not message.tool_calls:
            shown.append({"role": "assistant", "text": message.content})
    return shown


def _saved_replies(values: dict) -> dict[str, dict[str, Any]]:
    """Per reply a saved plan names (plan 3c spec 6.2): the plan's id, whether the reply's card
    is still the version saved (`current`), and whether the plan's shopping list shows under
    it (`list`: only the reply that saved it). On the current meal's plan, another reply whose
    card has the saved fingerprint for the same people as the saved reply's card (a change
    turn that kept the plan) is marked current too, without the list. A people turn that kept
    the dishes for other people is not the saved plan."""
    reply_plans = values.get("reply_plans") or {}
    saved_plans = values.get("saved_plans") or {}
    saved: dict[str, dict[str, Any]] = {}
    fingerprints = {reply_id: card_fingerprint(card) for reply_id, card in reply_plans.items()}
    for plan_id, entry in saved_plans.items():
        card = reply_plans.get(entry["reply_id"])
        if card is not None:
            saved[entry["reply_id"]] = {
                "plan_id": int(plan_id),
                "current": fingerprints[entry["reply_id"]] == entry["fingerprint"],
                "list": True,
            }
    entry = saved_plans.get(str(values.get("saved_plan_id")))
    saved_card = reply_plans.get(entry["reply_id"]) if entry is not None else None
    if entry is not None and saved_card is not None:
        for reply_id, fingerprint in fingerprints.items():
            if (
                reply_id not in saved
                and fingerprint == entry["fingerprint"]
                and same_people(reply_plans[reply_id], saved_card)
            ):
                saved[reply_id] = {
                    "plan_id": int(values["saved_plan_id"]),
                    "current": True,
                    "list": False,
                }
    return saved


def _items(values: dict, memory: Sequence[dict[str, Any]] = ()) -> list[dict[str, Any]]:
    """The conversation in order for display: messages, each reply's plan and saved state,
    the questions, and the memory items (`client_memory`), each right after the user message
    it came from (its `user_index` counts the thread's HumanMessages from 0).

    Old checkpoints lack reply_plans and questions, so both read as empty.
    """
    messages = values.get("messages") or []
    memory_by_user: dict[int, list[dict[str, Any]]] = {}
    for item in memory:
        memory_by_user.setdefault(item["user_index"], []).append(item)
    user_index = 0
    reply_plans = values.get("reply_plans") or {}
    saved = _saved_replies(values)
    questions = list(values.get("questions") or [])
    items: list[dict[str, Any]] = []
    next_question = 0

    def add_questions_through(count: int) -> None:
        nonlocal next_question
        while next_question < len(questions) and questions[next_question]["at"] <= count:
            items.append({"type": "question", "value": questions[next_question]["value"]})
            next_question += 1

    for index, message in enumerate(messages):
        add_questions_through(index)
        if isinstance(message, HumanMessage):
            if isinstance(message.content, str) and message.content:
                items.append({"type": "user", "text": message.content})
            items.extend(memory_by_user.get(user_index, []))
            user_index += 1
            continue
        if not isinstance(message.content, str):
            continue
        if isinstance(message, AIMessage) and not message.tool_calls:
            plan = client_card(reply_plans.get(message.id)) if message.id else None
            if message.content or plan is not None:
                items.append(
                    {
                        "type": "assistant",
                        "id": message.id,
                        "text": message.content,
                        "plan": plan,
                        "saved": saved.get(message.id),
                    }
                )
    add_questions_through(len(messages))
    return items


def _steps_for(namespace: tuple, node: str, update: Any) -> list[str]:
    if not isinstance(update, dict):
        return []
    if namespace:
        # Inside the planner: its tool calls show what it is doing.
        steps = []
        for message in update.get("messages") or []:
            for call in getattr(message, "tool_calls", None) or []:
                step = TOOL_STEPS.get(call["name"])
                if step and step not in steps:
                    steps.append(step)
        return steps
    steps = [NODE_STEPS[node]] if node in NODE_STEPS else []
    if node in RETRY_NODES and "retries" in update:
        steps.append("retry")
    return steps


def _events_for_update(namespace: tuple, node: str, update: Any) -> Iterator[str]:
    for step in _steps_for(namespace, node, update):
        yield event("progress", {"step": step})
    if namespace or not isinstance(update, dict):
        return
    # Each reply's card follows the reply, from `reply_plans`: a revision that leaves the plan
    # unchanged writes its card there only, not to `current_plan`.
    reply_plans = update.get("reply_plans") or {}
    for message in update.get("messages") or []:
        if not isinstance(message, AIMessage) or message.tool_calls:
            continue
        if message.content:
            yield event("message", {"role": "assistant", "text": message.content})
        if message.id is not None and message.id in reply_plans:
            # The reply's id rides with its card: card actions name it (plan 3c spec 5.1).
            yield event("plan", {**client_card(reply_plans[message.id]), "reply_id": message.id})
    if node == "save_by_words":
        yield from _typed_save_events(update)


def _typed_save_events(update: dict) -> Iterator[str]:
    """The events of a typed save (plan 3b-3a spec 5.4). A card the save's check rewrote (a
    conflict marked, a dish that left the library) replaces the shown one in place, as after
    the save button; a saved plan tells the client to read the thread's saved state again.
    The rewritten card is the newest one, which the update also writes as the current plan
    (`recheck`); the other cards in `reply_plans` are unchanged."""
    reply_plans = update.get("reply_plans") or {}
    rewritten = update.get("current_plan")
    changed = [i for i, card in reply_plans.items() if card == rewritten]
    if rewritten is not None and changed:
        yield event("card_updated", {**client_card(rewritten), "reply_id": changed[-1]})
    if update.get("saved_plan_id") is not None:
        yield event("saved", {"plan_id": update["saved_plan_id"]})


def agent_events_for_update(namespace: tuple, node: str, update: Any) -> Iterator[str]:
    """The events of one update of an agent thread's run. The reply and its card come only
    from the end of the turn, whose update re-adds the final reply (same id) with the turn's
    card; inside the plan flow, the planner's tool calls report progress as on a workflow
    thread."""
    if namespace:
        yield from _events_for_update(namespace, node, update)
        return
    if node in AGENT_NODE_STEPS:
        yield event("progress", {"step": AGENT_NODE_STEPS[node]})
    if node == "tools":
        # A `save_plan` call's update carries the save, as the workflow's typed save does
        # (other tools' updates may carry the thread's saved plan unchanged). The node's
        # update is one dict, or a list of them when several calls ran.
        for part in update if isinstance(update, list) else [update]:
            if isinstance(part, dict) and _saves(part):
                yield from _typed_save_events(part)
    if node == AGENT_FINISH_NODE:
        yield from _events_for_update(namespace, node, update)


def _saves(update: dict) -> bool:
    """Whether a tools-node update is a `save_plan` call's."""
    return any(
        isinstance(m, ToolMessage) and m.name == SAVE_PLAN for m in update.get("messages") or []
    )


def _fail_record(runtime: ChatRuntime, config: dict) -> None:
    """Finish the planning record of an interrupted run, if it has one (a main-agent turn
    keeps its record in `turn_run_id`)."""
    try:
        graph, _ = graph_for(runtime, _thread_key(config))
        values = graph.get_state(config).values
        key = "turn_run_id" if graph is not runtime.graph else "run_id"
        if values.get(key) is not None:
            runtime.recorder.fail(values[key], values.get("retries") or 0)
    except Exception:
        logger.exception("Finishing the planning record failed")


@dataclass(frozen=True)
class MessageMemory:
    """The typed message the memory extraction reads."""

    text: str
    locale: str


def extracts_memory(text: str) -> bool:
    """Spec 6.3: every message the user typed; not a button's fixed message nor "plan again".
    (An answer to a pending question goes through `resume`, which never extracts.)"""
    text = text.strip()
    fixed = {message for texts in ACTION_MESSAGES.values() for message in texts.values()}
    return text not in fixed and text not in REPLAN_MESSAGE.values()


def _stream(
    runtime: ChatRuntime,
    graph_input: Any,
    config: dict,
    thread_id: str,
    memory: MessageMemory | None = None,
) -> Iterator[str]:
    # The thread's lock is held for the whole run, so a card action never lands between two
    # of its checkpoints. It is released in the finally block, also when the client
    # disconnects (the lock may be released from another worker thread).
    if not acquire_thread(thread_id, LOCK_WAIT_SECONDS):
        yield event("error", {"code": "thread_busy"})
        yield event("done", {})
        return
    try:
        # The extraction starts under the lock, so the thread's messages it counts are the
        # ones this run adds to, and a message refused as busy is never extracted.
        if memory is not None:
            _start_memory(runtime, config, memory)
        agent_index = _agent_user_index(runtime, config, graph_input)
        yield from _run(runtime, graph_input, config, agent_index)
    finally:
        if runtime.memory_turns is not None:
            runtime.memory_turns.discard(_thread_key(config))
        release_thread(thread_id)


def _thread_key(config: dict) -> str:
    """The thread id as the graph's nodes see it: the memory jobs and rows are keyed by it."""
    return config["configurable"]["thread_id"]


def _start_memory(runtime: ChatRuntime, config: dict, memory: MessageMemory) -> None:
    parts = (runtime.memory_turns, runtime.store, runtime.client, runtime.session_factory)
    if any(part is None for part in parts):
        # Memory is off for this runtime: no job, rather than one bound to fail.
        return
    try:
        values = runtime.graph.get_state(config).values
    except Exception:
        logger.exception("Reading the thread for the memory extraction failed")
        return
    # The new message's position among the thread's HumanMessages (0-based).
    user_index = sum(isinstance(m, HumanMessage) for m in values.get("messages") or [])
    thread_id = _thread_key(config)
    job = memory_job(
        runtime.session_factory,
        runtime.client,
        runtime.store,
        thread_id,
        user_index,
        memory.text,
        memory.locale,
        values,
    )
    runtime.memory_turns.start(thread_id, job)


def _agent_user_index(runtime: ChatRuntime, config: dict, graph_input: Any) -> int | None:
    """On an agent thread, the position among the thread's HumanMessages (0-based) of the
    message a run answers, counted before the run as `_start_memory` counts it. A resume
    answers the turn's own message, the thread's last. None on a workflow thread."""
    if thread_engine(runtime.graph.checkpointer, _thread_key(config)) != "agent":
        return None
    try:
        values = runtime.graph.get_state(config).values
    except Exception:
        logger.exception("Reading the thread for the memory item failed")
        return None
    humans = sum(isinstance(m, HumanMessage) for m in values.get("messages") or [])
    return humans - 1 if isinstance(graph_input, Command) else humans


def _agent_memory_event(runtime: ChatRuntime, config: dict, index: int) -> Iterator[str]:
    """The memory item the agent's tools wrote for the run's message, when its row exists
    (sent again on a resume: the client replaces the item of the same row)."""
    if runtime.session_factory is None:
        return
    with runtime.session_factory() as session:
        row = session.scalar(
            select(MemoryWrite).where(
                MemoryWrite.thread_id == _thread_key(config), MemoryWrite.user_index == index
            )
        )
        item = client_memory(row) if row is not None else None
    if item is not None:
        yield event("memory", item)


def _memory_event(
    runtime: ChatRuntime, config: dict, agent_index: int | None = None
) -> Iterator[str]:
    """The memory item of this turn's message, once its extraction is done (also after an
    interrupt or a failed run: what was written stays written). An agent thread's item is
    the row its tools wrote."""
    if agent_index is not None:
        yield from _agent_memory_event(runtime, config, agent_index)
        return
    if runtime.memory_turns is None:
        return
    turn: MemoryTurn | None = runtime.memory_turns.pop(_thread_key(config))
    if turn is None:
        return
    row = MemoryWrite(id=turn.write_id, user_index=turn.user_index, decisions=turn.decisions)
    yield event("memory", client_memory(row))


def _run(
    runtime: ChatRuntime, graph_input: Any, config: dict, agent_index: int | None = None
) -> Iterator[str]:
    # False until the run ends normally or its failure is handled. A client that
    # disconnects closes this generator (GeneratorExit at a yield); the finally block then
    # closes the planning record, and nothing is yielded afterwards.
    settled = False
    try:
        graph, extra = graph_for(runtime, _thread_key(config))
        events_for = _events_for_update if graph is runtime.graph else agent_events_for_update
        for namespace, mode, data in graph.stream(
            graph_input, config, stream_mode=["updates", "custom"], subgraphs=True, **extra
        ):
            if mode == "custom":
                # A step a node reports while it runs (the `other` node's reply).
                if isinstance(data, dict) and isinstance(data.get("progress"), str):
                    yield event("progress", {"step": data["progress"]})
                continue
            for node, update in data.items():
                yield from events_for(namespace, node, update)
        pending = _pending(graph.get_state(config))
        settled = True
        if pending:
            yield event("interrupt", pending[0].value)
    except AllModelsFailed:
        settled = True
        _fail_record(runtime, config)
        yield event("error", {"code": "models_unavailable"})
    except CardOutOfDate:
        # The diner card names someone or something deleted since it was shown.
        settled = True
        _fail_record(runtime, config)
        yield event("error", {"code": "card_out_of_date"})
    except Exception:
        settled = True
        logger.exception("Chat stream failed")
        _fail_record(runtime, config)
        yield event("error", {"code": "internal"})
    finally:
        if not settled:
            _fail_record(runtime, config)
    yield from _memory_event(runtime, config, agent_index)
    yield event("done", {})


def _response(stream: Iterator[str]) -> StreamingResponse:
    return StreamingResponse(stream, media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/threads")
def create_thread(runtime: RuntimeDep) -> dict[str, str]:
    thread_id = str(uuid.uuid4())
    # An initial checkpoint, so the thread exists before its first message. An agent thread's
    # checkpoint names its engine, which the thread keeps whatever the setting later says.
    if get_settings().chat_engine == "agent":
        graph, _ = main_engine(runtime)
        seed = {"messages": [], "locale": "en", "engine": "agent"}
    else:
        graph, seed = runtime.graph, {"messages": [], "locale": "en"}
    graph.update_state(_config(thread_id), seed, as_node="__start__")
    return {"thread_id": thread_id}


@router.post("/threads/{thread_id}/messages")
def post_message(
    thread_id: str, body: MessageBody, runtime: RuntimeDep, session: SessionDep
) -> StreamingResponse:
    config, _ = _snapshot(runtime, thread_id)
    # Recorded before the run starts, so a run that is then refused as busy still counts.
    record_activity(session, thread_id, body.text, body.locale)
    session.commit()
    graph_input = {"messages": [HumanMessage(body.text)], "locale": body.locale}
    # The memory extraction runs beside workflow threads only.
    workflow = thread_engine(runtime.graph.checkpointer, _thread_key(config)) == "workflow"
    extracted = workflow and extracts_memory(body.text)
    memory = MessageMemory(body.text, body.locale) if extracted else None
    return _response(_stream(runtime, graph_input, config, thread_id, memory))


@router.post("/threads/{thread_id}/resume")
def resume(
    thread_id: str, body: ResumeBody, runtime: RuntimeDep, session: SessionDep
) -> StreamingResponse:
    config, state = _snapshot(runtime, thread_id)
    pending = _pending(state)
    if not pending:
        raise ApiError(409, "nothing_pending")
    value = body.value
    # The diner card takes an answer object or null, the conflict question the conflicts it
    # showed or null, and every other question text or null.
    asked = pending[0].value
    kind = asked.get("kind") if isinstance(asked, dict) else None
    expected = ANSWER_TYPES.get(kind, str)
    if value is not None and not isinstance(value, expected):
        raise ApiError(422, "wrong_answer_type")
    if isinstance(value, ConflictConfirmation):
        value = value.model_dump(mode="json")
    if isinstance(value, DinerAnswer):
        if value.headcount_too_low:
            # The card's total cannot be below the people ticked and added on it.
            raise ApiError(422, "headcount_too_low")
        value = value.model_dump(mode="json")
    # LangGraph ignores a bare resume of None, so answer by interrupt id (None means skip).
    command = Command(resume={pending[0].id: value}, update={"locale": body.locale})
    record_activity(session, thread_id)
    session.commit()
    return _response(_stream(runtime, command, config, thread_id))


def thread_lists(session: Session, values: dict) -> dict[str, dict[str, Any]]:
    """The list of every saved plan of the thread, by plan id; a plan gone since is left out."""
    lists = {}
    for plan_id in values.get("saved_plans") or {}:
        view = list_view(session, int(plan_id))
        if view is not None:
            lists[plan_id] = view
    return lists


@router.get("/threads/{thread_id}")
def read_thread(
    thread_id: str, runtime: RuntimeDep, session: Annotated[Session, Depends(get_session)]
) -> dict[str, Any]:
    config, state = _snapshot(runtime, thread_id)
    pending = _pending(state)
    key = _thread_key(config)
    rows = session.scalars(
        select(MemoryWrite).where(MemoryWrite.thread_id == key).order_by(MemoryWrite.id)
    )
    return {
        "items": _items(state.values, [client_memory(row) for row in rows]),
        "messages": _visible_messages(state.values.get("messages") or []),
        # Cards reach the client without their server-only fields (the request's labels).
        "current_plan": client_card(state.values.get("current_plan")),
        "pending": pending[0].value if pending else None,
        # Whether the newest plan card takes edits now: the edit endpoints' own rule.
        "editable": edit_refusal(state) is None,
        # The current meal's saved plan, and each saved plan's list (plan 3c spec 6.2).
        "saved_plan_id": state.values.get("saved_plan_id"),
        "lists": thread_lists(session, state.values),
    }
