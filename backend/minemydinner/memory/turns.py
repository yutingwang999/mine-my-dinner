"""The memory extraction beside each chat turn (spec 6.3, 6.5).

A user's typed message starts one extraction job per thread, which runs alongside the turn's
own route or reader call. The graph's `other` node waits for it (a feedback-only message gets
the fixed reply `memory_turn_reply` chooses from the line states), and the stream takes it at the end of the turn to send the memory
item. The job never decides the turn: a failed or slow job is the same as no memory.
"""

import contextvars
import dataclasses
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any

from langgraph.store.base import BaseStore
from sqlalchemy import select

from minemydinner.agent.labels import LabelTable, labels_scope, load_label_context
from minemydinner.llm.client import LLMClient
from minemydinner.memory.apply import MemoryTurn, apply_extraction
from minemydinner.memory.conflict import plan_conflicts
from minemydinner.memory.extraction import extract_memory, load_memory_context
from minemydinner.memory.matching import make_matcher
from minemydinner.models import Diner
from minemydinner.settings import get_settings

logger = logging.getLogger(__name__)

# How long the turn waits for the extraction before going on without it.
MEMORY_WAIT_SECONDS = 20
# The fixed reply to a message that is only feedback and was remembered (spec 6.5).
MEMORY_REPLY = {"zh": "好的，记下了。", "en": "Got it."}
# The fixed reply when every decision of a feedback-only message found no such dish: nothing
# was written and nothing waits for the user.
NOT_FOUND_REPLY = {
    "zh": "这道菜不在菜谱库里，所以没有记下。",
    "en": "That dish isn't in your library, so I didn't note it.",
}
# Replies to a line that waits for the user (spec goal 2): the dish chooser, the allergy offer.
CHOOSE_REPLY = {
    "zh": "记给哪道菜？请在下面选。",
    "en": "Which dish is it for? Choose below.",
}
OFFERED_REPLY = {
    "zh": "要记为过敏吗？请在下面确认。",
    "en": "Save it as an allergy? Confirm below.",
}
WAITING_BOTH_REPLY = {
    "zh": "记给哪道菜、要不要记为过敏，请在下面选。",
    "en": "Pick the dish and confirm the allergy below.",
}
# Every line was already stored: nothing new was written.
KNOWN_REPLY = {"zh": "好的，之前已经记过了。", "en": "Got it, I already had that."}
# The LLMClient task of the extraction on chat messages.
MEMORY_TASK = "memory"
# The LLMClient task of the dish matching that follows it (spec 6.4).
MATCH_TASK = "memory_match"
# The LLMClient task of the plan conflict check on a memory-only turn.
CONFLICT_TASK = "memory_conflict"

Job = Callable[[], MemoryTurn | None]


def memory_turn_reply(decisions: list[dict], locale: str) -> str:
    """The fixed reply of a memory-only turn, from the lines' states and kinds only. A line
    that waits for the user (`choose`, `offered`) is named first, even beside written lines;
    a turn whose lines were all already stored says so; a lone diet-word hint gets the plain
    reply (it was never stored, so "already had that" would be wrong)."""
    key = "zh" if locale == "zh" else "en"
    states = [d.get("state") for d in decisions]
    choose, offered = "choose" in states, "offered" in states
    if choose and offered:
        return WAITING_BOTH_REPLY[key]
    if choose:
        return CHOOSE_REPLY[key]
    if offered:
        return OFFERED_REPLY[key]

    def stored_before(d: dict) -> bool:
        return d.get("state") == "known" or (
            d.get("kind") == "preference" and d.get("action") == "same"
        )

    # Nothing written and nothing waits, and a line found no dish: not-found takes precedence
    # over the known reply.
    if "not_found" in states and all(
        stored_before(d) or d.get("state") in ("hint", "not_found") for d in decisions
    ):
        return NOT_FOUND_REPLY[key]

    if all(stored_before(d) or d.get("state") == "hint" for d in decisions) and any(
        stored_before(d) for d in decisions
    ):
        return KNOWN_REPLY[key]
    return MEMORY_REPLY[key]


class InlineExecutor(Executor):
    """Runs each job at once in the caller's thread (tests: the shared test session is never
    used from two threads)."""

    def submit(self, fn, /, *args, **kwargs) -> Future:
        future: Future = Future()
        try:
            future.set_result(fn(*args, **kwargs))
        except BaseException as error:  # noqa: BLE001 - the future carries it to `wait`
            future.set_exception(error)
        return future


