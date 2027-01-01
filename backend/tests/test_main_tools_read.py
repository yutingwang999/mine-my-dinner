import json

import pytest
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.store.memory import InMemoryStore
from pydantic import ValidationError

from minemydinner.agent.main.state import MainDeps, MainState
from minemydinner.agent.main.tools_read import READ_TOOLS
from minemydinner.agent.middleware import CallLayerMiddleware
from minemydinner.memory.store import add_note
from minemydinner.models import Rating
from minemydinner.constants import DISH_TYPES
from minemydinner.agent.records import PlanningRecorder, load_run
from minemydinner.dish_types import PLANNER_DISH_TYPES, STORED_DISH_TYPES
from tests.agentfakes import ScriptedChatModel, make_llm_client
from tests.planningfakes import (
    FakeEmbedClient,
    L,
    make_recipe,
    rollback_session_factory,
    rule,
    self_diner,
)
from tests.recipefakes import seeded  # noqa: F401
from tests.test_main_engine import call, calls, env, say, tool_results, veg  # noqa: F401

TOOLS = {t.name: t for t in READ_TOOLS}


@pytest.fixture
def invoke(session):
    factory = rollback_session_factory(session)

    def run(name, args=None, state=None, store=None, raw=False):
        deps = MainDeps(
            session_factory=factory,
            client=FakeEmbedClient(),
            recorder=None,
            graph_deps=None,
            plan_flow=None,
            diner_flow=None,
            store=InMemoryStore() if store is None else store,
        )
        runtime = ToolRuntime(
            state=state or {},
            context=deps,
            config={},
            stream_writer=lambda _: None,
            tool_call_id="call-1",
            store=None,
        )
        call = {"name": name, "args": {**(args or {}), "runtime": runtime}, "id": "call-1"}
        call["type"] = "tool_call"
        content = TOOLS[name].invoke(call).content
        # raw: the ToolMessage content as the model sees it (the result snapshots).
        return content if raw else json.loads(content)

    return run


def test_read_tools_are_named_and_hide_the_runtime():
    assert [t.name for t in READ_TOOLS] == ["search_recipes", "get_recipe", "get_inventory"]
    for t in READ_TOOLS:
        assert "runtime" not in t.tool_call_schema.model_json_schema().get("properties", {})


def test_search_returns_blocked_dish_with_reason(session, seeded, invoke):  # noqa: F811
    me = self_diner(session)
    rule(session, me.id, "allergy", allergen="crustaceans")
    crab = make_recipe(session, "葱姜炒河蟹", lines=[L("海米")])
    ok = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    result = invoke("search_recipes")
    by_id = {hit["id"]: hit for hit in result["hits"]}
    assert by_id[crab.id]["blocked"] == [{"diner": "Diner 1", "rule": "crustaceans"}]
    assert by_id[crab.id]["unknown_allergens"] == []
    assert by_id[ok.id]["blocked"] == [] and by_id[ok.id]["unknown_allergens"] == []
    assert result["semantic_paused"] is False and result["unresolved_must_use"] == []


def test_search_marks_unknown_allergens(session, seeded, invoke):  # noqa: F811
    me = self_diner(session)
    rule(session, me.id, "allergy", allergen="egg")
    odd = make_recipe(session, "神秘菜", lines=[L("某种酱", linked=False)])
    (hit,) = invoke("search_recipes")["hits"]
    assert hit["id"] == odd.id
    assert hit["unknown_allergens"] == ["某种酱"]
    assert hit["blocked"] == []


def test_get_recipe_and_not_found(session, seeded, invoke):  # noqa: F811
    recipe = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    assert invoke("get_recipe", {"recipe_id": recipe.id})["title"] == "清炒小白菜"
    assert invoke("get_recipe", {"recipe_id": 999999}) == {"error": "not_found"}


def test_get_inventory_returns_a_snapshot(session, seeded, invoke):  # noqa: F811
    assert "ingredients" in invoke("get_inventory")


