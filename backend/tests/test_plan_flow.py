"""The plan flow: the workflow's planning nodes as their own graph, driven from a parent
graph's node as a tool will drive it, so its interrupts pause and resume through the parent's
checkpointer."""

from dataclasses import dataclass
from typing import Any, TypedDict

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command
from sqlalchemy import delete

from minemydinner.agent.graph import (
    PERSISTENT_KEYS,
    GraphDeps,
    build_graph,
    build_plan_flow,
)
from minemydinner.agent.records import PlanningRecorder
from minemydinner.agent.request import (
    ParsedRequest,
    needs_question,
    request_problem,
    set_request_style,
)
from minemydinner.models import AppPreference
from tests.agentfakes import ScriptedChatModel, final_proposal, make_llm_client
from tests.planningfakes import L, make_recipe, rollback_session_factory, self_diner, stock
from tests.recipefakes import seeded  # noqa: F401
from tests.recorded import run_count_in_test


class ParentState(TypedDict):
    flow_input: dict
    flow_output: dict


@dataclass
class FlowEnv:
    graph: Any
    model: ScriptedChatModel
    session: Any
    config: dict


def parent_graph(flow) -> Any:
    """A parent graph whose one node invokes the flow, standing in for the tool."""

    def tool(state: ParentState) -> dict:
        return {"flow_output": flow.invoke(state["flow_input"])}

    builder = StateGraph(ParentState)
    builder.add_node("tool", tool)
    builder.add_edge(START, "tool")
    builder.add_edge("tool", END)
    return builder.compile(checkpointer=InMemorySaver())


@pytest.fixture
def flow_env(tmp_path, session, seeded):
    session.execute(delete(AppPreference))
    session.flush()
    set_request_style(session, "plan_then_adjust")
    model = ScriptedChatModel(structured={})
    factory = rollback_session_factory(session)
    client = make_llm_client(tmp_path, factory, model)
    deps = GraphDeps(factory, client, PlanningRecorder(factory))
    graph = parent_graph(build_plan_flow(deps))
    return FlowEnv(graph, model, session, {"configurable": {"thread_id": "flow-1"}})


@pytest.fixture
def veg(session, seeded):
    stock(session, "小白菜", level="plenty")
    return make_recipe(session, "清炒白菜", "vegetable dish", [L("小白菜")], servings=2)


@pytest.fixture
def meat(session, seeded):
    stock(session, "土豆", count=3)
    stock(session, "猪肉", level="plenty")
    return make_recipe(session, "土豆炖肉", "meat dish", [L("猪肉"), L("土豆")])


def request_dump(fields: dict) -> dict:
    return ParsedRequest.model_validate(fields).model_dump()


def flow_input(text: str, request: dict, before: dict | None = None) -> dict:
    """The flow's input: the conversation, the locale, the parsed request and the thread's
    persistent keys (from an earlier output)."""
    kept = {key: (before or {}).get(key) for key in PERSISTENT_KEYS}
    messages = [HumanMessage(text)]
    return {**kept, "messages": messages, "locale": "en", "request": request}


def invoke(env: FlowEnv, text: str, request: dict, before: dict | None = None, replies=None):
    if replies is not None:
        env.model.replies = list(replies)
    out = env.graph.invoke({"flow_input": flow_input(text, request, before)}, env.config)
    return out


def resume(env: FlowEnv, value) -> dict:
    return env.graph.invoke(Command(resume=value), env.config)


def test_flow_plans_from_a_parsed_request(flow_env, veg, meat):
    request = request_dump({"dishes": 2})
    out = invoke(flow_env, "two dishes", request, replies=[final_proposal([veg.id, meat.id])])
    result = out["flow_output"]
    assert [r["id"] for r in result["current_plan"]["recipes"]] == [veg.id, meat.id]
    assert result["plan_gate"] is None
    assert result["plan_versions"] == [result["current_plan"]]
    assert result["plan_request"] == request
    assert result["spec"] and result["constraints"] and "defaults_used" in result
    assert isinstance(result["messages"][-1], AIMessage)


def test_flow_gate_needs_answers_for_ask_first(flow_env, veg):
    set_request_style(flow_env.session, "ask_first")
    fields = {"dishes": 1, "soups": 0}
    request = request_dump(fields)
    expected = needs_question(ParsedRequest.model_validate(fields), "ask_first")
    assert expected == ["mode"]
    before = run_count_in_test(flow_env.session)
    out = invoke(flow_env, "one dish", request, replies=[final_proposal([veg.id])])
    result = out["flow_output"]
    assert result["plan_gate"] == {"kind": "needs_answers", "fields": expected}
    assert result["asked_question"] is True
    assert result.get("current_plan") is None
    assert run_count_in_test(flow_env.session) == before
    # The same request again: the question was asked once, so the flow plans.
    out = invoke(flow_env, "one dish", request, before=result)
    again = out["flow_output"]
    assert again["plan_gate"] is None
    assert [r["id"] for r in again["current_plan"]["recipes"]] == [veg.id]


