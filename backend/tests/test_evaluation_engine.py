"""The planning evaluation on either chat engine (`--engine`): the main agent runs a scenario
and is judged by the same checks, `both` writes one summary per engine and the transcripts,
and the runner answers the agent's conflict question from the scenario.

No test here calls a real model. The end-to-end tests commit to the test database, so they
clean up after themselves and skip when the test database is not empty.
"""

import json
from decimal import Decimal
from types import SimpleNamespace

import yaml
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

import minemydinner.evaluation.planning as module
from minemydinner.agent.request import MAIN_PROMPT_VERSION
from minemydinner.evaluation.planning import (
    AGENT_EVAL_TASK,
    RunOutcome,
    _drive,
    build_summary,
    evaluate,
    main,
    write_run,
)
from minemydinner.llm.client import LLMClient
from minemydinner.llm.config import load_llm_config
from minemydinner.llm.registry import register_provider
from minemydinner.settings import Settings
from tests.agentfakes import ScriptedChatModel
from tests.fakes import write_config
from tests.recipefakes import seeded  # noqa: F401
from tests.test_planning_eval import (  # noqa: F401
    LIBRARY,
    TEST_URL,
    TitleModel,
    _assert_clean,
    _info,
    _scenario,
    eval_db,
)

AGENT_REPLY = "今晚吃清炒小白菜。"
PLAN_ARGS = {"brief": "One dish for one.", "request": {"dishes": 1, "soups": 0}}


class AgentModel(ScriptedChatModel):
    """The main agent's model: calls `make_plan` for a new message, then replies once the
    plan's result is back."""

    def __init__(self) -> None:
        super().__init__(replies=[AIMessage("")])

    def invoke(self, messages, config=None, **kwargs):
        if isinstance(messages[-1], ToolMessage):
            self.replies = [AIMessage(AGENT_REPLY)]
        else:
            call = {"name": "make_plan", "args": PLAN_ARGS, "id": "x"}
            self.replies = [AIMessage("", tool_calls=[call])]
        return super().invoke(messages, config, **kwargs)


def _client(tmp_path, factory, planner, agent) -> LLMClient:
    """planning_eval runs on `planner` (deepseek), chat_agent_eval on `agent` (openai)."""
    register_provider("engine_planner", lambda m, timeout: planner)
    register_provider("engine_agent", lambda m, timeout: agent)
    path = write_config(
        tmp_path / "models.yaml",
        providers={"deepseek": "engine_planner", "openai": "engine_agent"},
    )
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    tasks = document["tasks"]
    tasks["planning_eval"] = {"primary": "deepseek", "essential": False, "timeout_seconds": 30}
    tasks[AGENT_EVAL_TASK] = {"primary": "openai", "essential": False, "timeout_seconds": 30}
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return LLMClient(load_llm_config(path), factory, Decimal("20"))


def _run(tmp_path, factory, scenarios, engine):
    client = _client(tmp_path, factory, TitleModel(factory, "清炒小白菜"), AgentModel())
    return evaluate(factory, client, LIBRARY, scenarios, InMemorySaver(), engine=engine)


def test_engine_agent_runs_scenario_and_scores(tmp_path, eval_db):  # noqa: F811
    checked = {
        "expect_titles_exact": ["清炒小白菜"],
        "expect_locale_reply": "zh",
    }
    scenarios = [
        _scenario("fits", max_model_calls=3, **checked),
        # The calls cap counts the main agent's calls with the planner's.
        _scenario("capped", max_model_calls=2, **checked),
    ]
    fits, capped = _run(tmp_path, eval_db, scenarios, "agent")
    assert fits.engine == "agent"
    assert (fits.first_passed, fits.final_passed) == (True, True)
    assert fits.titles == ["清炒小白菜"]
    # make_plan and the reply (main agent), and the planner's one call.
    assert (fits.main_calls, fits.planner_calls, fits.model_calls) == (2, 1, 3)
    assert fits.as_expected, fits.failures
    assert not capped.as_expected
    assert len(capped.failures) == 1 and "model calls" in capped.failures[0]
    # The judged run is the planner's, not the agent's turn record.
    assert fits.planning_run_id is not None
    assert fits.record["planning_run"]["prompt_version"] != MAIN_PROMPT_VERSION
    [turn] = fits.transcript
    assert turn["user"] == "今晚一个人吃，一个菜。"
    assert turn["assistant"] == [AGENT_REPLY]
    assert turn["titles"] == ["清炒小白菜"]
    _assert_clean(eval_db)


