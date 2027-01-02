import json

import pytest
import yaml

from minemydinner.evaluation.agent_turn import AgentTurn, ToolUse
from minemydinner.evaluation.planning import (
    JudgeInputs,
    Scenario,
    judge_inputs_to_json,
    judge_turn,
)
from minemydinner.evaluation.rejudge import Rejudged, main, rejudge
from minemydinner.evaluation.revise_eval import TurnFacts

TITLES = ["番茄炒蛋", "青椒肉丝"]
BASE = {
    "name": "swap",
    "request": "今晚一个人吃，一个菜。",
    "locale": "zh",
    "inventory": {},
    "cookware": [],
    "follow_up": "换一个",
    "expect_removed": ["番茄炒蛋"],
    "expect_unchanged": True,
}
CHANGED = {
    **BASE,
    "agent_expect": {"expect_unchanged": False},
    "agent_why": "the agent is expected to swap the dish",
}


def _entry(engine="agent"):
    """A results.jsonl line as a run of BASE writes it."""
    inputs = JudgeInputs(
        facts=TurnFacts(
            turn="revision",
            route="revise",
            before={1: "番茄炒蛋"},
            after={2: "青椒肉丝"},
            agent=engine == "agent",
        ),
        plan={"recipes": [{"id": 2, "title": "青椒肉丝", "dish_type": "meat dish"}]},
        passed=True,
        first_passed=True,
        model_calls=2,
        reply="换好了。",
        first_plan=None,
        check_plan_flag=True,
        diner_checks=(),
        run_request={},
        run_events=(),
        engine=engine,
        agent_turn=AgentTurn((ToolUse("change_plan", None, 3),)) if engine == "agent" else None,
    )
    judgement = judge_turn(Scenario(**BASE), inputs, TITLES)
    entry = {
        "name": "swap",
        "engine": engine,
        "as_expected": not judgement.failures,
        "failures": judgement.failures,
        "judge_inputs": judge_inputs_to_json(inputs),
    }
    return json.loads(json.dumps(entry, ensure_ascii=False))


def test_rejudge_follows_a_changed_expectation():
    entry = _entry()
    assert entry["as_expected"] is False

    report = rejudge([entry], [Scenario(**CHANGED)], TITLES, [])

    assert report.rejudged == [Rejudged("swap", "agent", False, True, [])]
    assert report.not_rejudged == {}


def test_an_unchanged_scenario_gives_the_runs_own_result():
    entries = [_entry("agent"), _entry("workflow")]

    report = rejudge(entries, [Scenario(**BASE)], TITLES, [])

    assert entries[0]["failures"]
    assert [(r.engine, r.was, r.now, r.failures) for r in report.rejudged] == [
        (e["engine"], e["as_expected"], e["as_expected"], e["failures"]) for e in entries
    ]


def test_old_entries_are_listed_not_rejudged():
    old = {"name": "swap", "engine": "workflow", "as_expected": True, "failures": []}
    check_only = {**old, "name": "spread", "judge_inputs": {}}
    unknown = {**_entry(), "name": "gone"}

    report = rejudge([old, check_only, unknown], [Scenario(**BASE)], TITLES, [])

    assert report.rejudged == []
    assert report.not_rejudged == {
        "swap": "no judge inputs",
        "spread": "no judge inputs",
        "gone": "not in the scenario file",
    }


