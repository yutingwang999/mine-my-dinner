"""The main agent graph: a turn's plan card on its final reply, the plan flow's interrupts
inside `make_plan`, the per-turn limits, solo tools, the guarantee check, saving and labels."""

import json
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command
from sqlalchemy import delete

from minemydinner.agent.graph import GraphDeps
from minemydinner.agent.labels import replace_nicknames, restore_labels
from minemydinner.agent.main import turn
from minemydinner.agent.main.engine import MAIN_MODEL_CALL_LIMIT, build_main_graph, main_context
from minemydinner.agent.main.tools import MAIN_TOOLS_VERSION
from minemydinner.agent.main.turn import GUARANTEE_REPLY, LIMIT_REPLY
from minemydinner.agent.records import PlanningRecorder
from minemydinner.agent.request import MAIN_PROMPT_VERSION, set_request_style
from minemydinner.models import AppPreference, Diner
from minemydinner.prompt_hash import prompt_sha256
from tests.agentfakes import ScriptedChatModel, final_proposal, make_llm_client
from tests.planningfakes import (
    L,
    make_recipe,
    rollback_session_factory,
    rule,
    self_diner,
    stock,
)
from tests.recipefakes import seeded  # noqa: F401
from tests.recorded import runs_in_test

PLAN_ARGS = {"brief": "Dinner for one, as the user asked.", "request": {"dishes": 1, "soups": 0}}


def call(name: str, args: dict | None = None, call_id: str = "x") -> dict:
    return {"name": name, "args": args or {}, "id": call_id}


def calls(*items: dict, content: str = "") -> AIMessage:
    """One model message with several tool calls (the scripted model gives each its own id)."""
    return AIMessage(content=content, tool_calls=list(items))


def make_plan_call(args: dict | None = None) -> AIMessage:
    return calls(call("make_plan", args or PLAN_ARGS))


def search_call() -> AIMessage:
    return calls(call("search_recipes", {"query": "dinner"}))


def serialized(factory):
    """The test's session factory, one session at a time: the tool calls of one model message
    run in parallel threads, and every session here shares the test's one connection."""
    lock = threading.RLock()

    @contextmanager
    def open_session():
        with lock, factory() as session:
            yield session

    return open_session


@dataclass
class MainEnv:
    graph: Any
    model: ScriptedChatModel
    session: Any
    deps: GraphDeps
    config: dict
    # The memory Store the turns' context carries.
    store: InMemoryStore

    def context(self):
        return main_context(self.deps, self.store)


@pytest.fixture
def env(tmp_path, session, seeded):  # noqa: F811
    session.execute(delete(AppPreference))
    session.flush()
    set_request_style(session, "plan_then_adjust")
    model = ScriptedChatModel(structured={})
    factory = serialized(rollback_session_factory(session))
    client = make_llm_client(
        tmp_path,
        factory,
        model,
        pre_hooks=(replace_nicknames,),
        post_hooks=(restore_labels,),
    )
    deps = GraphDeps(factory, client, PlanningRecorder(factory))
    graph = build_main_graph(deps, InMemorySaver())
    config = {"configurable": {"thread_id": "main-1"}}
    # As `create_thread` seeds an agent thread: its checkpoint names its engine.
    graph.update_state(
        config, {"messages": [], "locale": "en", "engine": "agent"}, as_node="__start__"
    )
    return MainEnv(graph, model, session, deps, config, InMemoryStore())


@pytest.fixture
def veg(session, seeded):  # noqa: F811
    stock(session, "小白菜", level="plenty")
    return make_recipe(session, "清炒白菜", "vegetable dish", [L("小白菜")], servings=2)


@pytest.fixture
def meat(session, seeded):  # noqa: F811
    stock(session, "土豆", count=3)
    stock(session, "猪肉", level="plenty")
    return make_recipe(session, "土豆炖肉", "meat dish", [L("猪肉"), L("土豆")])


def say(env: MainEnv, text: str, replies: list[AIMessage], locale: str = "en") -> dict:
    env.model.replies = list(replies)
    return env.graph.invoke(
        {"messages": [HumanMessage(text)], "locale": locale},
        env.config,
        context=env.context(),
    )


def resume(env: MainEnv, value) -> dict:
    return env.graph.invoke(Command(resume=value), env.config, context=env.context())


