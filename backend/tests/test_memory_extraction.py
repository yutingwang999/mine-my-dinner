from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import ValidationError

from minemydinner.memory.extraction import (
    MEMORY_PROMPT_VERSION,
    CONTEXT_TURNS,
    EARLIER_MAX_CHARS,
    MEMORY_SCHEMA_VERSION,
    NOTES_PER_DISH,
    PROMPT_DIR,
    RECENT_PLANS,
    EarlierMessage,
    MemoryContext,
    MemoryExtraction,
    NoteItem,
    RecentDish,
    context_block,
    extract_memory,
    load_memory_context,
    load_memory_prompt,
)
from minemydinner.memory.store import add_taste_preference, newest_notes
from minemydinner.settings import Settings, app_today, local_date
from minemydinner.models import MealPlan, MealPlanItem
from tests.agentfakes import ScriptedChatModel, make_llm_client
from tests.planningfakes import make_recipe, rollback_session_factory, rule, self_diner
from tests.recipefakes import seeded  # noqa: F401

SHANGHAI = Settings(_env_file=None, app_time_zone="Asia/Shanghai")


def _saved_plan(session, recipes, days_ago: int) -> MealPlan:
    plan = MealPlan(
        thread_id="t",
        constraints={},
        confirmed_at=datetime.now(UTC) - timedelta(days=days_ago),
    )
    session.add(plan)
    session.flush()
    for recipe in recipes:
        session.add(MealPlanItem(plan_id=plan.id, recipe_id=recipe.id, recipe_title=recipe.title))
    session.flush()
    return plan


def test_context_lists_recent_dishes_newest_first(session, seeded, memory_store):
    old = make_recipe(session, "老菜")
    older = make_recipe(session, "清炒白菜")
    newer = make_recipe(session, "红烧肉", "meat dish")
    _saved_plan(session, [old], days_ago=20)
    _saved_plan(session, [older], days_ago=3)
    newest = _saved_plan(session, [newer], days_ago=1)
    card = {"recipes": [{"id": older.id, "title": older.title}]}
    values = {"messages": [HumanMessage("hi", id="h"), AIMessage("plan", id="r")],
              "reply_plans": {"r": card}}

    # Read the stored values, as production does, not the in-memory UTC datetimes.
    session.flush()
    session.expire_all()

    context = load_memory_context(session, memory_store, values, "zh", SHANGHAI)

    assert [dish.recipe_id for dish in context.recent] == [newer.id, older.id]
    session.refresh(newest)
    assert context.recent[0].saved_on == local_date(newest.confirmed_at, SHANGHAI)
    assert context.conversation_dishes == [RecentDish(recipe_id=older.id, title="清炒白菜",
                                                      saved_on=None)]
    assert context.locale == "zh"


def test_context_keeps_only_the_newest_three_plans(session, seeded, memory_store):
    dishes = [make_recipe(session, f"菜{number}") for number in range(4)]
    for days_ago, dish in zip((4, 3, 2, 1), dishes, strict=True):
        _saved_plan(session, [dish], days_ago=days_ago)

    context = load_memory_context(session, memory_store, {}, "zh", SHANGHAI)

    assert RECENT_PLANS == 3
    assert [dish.recipe_id for dish in context.recent] == [d.id for d in dishes[:0:-1]]


def test_context_has_preferences_and_self_rules(session, seeded, memory_store):
    me = self_diner(session)
    rule(session, me.id, "dislike", ingredient="香菜")
    rule(session, me.id, "allergy", allergen="peanut")
    add_taste_preference(memory_store, "不爱吃辣", None)

    context = load_memory_context(session, memory_store, {}, "zh", SHANGHAI)

    assert [p.text for p in context.preferences] == ["不爱吃辣"]
    assert sorted(view.shown for view in context.rules) == sorted(["香菜", "花生"])
    assert context.conversation_dishes == []


def test_extract_sends_context_and_message(tmp_path, session, seeded, memory_store):
    preference = add_taste_preference(memory_store, "不爱吃辣", None)
    context = MemoryContext(
        locale="zh",
        today=date(2026, 12, 5),
        preferences=[preference],
        rules=[],
        recent=[RecentDish(recipe_id=41, title="红烧肉", saved_on=None)],
        conversation_dishes=[RecentDish(recipe_id=42, title="清炒白菜", saved_on=None)],
    )
    model = ScriptedChatModel(structured={"MemoryExtraction": [{"items": []}]})
    client = make_llm_client(tmp_path, rollback_session_factory(session), model)

    result = extract_memory(client, "memory", "红烧肉太咸了", context)

    assert result.parsed == MemoryExtraction(items=[])
    system, human = model.sent[-1]
    assert isinstance(system, SystemMessage)
    assert system.content == load_memory_prompt()
    assert preference.key in human.content
    assert "41" in human.content and "42" in human.content
    assert human.content.endswith("Message: 红烧肉太咸了")


