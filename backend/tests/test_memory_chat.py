"""The memory extraction beside each chat turn (T1.6 spec 6.3, 6.5): the reply to a
feedback-only message, the memory event and item, and which messages are extracted."""

import threading
import time

import pytest
from sqlalchemy import func, select

from minemydinner.agent.graph import OTHER_REPLY_EN
from minemydinner.agent.request import ACTION_MESSAGES, REPLAN_MESSAGE
from minemydinner.llm.client import AllModelsFailed, MonthlyCapExceeded
from minemydinner.memory.apply import MemoryTurn
from minemydinner.memory.extraction import load_memory_prompt
from minemydinner.memory import turns as turns_module
from minemydinner.memory.turns import MEMORY_REPLY, MemoryTurns
from minemydinner.models import DietaryRule, MemoryWrite, Rating
from tests.agentfakes import ScriptedChatModel
from tests.planningfakes import L, make_recipe, stock
from tests.recipefakes import by_zh, seeded  # noqa: F401
from tests.test_chat_api import (
    install,
    names,
    new_thread,
    of,
    plan_model,
    post_message,
    post_resume,
    sse,
)

NO_MEMORY = {"items": []}


@pytest.fixture
def recipe(session, seeded):
    stock(session, "小白菜", level="plenty")
    return make_recipe(session, "清炒白菜", "vegetable dish", [L("小白菜")], servings=2)


def items_of(client, tid) -> list[dict]:
    return client.get(f"/api/chat/threads/{tid}").json()["items"]


def memory_calls(model: ScriptedChatModel) -> int:
    prompt = load_memory_prompt()
    return sum(1 for call in model.sent if call and call[0].content == prompt)


def rows(session, tid) -> list[MemoryWrite]:
    session.expire_all()
    query = select(MemoryWrite).where(MemoryWrite.thread_id == tid).order_by(MemoryWrite.id)
    return list(session.scalars(query))


def test_feedback_only_message_replies_got_it_and_emits_memory(
    client, tmp_path, session, recipe
):
    rating = {"type": "rating", "dish": "清炒白菜", "recipe_id": None, "score": 2}
    model = ScriptedChatModel(
        structured={"Intent": [{"intent": "other"}], "MemoryExtraction": [{"items": [rating]}]}
    )
    install(tmp_path, session, model, "plan_then_adjust")
    tid = new_thread(client)

    events = sse(post_message(client, tid, "清炒白菜不好吃"))

    assert of(events, "message") == [{"role": "assistant", "text": MEMORY_REPLY["zh"]}]
    assert names(events)[-2:] == ["memory", "done"]
    [memory] = of(events, "memory")
    [row] = rows(session, tid)
    assert memory["type"] == "memory" and memory["write_id"] == row.id
    assert memory["user_index"] == 0
    [line] = memory["lines"]
    assert line["kind"] == "rating" and line["state"] == "applied" and line["score"] == 2
    assert session.get(Rating, recipe.id).score == 2

    items = items_of(client, tid)
    assert [item["type"] for item in items] == ["user", "memory", "assistant"]
    assert items[1] == memory
    assert items[2]["text"] == MEMORY_REPLY["zh"]


def test_feedback_reply_is_in_english_for_the_english_ui(client, tmp_path, session, recipe):
    rating = {"type": "rating", "dish": "清炒白菜", "recipe_id": None, "score": 5}
    model = ScriptedChatModel(
        structured={"Intent": [{"intent": "other"}], "MemoryExtraction": [{"items": [rating]}]}
    )
    install(tmp_path, session, model, "plan_then_adjust")
    events = sse(post_message(client, new_thread(client), "loved it", "en"))
    assert of(events, "message")[0]["text"] == MEMORY_REPLY["en"]


