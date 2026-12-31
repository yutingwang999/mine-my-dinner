"""The main agent's state and dependencies."""

from dataclasses import dataclass
from typing import Annotated, Any

from typing_extensions import TypedDict

from langchain.agents import AgentState
from langgraph.graph.state import CompiledStateGraph
from langgraph.store.base import BaseStore

from minemydinner.agent.graph import PERSISTENT_KEYS, GraphDeps
from minemydinner.agent.records import PlanningRecorder
from minemydinner.agent.state import ChatState, latest_value


def merge_labels(old: dict | None, new: dict | None) -> dict | None:
    """The label table only grows: tool calls run side by side may each write it back, and
    every label any of them gave out is kept."""
    if old is None or new is None:
        return new
    return {
        "labels": {**(old.get("labels") or {}), **(new.get("labels") or {})},
        "names": {**(old.get("names") or {}), **(new.get("names") or {})},
    }


def merge_actions(old: list[str] | None, new: list[str] | None) -> list[str]:
    """The turn's offered actions, once each: calls of one model message each add theirs.
    None starts a turn with none."""
    if new is None:
        return []
    return list(dict.fromkeys([*(old or []), *new]))


# The thread's persistent keys, each with the type `ChatState` gives it; the label table
# merges its writes.
_PersistentKeys = TypedDict(
    "_PersistentKeys",
    {
        key: Annotated[dict | None, merge_labels]
        if key == "diner_labels"
        else ChatState.__annotations__[key]
        for key in PERSISTENT_KEYS
    },
)


class MainState(_PersistentKeys, AgentState):
    """The main agent's state: the `messages` of `AgentState`, the keys a thread keeps
    across turns, and the turn's own fields."""

    # The latest value wins, as in `ChatState`.
    locale: Annotated[str, latest_value]
    # Which engine owns the thread.
    engine: str
    # The planning record of this turn, which the call layer and the budget write to.
    turn_run_id: int | None
    # The card the turn made; it is attached to the reply at the end of the turn.
    turn_card: dict | None
    # The actions `offer_action` put under this turn's reply.
    turn_actions: Annotated[list[str], merge_actions]
    # The message count when the turn began.
    turn_start: int
    # The thread's keys when the turn began (`TURN_SNAPSHOT_KEYS`), restored when the turn's
    # plan fails the guarantee check.
    turn_before: dict | None


@dataclass
class MainDeps:
    """The main agent's runtime context (`context_schema=MainDeps`)."""

    session_factory: Any
    client: Any
    recorder: PlanningRecorder
    graph_deps: GraphDeps
    # The plan flow (`build_plan_flow`), run by the planning tool.
    plan_flow: CompiledStateGraph
    # The diner card flow (`build_diner_card_flow`), run by `change_diners`.
    diner_flow: CompiledStateGraph
    # The memory Store (preferences and dish notes) the memory tools read and write.
    store: BaseStore