def test_prompt_version_and_schema_version():
    assert MEMORY_PROMPT_VERSION == "memory_v3"
    assert len(MEMORY_SCHEMA_VERSION) == 12
    assert '"items": []' in load_memory_prompt()


# ---- earlier messages (Task 2b) ----


def _context_of(session, store, values) -> MemoryContext:
    return load_memory_context(session, store, values, "zh", SHANGHAI)


def test_earlier_keeps_the_last_three_exchanges_oldest_first(session, seeded, memory_store):
    messages = []
    for number in range(5):
        messages.append(HumanMessage(f"问题{number}", id=f"h{number}"))
        messages.append(AIMessage(f"回答{number}", id=f"a{number}"))
    # Tool calls and empty replies are skipped. The latest message is never in `values`:
    # the chat reads the thread before the run adds it (memory/turns.py).
    messages.insert(-1, ToolMessage("tool output", tool_call_id="x"))
    messages.insert(-1, AIMessage("", id="empty"))

    context = _context_of(session, memory_store, {"messages": messages})

    assert CONTEXT_TURNS == 3
    assert context.earlier == [
        EarlierMessage(role=role, text=f"{word}{number}")
        for number in (2, 3, 4)
        for role, word in (("user", "问题"), ("assistant", "回答"))
    ]


def test_earlier_messages_are_cut_at_200_characters(session, seeded, memory_store):
    long = "很" * 250
    exact = "好" * EARLIER_MAX_CHARS
    values = {"messages": [HumanMessage(long, id="h"), AIMessage(exact, id="a")]}

    context = _context_of(session, memory_store, values)

    assert EARLIER_MAX_CHARS == 200
    assert context.earlier[0].text == "很" * 200 + "…"
    assert context.earlier[1].text == exact


def test_a_card_reply_becomes_a_plan_line(session, seeded, memory_store):
    card = {"recipes": [{"id": 12, "title": "红烧肉"}, {"id": 15, "title": "清炒白菜"}]}
    values = {
        "messages": [HumanMessage("今晚吃什么", id="h"), AIMessage("这是你的晚餐计划……", id="r")],
        "reply_plans": {"r": card},
    }

    context = _context_of(session, memory_store, values)

    assert context.earlier[1] == EarlierMessage(role="assistant", text="[plan: 红烧肉, 清炒白菜]")


def test_extract_sends_the_earlier_block_and_the_card_order(tmp_path, session, seeded):
    context = MemoryContext(
        locale="zh",
        today=date(2026, 12, 5),
        preferences=[],
        rules=[],
        recent=[],
        conversation_dishes=[RecentDish(recipe_id=12, title="红烧肉", saved_on=None),
                             RecentDish(recipe_id=15, title="清炒白菜", saved_on=None)],
        earlier=[EarlierMessage(role="user", text="我不吃香菜"),
                 EarlierMessage(role="assistant", text="[plan: 红烧肉, 清炒白菜]")],
    )
    model = ScriptedChatModel(structured={"MemoryExtraction": [{"items": []}]})
    client = make_llm_client(tmp_path, rollback_session_factory(session), model)

    extract_memory(client, "memory", "第一个菜很咸", context)

    human = model.sent[-1][1].content
    assert "Earlier in this conversation (for understanding only; do not extract from these):" in (
        human
    )
    assert "- user: 我不吃香菜\n- assistant: [plan: 红烧肉, 清炒白菜]" in human
    assert "in the order shown on the card (dish 1, dish 2, ...)" in human
    assert human.index("- 12: 红烧肉") < human.index("- 15: 清炒白菜")
    assert human.endswith("Message: 第一个菜很咸")


def test_the_schema_version_with_only_memory():
    # Changed from 5701c56143ec when `only_memory` joined the schema (Task 6b), and from
    # 91aefd0f71dc when notes gained `complaint`, `action` and `target` (memory_v3).
    assert MEMORY_SCHEMA_VERSION == "b5fc5beb82e4"


def test_used_memory_prompts_are_frozen():
    import hashlib

    from minemydinner.memory.extraction import PROMPT_DIR

    # Each was used by records, so a change is a new version, never an edit: memory_v1 and
    # memory_v2 by memory_writes and llm_calls rows on the check database and in browser
    # checks; match_v1 and conflict_v1 by llm_calls rows of memory_match and memory_conflict.
    # memory_v3 by memory evaluation round 3 (runs/20261205T045754Z-dev).
    frozen = {
        "memory_v1": "1298669d565323427ba98e7ecc11eece224e4240325bbb209753167183191e1d",
        "memory_v2": "cd7fc690ac034eb6771081cd35e62efb731a6c71748b77809b8a056e30450fbb",
        "memory_v3": "9f89aad9aab3322f8595ce907f55a2e1b6ebaf55d260096f0ab435862bd06fe4",
        "match_v1": "72d64ec092108653e96c7a6f376bab0df56ff32e6ce78e6486b6f8b6de1e11ed",
        "conflict_v1": "e31b91fcecfa1bcf5de185ee622263fa03585c1dd174106fbfb439e5cd7b651e",
    }
    for version, digest in frozen.items():
        text = (PROMPT_DIR / f"{version}.md").read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(text).hexdigest() == digest, version