def test_other_message_without_memory_keeps_the_fixed_reply(client, tmp_path, session, recipe):
    model = ScriptedChatModel(
        structured={"Intent": [{"intent": "other"}], "MemoryExtraction": [NO_MEMORY]}
    )
    install(tmp_path, session, model, "plan_then_adjust")
    tid = new_thread(client)
    events = sse(post_message(client, tid, "hello", "en"))
    assert of(events, "message")[0]["text"] == OTHER_REPLY_EN
    assert "memory" not in names(events)
    assert memory_calls(model) == 1


def test_plain_request_has_no_memory_item(client, tmp_path, session, recipe):
    model = plan_model(recipe)
    model.structured["MemoryExtraction"] = [NO_MEMORY]
    install(tmp_path, session, model, "plan_then_adjust")
    tid = new_thread(client)

    events = sse(post_message(client, tid))

    assert "memory" not in names(events) and "plan" in names(events)
    assert rows(session, tid) == []
    assert memory_calls(model) == 1
    assert [item["type"] for item in items_of(client, tid)] == ["user", "assistant"]


def test_extraction_failure_leaves_turn_unchanged(client, tmp_path, session, recipe, caplog):
    # No scripted MemoryExtraction: the call fails inside the job (AllModelsFailed).
    with_memory = plan_model(recipe)
    install(tmp_path, session, with_memory, "plan_then_adjust")
    expected = sse(post_message(client, new_thread(client)))

    failing = plan_model(recipe)
    del failing.structured["MemoryExtraction"]
    install(tmp_path, session, failing, "plan_then_adjust")
    tid = new_thread(client)
    events = sse(post_message(client, tid))

    assert names(events) == names(expected)
    assert of(events, "message") == of(expected, "message")
    assert "error" not in names(events) and "plan" in names(events)
    assert rows(session, tid) == []
    [failure] = [r for r in caplog.records if r.getMessage() == "Memory extraction failed"]
    assert failure.exc_info[0] is AllModelsFailed


def test_monthly_cap_leaves_turn_unchanged(client, tmp_path, session, recipe, monkeypatch):
    def over_cap(*_args, **_kwargs):
        raise MonthlyCapExceeded("over")

    model = ScriptedChatModel(
        structured={"Intent": [{"intent": "other"}], "MemoryExtraction": [NO_MEMORY]}
    )
    install(tmp_path, session, model, "plan_then_adjust")
    monkeypatch.setattr(turns_module, "extract_memory", over_cap)
    tid = new_thread(client)

    events = sse(post_message(client, tid, "hello", "en"))

    assert names(events) == ["progress", "message", "done"]
    assert of(events, "progress") == [{"step": "reply"}]
    assert of(events, "message")[0]["text"] == OTHER_REPLY_EN
    assert rows(session, tid) == []


def test_memory_item_survives_a_question(client, tmp_path, session, recipe):
    rating = {"type": "rating", "dish": "清炒白菜", "recipe_id": None, "score": 4}
    model = plan_model(recipe)
    model.structured["MemoryExtraction"] = [{"items": [rating]}]
    install(tmp_path, session, model, None)
    tid = new_thread(client)

    first = sse(post_message(client, tid, "清炒白菜不错，今晚再吃什么", "zh"))

    assert of(first, "interrupt")[0] == {"kind": "request_style"}
    assert names(first)[-3:] == ["interrupt", "memory", "done"]
    sse(post_resume(client, tid, "ask_first"))
    assert "plan" in names(sse(post_resume(client, tid, "two dishes")))
    kinds = [item["type"] for item in items_of(client, tid)]
    assert kinds == ["user", "memory", "question", "question", "user", "assistant"]
    assert memory_calls(model) == 1


