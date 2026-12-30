"""Memory and date set-up for planning scenarios (the main agent memory-in-planning plan,
Task 4): the four scenario keys, the reset between scenarios, the title check, the date
patch, and the change-only scenario judged from the card. Also the favourites keys (the
favourites-in-planning plan, Task 7): saved_plans, expect_favourites,
expect_favourites_left_out, and the development set's load. Scripted models only."""

from collections import Counter
from datetime import date

import pytest
from langgraph.store.memory import InMemoryStore
from sqlalchemy import func, select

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
    from minemydinner.agent.request import AGENT_PLANNER_PROMPT_VERSION, PROMPT_DIR
    from minemydinner.prompt_hash import prompt_sha256

    class Config:
        tasks: dict = {}

    class Client:
        config = Config()

    conditions = agent_conditions(Client())
    assert conditions["planner_prompt_version"] == AGENT_PLANNER_PROMPT_VERSION == "planner_v7"
    assert conditions["planner_prompt_sha256"] == prompt_sha256(PROMPT_DIR / "planner_v7.md")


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


# ---- the favourites keys (the favourites-in-planning plan, Task 7) ----

FAVOURITE_KEYS = (
    "    saved_plans:\n"
    "      - {days_ago: 3, titles: [A, B]}\n"
    "      - {days_ago: 10, titles: [A]}\n"
    "    expect_favourites: often\n"
    "    expect_favourites_left_out:\n"
    "      - {title: B, reason: time_limit}\n"
)


def _scenario_file(tmp_path, extra: str):
    path = tmp_path / "s.yaml"
    path.write_text(
        "scenarios:\n"
        "  - name: m\n    request: r\n    locale: zh\n    inventory: {}\n    cookware: []\n"
        + extra,
        encoding="utf-8",
    )
    return path


def test_scenario_favourite_keys_load(tmp_path):
    (scenario,) = load_scenarios(_scenario_file(tmp_path, FAVOURITE_KEYS), library_titles=["A", "B"])
    assert scenario.saved_plans == [
        {"days_ago": 3, "titles": ["A", "B"]}, {"days_ago": 10, "titles": ["A"]},
    ]
    assert scenario.expect_favourites == "often"
    assert scenario.expect_favourites_left_out == [{"title": "B", "reason": "time_limit"}]
    plain = Scenario(**BASE)
    assert (plain.saved_plans, plain.expect_favourites, plain.expect_favourites_left_out) == (
        [], None, [],
    )
    for value in ("liked", "both", "none"):
        (s,) = load_scenarios(_scenario_file(tmp_path, f"    expect_favourites: {value}\n"))
        assert s.expect_favourites == value


def test_scenario_request_kept_accepts_favourites(tmp_path):
    (scenario,) = load_scenarios(
        _scenario_file(tmp_path, "    follow_up: 再来一次\n    expect_request_kept: [favourites]\n")
    )
    assert scenario.expect_request_kept == ["favourites"]


@pytest.mark.parametrize(
    "extra, message",
    [
        ("    expect_favourites: loved\n", "expect_favourites"),
        ("    expect_favourites: true\n", "expect_favourites"),
        ("    expect_favourites_left_out: [{title: A, reason: tasty}]\n", "reason"),
        ("    expect_favourites_left_out: [{title: A}]\n", "expect_favourites_left_out"),
        ("    expect_favourites_left_out: [A]\n", "expect_favourites_left_out"),
        ("    saved_plans: [{titles: [A]}]\n", "saved_plans"),
        ("    saved_plans: [{days_ago: -1, titles: [A]}]\n", "saved_plans"),
        ("    saved_plans: [{days_ago: 2, titles: []}]\n", "saved_plans"),
        ("    saved_plans: [{days_ago: 2, titles: [A], extra: 1}]\n", "saved_plans"),
        # Judged once over the whole scenario, so an expect_any_of entry may not hold them.
        ("    expect_any_of: [{expect_favourites: liked}]\n", "expect_favourites"),
        ("    expect_any_of: [{expect_favourites_left_out: []}]\n", "expect_favourites_left_out"),
    ],
)
def test_scenario_favourite_keys_refuse_bad_values(tmp_path, extra, message):
    with pytest.raises(ValueError, match=message):
        load_scenarios(_scenario_file(tmp_path, extra))


