"""Memory and date set-up for planning scenarios (the main agent memory-in-planning plan,
Task 4): the four scenario keys, the reset between scenarios, the title check, the date
patch, and the change-only scenario judged from the card. Scripted models only."""

from datetime import date

import pytest
from langgraph.store.memory import InMemoryStore
from sqlalchemy import select

from minemydinner.evaluation.planning import (
    Scenario,
    agent_conditions,
    check_titles,
    expectation_failures,
    load_scenarios,
    reset_scenario_memory,
    reset_scenario_state,
    scenario_date,
)
from minemydinner.memory.store import (
    list_notes,
    list_taste_preferences,
    planning_notes,
)
from minemydinner.models import Rating
from minemydinner.evaluation.revise_eval import TurnFacts
from tests.agentfakes import final_proposal
from tests.planningfakes import L, make_recipe
from tests.recipefakes import seeded  # noqa: F401
from tests.test_main_engine import env, make_plan_call, say, veg  # noqa: F401
from tests.test_planner_memory import planner_openings
from langchain_core.messages import AIMessage

BASE = {"name": "m", "request": "r", "locale": "zh", "inventory": {}, "cookware": []}

MEMORY = {
    "ratings": {"清炒白菜": 5},
    "notes": {
        "清炒白菜": [
            {"text": "newest, too salty", "complaint": True},
            {"text": "older page note"},
        ]
    },
    "preferences": ["喜欢清淡", "不爱香菜"],
    "today": date(2026, 12, 23),
}


def test_scenario_memory_keys_load(tmp_path):
    path = tmp_path / "s.yaml"
    path.write_text(
        "scenarios:\n"
        "  - name: m\n    request: r\n    locale: zh\n    inventory: {}\n    cookware: []\n"
        "    ratings: {A: 4}\n"
        "    notes:\n      A:\n        - {text: x, complaint: false}\n"
        "    preferences: [p]\n"
        "    today: 2026-12-23\n",
        encoding="utf-8",
    )
    (scenario,) = load_scenarios(path)
    assert scenario.ratings == {"A": 4}
    assert scenario.notes == {"A": [{"text": "x", "complaint": False}]}
    assert scenario.preferences == ["p"]
    assert scenario.today == date(2026, 12, 23)
    assert Scenario(**BASE).today is None


def test_reset_scenario_memory_seeds_and_clears(session, seeded):  # noqa: F811
    recipe = make_recipe(session, "清炒白菜", "vegetable dish", [L("小白菜")])
    store = InMemoryStore()
    first = Scenario(**BASE, **MEMORY)
    reset_scenario_state(session, first)
    reset_scenario_memory(store, session, first)
    assert session.scalar(select(Rating.score).where(Rating.recipe_id == recipe.id)) == 5
    assert [n.text for n in list_notes(store, recipe.id)] == ["newest, too salty", "older page note"]
    assert planning_notes(store, recipe.id) == [
        {"text": "newest, too salty", "complaint": True},
        {"text": "older page note"},
    ]
    notes = {n.text: n.source for n in list_notes(store, recipe.id)}
    assert notes == {"newest, too salty": "chat", "older page note": "page"}
    assert [p.text for p in list_taste_preferences(store)] == ["喜欢清淡", "不爱香菜"]
    second = Scenario(**{**BASE, "name": "n"})
    reset_scenario_state(session, second)
    reset_scenario_memory(store, session, second)
    assert session.scalars(select(Rating)).all() == []
    assert list_notes(store, recipe.id) == []
    assert list_taste_preferences(store) == []


def test_check_titles_covers_memory_keys():
    ok = Scenario(**BASE, ratings={"A": 3}, notes={"A": [{"text": "x"}]})
    check_titles([ok], ["A"])
    with pytest.raises(ValueError, match="B"):
        check_titles([Scenario(**BASE, ratings={"B": 3})], ["A"])
    with pytest.raises(ValueError, match="C"):
        check_titles([Scenario(**BASE, notes={"C": [{"text": "x"}]})], ["A"])


def test_scenario_today_reaches_the_opening(env, veg):  # noqa: F811
    args = {"brief": "One dish.", "request": {"dishes": 1, "soups": 0}}
    with scenario_date(date(2026, 12, 23)):
        say(env, "一个菜", [make_plan_call(args), final_proposal([veg.id]), AIMessage("ok")])
    (opening,) = planner_openings(env)
    assert "Today: 2026-12-23 (Wednesday)" in opening


def test_no_date_changes_nothing():
    from minemydinner.agent import planner_memory

    before = planner_memory.app_today
    with scenario_date(None):
        assert planner_memory.app_today is before


def test_agent_conditions_record_the_planner_prompt():
    import hashlib

    from minemydinner.agent.request import AGENT_PLANNER_PROMPT_VERSION, PROMPT_DIR

    class Config:
        tasks: dict = {}

    class Client:
        config = Config()

    conditions = agent_conditions(Client())
    assert conditions["planner_prompt_version"] == AGENT_PLANNER_PROMPT_VERSION == "planner_v6"
    raw = (PROMPT_DIR / "planner_v6.md").read_bytes()
    assert conditions["planner_prompt_sha256"] == hashlib.sha256(raw).hexdigest()


def test_change_only_scenario_judged_from_the_card():
    scenario = Scenario(
        **BASE,
        follow_up="不要A",
        expect_removed=["A"],
        expect_titles_none=["A"],
        expect_titles_include=["B"],
    )

    def card(*titles):
        return {"recipes": [{"id": i, "title": t, "dish_type": "vegetable dish"}
                            for i, t in enumerate(titles, start=1)]}

    before = {1: "A", 2: "B"}
    facts = TurnFacts(turn="none", route="revise", before=before, after={2: "B"})
    assert expectation_failures(scenario, card("B"), False, 2, facts, check_plan_flag=False) == []
    # The card still shows A: the removal key and the none key both fail.
    kept = TurnFacts(turn="none", route="revise", before=before, after=before)
    failures = expectation_failures(scenario, card("A", "B"), False, 2, kept, check_plan_flag=False)
    assert any("still in the plan" in f for f in failures)
    assert "titles that must not be shown: ['A']" in failures
    # B is gone from the card: the include key fails.
    gone = TurnFacts(turn="none", route="revise", before=before, after={})
    failures = expectation_failures(scenario, card(), False, 2, gone, check_plan_flag=False)
    assert "titles not shown: ['B']" in failures
    # The title keys read the shown card, not the state: the state's plan dropped A but the
    # card still shows it, and only the titles check fires.
    split = TurnFacts(turn="none", route="revise", before=before, after={2: "B"})
    failures = expectation_failures(scenario, card("A", "B"), False, 2, split, check_plan_flag=False)
    assert failures == ["titles that must not be shown: ['A']"]