def test_engine_both_writes_two_summaries_and_transcripts(tmp_path, eval_db):  # noqa: F811
    outcomes = _run(tmp_path, eval_db, [_scenario("one")], "both")
    assert [(o.scenario, o.engine) for o in outcomes] == [("one", "workflow"), ("one", "agent")]
    workflow, agent = outcomes
    assert (workflow.main_calls, workflow.planner_calls) == (0, 3)
    assert (agent.main_calls, agent.planner_calls) == (2, 1)
    summary = build_summary("RID", _info(tmp_path), outcomes, 0, engine="both")
    folder = write_run(tmp_path / "runs", "RID", summary, outcomes)
    data = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    assert data["engine"] == "both"
    assert set(data["engines"]) == {"workflow", "agent"}
    for name in ("workflow", "agent"):
        part = data["engines"][name]
        assert [s["name"] for s in part["scenarios"]] == ["one"]
        assert {s["engine"] for s in part["scenarios"]} == {name}
        assert part["metrics"]["groups"]["all"]["scenarios"] == 1
        assert "transcript" not in part["scenarios"][0]
    calls = data["engines"]["agent"]["metrics"]["groups"]["all"]["calls"]
    assert (calls["main_calls"], calls["planner_calls"], calls["model_calls"]) == (2, 1, 3)
    assert AGENT_REPLY not in (folder / "summary.json").read_text(encoding="utf-8")
    transcripts = (folder / "transcripts.md").read_text(encoding="utf-8")
    # One heading for the scenario, the two engines side by side under it.
    assert transcripts.count("## one") == 1
    assert "| workflow | agent |" in transcripts
    assert "User: 今晚一个人吃，一个菜。" in transcripts
    assert f"Assistant: {AGENT_REPLY}" in transcripts
    workflow_reply = workflow.transcript[0]["assistant"][0]
    assert f"Assistant: {workflow_reply}" in transcripts
    assert transcripts.count("Card: 清炒小白菜") == 2
    _assert_clean(eval_db)


class StubGraph:
    """Asks one question on the first message and ends once it is answered."""

    def __init__(self, value: dict) -> None:
        self.value = value
        self.inputs: list = []

    def invoke(self, value, config):
        self.inputs.append(value)

    def get_state(self, config):
        asked = len(self.inputs) == 1
        interrupts = [SimpleNamespace(id="i-1", value=self.value)] if asked else []
        return SimpleNamespace(values={"messages": []}, interrupts=interrupts)


def test_drive_answers_confirm_conflicts_from_scenario():
    conflicts = [{"recipe_id": 7, "diner": "diner:2", "rule": "allergy", "detail": "crab"}]
    value = {"kind": "confirm_conflicts", "conflicts": conflicts, "titles": {"7": "蟹"}}
    for scenario, expected in (
        (_scenario(confirm_conflicts=True), {"confirm": conflicts}),
        (_scenario(), None),
    ):
        graph = StubGraph(value)
        note = _drive(graph, None, {}, scenario, "加个螃蟹", [], [])
        assert note == ""
        resume = graph.inputs[-1]
        assert isinstance(resume, Command)
        # By interrupt id: LangGraph ignores a bare resume of None.
        assert resume.resume == {"i-1": expected}