def test_middleware_reads_run_key(tmp_path, session, seeded):  # noqa: F811
    from langchain.agents import create_agent

    factory = rollback_session_factory(session)
    model = ScriptedChatModel(replies=[AIMessage("hello")])
    client = make_llm_client(tmp_path, factory, model)
    recorder = PlanningRecorder(factory)
    own = recorder.start("t", {}, [], "p", "t", False)
    other = recorder.start("t2", {}, [], "p", "t", False)
    agent = create_agent(
        model=model,
        tools=READ_TOOLS,
        middleware=[CallLayerMiddleware(client, "planning", recorder, run_key="turn_run_id")],
        state_schema=MainState,
    )
    agent.invoke({"messages": [HumanMessage("hi")], "turn_run_id": own, "run_id": other})
    session.expire_all()
    assert [e["kind"] for e in load_run(session, own).events] == ["model_call"]
    assert load_run(session, other).events == []


def test_main_search_carries_notes(session, seeded, invoke):  # noqa: F811
    recipe = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    session.add(Rating(recipe_id=recipe.id, score=2))
    session.flush()
    # The fixture's store is private to each call, so check the shape: notes comes last.
    (hit,) = invoke("search_recipes")["hits"]
    assert list(hit)[-1] == "notes" and hit["notes"] == [] and hit["rating"] == 2
    description = TOOLS["search_recipes"].description
    assert "rating" in description and "notes" in description


def test_main_search_hit_has_seeded_note(session, seeded, invoke):  # noqa: F811
    recipe = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    store = InMemoryStore()
    add_note(store, recipe.id, "Too salty\nlast time", "chat", None, complaint=True)
    (hit,) = invoke("search_recipes", store=store)["hits"]
    assert hit["notes"] == [{"text": "Too salty last time", "complaint": True}]


def test_search_dish_type_is_an_enum():
    schema = TOOLS["search_recipes"].tool_call_schema.model_json_schema()
    (enum, null) = schema["properties"]["dish_type"]["anyOf"]
    assert tuple(enum["enum"]) == STORED_DISH_TYPES == (*PLANNER_DISH_TYPES, "other")
    assert set(STORED_DISH_TYPES) == set(DISH_TYPES)
    assert null == {"type": "null"}


def test_search_filters_by_dish_type(session, seeded, invoke):  # noqa: F811
    soup = make_recipe(session, "番茄蛋汤", lines=[L("小白菜")], dish_type="soup")
    make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    result = invoke("search_recipes", {"dish_type": "soup"})
    assert [hit["id"] for hit in result["hits"]] == [soup.id]
    assert len(invoke("search_recipes", {"dish_type": None})["hits"]) == 2


def test_search_finds_an_other_dish(session, seeded, invoke):  # noqa: F811
    sauce = make_recipe(session, "蘸料汁", lines=[L("小白菜")], dish_type="other")
    make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    result = invoke("search_recipes", {"dish_type": "other"})
    assert [hit["id"] for hit in result["hits"]] == [sauce.id]


@pytest.mark.parametrize("value", ["meat", "汤", "Other", "Soup", ""])
def test_search_rejects_a_value_outside_the_enum(value, session, seeded, invoke):  # noqa: F811
    with pytest.raises(ValidationError):
        invoke("search_recipes", {"dish_type": value})


def test_a_value_outside_the_enum_goes_back_to_the_model(env, veg):  # noqa: F811
    search = calls(call("search_recipes", {"dish_type": "meat"}))
    out = say(env, "有什么荤菜", [search, AIMessage("Ok.")])
    (message,) = tool_results(out, "search_recipes")
    assert message.status == "error"
    assert "meat dish" in message.content
    assert out["messages"][-1].content == "Ok."


def test_get_recipe_has_rating_and_notes(session, seeded, invoke):  # noqa: F811
    noted = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    plain = make_recipe(session, "番茄炒蛋", lines=[L("番茄")])
    session.add(Rating(recipe_id=noted.id, score=4))
    session.flush()
    store = InMemoryStore()
    add_note(store, noted.id, "咸了，减盐", "chat", None, complaint=True)
    result = invoke("get_recipe", {"recipe_id": noted.id}, store=store)
    assert result["rating"] == 4
    hit = next(
        h for h in invoke("search_recipes", store=store)["hits"] if h["id"] == noted.id
    )
    assert result["notes"] == hit["notes"] and result["notes"][0]["text"] == "咸了，减盐"
    bare = invoke("get_recipe", {"recipe_id": plain.id}, store=store)
    assert (bare["rating"], bare["notes"]) == (None, [])
    assert "memory_unavailable" not in bare