def test_check_titles_covers_saved_plans_and_left_out():
    ok = Scenario(
        **BASE,
        saved_plans=[{"days_ago": 1, "titles": ["A"]}],
        expect_favourites_left_out=[{"title": "A", "reason": "rule"}],
    )
    check_titles([ok], ["A"])
    with pytest.raises(ValueError, match="saved_plans: B"):
        check_titles([Scenario(**BASE, saved_plans=[{"days_ago": 1, "titles": ["A", "B"]}])], ["A"])
    with pytest.raises(ValueError, match="C"):
        check_titles(
            [Scenario(**BASE, expect_favourites_left_out=[{"title": "C", "reason": "rule"}])],
            ["A"],
        )


def test_reset_scenario_state_seeds_and_clears_saved_plans(session, seeded):  # noqa: F811
    from datetime import UTC, datetime, timedelta

    from minemydinner.models import MealPlan, MealPlanItem

    cabbage = make_recipe(session, "清炒白菜", "vegetable dish", [L("小白菜")])
    eggs = make_recipe(session, "番茄炒蛋", "vegetable dish", [L("番茄")])
    first = Scenario(
        **BASE,
        saved_plans=[
            {"days_ago": 5, "titles": ["清炒白菜", "番茄炒蛋"]},
            {"days_ago": 40, "titles": ["清炒白菜"]},
        ],
    )
    reset_scenario_state(session, first)
    plans = session.scalars(select(MealPlan).order_by(MealPlan.id)).all()
    assert len(plans) == 2
    now = datetime.now(UTC)
    for plan, days in zip(plans, (5, 40)):
        assert abs(plan.confirmed_at - (now - timedelta(days=days))) < timedelta(minutes=1)
    items = [
        session.scalars(
            select(MealPlanItem.recipe_id).where(MealPlanItem.plan_id == plan.id)
            .order_by(MealPlanItem.id)
        ).all()
        for plan in plans
    ]
    assert items == [[cabbage.id, eggs.id], [cabbage.id]]
    titles = session.scalars(select(MealPlanItem.recipe_title).order_by(MealPlanItem.id)).all()
    assert titles == ["清炒白菜", "番茄炒蛋", "清炒白菜"]
    reset_scenario_state(session, Scenario(**{**BASE, "name": "n"}))
    assert session.scalars(select(MealPlan)).all() == []
    assert session.scalars(select(MealPlanItem)).all() == []


def test_seeded_saved_plans_count_as_often(session, seeded):  # noqa: F811
    """The seeded plans are what the favourites read: two plans in the window make a dish
    cooked often, one does not."""
    from minemydinner.planning.favourites import find_favourites

    make_recipe(session, "清炒白菜", "vegetable dish", [L("小白菜")])
    make_recipe(session, "番茄炒蛋", "vegetable dish", [L("番茄")])
    scenario = Scenario(
        **BASE,
        saved_plans=[
            {"days_ago": 5, "titles": ["清炒白菜", "番茄炒蛋"]},
            {"days_ago": 40, "titles": ["清炒白菜"]},
        ],
    )
    reset_scenario_state(session, scenario)
    assert [f.title for f in find_favourites(session, "often", None)] == ["清炒白菜"]


FAVOURITES_EVENT = {
    "kind": "favourites",
    "value": "liked",
    "added": ["A"],
    "left_out": [{"title": "B", "reason": "time_limit"}, {"title": "C", "reason": "rule"}],
}


@pytest.mark.parametrize(
    "expected, request_, ok",
    [
        ("liked", {"favourites": "liked"}, True),
        ("liked", {"favourites": "often"}, False),
        ("liked", {}, False),
        ("both", {"favourites": "both"}, True),
        ("none", {}, True),
        ("none", {"favourites": None}, True),
        ("none", {"favourites": "liked"}, False),
        (None, {"favourites": "liked"}, True),
    ],
)
def test_expect_favourites_judges_the_run_request(expected, request_, ok):
    from minemydinner.evaluation.planning import favourites_failures

    scenario = Scenario(**BASE, expect_favourites=expected)
    failures = favourites_failures(scenario, request_, [])
    assert (failures == []) is ok, failures
    if not ok:
        assert "favourites" in failures[0]


def test_expect_favourites_left_out_judges_the_event():
    from minemydinner.evaluation.planning import favourites_failures

    request_ = {"favourites": "liked"}
    met = Scenario(**BASE, expect_favourites_left_out=[{"title": "B", "reason": "time_limit"}])
    assert favourites_failures(met, request_, [{"kind": "other"}, FAVOURITES_EVENT]) == []
    wrong_reason = Scenario(**BASE, expect_favourites_left_out=[{"title": "B", "reason": "rule"}])
    (failure,) = favourites_failures(wrong_reason, request_, [FAVOURITES_EVENT])
    assert "B" in failure and "rule" in failure
    absent = Scenario(**BASE, expect_favourites_left_out=[{"title": "A", "reason": "rule"}])
    assert favourites_failures(absent, request_, [FAVOURITES_EVENT])
    (failure,) = favourites_failures(met, request_, [{"kind": "other"}])
    assert "no favourites event" in failure


