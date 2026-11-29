from sqlalchemy import select

from minemydinner.agent.saving import (
    card_fingerprint,
    card_version,
    saved_constraints,
    write_saved_plan,
)
from minemydinner.models import MealPlan, MealPlanItem
from minemydinner.recipes.service import delete_recipe
from tests.planningfakes import make_recipe

LOG = [{"kind": "remove", "recipe_id": 1}]


def values(**extra) -> dict:
    return {
        "constraints": {
            "headcount": 3,
            "diner_ids": [1, 2],
            "guest_rules": [{"kind": "allergy", "allergen": "peanut"}],
            "unconfirmed_diners": 1,
            "meal_avoid": ["pork"],
        },
        **extra,
    }


def card_of(*recipes, overrides=(), log=None) -> dict:
    return {
        "recipes": [{"id": r.id, "title": r.title, "servings": r.servings} for r in recipes],
        "edit": {"overrides": list(overrides), "log": LOG if log is None else log},
    }


def dishes(session):
    return (
        make_recipe(session, "番茄炒蛋", servings=2),
        make_recipe(session, "清炒小白菜", servings=3),
        make_recipe(session, "紫菜蛋花汤"),
    )


def items_of(session, plan_id):
    return session.scalars(
        select(MealPlanItem).where(MealPlanItem.plan_id == plan_id).order_by(MealPlanItem.id)
    ).all()


def test_first_save_inserts_plan_and_items(session):
    a, b, c = dishes(session)
    plan_id = write_saved_plan(session, "t-1", values(), card_of(a, b, c), None)
    (plan,) = session.scalars(select(MealPlan)).all()
    assert plan.id == plan_id and plan.thread_id == "t-1"
    assert plan.constraints == saved_constraints(values())
    assert plan.edits == LOG
    got = [(i.recipe_id, i.recipe_title, i.servings) for i in items_of(session, plan_id)]
    assert got == [(a.id, "番茄炒蛋", 2), (b.id, "清炒小白菜", 3), (c.id, "紫菜蛋花汤", None)]


def test_save_again_overwrites_same_row(session):
    a, b, c = dishes(session)
    plan_id = write_saved_plan(session, "t-1", values(), card_of(a, b), None)
    session.refresh(session.get(MealPlan, plan_id))
    first_at = session.get(MealPlan, plan_id).confirmed_at
    again = write_saved_plan(session, "t-1", values(), card_of(c, log=[]), plan_id)
    assert again == plan_id
    assert len(session.scalars(select(MealPlan)).all()) == 1
    assert [i.recipe_title for i in items_of(session, plan_id)] == ["紫菜蛋花汤"]
    plan = session.get(MealPlan, plan_id)
    assert plan.edits == []
    assert plan.confirmed_at > first_at


def test_a_missing_row_gets_a_new_plan(session):
    a, *_ = dishes(session)
    plan_id = write_saved_plan(session, "t-1", values(), card_of(a), 999999)
    assert plan_id != 999999 and session.get(MealPlan, plan_id) is not None


def test_saved_constraints_have_no_names(session):
    a, *_ = dishes(session)
    v = values(settled_diners={"guest_names": {"guest:1": "阿强"}})
    plan_id = write_saved_plan(session, "t-1", v, card_of(a), None)
    plan = session.get(MealPlan, plan_id)
    assert "阿强" not in str(plan.constraints) and "阿强" not in str(plan.edits)


def test_fingerprint_changes_with_dishes_and_overrides(session):
    a, b, c = dishes(session)
    base = card_of(a, b)
    assert card_fingerprint(base) == card_fingerprint(card_of(a, b))
    assert card_fingerprint(base) != card_fingerprint(card_of(a))
    assert card_fingerprint(base) != card_fingerprint(card_of(b, a))
    override = {"recipe_id": a.id, "diner_key": "diner:1"}
    assert card_fingerprint(base) != card_fingerprint(card_of(a, b, overrides=[override]))


def test_version_follows_the_fingerprint(session):
    a, b, _ = dishes(session)
    version = card_version(card_of(a, b))
    assert len(version) == 16 and int(version, 16) >= 0
    assert version == card_version(card_of(a, b, log=[]))
    assert version != card_version(card_of(b, a))
    override = {"recipe_id": a.id, "diner_key": "diner:1"}
    assert version != card_version(card_of(a, b, overrides=[override]))


def test_recipe_delete_keeps_saved_title(session, tmp_path):
    a, *_ = dishes(session)
    plan_id = write_saved_plan(session, "t-1", values(), card_of(a), None)
    delete_recipe(session, a.id, tmp_path)
    session.flush()
    session.expire_all()
    (item,) = items_of(session, plan_id)
    assert item.recipe_id is None and item.recipe_title == "番茄炒蛋"
