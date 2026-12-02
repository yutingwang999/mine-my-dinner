"""Listing, renaming and deleting conversations (T1.9 spec 6)."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from minemydinner.agent.conversations import record_activity
from minemydinner.api import conversations as conversations_api
from minemydinner.api.thread_locks import thread_lock
from minemydinner.models import (
    Conversation,
    LlmCall,
    MealPlan,
    MealPlanItem,
    PlanningRun,
    ShoppingList,
)
from tests.agentfakes import final_proposal
from tests.recipefakes import seeded  # noqa: F401
from tests.recorded import calls_in_test, runs_in_test
from tests.test_chat_api import names, post_message, sse
from tests.test_plan_edits_api import env, planned_thread  # noqa: F401
from tests.test_saved_plans_api import lists_url, save, with_egg

URL = "/api/conversations"


def make(session, thread_id: str, title: str, updated_at: datetime) -> None:
    session.add(Conversation(thread_id=thread_id, title=title, updated_at=updated_at))
    session.flush()


def test_list_is_newest_first(client, session):
    now = datetime(2024, 1, 1, tzinfo=timezone.utc)
    make(session, "t-old", "old", now - timedelta(days=2))
    make(session, "t-new", "new", now)
    make(session, "t-mid", "mid", now - timedelta(days=1))
    r = client.get(URL)
    assert r.status_code == 200
    mine = [row for row in r.json() if row["thread_id"] in {"t-old", "t-new", "t-mid"}]
    assert [row["thread_id"] for row in mine] == ["t-new", "t-mid", "t-old"]
    assert mine[0]["title"] == "new"
    assert datetime.fromisoformat(mine[0]["updated_at"]) == now


def test_rename_trims_and_keeps_updated_at(client, session):
    when = datetime(2024, 1, 1, tzinfo=timezone.utc)
    make(session, "t-1", "old", when)
    r = client.patch(f"{URL}/t-1", json={"title": "  周五晚饭  "})
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "周五晚饭" and r.json()["thread_id"] == "t-1"
    assert datetime.fromisoformat(r.json()["updated_at"]) == when
    session.expire_all()
    row = session.get(Conversation, "t-1")
    assert row.title == "周五晚饭" and row.updated_at == when


def test_rename_refuses_an_empty_or_long_title(client, session):
    make(session, "t-1", "keep", datetime(2024, 1, 1, tzinfo=timezone.utc))
    for bad in ("  ", "", "x" * 61):
        r = client.patch(f"{URL}/t-1", json={"title": bad})
        assert r.status_code == 422 and r.json()["code"] == "invalid_title"
    assert client.patch(f"{URL}/t-1", json={"title": "x" * 60}).status_code == 200
    session.expire_all()
    assert session.get(Conversation, "t-1").title == "x" * 60


def test_unknown_thread_is_404(client, env):  # noqa: F811
    r = client.patch(f"{URL}/nope", json={"title": "x"})
    assert r.status_code == 404 and r.json()["code"] == "not_found"
    r = client.delete(f"{URL}/nope")
    assert r.status_code == 404 and r.json()["code"] == "not_found"


def counts(session, tid) -> dict:
    session.expire_all()

    def n(model, *where):
        return session.scalar(select(func.count()).select_from(model).where(*where))

    plans = list(session.scalars(select(MealPlan.id).where(MealPlan.thread_id == tid)))
    return {
        "plans": len(plans),
        "items": n(MealPlanItem, MealPlanItem.plan_id.in_(plans)),
        "lists": n(ShoppingList, ShoppingList.plan_id.in_(plans)),
        "confirmed": n(ShoppingList, ShoppingList.plan_id.in_(plans), ShoppingList.confirmed),
        "conversation": n(Conversation, Conversation.thread_id == tid),
    }


def checkpoints(env, tid) -> list:
    return list(env.runtime.graph.checkpointer.list({"configurable": {"thread_id": tid}}))


def two_plans(client, env) -> tuple[str, int, int]:
    """A thread with two saved plans (two meals); returns the thread and the plan ids."""
    tid = with_egg(client, env)
    first = save(client, tid).json()["plan_id"]
    env.model.replies = [final_proposal([env.veg.id])]
    assert "plan" in names(sse(post_message(client, tid, "明天吃什么")))
    second = save(client, tid).json()["plan_id"]
    assert first != second
    return tid, first, second


def confirm(client, tid, plan_id) -> None:
    view = client.get(lists_url(tid, plan_id)).json()
    body = {"items": view["items"], "removed_keys": view["removed_keys"], "rev": view["rev"]}
    assert client.post(lists_url(tid, plan_id, "/confirm"), json=body).status_code == 200


def test_delete_keeps_plans_confirmed_lists_and_records(client, env):  # noqa: F811
    session = env.session
    tid, first, second = two_plans(client, env)
    confirm(client, tid, first)
    session.add(
        PlanningRun(
            thread_id=tid,
            prompt_version="v",
            tools_version="v",
            request={},
            defaults_used=[],
        )
    )
    session.add(LlmCall(task="t", provider="p", model="m", success=True))
    session.flush()
    runs, calls = len(runs_in_test(session)), len(calls_in_test(session))
    items_before = counts(session, tid)["items"]
    assert counts(session, tid) == {
        "plans": 2, "items": items_before, "lists": 2, "confirmed": 1, "conversation": 1,
    }
    assert checkpoints(env, tid)

    r = client.delete(f"{URL}/{tid}")
    assert r.status_code == 204, r.text

    assert counts(session, tid) == {
        "plans": 2, "items": items_before, "lists": 1, "confirmed": 1, "conversation": 0,
    }
    assert session.scalar(select(ShoppingList).where(ShoppingList.plan_id == second)) is None
    assert session.scalar(select(ShoppingList).where(ShoppingList.plan_id == first)).confirmed
    assert len(runs_in_test(session)) == runs and len(calls_in_test(session)) == calls
    assert checkpoints(env, tid) == []


def test_delete_removes_an_edited_confirmed_list_as_a_draft(client, env):  # noqa: F811
    session = env.session
    tid = with_egg(client, env)
    plan_id = save(client, tid).json()["plan_id"]
    confirm(client, tid, plan_id)
    view = client.get(lists_url(tid, plan_id)).json()
    put = client.put(
        lists_url(tid, plan_id),
        json={"items": view["items"][:1], "removed_keys": [], "rev": view["rev"]},
    )
    assert put.status_code == 200 and put.json()["confirmed"] is False
    assert client.delete(f"{URL}/{tid}").status_code == 204
    after = counts(session, tid)
    assert after["plans"] == 1 and after["lists"] == 0 and after["conversation"] == 0


def test_delete_refuses_a_busy_thread(client, env, monkeypatch):  # noqa: F811
    session = env.session
    tid, _first, _second = two_plans(client, env)
    monkeypatch.setattr(conversations_api, "LOCK_WAIT_SECONDS", 0.05)
    before = counts(session, tid)
    with thread_lock(tid):
        r = client.delete(f"{URL}/{tid}")
    assert r.status_code == 409 and r.json()["code"] == "thread_busy"
    assert counts(session, tid) == before
    assert checkpoints(env, tid)
    assert client.delete(f"{URL}/{tid}").status_code == 204


def test_activity_helper_row_is_listed(client, session):
    record_activity(session, "t-x", "第一句话", "zh")
    assert "t-x" in [row["thread_id"] for row in client.get(URL).json()]