def test_judged_request_keeps_the_favourites_switch():
    """expect_request_kept reads the parsed request, which drops the switch; the judged
    request adds it back from the run request."""
    from minemydinner.evaluation.planning import judged_request
    from minemydinner.evaluation.revise_eval import follow_up_failures

    run_request = {"parsed": {"query": "鸡"}, "favourites": "liked"}
    assert judged_request(run_request) == {"query": "鸡", "favourites": "liked"}
    assert judged_request({"parsed": {"query": "鸡"}}) == {"query": "鸡"}
    assert judged_request({}) is None
    scenario = Scenario(**BASE, follow_up="再来", expect_request_kept=["favourites"])
    kept = TurnFacts(request=judged_request(run_request))
    assert follow_up_failures(scenario, kept) == []
    lost = TurnFacts(request=judged_request({"parsed": {"query": "鸡"}}))
    assert follow_up_failures(scenario, lost) == [
        "request fields empty on the judged turn: ['favourites']"
    ]


def test_favourites_scenarios_load(session):
    """scenarios_favourites.yaml loads against library_memory_planning.yaml with no model
    call: every named title (saved plans and left-out favourites included) is a library dish,
    its stock, cookware, rules, friends and saved plans set up, and the brief's cases are
    there."""
    from pathlib import Path

    from minemydinner.evaluation.planning import load_library, read_library
    from minemydinner.models import MealPlan
    from minemydinner.seed import seed_all

    eval_dir = Path(__file__).resolve().parents[1] / "eval_data" / "planning"
    library = read_library(eval_dir / "library_memory_planning.yaml")
    titles = {dish["title"] for dish in library}
    scenarios = load_scenarios(eval_dir / "scenarios_favourites.yaml", library_titles=titles)
    assert 9 <= len(scenarios) <= 13
    assert {s.role for s in scenarios} == {"development"}
    seed_all(session)
    session.flush()
    load_library(session, library)
    for scenario in scenarios:
        assert scenario.today == date(2026, 12, 30), scenario.name
        assert scenario.expect and scenario.max_model_calls, scenario.name
        assert scenario.expect_favourites is not None, scenario.name
        reset_scenario_state(session, scenario)
        assert session.scalar(select(func.count()).select_from(MealPlan)) == len(
            scenario.saved_plans
        ), scenario.name
    by_value = Counter(s.expect_favourites for s in scenarios)
    assert {"liked", "often", "both", "none"} <= set(by_value)
    reasons = {i["reason"] for s in scenarios for i in s.expect_favourites_left_out}
    assert {"time_limit", "not_in_stock", "rule"} <= reasons
    unset = {s.request for s in scenarios if s.expect_favourites == "none"}
    assert any(r.startswith("想吃点好吃的") for r in unset)
    assert any(r.startswith("随便做两个") for r in unset)
    kept = [s for s in scenarios if "favourites" in s.expect_request_kept]
    assert len(kept) >= 2 and any(s.friends for s in kept)
    chicken = next(s for s in scenarios if "我爱吃的、要有鸡肉" in s.request)
    assert chicken.expect_favourites == "liked" and "must_use" in chicken.expect_request_kept
    sichuan = next(s for s in scenarios if "做两个我爱吃的川菜" in s.request)
    assert {"清蒸鲈鱼", "番茄炒蛋"} <= set(sichuan.expect_titles_none)
    assert {"清蒸鲈鱼", "番茄炒蛋"} <= set(sichuan.ratings)
    often = next(s for s in scenarios if s.expect_favourites == "often")
    counts = Counter(t for plan in often.saved_plans if plan["days_ago"] < 90 for t in plan["titles"])
    often_dishes = {t for t, n in counts.items() if n >= 2}
    assert any(t not in often.ratings for t in often_dishes)
    assert any(often.ratings.get(t) == 2 for t in often_dishes)


def test_favourite_keys_ignored_on_the_workflow():
    """The workflow has no switch: the favourites keys are checked on the agent engine only,
    so a favourites scenario run on both engines is not failed on the workflow for them."""
    from minemydinner.evaluation.planning import favourites_failures

    scenario = Scenario(
        **BASE,
        expect_favourites="liked",
        expect_favourites_left_out=[{"title": "B", "reason": "rule"}],
    )
    assert favourites_failures(scenario, {}, [], agent=False) == []
    assert len(favourites_failures(scenario, {}, [], agent=True)) == 2