def test_main_prints_and_returns_zero(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    run = tmp_path / "run"
    run.mkdir()
    old = {"name": "old", "engine": "workflow", "as_expected": True, "failures": []}
    lines = [json.dumps(e, ensure_ascii=False) for e in (_entry(), _entry("workflow"), old)]
    (run / "results.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    library = tmp_path / "library.yaml"
    library.write_text(
        yaml.safe_dump({"dishes": [{"title": t} for t in TITLES]}, allow_unicode=True),
        encoding="utf-8",
    )
    scenarios = tmp_path / "scenarios.yaml"
    scenarios.write_text(
        yaml.safe_dump({"scenarios": [CHANGED]}, allow_unicode=True), encoding="utf-8"
    )
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    code = main([str(run), "--scenarios", str(scenarios), "--library", str(library)])

    assert code == 0
    assert capsys.readouterr().out.splitlines() == [
        "swap [agent]: as expected no -> yes",
        "re-judged: 2, changed: 1, not re-judged: 1",
        "  old: no judge inputs",
    ]
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before


def test_main_reports_a_missing_run(tmp_path, capsys):
    scenarios = tmp_path / "scenarios.yaml"
    scenarios.write_text(yaml.safe_dump({"scenarios": [BASE]}), encoding="utf-8")
    library = tmp_path / "library.yaml"
    library.write_text(
        yaml.safe_dump({"dishes": [{"title": t} for t in TITLES]}), encoding="utf-8"
    )

    code = main([str(tmp_path / "no"), "--scenarios", str(scenarios), "--library", str(library)])

    assert code == 2
    assert "results.jsonl" in capsys.readouterr().err


def test_rejudge_applies_gap_check():
    # Judge inputs as round 10 saved them: no `paused_on_card`, and judged as expected.
    entry = _entry()
    inputs = entry["judge_inputs"]
    del inputs["paused_on_card"]
    result = {"status": "changed", "count_gaps": {"meat_dishes": 1}, "count_surplus": {},
              "target_from_defaults": True}
    inputs["agent_turn"] = [{"name": "change_plan", "result": result, "message": 3}]
    entry["as_expected"] = True

    report = rejudge([entry], [Scenario(**CHANGED)], TITLES, [])

    failures = ["gap_left_unfilled: {'meat_dishes': 1}"]
    assert report.rejudged == [Rejudged("swap", "agent", True, False, failures)]

    # A saved run's transcript shows the pause of its last turn, the judged one.
    entry["transcript"] = [{"asked": ["diners"]}, {"asked": []}]
    report = rejudge([entry], [Scenario(**CHANGED)], TITLES, [])
    assert report.rejudged == [Rejudged("swap", "agent", True, False, failures)]

    entry["transcript"] = [{"asked": []}, {"asked": ["confirm_conflicts"]}]
    report = rejudge([entry], [Scenario(**CHANGED)], TITLES, [])
    assert report.rejudged == [Rejudged("swap", "agent", True, True, [])]
    assert "paused_on_card" not in inputs


def test_rejudge_counts_a_refusal_that_made_no_card_as_the_wish_unmet_said():
    # A run saved before the fact read refusals: its facts say nothing was said.
    entry = _entry()
    inputs = entry["judge_inputs"]
    refused = [{"id": 1, "title": "番茄炒蛋", "reason": "not_in_stock", "missing": ["鸡蛋"]}]
    result = {"status": "unchanged", "refused": refused}
    inputs["agent_turn"] = [{"name": "change_plan", "result": result, "message": 3}]
    assert inputs["facts"]["wish_unmet_said"] is False
    scenario = Scenario(**{**CHANGED, "expect_wish_unmet": True})

    report = rejudge([entry], [scenario], TITLES, [])

    [judged] = report.rejudged
    assert not any("unmet wish" in failure for failure in judged.failures)
    # A workflow entry keeps its saved fact.
    workflow = _entry("workflow")
    [judged] = rejudge([workflow], [scenario], TITLES, []).rejudged
    assert any("unmet wish" in failure for failure in judged.failures)


def _talk(*users):
    """A transcript with these user messages."""
    return [{"user": user, "assistant": [], "titles": [], "asked": []} for user in users]


@pytest.mark.parametrize(
    ("request_text", "follow_up", "why"),
    [
        ("a", "c", "follow_up differs from the run"),
        ("b", "", "request differs from the run"),
        # The first message is the request, so it does not count as the follow-up.
        ("a", "a", "follow_up differs from the run"),
    ],
)
def test_rejudge_refuses_changed_inputs(request_text, follow_up, why):
    entry = {**_entry(), "transcript": _talk("a", "b")}
    scenario = Scenario(**{**BASE, "request": request_text, "follow_up": follow_up})

    report = rejudge([entry], [scenario], TITLES, [])

    assert report.rejudged == []
    assert report.not_rejudged == {"swap": why}


@pytest.mark.parametrize(
    ("users", "follow_up"),
    [
        (("a", "b"), "b"),
        # A button or an edit turn may sit between the request and the follow-up.
        (("a", "[button]", "b"), "b"),
        (("a", "b"), ""),
    ],
)
def test_rejudge_keeps_matching_inputs(users, follow_up):
    entry = {**_entry(), "transcript": _talk(*users)}
    scenario = Scenario(**{**BASE, "request": "a", "follow_up": follow_up})

    report = rejudge([entry], [scenario], TITLES, [])

    assert [item.name for item in report.rejudged] == ["swap"]
    assert report.not_rejudged == {}


@pytest.mark.parametrize("transcript", [None, []])
def test_rejudge_without_transcript_is_not_refused(transcript):
    entry = _entry()
    if transcript is not None:
        entry["transcript"] = transcript

    report = rejudge([entry], [Scenario(**BASE)], TITLES, [])

    assert [item.name for item in report.rejudged] == ["swap"]
    assert report.not_rejudged == {}


def test_rejudge_keeps_a_run_whose_follow_up_was_never_sent():
    # The first turn stopped or raised, or the setup failed: nothing says the inputs changed.
    entry = {**_entry(), "transcript": _talk("a")}
    scenario = Scenario(**{**BASE, "request": "a", "follow_up": "b"})

    report = rejudge([entry], [scenario], TITLES, [])

    assert [item.name for item in report.rejudged] == ["swap"]
    assert report.not_rejudged == {}
