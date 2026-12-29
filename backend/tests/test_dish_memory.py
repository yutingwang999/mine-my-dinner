import json
from dataclasses import replace

import pytest
from langchain.tools import ToolRuntime
from langgraph.store.memory import InMemoryStore

from minemydinner.agent.graph import GraphDeps, shortlist_json
from minemydinner.agent.main.engine import agent_graph_deps
from minemydinner.memory.store import add_note, planning_notes
from minemydinner.models import Rating
from minemydinner.planning.context import MealConstraints
from minemydinner.planning.dish_memory import NOTE_TEXT_MAX, dish_memory
from minemydinner.planning.shortlist import ShortlistEntry
from minemydinner.planning.tools import PLANNER_TOOLS, PlannerDeps
from tests.planningfakes import FakeEmbedClient, L, make_recipe, rollback_session_factory
from tests.recipefakes import seeded  # noqa: F401


def put(store, recipe_id, n, text, complaint=None):
    value = {"text": text, "created_at": f"2026-12-{n:02d}T00:00:00+00:00", "source": "chat"}
    if complaint is not None:
        value["complaint"] = complaint
    store.put(("recipe_notes", str(recipe_id)), f"k{n}", value)


def test_dish_memory_keeps_the_newest_complaint(session):
    store = InMemoryStore()
    put(store, 1, 4, "a", False)
    put(store, 1, 3, "b")
    put(store, 1, 2, "c", True)
    put(store, 1, 1, "d", True)
    assert [n["text"] for n in planning_notes(store, 1)] == ["a", "b", "c"]


def test_dish_memory_two_newest_when_complaint_among_them():
    store = InMemoryStore()
    put(store, 1, 3, "a", True)
    put(store, 1, 2, "b")
    put(store, 1, 1, "c")
    assert [n["text"] for n in planning_notes(store, 1)] == ["a", "b"]


def test_dish_memory_complaint_field():
    store = InMemoryStore()
    add_note(store, 1, "page note", "page", None)
    add_note(store, 1, "chat note", "chat", None, complaint=False)
    by_text = {n["text"]: n for n in planning_notes(store, 1)}
    assert "complaint" not in by_text["page note"]
    assert by_text["chat note"]["complaint"] is False


class CountingStore(InMemoryStore):
    """Counts `batch` calls; every Store read and write goes through `batch`."""

    calls = 0

    def batch(self, ops):
        self.calls += 1
        return super().batch(ops)


def test_dish_memory_reads_the_store_once(session, seeded):  # noqa: F811
    ids = [
        make_recipe(session, title, lines=[L("小白菜")]).id
        for title in ("清炒小白菜", "蒜蓉小白菜", "小白菜汤")
    ]
    store = CountingStore()
    for recipe_id in ids:
        put(store, recipe_id, 3, "a")
        put(store, recipe_id, 2, "b", False)
        put(store, recipe_id, 1, f"c{recipe_id}", True)
    expected = {
        recipe_id: {"rating": None, "notes": planning_notes(store, recipe_id)}
        for recipe_id in ids
    }
    store.calls = 0
    assert dish_memory(session, store, ids) == expected
    assert store.calls == 1


def test_dish_memory_no_ids_reads_nothing(session):
    store = CountingStore()
    assert dish_memory(session, store, []) == {}
    assert store.calls == 0


def test_dish_memory_cuts_text(session, seeded):  # noqa: F811
    recipe = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    store = InMemoryStore()
    put(store, recipe.id, 1, "x" * 50 + "\n" + "y" * 50)
    (note,) = dish_memory(session, store, [recipe.id])[recipe.id]["notes"]
    assert "\n" not in note["text"] and len(note["text"]) == NOTE_TEXT_MAX


def test_dish_memory_rating(session, seeded):  # noqa: F811
    rated = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    plain = make_recipe(session, "番茄炒蛋", lines=[L("鸡蛋")])
    session.add(Rating(recipe_id=rated.id, score=4))
    session.flush()
    out = dish_memory(session, InMemoryStore(), [rated.id, plain.id])
    assert out[rated.id] == {"rating": 4, "notes": []}
    assert out[plain.id] == {"rating": None, "notes": []}


