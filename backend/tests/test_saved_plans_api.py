"""Saving a plan and its shopping list (plan 3c spec 6.1-6.6)."""

import pytest
from sqlalchemy import func, select

from minemydinner.agent.plan_card import meal_constraints
from minemydinner.agent.saving import card_version
from minemydinner.api.thread_locks import thread_lock
from minemydinner.models import MealPlan, Recipe, ShoppingList
from minemydinner.planning.context import load_planning_context
from minemydinner.planning.shopping import build_list
from tests.agentfakes import final_proposal
from tests.planningfakes import rule
from tests.recipefakes import by_zh, seeded  # noqa: F401
from tests.test_chat_api import names, post_message, sse
from tests.test_plan_edits_api import (  # noqa: F401
    edit,
    env,
    ids,
    newest,
    newest_version,
    planned_thread,
    thread,
    values_of,
)


def save(client, tid, reply_id=None, locale="zh", card_version=None):
    """Saves the newest card as now stored, unless the test names another `reply_id` or
    `card_version`."""
    body = {
        "reply_id": reply_id or newest(client, tid),
        "card_version": card_version or newest_version(client, tid),
        "locale": locale,
    }
    return client.post(f"/api/chat/threads/{tid}/plan/save", json=body)


def lists_url(tid, plan_id, suffix=""):
    return f"/api/chat/threads/{tid}/shopping-lists/{plan_id}{suffix}"


def plan_rows(env, tid) -> int:
    env.session.expire_all()
    return env.session.scalar(
        select(func.count()).select_from(MealPlan).where(MealPlan.thread_id == tid)
    )


def list_row(env, plan_id) -> ShoppingList:
    env.session.expire_all()
    return env.session.scalar(select(ShoppingList).where(ShoppingList.plan_id == plan_id))


def reply_item(client, tid, reply_id) -> dict:
    [item] = [
        i for i in thread(client, tid)["items"] if i["type"] == "assistant" and i["id"] == reply_id
    ]
    return item


def with_egg(client, env) -> str:
    """A planned thread whose card has the stocked vegetable dish and, added by hand, the egg
    dish whose 番茄 and 鸡蛋 are not in stock."""
    tid = planned_thread(client, env)
    assert edit(client, tid, "add", recipe_id=env.egg.id).status_code == 200
    return tid


def keys_of(view: dict) -> list[str]:
    return [i["key"] for i in view["items"]]


def test_save_writes_plan_and_draft(client, env):
    tid = with_egg(client, env)
    reply_id = newest(client, tid)
    r = save(client, tid)
    assert r.status_code == 200, r.text
    body = r.json()
    plan_id = body["plan_id"]
    assert plan_rows(env, tid) == 1
    row = list_row(env, plan_id)
    assert row is not None and row.confirmed is False
    values = values_of(env, tid)
    ctx = load_planning_context(env.session, meal_constraints(values))
    expected = build_list(env.session, ctx, [env.veg.id, env.egg.id], 1)
    assert row.items["items"] == expected.model_dump(mode="json")["items"]
    view = body["list"]
    assert view["plan_id"] == plan_id and view["confirmed"] is False
    assert view["titles"] == ["清炒白菜", "番茄炒蛋"]
    assert view["items"] == expected.model_dump(mode="json")["items"]
    assert view["removed_keys"] == []
    # The vegetable dish's recipe is for 2, the meal for 1.
    assert [n["recipe_id"] for n in view["servings_notes"]] == [env.veg.id]
    assert view["saved_at"]
    assert {i["names"][0] for i in view["items"]} == {"番茄", "鸡蛋"}
    assert values["saved_plan_id"] == plan_id
    assert values["saved_plans"][str(plan_id)]["reply_id"] == reply_id
    shown = thread(client, tid)
    assert shown["saved_plan_id"] == plan_id
    assert reply_item(client, tid, reply_id)["saved"] == {"plan_id": plan_id, "current": True}
    assert shown["lists"][str(plan_id)] == view
    assert client.get(lists_url(tid, plan_id)).json() == view


