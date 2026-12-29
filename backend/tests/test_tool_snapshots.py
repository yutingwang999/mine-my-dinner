"""The safety net: what models see stays byte for byte as today.

Spec snapshots (`snapshots/specs.json`) cover every model-facing tool spec and schema and the
pinned versions, checked in fresh processes in more than one import order. Result snapshots
(`snapshots/results/*.txt`) cover key tool results, the planner's openings and the main
agent's context block. Rewrite a snapshot only when a change to what models see was accepted
(see docs/local-development.md).
"""

import json
import subprocess
import sys
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest
from langchain_core.messages import AIMessage
from langgraph.store.memory import InMemoryStore
from sqlalchemy import delete

from minemydinner.agent import follow_up
from minemydinner.agent.main.context import context_block
from minemydinner.constants import DISH_TYPES
from minemydinner.dish_types import PLANNER_DISH_TYPES
from minemydinner.memory.store import PREFERENCES
from minemydinner.models import AppPreference, Rating
from minemydinner.planning import tools as planning_tools
from tests.agentfakes import final_proposal
from tests.planningfakes import L, make_recipe, rule, self_diner
from tests.recipefakes import seeded  # noqa: F401
from tests.snapshots import (
    SPECS_PATH,
    VERSIONS,
    assert_snapshot,
    current_versions,
    first_difference,
    read_text,
    stable,
)
from tests.test_dish_memory import _search
from tests.test_main_context import _dish, _spec, _target
from tests.test_main_engine import env, make_plan_call, say, veg  # noqa: F401
from tests.test_main_tools_read import invoke  # noqa: F401
from tests.test_planner_memory import _workflow_plan, planner_openings

BACKEND = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 24)

# ---- versions and specs ----


def test_versions_are_pinned():
    assert current_versions() == VERSIONS


def test_dish_type_literals_are_one():
    assert follow_up.DishType is planning_tools.SearchDishType
    assert set(PLANNER_DISH_TYPES) == set(DISH_TYPES) - {"other"}


@pytest.mark.parametrize(
    "first",
    [
        pytest.param("minemydinner.main", id="app_first"),
        pytest.param("minemydinner.agent.main.tools", id="main_tools_first"),
        pytest.param("minemydinner.evaluation.memory", id="memory_runner_first"),
    ],
)
def test_specs_in_fresh_process(first):
    code = (
        f"import {first}\n"
        "import sys\n"
        "from tests.snapshots import dump_specs\n"
        "sys.stdout.buffer.write(dump_specs().encode('utf-8'))\n"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, capture_output=True)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    actual = done.stdout.decode("utf-8")
    expected = read_text(SPECS_PATH)
    if actual != expected:
        pytest.fail(spec_difference(expected, actual))


def spec_difference(expected: str, actual: str) -> str:
    """Which surface (or version) differs, and its first differing line."""
    try:
        want, got = json.loads(expected), json.loads(actual)
    except json.JSONDecodeError as error:
        where = first_difference(expected, actual)
        return f"the subprocess output is not specs JSON ({error}): {where}"
    for section in ("specs", "versions"):
        names = list(dict.fromkeys([*want[section], *got[section]]))
        for name in names:
            left, right = want[section].get(name), got[section].get(name)
            if left != right:
                where = first_difference(
                    json.dumps(left, ensure_ascii=False, indent=2),
                    json.dumps(right, ensure_ascii=False, indent=2),
                )
                return f"{section}.{name} differs: {where}"
    return "specs.json differs in formatting: " + first_difference(expected, actual)


def test_stable_swaps_only_id_places():
    # A fresh database gives small ids: a count equal to an id stays as it is.
    text = '{"id": 1, "servings": 1}\n{"id":2,"rating":2}\n- 1 dish (soup)\nHeadcount: 1'
    assert stable(text, {1: "a", 2: "b"}) == (
        '{"id": <id:a>, "servings": 1}\n{"id":<id:b>,"rating":2}\n- <id:a> dish (soup)\n'
        "Headcount: 1"
    )
    assert stable('{"id": 12345}', {1234: "a", 12345: "b"}) == '{"id": <id:b>}'
    with pytest.raises(AssertionError, match="id 4321"):
        stable('{"other": 4321}', {4321: "a"})
    # A date that holds the id's digits is not a left-over id.
    assert stable('Today: 2026-12-24\n{"id": 2026}', {2026: "a"}) == (
        'Today: 2026-12-24\n{"id": <id:a>}'
    )


# ---- the Store every result snapshot reads ----

