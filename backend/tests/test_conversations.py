"""The conversations table: titles, and activity recorded by each action."""

from datetime import datetime, timezone

from sqlalchemy import func, select

from minemydinner.agent.conversations import conversation_title, record_activity
from minemydinner.models import Conversation
from tests.recipefakes import seeded  # noqa: F401
from tests.test_chat_api import (  # noqa: F401
    chat_env,
    names,
    new_thread,
    of,
    post_message,
    post_resume,
    recipe,
    sse,
)
from tests.test_plan_edits_api import edit, env, planned_thread  # noqa: F401
from tests.test_saved_plans_api import lists_url, save, with_egg

PAST = datetime(2020, 1, 1, tzinfo=timezone.utc)


def row_of(session, thread_id) -> Conversation | None:
    session.expire_all()
    return session.get(Conversation, thread_id)


def age(session, thread_id) -> None:
    """Set the row's updated_at to a fixed past time, so a later touch is visible even though
    `now()` does not move inside one test transaction."""
    row = session.get(Conversation, thread_id)
    row.updated_at = PAST
    session.flush()


def moved(session, thread_id) -> bool:
    row = row_of(session, thread_id)
    return row is not None and row.updated_at > PAST


def test_title_collapses_whitespace_and_cuts_at_20():
    assert conversation_title("  周五  四个人\n吃饭 ", "zh") == "周五 四个人 吃饭"
    text = "周五四个人吃饭，一个人不吃羊肉，另一个人吃素"
    assert conversation_title(text, "zh") == text[:20] + "…"


def test_empty_title_by_locale():
    assert conversation_title("   ", "zh") == "新对话"
    assert conversation_title("", "en") == "New conversation"


def test_first_message_creates_the_row(session):
    record_activity(session, "t-1", "周五四个人吃饭", "zh")
    row = row_of(session, "t-1")
    assert row.title == "周五四个人吃饭"


def test_later_activity_moves_updated_at_only(session):
    record_activity(session, "t-1", "first", "en")
    age(session, "t-1")
    record_activity(session, "t-1", "second", "en")
    row = row_of(session, "t-1")
    assert row.title == "first" and row.updated_at > PAST


def test_touch_without_a_row_does_nothing(session):
    record_activity(session, "t-none")
    assert row_of(session, "t-none") is None
    assert session.scalar(select(func.count()).select_from(Conversation)) == 0


def test_posting_a_message_creates_the_conversation(chat_env, client):
    tid = new_thread(client)
    assert row_of(chat_env.session, tid) is None
    sse(post_message(client, tid, "周五四个人吃饭"))
    assert row_of(chat_env.session, tid).title == "周五四个人吃饭"


def test_a_later_message_moves_updated_at(chat_env, client):
    tid = new_thread(client)
    sse(post_message(client, tid, "周五四个人吃饭"))
    age(chat_env.session, tid)
    sse(post_message(client, tid, "换一个"))
    assert moved(chat_env.session, tid)
    assert row_of(chat_env.session, tid).title == "周五四个人吃饭"


def test_resume_moves_updated_at(client, env):  # noqa: F811
    env.model.structured["ParsedRequest"] = [
        {"headcount": 2, "others_mentioned": True, "dishes": 1}
    ]
    tid = new_thread(client)
    events = sse(post_message(client, tid, "我和小王吃饭"))
    assert of(events, "interrupt")[0]["kind"] == "diners"
    age(env.session, tid)
    sse(post_resume(client, tid, {"selected": [env.me.id, env.wang.id]}))
    assert moved(env.session, tid)


def test_plan_edit_moves_updated_at(client, env):  # noqa: F811
    tid = planned_thread(client, env)
    age(env.session, tid)
    assert edit(client, tid, "remove", recipe_id=env.veg.id).status_code == 200
    assert moved(env.session, tid)


def test_refused_edit_does_not_move_updated_at(client, env):  # noqa: F811
    tid = planned_thread(client, env)
    age(env.session, tid)
    r = edit(client, tid, "remove", recipe_id=env.egg.id)
    assert r.status_code == 422
    assert not moved(env.session, tid)


def test_plan_save_moves_updated_at(client, env):  # noqa: F811
    tid = with_egg(client, env)
    age(env.session, tid)
    assert save(client, tid).status_code == 200
    assert moved(env.session, tid)


def test_list_put_and_confirm_move_updated_at(client, env):  # noqa: F811
    tid = with_egg(client, env)
    view = save(client, tid).json()["list"]
    plan_id = view["plan_id"]
    age(env.session, tid)
    body = {"items": view["items"], "removed_keys": [], "rev": view["rev"]}
    put = client.put(lists_url(tid, plan_id), json=body)
    assert put.status_code == 200, put.text
    assert moved(env.session, tid)
    age(env.session, tid)
    body["rev"] = put.json()["rev"]
    confirm = client.post(lists_url(tid, plan_id, "/confirm"), json=body)
    assert confirm.status_code == 200, confirm.text
    assert moved(env.session, tid)