def test_save_again_same_meal_overwrites(client, env):
    tid = with_egg(client, env)
    reply_id = newest(client, tid)
    plan_id = save(client, tid).json()["plan_id"]
    assert edit(client, tid, "remove", recipe_id=env.egg.id).status_code == 200
    assert reply_item(client, tid, reply_id)["saved"] == {"plan_id": plan_id, "current": False}
    r = save(client, tid)
    assert r.status_code == 200, r.text
    assert r.json()["plan_id"] == plan_id
    assert plan_rows(env, tid) == 1
    assert r.json()["list"]["items"] == [] and r.json()["list"]["titles"] == ["清炒白菜"]
    assert reply_item(client, tid, reply_id)["saved"] == {"plan_id": plan_id, "current": True}


def test_save_after_change_turn_moves_list(client, env):
    tid = with_egg(client, env)
    first = newest(client, tid)
    plan_id = save(client, tid).json()["plan_id"]
    drop = {"kind": "change", "remove": [{"id": env.egg.id, "mode": "drop", "quote": "番茄炒蛋"}]}
    env.model.structured["FollowUpReading"] = [drop]
    assert "plan" in names(sse(post_message(client, tid, "番茄炒蛋不要了")))
    second = newest(client, tid)
    assert second != first
    # The new reply of the same meal is not saved yet; the old one still is.
    assert reply_item(client, tid, second)["saved"] is None
    assert values_of(env, tid)["saved_plan_id"] == plan_id
    r = save(client, tid, second)
    assert r.status_code == 200, r.text
    assert r.json()["plan_id"] == plan_id
    assert plan_rows(env, tid) == 1
    assert values_of(env, tid)["saved_plans"][str(plan_id)]["reply_id"] == second
    assert reply_item(client, tid, first)["saved"] is None
    assert reply_item(client, tid, second)["saved"] == {"plan_id": plan_id, "current": True}


def test_new_meal_saves_new_row(client, env):
    tid = planned_thread(client, env)
    first = save(client, tid).json()["plan_id"]
    env.model.replies = [final_proposal([env.veg.id])]
    assert "plan" in names(sse(post_message(client, tid, "明天吃什么")))
    assert values_of(env, tid)["saved_plan_id"] is None
    r = save(client, tid)
    assert r.status_code == 200, r.text
    second = r.json()["plan_id"]
    assert second != first and plan_rows(env, tid) == 2
    assert set(thread(client, tid)["lists"]) == {str(first), str(second)}
    # The first meal's list stays reachable.
    assert client.get(lists_url(tid, first)).status_code == 200


def test_save_blocked_by_open_conflict(client, env):
    tid = planned_thread(client, env, with_wang=True)
    rule(env.session, env.wang.id, "dietary restriction", ingredient="小白菜")
    plan = edit(client, tid, "add", recipe_id=env.egg.id).json()["plan"]
    assert plan["edit"]["conflicts"]
    before = values_of(env, tid)
    r = save(client, tid)
    assert r.status_code == 409 and r.json()["code"] == "unresolved_conflicts"
    assert r.json()["plan"]["edit"]["conflicts"] == plan["edit"]["conflicts"]
    assert plan_rows(env, tid) == 0
    after = values_of(env, tid)
    assert after["reply_plans"] == before["reply_plans"]
    assert after.get("saved_plans") is None and after.get("saved_plan_id") is None