def test_memory_item_survives_card_interrupt(client, tmp_path, session, recipe):
    model = plan_model(recipe)
    model.structured["ParsedRequest"] = [{"headcount": 2, "others_mentioned": True}]
    rule = {"type": "rule", "food": "香菜", "kind": "restriction"}
    model.structured["MemoryExtraction"] = [{"items": [rule]}]
    install(tmp_path, session, model, "plan_then_adjust")
    tid = new_thread(client)

    first = sse(post_message(client, tid, "我不吃香菜，今晚我和朋友吃饭"))

    assert of(first, "interrupt")[0]["kind"] == "diners"
    assert names(first)[-3:] == ["interrupt", "memory", "done"]
    session.expire_all()
    coriander = by_zh(session, "香菜").id
    assert session.scalar(
        select(func.count()).select_from(DietaryRule).where(
            DietaryRule.ingredient_id == coriander
        )
    ) == 1
    assert [item["type"] for item in items_of(client, tid)] == ["user", "memory"]

    events = sse(post_resume(client, tid, None))

    assert "plan" in names(events) and "memory" not in names(events)
    kinds = [item["type"] for item in items_of(client, tid)]
    assert kinds[:2] == ["user", "memory"] and kinds[-1] == "assistant"
    assert kinds.count("memory") == 1
    assert memory_calls(model) == 1


def _own_proposed(events) -> list[dict]:
    [card] = of(events, "interrupt")
    [me] = [row for row in card["rows"] if row["is_self"]]
    return me["proposed"]


def _allergy_model(recipe, extraction) -> ScriptedChatModel:
    model = plan_model(recipe)
    model.structured["ParsedRequest"] = [
        {"self_rules": {"allergens": ["peanut"], "diet_words": []}}
    ]
    if extraction is None:
        del model.structured["MemoryExtraction"]
    else:
        model.structured["MemoryExtraction"] = [extraction]
    return model


def test_allergy_offered_by_memory_keeps_meal_tick_without_save(
    client, tmp_path, session, recipe
):
    offer = {"type": "rule", "food": "花生", "kind": "allergy"}
    model = _allergy_model(recipe, {"items": [offer]})
    install(tmp_path, session, model, "plan_then_adjust")

    events = sse(post_message(client, new_thread(client), "我对花生过敏"))

    [proposed] = _own_proposed(events)
    assert proposed["allergen"] == "peanut" and proposed["memory_line"] is True


def test_card_without_memory_result_unchanged(client, tmp_path, session, recipe):
    model = _allergy_model(recipe, None)
    install(tmp_path, session, model, "plan_then_adjust")

    events = sse(post_message(client, new_thread(client), "我对花生过敏"))

    [proposed] = _own_proposed(events)
    assert proposed["allergen"] == "peanut" and proposed["memory_line"] is False


def test_memory_item_follows_its_own_user_message(client, tmp_path, session, recipe):
    rating = {"type": "rating", "dish": "清炒白菜", "recipe_id": None, "score": 4}
    model = plan_model(recipe)
    model.structured["MemoryExtraction"] = [NO_MEMORY, {"items": [rating]}]
    model.structured["Intent"] = [{"intent": "plan"}]
    model.structured["FollowUpReading"] = [{"kind": "new_meal"}]
    install(tmp_path, session, model, "plan_then_adjust")
    tid = new_thread(client)
    sse(post_message(client, tid))
    second = sse(post_message(client, tid, "清炒白菜不错，明天再来一顿"))
    [memory] = of(second, "memory")
    assert memory["user_index"] == 1
    kinds = [item["type"] for item in items_of(client, tid)]
    assert kinds == ["user", "assistant", "user", "memory", "assistant"]


def test_earlier_messages_exclude_the_message_being_extracted(
    client, tmp_path, session, recipe
):
    model = plan_model(recipe)
    model.structured["MemoryExtraction"] = [NO_MEMORY]
    model.structured["Intent"] = [{"intent": "plan"}]
    model.structured["FollowUpReading"] = [{"kind": "new_meal"}]
    install(tmp_path, session, model, "plan_then_adjust")
    tid = new_thread(client)
    sse(post_message(client, tid, "今晚吃什么"))
    sse(post_message(client, tid, "第一个菜很咸"))
    prompt = load_memory_prompt()
    [_, second] = [call for call in model.sent if call and call[0].content == prompt]
    earlier, message = second[1].content.split("\n\nMessage: ")
    assert message == "第一个菜很咸"
    assert "- user: 今晚吃什么" in earlier
    assert "- assistant: [plan: 清炒白菜]" in earlier
    assert "第一个菜很咸" not in earlier