# ---- memory_v3: today, the time zone, dish notes, the note fields ----


def _put_note(store, recipe_id: int, key: str, text: str, minutes: int) -> None:
    created = datetime(2026, 12, 1, tzinfo=UTC) + timedelta(minutes=minutes)
    store.put(("recipe_notes", str(recipe_id)), key,
              {"text": text, "created_at": created.isoformat(), "source": "chat",
               "write_id": None})


def test_context_block_starts_with_today():
    context = MemoryContext(locale="zh", preferences=[], rules=[], recent=[],
                            conversation_dishes=[], today=date(2026, 12, 5))

    assert context_block(context).split("\n")[0] == "Today: 2026-12-05 (Saturday)"


def test_context_block_lists_dish_notes_with_labels(session, seeded, memory_store):
    first = make_recipe(session, "红烧肉", "meat dish")
    second = make_recipe(session, "清炒白菜")
    _saved_plan(session, [second], days_ago=2)
    _saved_plan(session, [first], days_ago=1)
    _put_note(memory_store, first.id, "key-old", "少放糖", minutes=1)
    _put_note(memory_store, first.id, "key-new", "咸了，减盐", minutes=2)
    _put_note(memory_store, second.id, "key-cabbage", "多放蒜", minutes=3)
    card = {"recipes": [{"id": second.id, "title": second.title}]}
    values = {"messages": [HumanMessage("hi", id="h"), AIMessage("plan", id="r")],
              "reply_plans": {"r": card}}

    context = load_memory_context(session, memory_store, values, "zh", SHANGHAI)
    block = context_block(context)

    assert [note.label for note in context.dish_notes[first.id]] == ["n1", "n2"]
    assert [note.key for note in context.dish_notes[first.id]] == ["key-new", "key-old"]
    assert [note.label for note in context.dish_notes[second.id]] == ["n3"]
    assert f"- {first.id}: 红烧肉 (saved " in block
    assert ")\n  - n1: 咸了，减盐\n  - n2: 少放糖\n" in block
    # The card's dish shows the same labels as in the recent list.
    assert block.count("  - n3: 多放蒜") == 2
    assert f"- {second.id}: 清炒白菜\n  - n3: 多放蒜" in block
    assert "key-" not in block


def test_dish_notes_newest_five(session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    _saved_plan(session, [dish], days_ago=1)
    for number in range(7):
        _put_note(memory_store, dish.id, f"k{number}", f"建议{number}", minutes=number)

    context = load_memory_context(session, memory_store, {}, "zh", SHANGHAI)

    assert NOTES_PER_DISH == 5
    assert [note.text for note in context.dish_notes[dish.id]] == [
        f"建议{number}" for number in (6, 5, 4, 3, 2)
    ]
    assert [note.key for note in newest_notes(memory_store, dish.id, 5)] == [
        f"k{number}" for number in (6, 5, 4, 3, 2)
    ]


def test_saved_on_uses_app_time_zone():
    late = datetime(2026, 12, 4, 15, 30, tzinfo=UTC)  # 23:30 in Shanghai
    early = datetime(2026, 12, 4, 16, 30, tzinfo=UTC)  # 00:30 the next day in Shanghai

    assert local_date(late, SHANGHAI) == date(2026, 12, 4)
    assert local_date(early, SHANGHAI) == date(2026, 12, 5)
    assert app_today(SHANGHAI) == datetime.now(ZoneInfo("Asia/Shanghai")).date()


def test_note_item_schema_fields():
    base = {"type": "note", "dish": "红烧肉", "recipe_id": 12, "text": "咸了，减盐"}
    with pytest.raises(ValidationError):
        NoteItem.model_validate(base)
    with pytest.raises(ValidationError):
        NoteItem.model_validate({**base, "complaint": True})
    with pytest.raises(ValidationError):
        NoteItem.model_validate({**base, "action": "add"})

    item = NoteItem.model_validate({**base, "complaint": True, "action": "add"})

    assert item.complaint is True and item.action == "add" and item.target is None
    assert NoteItem.model_validate(
        {**base, "complaint": False, "action": "same", "target": "n2"}
    ).target == "n2"


def test_memory_v3_is_the_version():
    assert MEMORY_PROMPT_VERSION == "memory_v3"
    expected = (PROMPT_DIR / "memory_v3.md").read_text(encoding="utf-8").removesuffix("\n")
    assert load_memory_prompt() == expected


def test_tests_run_in_a_fixed_zone():
    # conftest.py sets APP_TIME_ZONE so memory jobs (which call get_settings()) never depend
    # on the machine's zone.
    from minemydinner.settings import get_settings

    assert get_settings().app_time_zone == "Asia/Shanghai"