def test_save_rechecks_new_conflict(client, env):
    tid = planned_thread(client, env, with_wang=True)
    reply_id = newest(client, tid)
    # A rule added after planning: the card itself never marked it.
    rule(env.session, env.wang.id, "dietary restriction", ingredient="小白菜")
    r = save(client, tid)
    assert r.status_code == 409 and r.json()["code"] == "unresolved_conflicts"
    plan = r.json()["plan"]
    [conflict] = plan["edit"]["conflicts"]
    assert conflict["recipe_id"] == env.veg.id and conflict["diner_name"] == "小王"
    assert plan["passed"] is False
    assert plan_rows(env, tid) == 0
    values = values_of(env, tid)
    assert values["reply_plans"][reply_id]["edit"]["conflicts"] == plan["edit"]["conflicts"]
    assert reply_item(client, tid, reply_id)["plan"] == plan
    assert values.get("saved_plan_id") is None
    # Keeping the dish resolves it; the save then goes through.
    kept = edit(client, tid, "keep", recipe_id=env.veg.id, confirm=[conflict])
    assert kept.status_code == 200, kept.text
    assert save(client, tid).status_code == 200


def test_save_passing_card_not_rewritten(client, env):
    tid = planned_thread(client, env)
    reply_id = newest(client, tid)
    config = {"configurable": {"thread_id": tid}}
    values = values_of(env, tid)
    card = {**values["reply_plans"][reply_id], "unfinished": {"words": "想吃点海鲜"}}
    env.runtime.graph.update_state(
        config,
        {"reply_plans": {**values["reply_plans"], reply_id: card}, "current_plan": card},
        as_node="present_plan",
    )
    r = save(client, tid)
    assert r.status_code == 200, r.text
    assert values_of(env, tid)["reply_plans"][reply_id] == card


def test_save_stale_card_refused(client, env):
    tid = planned_thread(client, env)
    first = newest(client, tid)
    env.model.replies = [final_proposal([env.veg.id])]
    assert "plan" in names(sse(post_message(client, tid, "再来一次")))
    r = save(client, tid, first)
    assert r.status_code == 409 and r.json()["code"] == "stale_card"
    assert plan_rows(env, tid) == 0
    assert save(client, tid).status_code == 200


def test_save_no_dishes_refused(client, env):
    tid = planned_thread(client, env)
    assert edit(client, tid, "remove", recipe_id=env.veg.id).status_code == 200
    r = save(client, tid)
    assert r.status_code == 409 and r.json()["code"] == "no_plan"
    assert plan_rows(env, tid) == 0


def test_save_busy_thread_refused(client, env):
    tid = planned_thread(client, env)
    env.model.structured["ParsedRequest"] = [{"headcount": 2, "others_mentioned": True}]
    sse(post_message(client, tid, "我和小王吃饭"))
    assert thread(client, tid)["pending"]["kind"] == "diners"
    r = save(client, tid)
    assert r.status_code == 409 and r.json()["code"] == "thread_busy"