def turn_run(session):
    """The newest main-agent turn record (a plan flow's planner run has its own record)."""
    return [r for r in runs_in_test(session) if r.prompt_version == MAIN_PROMPT_VERSION][-1]


def tool_results(out: dict, name: str) -> list[ToolMessage]:
    return [m for m in out["messages"] if isinstance(m, ToolMessage) and m.name == name]


def final(out: dict) -> AIMessage:
    last = out["messages"][-1]
    assert isinstance(last, AIMessage) and not last.tool_calls
    return last


def test_plan_turn_attaches_card_to_final_reply(env, veg):
    out = say(
        env,
        "one dish for me",
        [make_plan_call(), final_proposal([veg.id]), AIMessage("Here is your dinner.")],
    )
    reply = final(out)
    assert reply.content == "Here is your dinner."
    assert list(out["reply_plans"]) == [reply.id]
    card = out["reply_plans"][reply.id]
    assert card == out["current_plan"]
    assert [r["id"] for r in card["recipes"]] == [veg.id]
    assert len(out["plan_versions"]) == 1
    (result,) = tool_results(out, "make_plan")
    payload = json.loads(result.content)
    assert payload["status"] == "planned"
    dish = {"id": veg.id, "title": "清炒白菜", "dish_type": "vegetable dish"}
    assert payload["dishes"] == [dish]
    assert {"planner_note", "unmet", "missing", "defaults_used"} <= set(payload)
    # The turn's own record: the main prompt and tools versions, and the brief.
    run = turn_run(env.session)
    assert run.tools_version == MAIN_TOOLS_VERSION
    assert run.request == {"messages": ["one dish for me"], "locale": "en"}
    assert {"kind": "brief", "text": PLAN_ARGS["brief"]} in run.events
    assert run.final_passed is True


def test_make_plan_diner_card_pauses_the_turn(env, session, veg):
    me = self_diner(session)
    request = {
        "headcount": 2,
        "others_mentioned": True,
        "dishes": 1,
        "mode": "shopping",
        "guests": [{"name": "Alex", "allergens": ["peanut"]}],
    }
    out = say(
        env,
        "me and Alex, who is allergic to peanuts",
        [
            make_plan_call({"brief": "Dinner with Alex.", "request": request}),
            final_proposal([veg.id]),
            AIMessage("Dinner for two."),
        ],
    )
    (card,) = out["__interrupt__"]
    assert card.value["kind"] == "diners"
    chosen = {
        "selected": [me.id],
        "guests": [{"name": "Alex", "rules": [{"rule_type": "allergy", "allergen": "peanut"}]}],
    }
    out = resume(env, {card.id: chosen})
    assert "__interrupt__" not in out
    reply = final(out)
    assert reply.content == "Dinner for two."
    assert [r["id"] for r in out["reply_plans"][reply.id]["recipes"]] == [veg.id]
    assert out["settled_diners"] is not None
    assert len(tool_results(out, "make_plan")) == 1
    # One planner run across the pause and the resume.
    planner_runs = [r for r in runs_in_test(env.session) if r.prompt_version != MAIN_PROMPT_VERSION]
    assert len(planner_runs) == 1
    # The tool ran again on resume; its brief is recorded once.
    briefs = [e for e in turn_run(env.session).events if e["kind"] == "brief"]
    assert briefs == [{"kind": "brief", "text": "Dinner with Alex."}]


def test_make_plan_needs_answers_returns_to_agent(env, session, veg):
    set_request_style(session, "ask_first")
    out = say(
        env,
        "one dish",
        [make_plan_call(), AIMessage("Should I plan from what you have, or may you shop?")],
    )
    (result,) = tool_results(out, "make_plan")
    payload = json.loads(result.content)
    assert payload["status"] == "needs_answers"
    assert payload["fields"] == ["mode"]
    assert final(out).content.startswith("Should I plan")
    assert not out.get("reply_plans")
    assert out.get("current_plan") is None
    assert out["turn_card"] is None
    assert out["asked_question"] is True


def test_model_sees_context_block_and_no_earlier_tool_results(env, veg):
    say(env, "one dish", [make_plan_call(), final_proposal([veg.id]), AIMessage("Here.")])
    env.model.sent.clear()
    say(env, "thanks", [AIMessage("Enjoy.")])
    (sent,) = env.model.sent
    system, block = sent[0], sent[1]
    assert system.type == "system" and system.content.startswith("# Role")
    assert block.type == "system" and "Current plan:" in block.content
    assert f"- {veg.id} 清炒白菜 (vegetable dish)" in block.content
    (earlier,) = [m for m in sent if isinstance(m, ToolMessage)]
    assert earlier.content == "[earlier tool result omitted]"