def test_action_and_resume_messages_are_not_extracted(client, tmp_path, session, recipe):
    model = plan_model(recipe)
    model.structured["MemoryExtraction"] = [NO_MEMORY]
    env = install(tmp_path, session, model, None)
    tid = new_thread(client)

    sse(post_message(client, tid, "dinner please", "en"))
    assert memory_calls(env.model) == 1
    # The style question's answer resumes the run: not extracted.
    assert "plan" in names(sse(post_resume(client, tid, "plan_then_adjust")))
    sse(post_message(client, tid, ACTION_MESSAGES["en"]["switch_to_shopping"], "en"))
    sse(post_message(client, tid, REPLAN_MESSAGE["zh"]))
    assert memory_calls(env.model) == 1


def test_deleting_conversation_deletes_memory_rows(client, tmp_path, session, recipe):
    rating = {"type": "rating", "dish": "清炒白菜", "recipe_id": None, "score": 2}
    model = ScriptedChatModel(
        structured={"Intent": [{"intent": "other"}], "MemoryExtraction": [{"items": [rating]}]}
    )
    install(tmp_path, session, model, "plan_then_adjust")
    tid, kept = new_thread(client), new_thread(client)
    sse(post_message(client, tid, "清炒白菜不好吃"))
    sse(post_message(client, kept, "清炒白菜不好吃"))
    assert len(rows(session, tid)) == 1

    assert client.delete(f"/api/conversations/{tid}").status_code == 204

    assert rows(session, tid) == []
    assert len(rows(session, kept)) == 1
    # The memory itself stays: only the write records of the conversation go.
    assert session.get(Rating, recipe.id).score == 2


# ---- MemoryTurns on a real executor (no database) ----


def test_wait_returns_the_job_turn():
    turns = MemoryTurns()
    turn = MemoryTurn(write_id=1, user_index=0, decisions=[{"kind": "rating"}])
    turns.start("t", lambda: turn)
    assert turns.wait("t", 5) == turn
    assert turns.pop("t") == turn
    assert turns.wait("t", 0.01) is None


def test_wait_times_out_without_raising():
    release = threading.Event()
    turns = MemoryTurns()
    try:
        turns.start("t", lambda: release.wait(5) and None)
        assert turns.wait("t", 0.05) is None
    finally:
        release.set()


def test_a_job_has_one_deadline_for_every_wait():
    release = threading.Event()
    turns = MemoryTurns(deadline_seconds=0.2)
    try:
        turns.start("t", lambda: release.wait(5) and None)
        began = time.monotonic()
        assert turns.wait("t", 20) is None
        assert 0.1 <= time.monotonic() - began < 2
        began = time.monotonic()
        assert turns.pop("t", 20) is None
        assert time.monotonic() - began < 0.1
    finally:
        release.set()


def test_a_late_job_logs_its_timeout_once(caplog):
    release = threading.Event()
    turns = MemoryTurns()
    try:
        turns.start("t", lambda: release.wait(5) and None)
        for _ in range(3):
            assert turns.wait("t", 0.01) is None
        late = [r for r in caplog.records if "did not finish" in r.getMessage()]
        assert len(late) == 1
    finally:
        release.set()


def test_a_failing_job_is_no_turn():
    def boom():
        raise RuntimeError("down")

    turns = MemoryTurns()
    turns.start("t", boom)
    assert turns.wait("t", 5) is None
    assert turns.pop("t") is None


def test_the_job_runs_in_a_copy_of_the_callers_context():
    import contextvars

    marker = contextvars.ContextVar("marker", default=None)
    marker.set("caller")
    turns = MemoryTurns()
    seen = []
    turns.start("t", lambda: seen.append(marker.get()))
    turns.wait("t", 5)
    assert seen == ["caller"]


def test_no_job_is_no_turn():
    assert MemoryTurns().pop("nothing", 0.01) is None