def test_draft_put_and_confirm(client, env):
    tid = with_egg(client, env)
    view = save(client, tid).json()["list"]
    plan_id = view["plan_id"]
    first, second = view["items"]
    items = [
        {**first, "note": "两个大的", "edited": True},
        {"group": "other", "names": ["纸巾"], "note": "一包"},
    ]
    r = client.put(
        lists_url(tid, plan_id),
        json={"items": items, "removed_keys": [second["key"]], "rev": view["rev"]},
    )
    assert r.status_code == 200, r.text
    saved = r.json()
    assert saved["confirmed"] is False
    assert saved["removed_keys"] == [second["key"]]
    kept, added = saved["items"]
    assert kept["key"] == first["key"] and kept["note"] == "两个大的" and kept["edited"]
    # Facts stay code's.
    assert kept["parts"] == first["parts"] and kept["group"] == first["group"]
    assert added["key"].startswith("u:") and added["added"] is True and added["parts"] == []
    confirmed = client.post(
        lists_url(tid, plan_id, "/confirm"),
        json={"items": saved["items"], "removed_keys": saved["removed_keys"], "rev": saved["rev"]},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["confirmed"] is True
    assert confirmed.json()["items"] == saved["items"]
    assert list_row(env, plan_id).confirmed is True
    again = client.put(
        lists_url(tid, plan_id),
        json={
            "items": saved["items"][:1],
            "removed_keys": [added["key"]],
            "rev": confirmed.json()["rev"],
        },
    )
    assert again.status_code == 200 and again.json()["confirmed"] is False
    assert keys_of(again.json()) == [first["key"]]


def test_list_refuses_injected_facts_and_bad_input(client, env):
    tid = with_egg(client, env)
    view = save(client, tid).json()["list"]
    plan_id = view["plan_id"]
    first = view["items"][0]
    forged = {
        "key": "i:999999",
        "group": "meat",
        "names": ["牛肉"],
        "parts": [{"recipe_id": env.veg.id, "title": "x", "amount": 5, "unit": "g"}],
        "shortfall": {"amount": 1, "unit": "g", "have": 0},
        "added": False,
    }
    changed = {**first, "parts": [], "shortfall": {"amount": 9, "unit": "g", "have": 0}}
    r = client.put(
        lists_url(tid, plan_id),
        json={"items": [changed, forged], "removed_keys": [], "rev": view["rev"]},
    )
    assert r.status_code == 200, r.text
    # The generated line the client left out stays as stored: removals are explicit only.
    by_key = {i["key"]: i for i in r.json()["items"]}
    assert len(by_key) == 3
    kept = by_key[first["key"]]
    assert by_key[view["items"][1]["key"]] == view["items"][1]
    [added] = [i for i in r.json()["items"] if i["added"]]
    assert kept["parts"] == first["parts"] and kept["shortfall"] == first["shortfall"]
    assert added["added"] is True and added["parts"] == [] and added["shortfall"] is None
    assert added["key"].startswith("u:")
    url = lists_url(tid, plan_id)
    rev = r.json()["rev"]
    for bad in (
        {"items": [{"group": "other", "names": [""]}], "removed_keys": [], "rev": rev},
        {"items": [{"group": "other", "names": ["x" * 101]}], "removed_keys": [], "rev": rev},
        {
            "items": [{"group": "other", "names": ["x"], "note": "y" * 201}],
            "removed_keys": [],
            "rev": rev,
        },
        {"items": [{"group": "nowhere", "names": ["x"]}], "removed_keys": [], "rev": rev},
        {"items": [{"group": "other", "names": ["x"]}] * 201, "removed_keys": [], "rev": rev},
        # A write must name the list revision it was made on.
        {"items": [], "removed_keys": []},
    ):
        assert client.put(url, json=bad).status_code == 422


def test_list_editable_during_run(client, env):
    tid = with_egg(client, env)
    view = save(client, tid).json()["list"]
    with thread_lock(tid):
        r = client.put(
            lists_url(tid, view["plan_id"]),
            json={"items": view["items"][:1], "removed_keys": [], "rev": view["rev"]},
        )
        assert r.status_code == 200, r.text
        assert client.get(lists_url(tid, view["plan_id"])).status_code == 200


def test_list_of_other_thread_404(client, env):
    tid = with_egg(client, env)
    plan_id = save(client, tid).json()["plan_id"]
    other = planned_thread(client, env)
    assert client.get(lists_url(other, plan_id)).json()["code"] == "not_found"
    for method, suffix in (("put", ""), ("post", "/confirm")):
        r = getattr(client, method)(
            lists_url(other, plan_id, suffix), json={"items": [], "removed_keys": [], "rev": 0}
        )
        assert r.status_code == 404 and r.json()["code"] == "not_found"
    assert client.get(lists_url(tid, 999999999)).status_code == 404


def test_resave_carries_user_work(client, env):
    tid = with_egg(client, env)
    view = save(client, tid).json()["list"]
    plan_id = view["plan_id"]
    tomato = f"i:{by_zh(env.session, '番茄').id}"
    items = [i for i in view["items"] if i["key"] != tomato]
    items.append({"group": "other", "names": ["保鲜袋"]})
    r = client.post(
        lists_url(tid, plan_id, "/confirm"),
        json={"items": items, "removed_keys": [tomato], "rev": view["rev"]},
    )
    assert r.status_code == 200 and r.json()["confirmed"] is True
    assert edit(client, tid, "add", recipe_id=env.pork.id).status_code == 200
    again = save(client, tid)
    assert again.status_code == 200, again.text
    view = again.json()["list"]
    assert again.json()["plan_id"] == plan_id
    assert view["confirmed"] is False
    assert tomato in view["removed_keys"] and tomato not in keys_of(view)
    assert f"i:{by_zh(env.session, '五花肉').id}" in keys_of(view)
    assert [i["names"] for i in view["items"] if i["added"]] == [["保鲜袋"]]


def test_group_endpoint(client, env):
    tid = planned_thread(client, env)
    url = f"/api/chat/threads/{tid}/shopping-lists/group"
    assert client.post(url, json={"name": "香菜"}).json() == {"group": "vegetable"}
    assert client.post(url, json={"name": "纸巾"}).json() == {"group": "other"}
    assert client.post(url, json={"name": ""}).status_code == 422


def test_save_makes_no_model_call(client, env):
    tid = with_egg(client, env)
    calls = len(env.model.sent)
    view = save(client, tid).json()["list"]
    plan_id = view["plan_id"]
    body = {"items": view["items"], "removed_keys": [], "rev": view["rev"]}
    put = client.put(lists_url(tid, plan_id), json=body)
    assert put.status_code == 200
    body["rev"] = put.json()["rev"]
    assert client.post(lists_url(tid, plan_id, "/confirm"), json=body).status_code == 200
    assert len(env.model.sent) == calls


def test_failed_state_write_saves_nothing(client, env, monkeypatch):
    tid = with_egg(client, env)
    graph = env.runtime.graph
    real = graph.update_state

    def failing(config, update, *args, **kwargs):
        if "saved_plan_id" in update:
            raise RuntimeError("checkpoint down")
        return real(config, update, *args, **kwargs)

    monkeypatch.setattr(graph, "update_state", failing)
    with pytest.raises(RuntimeError):
        save(client, tid)
    assert plan_rows(env, tid) == 0
    assert values_of(env, tid).get("saved_plan_id") is None


def test_failed_commit_restores_saved_state(client, env, monkeypatch):
    tid = with_egg(client, env)
    first = save(client, tid).json()["plan_id"]
    before = values_of(env, tid)["saved_plans"]
    assert edit(client, tid, "remove", recipe_id=env.egg.id).status_code == 200

    def failing():
        raise RuntimeError("database down")

    monkeypatch.setattr(env.session, "commit", failing)
    with pytest.raises(RuntimeError):
        save(client, tid)
    values = values_of(env, tid)
    assert values["saved_plan_id"] == first and values["saved_plans"] == before


def test_stale_list_write_refused(client, env):
    tid = with_egg(client, env)
    view = save(client, tid).json()["list"]
    plan_id = view["plan_id"]
    # The plan gains a dish and is saved again: the draft gains 五花肉 and a new revision.
    assert edit(client, tid, "add", recipe_id=env.pork.id).status_code == 200
    resaved = save(client, tid).json()["list"]
    pork = f"i:{by_zh(env.session, '五花肉').id}"
    assert pork in keys_of(resaved) and resaved["rev"] != view["rev"]
    stored = list_row(env, plan_id).items
    # A PUT or confirm built from the old draft is refused; nothing is written.
    for method, suffix in (("put", ""), ("post", "/confirm")):
        body = {"items": view["items"], "removed_keys": [], "rev": view["rev"]}
        r = getattr(client, method)(lists_url(tid, plan_id, suffix), json=body)
        assert r.status_code == 409 and r.json()["code"] == "stale_list", r.text
    row = list_row(env, plan_id)
    assert row.items == stored and row.confirmed is False and row.rev == resaved["rev"]


def test_other_tab_added_line_survives_a_stale_tab(client, env):
    tid = with_egg(client, env)
    view = save(client, tid).json()["list"]
    plan_id = view["plan_id"]
    # Tab B adds a line by hand.
    tab_b = client.put(
        lists_url(tid, plan_id),
        json={
            "items": [*view["items"], {"group": "other", "names": ["纸巾"]}],
            "removed_keys": [],
            "rev": view["rev"],
        },
    )
    assert tab_b.status_code == 200, tab_b.text
    # Tab A, still showing the list without it, confirms its own copy: refused.
    tab_a = client.post(
        lists_url(tid, plan_id, "/confirm"),
        json={"items": view["items"], "removed_keys": [], "rev": view["rev"]},
    )
    assert tab_a.status_code == 409 and tab_a.json()["code"] == "stale_list"
    row = list_row(env, plan_id)
    assert row.confirmed is False
    assert [i["names"] for i in row.items["items"] if i["added"]] == [["纸巾"]]
    # Read again, tab A gets tab B's list and its revision; its write then goes through.
    fresh = client.get(lists_url(tid, plan_id)).json()
    assert fresh == tab_b.json()
    again = client.post(
        lists_url(tid, plan_id, "/confirm"),
        json={"items": fresh["items"], "removed_keys": [], "rev": fresh["rev"]},
    )
    assert again.status_code == 200 and again.json()["confirmed"] is True


def test_every_list_write_bumps_rev_and_updated_at(client, env):
    tid = with_egg(client, env)
    view = save(client, tid).json()["list"]
    plan_id = view["plan_id"]
    revs = [view["rev"]]
    times = [list_row(env, plan_id).updated_at]
    body = {"items": view["items"], "removed_keys": []}
    put = client.put(lists_url(tid, plan_id), json={**body, "rev": revs[-1]})
    revs.append(put.json()["rev"])
    times.append(list_row(env, plan_id).updated_at)
    confirmed = client.post(lists_url(tid, plan_id, "/confirm"), json={**body, "rev": revs[-1]})
    revs.append(confirmed.json()["rev"])
    times.append(list_row(env, plan_id).updated_at)
    revs.append(save(client, tid).json()["list"]["rev"])
    times.append(list_row(env, plan_id).updated_at)
    assert len(set(revs)) == 4 and revs == sorted(revs)
    assert times == sorted(times) and len(set(times)) == 4


def test_save_on_a_card_changed_elsewhere_refused(client, env):
    tid = with_egg(client, env)
    seen = newest_version(client, tid)
    # Another tab removes the egg dish from the same card.
    assert edit(client, tid, "remove", recipe_id=env.egg.id).status_code == 200
    before = values_of(env, tid)
    r = save(client, tid, card_version=seen)
    assert r.status_code == 409 and r.json()["code"] == "stale_card"
    assert plan_rows(env, tid) == 0
    after = values_of(env, tid)
    assert after["reply_plans"] == before["reply_plans"]
    assert after.get("saved_plan_id") is None
    # Without the version the body is refused.
    body = {"reply_id": newest(client, tid), "locale": "zh"}
    assert client.post(f"/api/chat/threads/{tid}/plan/save", json=body).status_code == 422


def test_save_refusal_card_carries_version(client, env):
    tid = planned_thread(client, env, with_wang=True)
    reply_id = newest(client, tid)
    rule(env.session, env.wang.id, "dietary restriction", ingredient="小白菜")
    r = save(client, tid)
    assert r.status_code == 409 and r.json()["code"] == "unresolved_conflicts"
    stored = values_of(env, tid)["reply_plans"][reply_id]
    assert r.json()["plan"]["version"] == card_version(stored)


def test_save_drops_a_dish_that_left_the_library(client, env):
    tid = with_egg(client, env)
    r = save(client, tid)
    assert r.status_code == 200 and r.json()["plan"] is None
    env.session.delete(env.session.get(Recipe, env.egg.id))
    env.session.flush()
    r = save(client, tid)
    assert r.status_code == 200, r.text
    assert ids(r.json()["plan"]) == [env.veg.id]
    assert r.json()["list"]["titles"] == ["清炒白菜"]
    stored = values_of(env, tid)["reply_plans"][newest(client, tid)]
    assert stored["recipes"] == r.json()["plan"]["recipes"]