def test_limit_reply_when_model_calls_run_out(env, veg):
    out = say(env, "find me something", [search_call()])
    assert len(env.model.sent) == MAIN_MODEL_CALL_LIMIT
    reply = final(out)
    assert reply.content == LIMIT_REPLY["en"]
    assert not any(
        "limits exceeded" in str(m.content) for m in out["messages"] if isinstance(m, AIMessage)
    )
    assert not out.get("reply_plans")
    assert {"kind": "limit"} in turn_run(env.session).events


def test_budget_stop_answers_the_open_tool_calls(env, monkeypatch):
    from minemydinner.agent.main import engine

    # Every scripted call reports 10 input tokens, so the first one reaches this budget.
    monkeypatch.setattr(engine, "MAIN_INPUT_TOKEN_BUDGET", 10)
    env.graph = engine.build_main_graph(env.deps, InMemorySaver())
    out = say(env, "find me something", [search_call()])
    assert len(env.model.sent) == 1
    (asked, result, reply) = out["messages"][-3:]
    assert [c["id"] for c in asked.tool_calls] == [result.tool_call_id]
    assert result.content == "Not run: the turn ended."
    assert reply.content == LIMIT_REPLY["en"]
    run = turn_run(env.session)
    assert {"kind": "limit"} in run.events and run.final_passed is False


def test_limit_after_plan_still_shows_card(env, veg):
    out = say(env, "one dish for me", [make_plan_call(), final_proposal([veg.id]), search_call()])
    reply = final(out)
    assert reply.content == LIMIT_REPLY["en"]
    assert list(out["reply_plans"]) == [reply.id]
    assert [r["id"] for r in out["reply_plans"][reply.id]["recipes"]] == [veg.id]


def test_solo_tool_refuses_siblings(env, veg):
    both = calls(call("make_plan", PLAN_ARGS, "a"), call("search_recipes", {"query": "x"}, "b"))
    out = say(env, "one dish", [both, final_proposal([veg.id]), AIMessage("Done.")])
    (search,) = tool_results(out, "search_recipes")
    assert search.content == (
        "Not run: make_plan must be called alone. Call this again after it."
    )
    (planned,) = tool_results(out, "make_plan")
    assert json.loads(planned.content)["status"] == "planned"
    assert [r["id"] for r in out["current_plan"]["recipes"]] == [veg.id]


def test_change_plan_confirm_runs_alone(env, veg, meat):
    say(env, "one dish", [make_plan_call(), final_proposal([veg.id]), AIMessage("First.")])
    # The other writer comes first: the confirming call still wins, as a solo call.
    both = calls(
        call("change_conditions", {"time_limit_min": 30}, "a"),
        call("change_plan", {"replace": [{"out": veg.id, "in": meat.id}], "confirm": True}, "b"),
    )
    out = say(env, "swap in the stew, within 30 minutes", [both, AIMessage("Swapped.")])
    (conditions,) = tool_results(out, "change_conditions")
    assert conditions.content == (
        "Not run: change_plan must be called alone. Call this again after it."
    )
    (changed,) = tool_results(out, "change_plan")
    assert json.loads(changed.content)["status"] == "changed"
    assert [r["id"] for r in out["current_plan"]["recipes"]] == [meat.id]


def test_guarantee_restores_plan(env, veg, meat, monkeypatch):
    first = say(
        env, "one dish", [make_plan_call(), final_proposal([veg.id]), AIMessage("First.")]
    )
    before = first["current_plan"]
    plans_before = dict(first["reply_plans"])
    monkeypatch.setattr(
        turn,
        "check_guarantees",
        lambda session, values, before=None, new_rules=frozenset(): ["unconfirmed_rule"],
    )
    second = {"brief": "Shop for it.", "request": {"dishes": 1, "soups": 0, "mode": "shopping"}}
    out = say(
        env,
        "another one, I can shop",
        [make_plan_call(second), final_proposal([meat.id]), AIMessage("Second.")],
    )
    assert out["current_plan"] == before
    # Every key the turn's plan changed is put back with it.
    assert out["request"]["mode"] is None
    for key in ("spec", "plan_versions", "request", "plan_request", "constraints"):
        assert out[key] == first[key], key
    assert out["reply_plans"] == plans_before
    assert final(out).content == GUARANTEE_REPLY["en"]
    assert out["turn_card"] is None
    assert {"kind": "guarantee", "problems": ["unconfirmed_rule"]} in turn_run(env.session).events