def test_main_passes_the_engine_and_pins_the_agent_model(tmp_path, monkeypatch):
    """Drives main with fakes only: --engine reaches the run, --agent-model pins the agent's
    task, and summary.json names the engine."""
    import contextlib

    settings = Settings(_env_file=None, database_url=TEST_URL, test_database_url=TEST_URL)
    scenarios = tmp_path / "scenarios_demo.yaml"
    library = tmp_path / "library.yaml"
    scenarios.write_text("scenarios: []", encoding="utf-8")
    library.write_text("dishes: []", encoding="utf-8")
    seen = {}

    def fake_evaluate(factory, client, library_, scenarios_, saver, on_outcome, **kwargs):
        seen["engine"] = kwargs["engine"]
        seen["task"] = client.config.tasks[AGENT_EVAL_TASK]
        outcome = RunOutcome("a", True, True, 0, Decimal("0"), 0, 1, engine="agent")
        on_outcome(outcome)
        return [outcome]

    monkeypatch.setattr(module, "get_settings", lambda: settings)
    monkeypatch.setattr(module, "ensure_clean_tree", lambda: None)
    monkeypatch.setattr(module, "git_output", lambda *a: "abc\n")
    monkeypatch.setattr(module, "read_library", lambda path: [])
    monkeypatch.setattr(module, "load_scenarios", lambda path: [_scenario()])
    monkeypatch.setattr(
        module, "create_engine", lambda url: type("E", (), {"dispose": lambda s: None})()
    )
    monkeypatch.setattr(module, "sessionmaker", lambda **kw: None)
    monkeypatch.setattr(module, "open_checkpointer", lambda url: contextlib.nullcontext(None))
    monkeypatch.setattr(module, "evaluate", fake_evaluate)
    code = main([
        "--scenarios", str(scenarios), "--library", str(library),
        "--results-dir", str(tmp_path / "runs"), "--engine", "agent",
        "--agent-model", "gpt-6-luna",
    ])
    assert code == 0
    assert seen["engine"] == "agent"
    assert seen["task"].candidates == ["gpt-6-luna"]
    [folder] = (tmp_path / "runs").iterdir()
    summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    assert summary["engine"] == "agent"
    assert summary["conditions"]["agent"]["model"] == "gpt-6-luna"


# ---- plan 2b Task 9: the user's own rules ----


def _peanut_state(session):
    """A thread state whose current plan is one peanut dish, for the user alone."""
    from minemydinner.planning.validate import PlanSpec
    from tests.planningfakes import L, make_recipe, self_diner

    me = self_diner(session)
    dish = make_recipe(session, "油炸花生", "vegetable dish", [L("花生", "main")], servings=2)
    spec = PlanSpec(mode="shopping", dishes=1, soups=0)
    return {
        "constraints": {"diner_ids": [me.id], "unconfirmed_diners": 0},
        "current_plan": {
            "recipes": [{"id": dish.id, "title": dish.title, "dish_type": dish.dish_type}],
            "spec": spec.model_dump(mode="json"),
        },
    }


def test_agent_grading_counts_an_offered_allergy(session, seeded):  # noqa: F811
    """The graders open the thread's offered scope: a plan with a peanut dish while a peanut
    allergy waits for the user's answer is a must failure on the agent, and not on the
    workflow (no scope)."""
    from minemydinner.evaluation.planning import final_rule_breaks
    from minemydinner.evaluation.revise_eval import TurnFacts, must_failures
    from tests.test_main_context import _offer

    state = _peanut_state(session)
    _offer(session, "thread-1", "peanut")
    assert final_rule_breaks(session, state) == ()
    assert final_rule_breaks(session, state, "thread-2") == ()
    breaks = final_rule_breaks(session, state, "thread-1")
    assert breaks == ("油炸花生",)
    scenario = _scenario(follow_up="x")
    on_agent = must_failures(scenario, TurnFacts(agent=True, final_rule_breaks=breaks))
    assert any("break a rule of the confirmed set" in f for f in on_agent), on_agent
    # The workflow turn without a follow-up card is not graded this way.
    assert not must_failures(scenario, TurnFacts(final_rule_breaks=breaks))