class MemoryTurns:
    """The running extraction job of each thread. The thread's lock allows one turn at a time,
    so one job per thread; a new start replaces an entry nobody took.

    Each job has one deadline, `deadline_seconds` after its start: every wait ends by then, so
    a turn that waits for its job twice (the `other` node, then the stream) waits at most that
    long in all (spec 6.3: the slower of the two, not both)."""

    def __init__(
        self, executor: Executor | None = None, deadline_seconds: float = MEMORY_WAIT_SECONDS
    ) -> None:
        # The pool lives as long as the runtime; a job still running after its client left
        # finishes and may still write its row (shown on the next reload).
        self._executor = executor or ThreadPoolExecutor(
            max_workers=2, thread_name_prefix="memory"
        )
        self._deadline_seconds = deadline_seconds
        # thread id -> (future, deadline, whether its failure was logged)
        self._jobs: dict[str, tuple[Future, float, list[bool]]] = {}
        self._lock = threading.Lock()

    def start(self, thread_id: str, job: Job) -> None:
        deadline = time.monotonic() + self._deadline_seconds
        # The job runs in the caller's context (a copy), as LangGraph runs its nodes.
        context = contextvars.copy_context()
        future = self._executor.submit(context.run, job)
        with self._lock:
            self._jobs[thread_id] = (future, deadline, [False])

    def wait(self, thread_id: str, timeout: float) -> MemoryTurn | None:
        """The job's turn; None when there is no job, or it failed or did not finish within
        `timeout` or by its deadline, whichever comes first. Never raises."""
        with self._lock:
            entry = self._jobs.get(thread_id)
        if entry is None:
            return None
        future, deadline, logged = entry
        remaining = max(0.0, min(timeout, deadline - time.monotonic()))
        try:
            return future.result(timeout=remaining)
        except FutureTimeout:
            # The gate, the `other` node and the stream may all wait: log once per job.
            if not logged[0]:
                logged[0] = True
                logger.warning("Memory extraction did not finish in time")
        except Exception:
            if not logged[0]:
                logged[0] = True
                logger.exception("Memory extraction failed")
        return None

    def pop(self, thread_id: str, timeout: float = MEMORY_WAIT_SECONDS) -> MemoryTurn | None:
        """Wait for the job's turn, then forget the job."""
        turn = self.wait(thread_id, timeout)
        self.discard(thread_id)
        return turn

    def discard(self, thread_id: str) -> None:
        """Forget the thread's job without waiting (a client that left the stream)."""
        with self._lock:
            self._jobs.pop(thread_id, None)


def memory_job(
    session_factory: Any,
    client: LLMClient,
    store: BaseStore,
    thread_id: str,
    user_index: int,
    text: str,
    locale: str,
    values: dict,
) -> Job:
    """The extraction of one typed message: its own session, the conversation's label scope
    (as the graph's nodes set it) around every model call, the context, the extraction, then
    the writes, matching a dish name to a recipe with the matching model when needed. Every
    failure is logged and is no memory; a failed matching call only leaves the dish to the
    user's choice."""

    def run() -> MemoryTurn | None:
        try:
            with session_factory() as session:
                self_id = session.scalar(select(Diner.id).where(Diner.is_self))
                table = LabelTable.from_state(values.get("diner_labels"), self_id)
                labels = load_label_context(session, table, locale)
                # Every model call below, the matching and conflict calls included, runs in the
                # scope: restored text (a nickname in a dish name or a preference) must not
                # reach a provider.
                with labels_scope(labels):
                    context = load_memory_context(
                        session, store, values, locale, get_settings()
                    )
                    result = extract_memory(client, MEMORY_TASK, text, context)
                    turn = apply_extraction(
                        session, store, thread_id, user_index, text, locale, result, context,
                        matcher=make_matcher(client, MATCH_TASK),
                    )
                    if turn is not None and turn.only_memory and context.conversation_dishes:
                        # Only a memory-only turn can end without planning, and only a plan
                        # card has something to ask about (spec 6.3).
                        conflicts = plan_conflicts(
                            client, CONFLICT_TASK, turn.decisions, context.conversation_dishes
                        )
                        turn = dataclasses.replace(turn, conflicts=conflicts)
            return turn
        except Exception:
            logger.exception("Memory extraction failed")
            return None

    return run