NOTE_COMPLAINT = "太咸了\n下次少放盐"
NOTE_PLAIN = "孩子们很喜欢"
PREFERENCE = "喜欢清淡"


def fill_store(store: InMemoryStore, recipe_id: int) -> InMemoryStore:
    """Two notes on the dish (the older one a complaint) and one taste preference, with fixed
    keys and created times."""
    namespace = ("recipe_notes", str(recipe_id))
    store.put(
        namespace,
        "note-complaint",
        {
            "text": NOTE_COMPLAINT,
            "created_at": "2026-12-20T10:00:00+00:00",
            "source": "chat",
            "write_id": None,
            "complaint": True,
        },
    )
    store.put(
        namespace,
        "note-plain",
        {
            "text": NOTE_PLAIN,
            "created_at": "2026-12-22T10:00:00+00:00",
            "source": "page",
            "write_id": None,
        },
    )
    store.put(
        PREFERENCES,
        "pref-light",
        {
            "text": PREFERENCE,
            "created_at": "2026-12-01T10:00:00+00:00",
            "confirmed_at": "2026-12-01T10:00:00+00:00",
            "status": "active",
            "replaced_by": None,
            "write_id": None,
        },
    )
    return store


def rate(session, recipe_id: int, score: int) -> None:
    session.add(Rating(recipe_id=recipe_id, score=score))
    session.flush()


# ---- result snapshots ----


def test_main_search_result_snapshot(session, seeded, invoke):  # noqa: F811
    me = self_diner(session)
    rule(session, me.id, "allergy", allergen="crustaceans")
    crab = make_recipe(session, "葱姜炒河蟹", "meat dish", lines=[L("海米")])
    noted = make_recipe(session, "清炒小白菜", lines=[L("小白菜")], servings=2)
    rate(session, noted.id, 4)
    store = fill_store(InMemoryStore(), noted.id)
    content = invoke("search_recipes", store=store, raw=True)
    ids = {crab.id: crab.title, noted.id: noted.title}
    assert_snapshot("main_search", stable(content, ids))


@pytest.mark.parametrize("chat_engine", ["agent", "workflow"])
def test_planner_search_result_snapshot(session, seeded, chat_engine):  # noqa: F811
    noted = make_recipe(session, "清炒小白菜", lines=[L("小白菜")], servings=2)
    plain = make_recipe(session, "红烧肉", "meat dish", lines=[L("五花肉")])
    rate(session, noted.id, 4)
    store = fill_store(InMemoryStore(), noted.id)
    content = _search(session, store if chat_engine == "agent" else None, raw=True)
    ids = {noted.id: noted.title, plain.id: plain.title}
    assert_snapshot(f"planner_search_{chat_engine}", stable(content, ids))


@pytest.mark.parametrize("chat_engine", ["agent", "workflow"])
def test_opening_snapshot(request, tmp_path, session, seeded, veg, chat_engine):  # noqa: F811
    rate(session, veg.id, 4)
    if chat_engine == "agent":
        main = request.getfixturevalue("env")
        fill_store(main.store, veg.id)
        args = {"brief": "One light dish.", "request": {"dishes": 1, "soups": 0}}
        replies = [make_plan_call(args), final_proposal([veg.id]), AIMessage("ok")]
        with patch("minemydinner.agent.planner_memory.app_today", return_value=TODAY):
            say(main, "今天想吃辣的", replies)
        (opening,) = planner_openings(main)
    else:
        sent = _workflow_plan(tmp_path, session, veg)
        (call,) = [b for b in sent if b and "PlanProposal" in b[0].content]
        opening = next(m.content for m in call if m.type == "human")
    assert_snapshot(f"opening_{chat_engine}", stable(opening, {veg.id: veg.title}))


def test_context_block_snapshot(session, seeded, memory_store):  # noqa: F811
    # The request style line reads the app preferences: none set, as the main engine tests do.
    session.execute(delete(AppPreference))
    session.flush()
    me = self_diner(session)
    rule(session, me.id, "allergy", allergen="crustaceans")
    noted = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    soup = make_recipe(session, "冬瓜汤", dish_type="soup", lines=[L("冬瓜")])
    fill_store(memory_store, noted.id)
    values = {
        "current_plan": {
            "recipes": [_dish(noted), _dish(soup)],
            "locked": [noted.id],
            "spec": _spec(dishes=1, soups=1),
        },
        "meal_target": _target(dishes=1, soups=1, from_defaults=True),
    }
    block = context_block(session, memory_store, values, "zh", TODAY)
    ids = {noted.id: noted.title, soup.id: soup.title}
    assert_snapshot("context_block", stable(block, ids))