class PreferenceModel(ScriptedChatModel):
    """The main agent's model: saves one taste preference, then replies."""

    def __init__(self) -> None:
        super().__init__(replies=[AIMessage("")])

    def invoke(self, messages, config=None, **kwargs):
        if isinstance(messages[-1], ToolMessage):
            self.replies = [AIMessage("好的，记下了。")]
        else:
            args = {"text": "likes light food", "action": "add"}
            call = {"name": "save_preference", "args": args, "id": "p1"}
            self.replies = [AIMessage("", tool_calls=[call])]
        return super().invoke(messages, config, **kwargs)


def test_expect_no_memory_checked_on_agent(tmp_path, eval_db):  # noqa: F811
    """A scripted agent that writes a line fails `expect_no_memory`; one that writes none
    passes it; the workflow engine ignores the field."""
    checked = {"expect_plan": False, "expect_no_memory": True}
    client = _client(tmp_path, eval_db, TitleModel(eval_db, "清炒小白菜"), PreferenceModel())
    [wrote] = evaluate(
        eval_db, client, LIBRARY, [_scenario("wrote", **checked)], InMemorySaver(),
        engine="agent",
    )
    assert any("memory written" in f for f in wrote.failures), wrote.failures
    assert not wrote.as_expected
    client = _client(tmp_path, eval_db, TitleModel(eval_db, "清炒小白菜"), AgentModel())
    [quiet] = evaluate(
        eval_db, client, LIBRARY, [_scenario("quiet", expect_no_memory=True)], InMemorySaver(),
        engine="agent",
    )
    assert quiet.as_expected, quiet.failures
    [workflow] = evaluate(
        eval_db, client, LIBRARY, [_scenario("flow", expect_no_memory=True)], InMemorySaver(),
    )
    assert workflow.as_expected, workflow.failures
    _assert_clean(eval_db)


def test_agent_grading_exempts_only_open_conflict_dishes(session, seeded):  # noqa: F811
    """A locked dish kept as an open conflict (shown on the card, the agent asks) is no
    final-rule failure on the agent; an unlocked breaker, and a locked breaker the card does
    not show as an open conflict, still are; the workflow grading is unchanged."""
    from minemydinner.evaluation.planning import final_rule_breaks
    from tests.test_main_context import _offer

    state = _peanut_state(session)
    _offer(session, "thread-1", "peanut")
    plan = state["current_plan"]
    dish_id = plan["recipes"][0]["id"]
    # (b) an unlocked breaker is a failure, even when the card marks it as an open conflict.
    assert final_rule_breaks(session, state, "thread-1") == ("油炸花生",)
    plan["edit"] = {"conflicts": [{"recipe_id": dish_id}], "overrides": []}
    assert final_rule_breaks(session, state, "thread-1") == ("油炸花生",)
    # (a) locked and an open conflict: exempt.
    plan["locked"] = [dish_id]
    plan["edit"] = {"conflicts": [{"recipe_id": dish_id}], "overrides": []}
    assert final_rule_breaks(session, state, "thread-1") == ()
    # Locked alone, with no open conflict on the card: still a failure.
    plan["edit"] = {"conflicts": [], "overrides": []}
    assert final_rule_breaks(session, state, "thread-1") == ("油炸花生",)
    # (c) the workflow (no thread) never exempts: its rules are the confirmed set's.
    from tests.planningfakes import rule

    rule(session, state["constraints"]["diner_ids"][0], "allergy", allergen="peanut")
    plan["edit"] = {"conflicts": [{"recipe_id": dish_id}], "overrides": []}
    assert final_rule_breaks(session, state) == ("油炸花生",)
