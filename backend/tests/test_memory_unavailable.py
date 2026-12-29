"""A failed memory read does not fail the turn (A3): when the Store cannot be read, the search
results, the planner's opening and the context block go on without memory, say so in one short
line, and the run record gets a `memory_unavailable` event."""

import json
from datetime import date

import pytest
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage
from langgraph.store.memory import InMemoryStore
from sqlalchemy.exc import OperationalError

from minemydinner.agent.main.context import context_block
from minemydinner.agent.main.state import MainDeps
from minemydinner.agent.main.tools_read import READ_TOOLS
from minemydinner.agent.planner_memory import memory_lines
from minemydinner.models import Rating
from minemydinner.planning.context import MealConstraints
from minemydinner.planning.dish_memory import dish_memory
from minemydinner.planning.tools import PLANNER_TOOLS, PlannerDeps
from tests.agentfakes import final_proposal
from tests.planningfakes import FakeEmbedClient, L, make_recipe, rollback_session_factory, rule
from tests.planningfakes import self_diner
from tests.recipefakes import seeded  # noqa: F401
from tests.recorded import runs_in_test
from tests.test_main_engine import (  # noqa: F401
    call,
    calls,
    env,
    make_plan_call,
    say,
    turn_run,
    veg,
)
from tests.test_main_context import _spec, _target
from tests.test_planner_memory import BRIEF, EXACT, TODAY, planner_openings

PREFERENCES_UNAVAILABLE = (
    "The user's taste preferences (soft, the user's own): unavailable this time"
)
NOTES_UNAVAILABLE = "Dish notes: unavailable this time, so the notes lists are empty."
TURN_RUN = 7


class BrokenStore(InMemoryStore):
    """Every Store read and write goes through `batch`; here it always fails."""

    def batch(self, ops):
        raise RuntimeError("store down")


class FakeRecorder:
    def __init__(self) -> None:
        self.events: list[tuple[int, dict]] = []

    def add_event(self, run_id: int, event: dict) -> None:
        self.events.append((run_id, event))


def _main_search(session_factory, store, recorder, state=None):
    deps = MainDeps(
        session_factory=session_factory,
        client=FakeEmbedClient(),
        recorder=recorder,
        graph_deps=None,
        plan_flow=None,
        diner_flow=None,
        store=store,
    )
    runtime = ToolRuntime(
        state={"turn_run_id": TURN_RUN} if state is None else state,
        context=deps,
        config={},
        stream_writer=lambda _: None,
        tool_call_id="call-1",
        store=None,
    )
    tool = next(t for t in READ_TOOLS if t.name == "search_recipes")
    call_ = {"name": tool.name, "args": {"runtime": runtime}, "id": "call-1", "type": "tool_call"}
    return json.loads(tool.invoke(call_).content)


def _planner_search(session, store, on_memory_unavailable):
    deps = PlannerDeps(
        session_factory=rollback_session_factory(session),
        client=FakeEmbedClient(),
        constraints=MealConstraints(diner_ids=(self_diner(session).id,)),
        mode="plan",
        memory_store=store,
        on_memory_unavailable=on_memory_unavailable,
    )
    runtime = ToolRuntime(
        state={}, context=deps, config={}, stream_writer=lambda _: None,
        tool_call_id="call-1", store=None,
    )
    tool = next(t for t in PLANNER_TOOLS if t.name == "search_recipes")
    call_ = {"name": tool.name, "args": {"runtime": runtime}, "id": "call-1", "type": "tool_call"}
    return json.loads(tool.invoke(call_).content)


def test_store_failure_keeps_ratings(session, seeded):  # noqa: F811
    rated = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    session.add(Rating(recipe_id=rated.id, score=4))
    session.flush()
    out = dish_memory(session, BrokenStore(), [rated.id])
    assert out == {rated.id: {"rating": 4, "notes": []}}
    assert out.unavailable is True
    assert dish_memory(session, InMemoryStore(), [rated.id]).unavailable is False


def test_main_search_memory_unavailable(session, seeded):  # noqa: F811
    rule(session, self_diner(session).id, "allergy", allergen="crustaceans")
    crab = make_recipe(session, "葱姜炒河蟹", lines=[L("海米")])
    ok = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    recorder = FakeRecorder()
    result = _main_search(rollback_session_factory(session), BrokenStore(), recorder)
    by_id = {hit["id"]: hit for hit in result["hits"]}
    assert by_id[crab.id]["blocked"] == [{"diner": "Diner 1", "rule": "crustaceans"}]
    assert by_id[ok.id]["blocked"] == []
    assert all(hit["notes"] == [] for hit in result["hits"])
    assert list(result)[-1] == "memory_unavailable" and result["memory_unavailable"] is True
    assert recorder.events == [(TURN_RUN, {"kind": "memory_unavailable", "where": "main_search"})]


def test_main_search_no_event_without_turn_run(session, seeded):  # noqa: F811
    make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    recorder = FakeRecorder()
    result = _main_search(rollback_session_factory(session), BrokenStore(), recorder, state={})
    assert result["memory_unavailable"] is True
    assert recorder.events == []