def test_check_guarantees_finds_unknown_and_blocked_dishes(env, session, veg):
    out = say(env, "one dish", [make_plan_call(), final_proposal([veg.id]), AIMessage("ok")])
    values = dict(out)
    assert turn.check_guarantees(session, values) == []
    plan = values["current_plan"]
    ghost = {**plan, "recipes": [*plan["recipes"], {"id": 999999, "title": "?", "dish_type": "x"}]}
    assert turn.check_guarantees(session, {**values, "current_plan": ghost}) == ["not_in_library"]
    rule(session, self_diner(session).id, "dietary restriction", ingredient="小白菜")
    assert turn.check_guarantees(session, values) == ["unconfirmed_rule"]


def test_save_plan_saves_newest_card(env, veg):
    say(env, "one dish", [make_plan_call(), final_proposal([veg.id]), AIMessage("Here.")])
    out = say(env, "save it", [calls(call("save_plan")), AIMessage("Saved.")])
    (result,) = tool_results(out, "save_plan")
    assert json.loads(result.content) == {"status": "saved"}
    assert out["saved_plan_id"] is not None


def test_nicknames_never_reach_the_main_model(env, session):
    friend = Diner(display_name="小王", is_self=False)
    session.add(friend)
    session.flush()
    out = say(env, "我和小王吃饭", [AIMessage("好的。")], locale="zh")
    sent = json.dumps(
        [[m.content for m in batch if m.type != "system" or "Today" in m.content]
         for batch in env.model.sent],
        ensure_ascii=False,
    )
    assert "Diner 2" in sent
    assert "小王" not in sent
    # The label the model saw is kept, so later calls number the friend the same way.
    assert out["diner_labels"]["labels"][f"diner:{friend.id}"] == "Diner 2"


class RecordingFlow:
    """Stands in for the plan flow: records its input and returns an ask-first gate."""

    def __init__(self) -> None:
        self.inputs: list[dict] = []

    def invoke(self, value: dict) -> dict:
        self.inputs.append(value)
        gate = {"kind": "needs_answers", "fields": ["mode"]}
        return {**value, "plan_gate": gate, "asked_question": True}


def test_make_plan_passes_the_stated_headcount(env, veg):
    flow = RecordingFlow()
    context = env.context()
    context.plan_flow = flow
    say(env, "earlier", [AIMessage("Earlier reply.")])
    env.model.replies = [
        make_plan_call({"brief": "For three.", "request": {"headcount": 3, "dishes": 2}}),
        AIMessage("Shop or not?"),
    ]
    env.graph.invoke(
        {"messages": [HumanMessage("dinner for three")], "locale": "en"},
        env.config,
        context=context,
    )
    (value,) = flow.inputs
    assert value["parsed_headcount"] == 3
    assert value["request"]["headcount"] == 3
    assert value["locale"] == "en"
    assert [m.content for m in value["messages"]] == [
        "earlier",
        "Earlier reply.",
        "dinner for three",
    ]


class StaleVersionFlow:
    """The real plan flow, with the version `present_plan` appended changed after the run, so
    the card it returns is no longer the newest version."""

    def __init__(self, flow) -> None:
        self.flow = flow

    def invoke(self, value: dict) -> dict:
        output = self.flow.invoke(value)
        versions = list(output["plan_versions"])
        versions[-1] = {**versions[-1], "passed": not versions[-1]["passed"]}
        return {**output, "plan_versions": versions}


def test_make_plan_puts_the_target_on_the_presented_version(env, veg):
    out = say(env, "dinner", [make_plan_call(), final_proposal([veg.id]), AIMessage("Here.")])
    target = out["meal_target"]
    assert out["current_plan"]["meal_target"] == target
    assert out["plan_versions"][-1] == out["current_plan"]


