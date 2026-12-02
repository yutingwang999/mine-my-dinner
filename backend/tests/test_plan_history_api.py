"""Saved plans: list, read a plan's list, delete a plan (T1.9 spec 6.2 and 6.4)."""

from datetime import datetime

from sqlalchemy import func, select

from minemydinner.models import MealPlan, MealPlanItem, ShoppingList
from minemydinner.planning.search import search_recipes
from tests.planningfakes import ctx_for
from tests.recipefakes import seeded  # noqa: F401
from tests.test_conversations_api import confirm, two_plans
from tests.test_plan_edits_api import env, planned_thread  # noqa: F401
from tests.test_saved_plans_api import save

URL = "/api/saved-plans"


def rows_for(client, tid: str) -> list[dict]:
    return [row for row in client.get(URL).json() if row["thread_id"] == tid]


def test_saved_plans_are_newest_first_with_state_and_items(client, env):  # noqa: F811
    tid, first, second = two_plans(client, env)
    confirm(client, tid, first)
    rows = rows_for(client, tid)
    assert [row["plan_id"] for row in rows] == [second, first]
    newest, older = rows
    assert older["list_state"] == "confirmed" and newest["list_state"] == "draft"
    for row in rows:
        assert row["conversation_exists"] is True
        assert row["thread_id"] == tid
        assert row["titles"] and all(isinstance(t, str) for t in row["titles"])
        assert row["headcount"] is None or isinstance(row["headcount"], int)
        assert datetime.fromisoformat(row["saved_at"])
        view = client.get(f"{URL}/{row['plan_id']}/list").json()
        assert row["titles"] == view["titles"]
        assert row["item_count"] == len(view["items"])
        assert row["items"] == view["items"]
        assert row["item_count"] == len(row["items"])
    assert older["item_count"] > 0


def test_a_deleted_conversation_shows_as_not_existing(client, env):  # noqa: F811
    tid, first, second = two_plans(client, env)
    assert client.delete(f"/api/conversations/{tid}").status_code == 204
    rows = rows_for(client, tid)
    assert {row["plan_id"] for row in rows} == {first, second}
    assert all(row["conversation_exists"] is False for row in rows)


def test_a_plan_whose_draft_was_deleted_has_no_list(client, env):  # noqa: F811
    tid, first, second = two_plans(client, env)
    confirm(client, tid, first)
    assert client.delete(f"/api/conversations/{tid}").status_code == 204
    by_id = {row["plan_id"]: row for row in rows_for(client, tid)}
    assert by_id[first]["list_state"] == "confirmed" and by_id[first]["item_count"] > 0
    gone = by_id[second]
    assert gone["list_state"] == "none"
    assert gone["items"] == [] and gone["item_count"] == 0
    assert gone["titles"]
    assert client.get(f"{URL}/{second}/list").status_code == 404


def test_list_endpoint_works_after_the_conversation_is_deleted(client, env):  # noqa: F811
    tid, first, _second = two_plans(client, env)
    confirm(client, tid, first)
    before = client.get(f"{URL}/{first}/list").json()
    assert client.delete(f"/api/conversations/{tid}").status_code == 204
    r = client.get(f"{URL}/{first}/list")
    assert r.status_code == 200 and r.json() == before
    assert before["confirmed"] is True and before["plan_id"] == first
    missing = client.get(f"{URL}/999999999/list")
    assert missing.status_code == 404 and missing.json()["code"] == "not_found"


def test_plan_delete_is_refused_while_the_conversation_exists(client, env):  # noqa: F811
    tid, first, _second = two_plans(client, env)
    r = client.delete(f"{URL}/{first}")
    assert r.status_code == 409 and r.json()["code"] == "conversation_exists"
    assert env.session.get(MealPlan, first) is not None
    assert client.delete(f"{URL}/999999999").status_code == 404


def test_plan_delete_removes_items_and_list(client, env):  # noqa: F811
    session = env.session
    tid, first, second = two_plans(client, env)
    confirm(client, tid, first)
    assert client.delete(f"/api/conversations/{tid}").status_code == 204
    assert client.delete(f"{URL}/{first}").status_code == 204
    session.expire_all()
    assert session.get(MealPlan, first) is None
    for model in (MealPlanItem, ShoppingList):
        n = session.scalar(select(func.count()).select_from(model).where(model.plan_id == first))
        assert n == 0
    # The plan with no list goes the same way, and a second delete is a 404.
    assert client.delete(f"{URL}/{second}").status_code == 204
    r = client.delete(f"{URL}/{second}")
    assert r.status_code == 404 and r.json()["code"] == "not_found"
    assert rows_for(client, tid) == []


def test_a_deleted_plan_no_longer_counts_as_recently_cooked(client, env):  # noqa: F811
    session = env.session
    tid, first, _second = two_plans(client, env)
    recipe_ids = set(
        session.scalars(select(MealPlanItem.recipe_id).where(MealPlanItem.plan_id == first))
    )
    assert recipe_ids

    def found() -> set[int]:
        hits = search_recipes(session, None, ctx_for(session), exclude_recent_days=7, limit=None)
        return {hit.id for hit in hits.hits}

    assert not (recipe_ids & found())
    assert client.delete(f"/api/conversations/{tid}").status_code == 204
    assert client.delete(f"{URL}/{first}").status_code == 204
    assert recipe_ids & found()


def test_headcount_is_the_saved_one(client, env):  # noqa: F811
    tid = planned_thread(client, env, with_wang=True)
    plan_id = save(client, tid).json()["plan_id"]
    env.session.expire_all()
    stated = env.session.get(MealPlan, plan_id).constraints["headcount"]
    assert stated is not None
    [row] = rows_for(client, tid)
    assert row["headcount"] == stated


def test_dishes_list_each_title_with_its_recipe_id_in_order(client, env):  # noqa: F811
    tid, first, _second = two_plans(client, env)
    items = list(
        env.session.scalars(
            select(MealPlanItem).where(MealPlanItem.plan_id == first).order_by(MealPlanItem.id)
        )
    )
    assert items
    row = next(r for r in rows_for(client, tid) if r["plan_id"] == first)
    assert row["dishes"] == [{"title": i.recipe_title, "recipe_id": i.recipe_id} for i in items]
    assert row["titles"] == [d["title"] for d in row["dishes"]]
    assert all(isinstance(d["recipe_id"], int) for d in row["dishes"])


def test_a_dish_whose_recipe_was_deleted_has_no_recipe_id(client, env):  # noqa: F811
    tid, first, _second = two_plans(client, env)
    items = list(
        env.session.scalars(
            select(MealPlanItem).where(MealPlanItem.plan_id == first).order_by(MealPlanItem.id)
        )
    )
    gone = items[0]
    title, others = gone.recipe_title, [i.recipe_id for i in items[1:]]
    gone.recipe_id = None  # what ON DELETE SET NULL leaves behind
    env.session.commit()
    row = next(r for r in rows_for(client, tid) if r["plan_id"] == first)
    assert row["dishes"][0] == {"title": title, "recipe_id": None}
    assert [d["recipe_id"] for d in row["dishes"][1:]] == others
    assert row["titles"][0] == title