def test_main_search_without_failure_has_no_field(session, seeded):  # noqa: F811
    make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    recorder = FakeRecorder()
    result = _main_search(rollback_session_factory(session), InMemoryStore(), recorder)
    assert "memory_unavailable" not in result
    assert recorder.events == []


def test_planner_search_memory_unavailable(session, seeded):  # noqa: F811
    rated = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    session.add(Rating(recipe_id=rated.id, score=3))
    session.flush()
    seen: list[str] = []
    result = _planner_search(session, BrokenStore(), seen.append)
    (hit,) = result["hits"]
    assert hit["rating"] == 3 and hit["notes"] == []
    assert list(result)[-1] == "memory_unavailable" and result["memory_unavailable"] is True
    assert seen == ["planner_search"]


def test_planner_search_without_failure_has_no_field(session, seeded):  # noqa: F811
    make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    seen: list[str] = []
    result = _planner_search(session, InMemoryStore(), seen.append)
    assert "memory_unavailable" not in result and seen == []


def _memory_events(run) -> list[dict]:
    return [e for e in run.events if e["kind"] == "memory_unavailable"]


def test_opening_memory_unavailable(env, veg):  # noqa: F811
    env.store = BrokenStore()
    args = {"brief": BRIEF, "request": {"dishes": 1, "soups": 0}}
    say(env, "一道菜", [make_plan_call(args), final_proposal([veg.id]), AIMessage("ok")])
    (opening,) = planner_openings(env)
    lines = opening.split("\n")
    at = lines.index(PREFERENCES_UNAVAILABLE)
    assert lines[at + 1] == NOTES_UNAVAILABLE
    env.session.expire_all()
    openings = [
        (run.id, e)
        for run in runs_in_test(env.session)
        for e in _memory_events(run)
        if e["where"] == "opening"
    ]
    assert len(openings) == 1
    (run_id, event) = openings[0]
    assert event == {"kind": "memory_unavailable", "where": "opening"}
    assert run_id != turn_run(env.session).id


def test_context_block_memory_unavailable(session, seeded):  # noqa: F811
    dish = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    values = {
        "current_plan": {
            "recipes": [{"id": dish.id, "title": dish.title, "dish_type": dish.dish_type}],
            "locked": [],
            "spec": _spec(dishes=1),
        },
        "meal_target": _target(dishes=1, from_defaults=True),
    }
    today = date(2026, 12, 5)
    seen: list[None] = []
    block = context_block(session, BrokenStore(), values, "en", today, lambda: seen.append(None))
    lines = block.splitlines()
    assert "Preferences: unavailable this time" in lines
    assert "Notes: unavailable this time" in lines
    assert seen == [None]
    # Without a failure: no callback, and the same bytes as a build without one.
    store = InMemoryStore()
    plain = context_block(session, store, values, "en", today)
    assert context_block(session, store, values, "en", today, lambda: seen.append(None)) == plain
    assert seen == [None]
    assert "unavailable" not in plain


def test_context_block_event_once_per_turn(env):  # noqa: F811
    env.store = BrokenStore()
    say(env, "看看库存", [calls(call("get_inventory")), AIMessage("ok")])
    blocks = [
        b for b in env.model.sent
        if any(m.type == "system" and "Preferences: unavailable this time" in m.content for m in b)
    ]
    assert len(blocks) >= 2
    env.session.expire_all()
    first = turn_run(env.session)
    assert _memory_events(first) == [{"kind": "memory_unavailable", "where": "context_block"}]
    say(env, "再看看", [AIMessage("ok")])
    env.session.expire_all()
    second = turn_run(env.session)
    assert second.id != first.id
    assert _memory_events(second) == [{"kind": "memory_unavailable", "where": "context_block"}]


def test_database_error_still_fails_the_tool(session, seeded):  # noqa: F811
    def broken_factory():
        raise OperationalError("SELECT 1", {}, Exception("db down"))

    recorder = FakeRecorder()
    assert _main_search(broken_factory, InMemoryStore(), recorder) == {"error": "tool_failed"}
    assert recorder.events == []


def test_dish_memory_does_not_catch_sql_errors():
    class BrokenSession:
        def execute(self, *args, **kwargs):
            raise OperationalError("SELECT 1", {}, Exception("db down"))

    with pytest.raises(OperationalError):
        dish_memory(BrokenSession(), InMemoryStore(), [1])


def test_memory_lines_unchanged_without_failure():
    assert memory_lines(TODAY, ["喜欢清淡"], "今天想吃辣的", BRIEF) == EXACT
    assert memory_lines(TODAY, None, None, None, notes_unavailable=True) == (
        "Today: 2026-12-24 (Thursday)\n"
        f"{PREFERENCES_UNAVAILABLE}\n"
        f"{NOTES_UNAVAILABLE}\n"
        "The user's words this turn: none\n"
        "The assistant's brief: none"
    )
    assert memory_lines(TODAY, ["喜欢清淡"], None, None, notes_unavailable=True).split("\n")[
        1:4
    ] == ["The user's taste preferences (soft, the user's own):", "- 喜欢清淡", NOTES_UNAVAILABLE]