def test_make_plan_refuses_a_card_that_is_not_the_newest_version(env, veg):
    # The flow's card is always the version present_plan appended; a mismatch is a bug and
    # stops the turn, instead of a version left without the target.
    context = env.context()
    context.plan_flow = StaleVersionFlow(context.plan_flow)
    env.model.replies = [make_plan_call(), final_proposal([veg.id]), AIMessage("Here.")]
    with pytest.raises(RuntimeError, match="newest version"):
        env.graph.invoke(
            {"messages": [HumanMessage("dinner")], "locale": "en"}, env.config, context=context
        )


def test_typed_replan_keeps_a_stated_target(env, veg):
    flow = RecordingFlow()
    context = env.context()
    context.plan_flow = flow
    stated = {
        "dishes": 4, "meat_dishes": 1, "vegetable_dishes": 1,
        "meat_bound": "exact", "vegetable_bound": "exact",
        "soups": 0, "staples": 0, "desserts": 0, "snacks": 0, "from_defaults": False,
    }
    say(env, "earlier", [AIMessage("Earlier reply.")])
    env.graph.update_state(env.config, {"meal_target": stated})

    def replan(text: str) -> dict:
        env.model.replies = [
            make_plan_call({"brief": "Plan again.", "request": {}}),
            AIMessage("Shop or not?"),
        ]
        env.graph.invoke(
            {"messages": [HumanMessage(text)], "locale": "en"}, env.config, context=context
        )
        return flow.inputs[-1]["request"]

    # "重新规划一下" with no count plans the stated target again, not the defaults. Exact
    # sides below the total are minimums (`ranges_for`), so the request says so.
    request = replan("重新规划一下")
    assert request["dishes"] == 4
    assert (request["meat_dishes"], request["vegetable_dishes"]) == (1, 1)
    assert request["meat_bound"] == request["vegetable_bound"] == "at_least"
    # A target from the defaults is derived from the defaults again.
    env.graph.update_state(env.config, {"meal_target": {**stated, "from_defaults": True}})
    request = replan("换一桌")
    assert all(request.get(name) is None for name in ("dishes", "meat_dishes", "soups"))


def test_make_plan_result_names_a_shortfall(env, veg):
    # The library has no soup, so feasibility stops the plan before the planner runs.
    args = {"brief": "One dish and a soup.", "request": {"dishes": 1, "soups": 1}}
    out = say(env, "one dish and a soup", [make_plan_call(args), AIMessage("No soup.")])
    (result,) = tool_results(out, "make_plan")
    payload = json.loads(result.content)
    assert payload["status"] == "no_plan"
    assert payload["reasons"]
    (reason,) = [r for r in payload["reasons"] if r["category"] == "soups"]
    assert reason["text"] and reason["needed"] == 1 and reason["available"] == 0


def test_ask_first_asks_again_for_the_next_new_meal(env, session, veg):
    set_request_style(session, "ask_first")
    gated = say(env, "one dish", [make_plan_call(), AIMessage("Shop or not?")])
    assert json.loads(tool_results(gated, "make_plan")[-1].content)["status"] == "needs_answers"
    planned = say(
        env, "just plan it", [make_plan_call(), final_proposal([veg.id]), AIMessage("Here.")]
    )
    assert json.loads(tool_results(planned, "make_plan")[-1].content)["status"] == "planned"
    assert planned["asked_question"] is False
    again = say(env, "another meal", [make_plan_call(), AIMessage("Shop or not?")])
    assert json.loads(tool_results(again, "make_plan")[-1].content)["status"] == "needs_answers"
    assert again["asked_question"] is True


def test_save_plan_in_the_turn_that_made_the_plan_is_refused(env, veg):
    both = [
        make_plan_call(),
        final_proposal([veg.id]),
        calls(call("save_plan")),
        AIMessage("Here is your plan."),
    ]
    out = say(env, "one dish and save it", both)
    (result,) = tool_results(out, "save_plan")
    assert json.loads(result.content) == {"status": "not_shown_yet"}
    assert out.get("saved_plan_id") is None
    # The card still reaches the final reply.
    assert list(out["reply_plans"]) == [final(out).id]


