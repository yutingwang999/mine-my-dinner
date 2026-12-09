"""The offered allergy (spec "The offered allergy"): while an allergy line the agent offered
waits for the user's answer, it counts as the user's hard rule in its thread.

It is read from the thread's `MemoryWrite` rows each time a rule set is built, never copied
into the graph state. An agent thread's runs and hand edits open `offered_scope` with the
thread's id; `load_planning_context` adds the offered rules inside it. Workflow threads never
open it.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.models import Diner, MemoryWrite
from minemydinner.planning.context import RuleRef

# The agent thread whose offered allergies count, or None outside every scope. Pool threads
# that copy the context (LangGraph's tool and task runners do) see it.
_offered_thread: ContextVar[str | None] = ContextVar("offered_thread", default=None)


@contextmanager
def offered_scope(thread_id: str) -> Iterator[None]:
    token = _offered_thread.set(thread_id)
    try:
        yield
    finally:
        _offered_thread.reset(token)


def current_offered_thread() -> str | None:
    return _offered_thread.get()


def _rule(key: str, line: dict) -> RuleRef:
    """The rule the offer names, as `memory/lines.py` `_offered_rule` would save it."""
    if line["target"] == "allergen":
        return RuleRef(key, "allergy", line["allergen"], None, None)
    if line["target"] == "ingredient":
        return RuleRef(key, "allergy", None, line["ingredient_id"], None)
    return RuleRef(key, "dietary restriction", None, None, line["food"])


def offered_rules(session: Session, thread_id: str) -> tuple[RuleRef, ...]:
    """The user's rules from the thread's allergy lines still `offered`, oldest first."""
    me = session.scalars(select(Diner.id).where(Diner.is_self.is_(True))).first()
    if me is None:
        return ()
    rows = session.scalars(
        select(MemoryWrite.decisions)
        .where(MemoryWrite.thread_id == thread_id)
        .order_by(MemoryWrite.id)
    )
    return tuple(
        _rule(f"diner:{me}", line)
        for decisions in rows
        for line in decisions
        if line.get("kind") == "allergy" and line.get("state") == "offered"
    )
