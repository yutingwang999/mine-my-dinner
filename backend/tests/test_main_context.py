from datetime import date

import pytest

from minemydinner.agent.main.context import context_block
from minemydinner.models import Diner
from tests.planningfakes import L, make_recipe, rule, self_diner
from tests.recipefakes import seeded  # noqa: F401


def _settled(diner_ids) -> dict:
    return {
        "diner_ids": list(diner_ids),
        "meal_rules": [],
        "guest_names": {},
        "others": 0,
        "others_answer": None,
        "headcount": len(diner_ids),
        "stated_headcount": None,
    }


def _constraints(diner_ids) -> dict:
    return {
        "diner_ids": list(diner_ids),
        "guest_rules": [],
        "unconfirmed_diners": 0,
        "headcount": len(diner_ids),
    }


@pytest.fixture
def env(session, seeded):  # noqa: F811
    class Env:
        pass

    e = Env()
    e.session = session
    e.me = self_diner(session)
    e.friend = Diner(display_name="小王", is_self=False)
    session.add(e.friend)
    session.flush()
    return e


def test_context_block_lists_plan_and_locks(env):
    session = env.session
    rule(session, env.me.id, "allergy", allergen="crustaceans")
    added = make_recipe(session, "清炒小白菜", lines=[L("小白菜")])
    kept = make_recipe(session, "海米冬瓜", dish_type="soup", lines=[L("海米")])
    free = make_recipe(session, "番茄炒蛋", lines=[L("番茄")])
    plan = {
        "recipes": [
            {"id": r.id, "title": r.title, "dish_type": r.dish_type} for r in (added, kept, free)
        ],
        "locked": [added.id],
        "edit": {"overrides": [{"recipe_id": kept.id, "diner_key": f"diner:{env.me.id}",
                                "allergen": "crustaceans"}]},
    }
    values = {
        "current_plan": plan,
        "settled_diners": _settled([env.me.id]),
        "constraints": _constraints([env.me.id]),
    }
    block = context_block(session, values, "zh", date(2026, 12, 5))
    lines = block.splitlines()
    assert lines[0] == "Today: 2026-12-05 (Saturday)"
    assert lines[1] == "Reply locale: zh"
    assert lines[2].startswith("Request style: ")
    assert lines[3] == "Current plan:"
    assert f"- {added.id} 清炒小白菜 (vegetable dish) [locked: hand-added]" in lines
    assert f"- {kept.id} 海米冬瓜 (soup) [locked: kept against crustaceans]" in lines
    assert f"- {free.id} 番茄炒蛋 (vegetable dish)" in lines
    assert lines[-2:] == ["Who eats:", "- Diner 1: allergy crustaceans"]


def test_context_block_without_plan_or_diners(env):
    block = context_block(env.session, {}, "en", date(2026, 12, 5))
    assert block.splitlines()[3:] == ["Current plan:", "none", "Who eats:", "not settled"]


def test_context_block_uses_labels_not_names(env):
    ids = [env.me.id, env.friend.id]
    values = {
        "settled_diners": _settled(ids),
        "constraints": _constraints(ids),
        "diner_labels": {
            "labels": {f"diner:{env.me.id}": "Diner 1", f"diner:{env.friend.id}": "Diner 2"},
            "names": {},
        },
    }
    block = context_block(env.session, values, "zh", date(2026, 12, 5))
    assert "Diner 2" in block
    assert "小王" not in block