def test_used_main_prompts_are_frozen():
    from minemydinner.agent.request import PROMPT_DIR

    # Each was used by records, so a change is a new version, never an edit: main_v1 by
    # chat agent evaluation round 0 (the runs/20261205T14*-both and 20261205T15*-both folders);
    # main_v2 by round 1 (the runs/20261205T19*-both folders); main_v3 by round 2 (the
    # runs/20261206T111*-both folders); main_v4 by the memory evaluation run
    # 20261207T114419Z-dev; main_v5 by chat agent evaluation round 12 (the
    # runs/20270101T04*-agent folders); main_v6 by round 14 (the runs/20270101T15*-agent
    # folders); main_v7 by round 16 (the runs/20270101T16*-agent and 20270101T17*-agent
    # folders); main_v8 by round 18 (the runs/20270102T06*-agent and 20270102T07*-agent
    # folders) and round 19.
    frozen = {
        "main_v1": "e44580cb90adb1bed6ca33742369e898867508de6154803fc2bfe7df158fa312",
        "main_v2": "d72cf9751e8b7f8a0f7d403e30a7757c917810b5ecdd0c8e8bbb4bd03033dd7c",
        "main_v3": "983c672f678fe43bbefee844b6d53fad3645d547f6b1a2785e0f504f195d94c3",
        "main_v4": "0d26ccb2d2147b892f5b3bc069a6870799f663679b5b8f60ed6154b9a844fcd1",
        "main_v5": "ffe80e9272f3c11d816db9c3967ea31682de0ce844121356a0232729740221a5",
        "main_v6": "069b2c3480e10c8a2e66fe6c084dbee9ba306f814644664329f1d0640bb6d37f",
        "main_v7": "5210d26b757931d550d2ac248ae1fe166d9a685ae482313949264de729c833db",
        "main_v8": "2783e6a59c9e6ce39864f3a6343d41ab6ec1b941240da157a3f913d5398c9ee4",
    }
    for version, digest in frozen.items():
        assert prompt_sha256(PROMPT_DIR / f"{version}.md") == digest, version


def test_main_v5_exists_and_main_v4_unchanged():
    from minemydinner.agent.request import PROMPT_DIR

    # main_v4 itself is pinned by test_used_main_prompts_are_frozen; main_v5 is a new file.
    v4, v5 = PROMPT_DIR / "main_v4.md", PROMPT_DIR / "main_v5.md"
    assert v5.is_file()
    assert prompt_sha256(v5) != prompt_sha256(v4)


def _prompt_text(version: str) -> str:
    from minemydinner.agent.request import PROMPT_DIR

    return (PROMPT_DIR / f"{version}.md").read_bytes().replace(b"\r\n", b"\n").decode("utf-8")


def test_main_v8_exists_and_main_v7_unchanged():
    from minemydinner.agent.request import PROMPT_DIR

    # main_v7 itself is pinned by test_used_main_prompts_are_frozen; main_v8 is a new file.
    v7, v8 = PROMPT_DIR / "main_v7.md", PROMPT_DIR / "main_v8.md"
    assert v8.is_file()
    assert prompt_sha256(v8) != prompt_sha256(v7)


def test_main_prompt_not_longer_than_main_v5():
    # main_v6 design: not longer than main_v5, line ends read as LF; a rule is never cut to fit.
    assert MAIN_PROMPT_VERSION == "main_v8"
    assert len(_prompt_text("main_v5")) == 20398
    assert len(_prompt_text(MAIN_PROMPT_VERSION)) <= len(_prompt_text("main_v5"))


def test_main_prompt_keeps_every_rule():
    from minemydinner.agent.main.tools import ALL_TOOLS

    # docs/main-prompt-rules.md: every rule that is not dropped has its key phrases in the prompt,
    # or, for a rule moved to a tool, in the description of every tool its fate names.
    rules = Path(__file__).resolve().parents[2] / "docs" / "main-prompt-rules.md"
    prompt = _prompt_text(MAIN_PROMPT_VERSION)
    descriptions = {t.name: t.description for t in ALL_TOOLS}
    rows = [
        [cell.strip() for cell in line.strip().strip("|").split(" | ")]
        for line in rules.read_text(encoding="utf-8").splitlines()
        if line.startswith(("| R", "| N"))
    ]
    assert len(rows) == 103
    missing = []
    for rule_id, _rule, _line, _source, fate, _section, key in rows:
        if fate.startswith("drop"):
            continue
        phrases = key.split(" ;; ")
        if fate.startswith("to tool:"):
            names = fate.removeprefix("to tool:").split("(")[0]
            tools = [name.strip().strip("`") for name in names.split(",")]
            missing += [
                (rule_id, tool, phrase)
                for tool in tools
                for phrase in phrases
                if phrase not in descriptions[tool]
            ]
        else:
            missing += [(rule_id, phrase) for phrase in phrases if phrase not in prompt]
    assert missing == []