def _search(session, memory_store, raw=False):
    deps = PlannerDeps(
        session_factory=rollback_session_factory(session),
        client=FakeEmbedClient(),
        constraints=MealConstraints(diner_ids=()),
        mode="plan",
        memory_store=memory_store,
    )
    runtime = ToolRuntime(
        state={}, context=deps, config={}, stream_writer=lambda _: None,
        tool_call_id="call-1", store=None,
    )
    tool = next(t for t in PLANNER_TOOLS if t.name == "search_recipes")
    call = {"name": tool.name, "args": {"runtime": runtime}, "id": "call-1", "type": "tool_call"}
    content = tool.invoke(call).content
    # raw: the ToolMessage content as the model sees it (the result snapshots).
    return content if raw else json.loads(content)


def test_planner_search_carries_notes_when_on(session, seeded):  # noqa: F811
    recipe = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    store = InMemoryStore()
    put(store, recipe.id, 1, "太咸了", True)
    (hit,) = _search(session, store)["hits"]
    assert list(hit)[-1] == "notes"
    assert hit["notes"] == [{"text": "太咸了", "complaint": True}]


def test_workflow_search_and_shortlist_unchanged(session, seeded):  # noqa: F811
    recipe = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    hits = _search(session, None)["hits"]
    (hit,) = hits
    assert "notes" not in hit
    assert list(hit) == [
        "id", "title", "dish_type", "time_min", "time_source", "tags", "servings", "rating",
        "missing", "missing_cookware", "uses_expiring", "dislikes",
    ]
    # Every hit, values included, as the workflow's planner reads it today.
    assert hits == [
        {
            "id": recipe.id, "title": "清炒小白菜", "dish_type": "vegetable dish",
            "time_min": None, "time_source": None, "tags": [], "servings": None, "rating": None,
            "missing": ["小白菜"], "missing_cookware": [], "uses_expiring": [], "dislikes": [],
        }
    ]
    entries = {"meat dish": [_entry(1), _entry(2, missing=["葱"])]}
    one = (
        '{"meat dish":{"complete":false,"candidates":[{"id":1,"title":"dish 1","time_min":null,'
        '"time_source":null,"servings":null,"missing":[],"missing_cookware":[],"uses_expiring":[],'
        '"dislikes":[]},{"id":2,"title":"dish 2","time_min":null,"time_source":null,'
        '"servings":null,"missing":["葱"],"missing_cookware":[],"uses_expiring":[],"dislikes":[]}]}}'
    )
    assert shortlist_json(entries) == one
    with_mains = shortlist_json(entries, mains={1: ["肉"], 2: []})
    assert with_mains == one.replace('"title":"dish 1",', '"title":"dish 1","main":["肉"],').replace(
        '"title":"dish 2",', '"title":"dish 2","main":[],'
    )


def _entry(id_, missing=()):
    return ShortlistEntry(
        id=id_, title=f"dish {id_}", dish_type="meat dish", time_min=None, time_source=None,
        servings=None, missing=list(missing), missing_cookware=[], uses_expiring=[], dislikes=[],
    )


def test_shortlist_json_with_memory():
    memory = {1: {"rating": 5, "notes": [{"text": "好吃"}]}, 2: {"rating": None, "notes": []}}
    data = json.loads(shortlist_json({"meat dish": [_entry(1), _entry(2)]}, memory=memory))
    first, second = data["meat dish"]["candidates"]
    assert list(first)[-2:] == ["rating", "notes"]
    assert first["rating"] == 5 and first["notes"] == [{"text": "好吃"}]
    assert second["rating"] is None and second["notes"] == []


def test_main_context_turns_memory_on():
    plain = GraphDeps(None, None, None)
    assert plain.memory_in_planning is False and plain.store is None
    store = InMemoryStore()
    on = agent_graph_deps(plain, store)
    assert on.memory_in_planning is True and on.store is store
    assert on.memory_targets is not None
    assert replace(plain).memory_in_planning is False