def test_flow_gate_count_problem(flow_env):
    fields = {"dishes": 13}
    problem = request_problem(ParsedRequest.model_validate(fields))
    assert problem
    out = invoke(flow_env, "thirteen dishes", request_dump(fields))
    result = out["flow_output"]
    assert result["plan_gate"] == {
        "kind": "needs_answers",
        "fields": ["composition"],
        "problem": problem,
    }
    assert result.get("current_plan") is None


def test_flow_asks_style_then_plans(flow_env, veg):
    set_request_style(flow_env.session, None)
    request = request_dump({"dishes": 1, "soups": 0})
    out = invoke(flow_env, "dinner?", request, replies=[final_proposal([veg.id])])
    assert [i.value for i in out["__interrupt__"]] == [{"kind": "request_style"}]
    out = resume(flow_env, "plan_then_adjust")
    assert "__interrupt__" not in out
    result = out["flow_output"]
    assert result["plan_gate"] is None
    assert [r["id"] for r in result["current_plan"]["recipes"]] == [veg.id]


PEANUT_RULE = {"rule_type": "allergy", "allergen": "peanut"}


def test_flow_diner_card_interrupts_and_resumes(flow_env, session, veg):
    me = self_diner(session)
    request = request_dump(
        {
            "headcount": 2,
            "others_mentioned": True,
            "dishes": 1,
            "mode": "shopping",
            "guests": [{"name": "Alex", "allergens": ["peanut"]}],
        }
    )
    out = invoke(
        flow_env, "me and Alex, who is allergic to peanuts", request,
        replies=[final_proposal([veg.id])],
    )
    (card,) = out["__interrupt__"]
    assert card.value["kind"] == "diners"
    chosen = {"selected": [me.id], "guests": [{"name": "Alex", "rules": [PEANUT_RULE]}]}
    out = resume(flow_env, {card.id: chosen})
    assert "__interrupt__" not in out
    result = out["flow_output"]
    assert [r["id"] for r in result["current_plan"]["recipes"]] == [veg.id]
    assert result["constraints"]["guest_rules"] == [
        {
            "diner_key": "guest:1",
            "rule_type": "allergy",
            "allergen": "peanut",
            "ingredient_id": None,
            "text": None,
        }
    ]


# The workflow graph's nodes and edges before the plan flow was split out of it.
WORKFLOW_NODES = [
    "__end__", "__start__", "ask_question", "ask_style", "build_change", "check_feasibility",
    "load_context", "other", "parse_request", "pick_dishes", "planner", "present_change",
    "present_plan", "read_follow_up", "route_intent", "save_by_words", "select_diners",
    "unclear", "validate_plan",
]
WORKFLOW_EDGES = [
    ("__start__", "read_follow_up", True),
    ("__start__", "route_intent", True),
    ("ask_question", "parse_request", False),
    ("ask_style", "ask_question", True),
    ("ask_style", "ask_style", True),
    ("ask_style", "load_context", True),
    ("ask_style", "select_diners", True),
    ("ask_style", "unclear", True),
    ("build_change", "pick_dishes", True),
    ("build_change", "present_change", True),
    ("build_change", "unclear", True),
    ("check_feasibility", "planner", True),
    ("check_feasibility", "present_plan", True),
    ("load_context", "check_feasibility", False),
    ("other", "__end__", False),
    ("parse_request", "ask_question", True),
    ("parse_request", "ask_style", True),
    ("parse_request", "load_context", True),
    ("parse_request", "select_diners", True),
    ("parse_request", "unclear", True),
    ("pick_dishes", "present_change", False),
    ("planner", "validate_plan", False),
    ("present_change", "__end__", False),
    ("present_plan", "__end__", False),
    ("read_follow_up", "build_change", True),
    ("read_follow_up", "other", True),
    ("read_follow_up", "parse_request", True),
    ("read_follow_up", "save_by_words", True),
    ("route_intent", "ask_question", True),
    ("route_intent", "ask_style", True),
    ("route_intent", "build_change", True),
    ("route_intent", "load_context", True),
    ("route_intent", "other", True),
    ("route_intent", "parse_request", True),
    ("route_intent", "select_diners", True),
    ("route_intent", "unclear", True),
    ("save_by_words", "__end__", False),
    ("select_diners", "build_change", True),
    ("select_diners", "load_context", True),
    ("unclear", "__end__", False),
    ("validate_plan", "check_feasibility", True),
    ("validate_plan", "present_plan", True),
]


def test_workflow_graph_unchanged():
    graph = build_graph(GraphDeps(None, None, None), None).get_graph()
    assert sorted(graph.nodes) == WORKFLOW_NODES
    assert sorted((e.source, e.target, e.conditional) for e in graph.edges) == WORKFLOW_EDGES