def test_main_prompt_names_every_tool():
    from minemydinner.agent.main.tools import ALL_TOOLS
    from minemydinner.agent.main.tools_button import APPLY_BUTTON
    from minemydinner.agent.request import load_prompt

    # Every tool the model may call is taught by the prompt; apply_button is run by code only.
    assert MAIN_PROMPT_VERSION == "main_v8"
    prompt = load_prompt("main")
    missing = [t.name for t in ALL_TOOLS if t.name != APPLY_BUTTON and f"`{t.name}`" not in prompt]
    assert missing == []


def test_tool_sets_use_defined_names():
    from minemydinner.agent.main.tools import ALL_TOOLS

    names = {t.name for t in ALL_TOOLS}
    assert turn.SOLO_TOOLS | turn.PLAN_WRITING_TOOLS | turn.RULE_TOOLS <= names


def test_main_v4_keeps_main_v3():
    from minemydinner.agent.request import PROMPT_DIR

    # main_v4 is main_v3 plus memory: every main_v3 line is kept, in order, except the one
    # change_diners line, which no longer takes the user's own lasting rules.
    def lines(version: str) -> list[str]:
        data = (PROMPT_DIR / f"{version}.md").read_bytes().replace(b"\r\n", b"\n")
        return data.decode("utf-8").split("\n")

    old, new = lines("main_v3"), lines("main_v4")
    changed = [line for line in old if line.startswith("- Call `change_diners`")]
    assert len(changed) == 1
    kept = [line for line in old if line not in changed]
    position = 0
    for line in kept:
        assert line in new[position:], line
        position = new.index(line, position) + 1
    (diners,) = [line for line in new if line.startswith("- Call `change_diners`")]
    assert diners != changed[0]
    assert "the user's own lasting rules and allergies go to the memory tools" in diners


def test_main_prompt_names_the_count_fields():
    from minemydinner.agent.request import load_prompt

    # The count fields the tools return and take (dish counts plan) are named as they are.
    assert MAIN_PROMPT_VERSION == "main_v8"
    prompt = load_prompt("main")
    fields = [
        "`target`", "`present`", "`count_gaps`", "`count_surplus`", "`user_removes`",
        "`past_target`", "`breaks_split`", "`defaults_moved`", "`unchanged`", "Counts:",
    ]
    assert [field for field in fields if field not in prompt] == []


def test_main_v5_keeps_main_v4_planning_and_memory_lines():
    from minemydinner.agent.request import PROMPT_DIR

    # The first-plan ("Planning") and "Memory" sections change only where a tool changed: these
    # main_v4 lines, by their start. Every other line of the two is in main_v5 as it was, in
    # order.
    changed = (
        "Memory is the user's own lasting taste",  # the ratings in the context block
        "- The user's own lasting rules and allergies",  # `self_rules` takes only diet words
        "- A rule or an allergy goes before planning",  # no `confirm_conflicts`
        "- After `save_rule` or `offer_allergy`",  # "After a change"
    )

    def lines(version: str) -> list[str]:
        data = (PROMPT_DIR / f"{version}.md").read_bytes().replace(b"\r\n", b"\n")
        return data.decode("utf-8").split("\n")

    def section(all_lines: list[str], heading: str) -> list[str]:
        start = all_lines.index(heading) + 1
        end = next(i for i in range(start, len(all_lines)) if all_lines[i].startswith("# "))
        return all_lines[start:end]

    for heading in ("# Planning", "# Memory"):
        old, new = section(lines("main_v4"), heading), section(lines("main_v5"), heading)
        position = 0
        for line in old:
            if line.startswith(changed):
                continue
            assert line in new[position:], line
            position = new.index(line, position) + 1


def test_main_v5_drops_removed_tools():
    from minemydinner.agent.request import PROMPT_DIR

    prompt = (PROMPT_DIR / "main_v5.md").read_text(encoding="utf-8")
    gone = ["confirm_conflicts", "any_mix", "Search with `search_recipes` and add fitting dishes"]
    assert [text for text in gone if text in prompt] == []
    named = ["`candidates`", "`offer_action`", "`confirm: true`"]
    assert [text for text in named if text not in prompt] == []


def test_open_tool_calls_get_an_answer_in_the_request():
    """A question left pending when the user sent a new message leaves its tool call (and any
    sibling) without a result; the request answers each right after its message."""
    asked = AIMessage(
        "", tool_calls=[call("make_plan", PLAN_ARGS, "a"), call("search_recipes", {}, "b")]
    )
    done = AIMessage("", tool_calls=[call("search_recipes", {}, "c")])
    result = ToolMessage("[]", tool_call_id="c", name="search_recipes")
    messages = [
        HumanMessage("dinner"),
        asked,
        HumanMessage("never mind"),
        done,
        result,
    ]
    repaired = turn.answer_open_tool_calls(messages)
    assert repaired[:2] == messages[:2]
    filled = repaired[2:4]
    assert [(m.tool_call_id, m.name) for m in filled] == [
        ("a", "make_plan"),
        ("b", "search_recipes"),
    ]
    assert all(m.content == turn.NOT_RUN_NEW_MESSAGE for m in filled)
    assert repaired[4:] == messages[2:]
    # A history with every call answered is sent as it is.
    assert turn.answer_open_tool_calls(messages[3:]) == messages[3:]


def test_new_message_while_diner_card_pending(env, session, veg):
    request = {"headcount": 2, "others_mentioned": True, "dishes": 1}
    out = say(
        env,
        "me and Alex",
        [make_plan_call({"brief": "Dinner with Alex.", "request": request})],
    )
    assert out["__interrupt__"]
    asked = turn_run(env.session)
    env.model.sent.clear()
    out = say(env, "never mind, thanks", [AIMessage("OK.")])
    assert final(out).content == "OK."
    (sent,) = env.model.sent
    called = {c["id"] for m in sent if isinstance(m, AIMessage) for c in m.tool_calls}
    answered = {m.tool_call_id for m in sent if isinstance(m, ToolMessage)}
    assert called and called == answered
    # The stored history is not changed; the open turn's record is closed as failed.
    assert not [m for m in out["messages"] if isinstance(m, ToolMessage)]
    env.session.expire_all()
    assert asked.final_passed is False
    assert turn_run(env.session).final_passed is True


def test_a_change_turn_record_holds_the_tool_trace(env, session, veg, meat):
    """Spec "Records": a change turn's record keeps the call the model made, the result it
    saw on its next call, and the changed plan."""
    say(env, "one dish for me", [make_plan_call(), final_proposal([veg.id]), AIMessage("Here.")])
    swap = calls(call("change_plan", {"replace": [{"out": veg.id, "in": meat.id}]}))
    say(env, "swap the cabbage for the stew", [swap, AIMessage("Swapped.")])
    record = turn_run(session)
    model_calls = [e for e in record.events if e["kind"] == "model_call"]
    assert model_calls[0]["step"] == "main"
    assert [c["name"] for c in model_calls[0]["response"]["tool_calls"]] == ["change_plan"]
    later = model_calls[1:]
    results = [
        m for event in later for m in event["messages"]
        if m["type"] == "tool" and m["name"] == "change_plan"
    ]
    assert results and results[-1]["status"] == "success"
    assert json.loads(results[-1]["content"])["status"] == "changed"
    assert [r["id"] for r in record.final_plan["recipes"]] == [meat.id]


def test_main_prompt_override(monkeypatch):
    import importlib

    import minemydinner.agent.request as request_module

    # A reload makes new classes in the module (ParsedRequest and others) that modules which
    # imported the old ones by name would not match, so the module's own objects are put back
    # afterwards rather than made again by a second reload.
    saved = dict(request_module.__dict__)
    try:
        monkeypatch.setenv("MMD_MAIN_PROMPT_VERSION", "main_v5")
        assert importlib.reload(request_module).MAIN_PROMPT_VERSION == "main_v5"
        monkeypatch.setenv("MMD_MAIN_PROMPT_VERSION", "main_v4")
        assert importlib.reload(request_module).MAIN_PROMPT_VERSION == "main_v4"
        monkeypatch.setenv("MMD_MAIN_PROMPT_VERSION", "main_v999")
        with pytest.raises(ValueError, match="main_v999"):
            importlib.reload(request_module)
    finally:
        request_module.__dict__.clear()
        request_module.__dict__.update(saved)
    assert request_module.MAIN_PROMPT_VERSION == "main_v8"
    assert request_module.ParsedRequest is saved["ParsedRequest"]
