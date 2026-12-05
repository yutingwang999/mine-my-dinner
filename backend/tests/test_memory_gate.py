"""Messages that only state memory do not re-plan (T1.6 spec 6.3, added 2026-12-03)."""

import pytest
from sqlalchemy import select

from minemydinner.memory.conflict import PlanConflict, load_conflict_prompt, plan_conflicts
from minemydinner.memory.extraction import MemoryExtraction, RecentDish, load_memory_prompt
from minemydinner.memory.store import add_note, list_notes
from minemydinner.memory.turns import MEMORY_REPLY, NOT_FOUND_REPLY, memory_turn_reply
from minemydinner.models import MemoryWrite
from tests.agentfakes import ScriptedChatModel
from tests.planningfakes import L, make_recipe, stock
from tests.recipefakes import seeded  # noqa: F401
from tests.test_chat_api import install, names, new_thread, of, plan_model, post_message, sse

NO_MEMORY = {"items": []}
NOTE = {"type": "note", "dish": "清炒白菜", "recipe_id": None, "text": "咸了，减盐",
        "complaint": False, "action": "add"}
PREFERENCE = {"type": "preference", "text": "不太爱吃辣", "action": "add", "target": None}
RULE = {"type": "rule", "food": "香菜", "kind": "restriction"}


@pytest.fixture
def recipe(session, seeded):
    stock(session, "小白菜", level="plenty")
    dish = make_recipe(session, "清炒白菜", "vegetable dish", [L("小白菜")], servings=2)
    # A replacement of the same dish type: without one the swap question is not asked.
    make_recipe(session, "蒜蓉小白菜", "vegetable dish", [L("小白菜")], servings=2)
    return dish


def drop_replacement(session) -> None:
    from minemydinner.models import Recipe

    spare = session.scalar(select(Recipe).where(Recipe.title == "蒜蓉小白菜"))
    session.delete(spare)
    session.flush()


def prompt_calls(model: ScriptedChatModel, prompt: str) -> int:
    return sum(1 for call in model.sent if call and call[0].content == prompt)


def after_plan(
    client, tmp_path, session, recipe, extraction, reading="change", conflict=None, text=None,
    between=None,
):
    """A thread with one plan card, then one more message with the scripted extraction."""
    model = plan_model(recipe)
    model.structured["MemoryExtraction"] = [NO_MEMORY, extraction]
    model.structured["FollowUpReading"] = [{"kind": reading}]
    if conflict is not None:
        model.structured["PlanConflict"] = [conflict]
    install(tmp_path, session, model, "plan_then_adjust")
    tid = new_thread(client)
    sse(post_message(client, tid))
    if between is not None:
        between(tid)
    calls = len(model.sent)
    events = sse(post_message(client, tid, text or "第一个菜很咸"))
    return model, tid, events, len(model.sent) - calls


def test_extraction_schema_has_only_memory():
    assert "only_memory" in MemoryExtraction.model_json_schema()["properties"]
    assert MemoryExtraction(items=[]).only_memory is False
    assert "only_memory" in load_memory_prompt()
    assert "recipe_ids" in PlanConflict.model_json_schema()["properties"]
    assert load_conflict_prompt()


def test_feedback_after_plan_does_not_replan(client, tmp_path, session, recipe):
    extraction = {"items": [NOTE], "only_memory": True}
    model, tid, events, new_calls = after_plan(client, tmp_path, session, recipe, extraction)

    # A note that is not a complaint is stored and asks nothing.
    assert of(events, "message") == [{"role": "assistant", "text": "好的，记下了。"}]
    assert "plan" not in names(events)
    assert of(events, "memory")
    # Only the reader and the extraction ran: no planner, picker or parse call.
    assert new_calls == 2
    assert "progress" in names(events)
    assert {"step": "reply"} in of(events, "progress")


def test_preference_after_plan_asks_on_conflict(client, tmp_path, session, recipe):
    extraction = {"items": [PREFERENCE], "only_memory": True}
    model, tid, events, new_calls = after_plan(
        client, tmp_path, session, recipe, extraction, conflict={"recipe_ids": [recipe.id]},
        text="最近不太爱吃辣的",
    )

    assert of(events, "message") == [
        {
            "role": "assistant",
            "text": "好的，记下了。现在的方案里“清炒白菜”可能不合这个口味，要按这个调整吗？",
        }
    ]
    assert "plan" not in names(events)
    assert new_calls == 3
    assert prompt_calls(model, load_conflict_prompt()) == 1


def test_preference_question_in_english(client, tmp_path, session, recipe):
    extraction = {"items": [PREFERENCE], "only_memory": True}
    model = plan_model(recipe)
    model.structured["MemoryExtraction"] = [NO_MEMORY, extraction]
    model.structured["FollowUpReading"] = [{"kind": "change"}]
    model.structured["PlanConflict"] = [{"recipe_ids": [recipe.id]}]
    install(tmp_path, session, model, "plan_then_adjust")
    tid = new_thread(client)
    sse(post_message(client, tid, "dinner", "en"))
    events = sse(post_message(client, tid, "I am off spicy food lately", "en"))
    assert of(events, "message") == [
        {
            "role": "assistant",
            "text": "Got it. “清炒白菜” in the current plan may not suit this. "
            "Should I adjust the plan?",
        }
    ]


def test_preference_without_conflict_gets_the_plain_reply(client, tmp_path, session, recipe):
    extraction = {"items": [PREFERENCE], "only_memory": True}
    _, _, events, _ = after_plan(
        client, tmp_path, session, recipe, extraction, conflict={"recipe_ids": []}
    )
    assert of(events, "message") == [{"role": "assistant", "text": MEMORY_REPLY["zh"]}]
    assert "plan" not in names(events)


def test_conflict_ids_outside_card_dropped(client, tmp_path, session, recipe):
    extraction = {"items": [PREFERENCE], "only_memory": True}
    _, _, events, _ = after_plan(
        client, tmp_path, session, recipe, extraction,
        conflict={"recipe_ids": [recipe.id + 1000, recipe.id]},
    )
    [message] = of(events, "message")
    assert "“清炒白菜”" in message["text"] and "1" not in message["text"].replace("。", "")
    assert "plan" not in names(events)


def test_failed_conflict_call_means_no_question(client, tmp_path, session, recipe):
    extraction = {"items": [PREFERENCE], "only_memory": True}
    model = plan_model(recipe)
    model.structured["MemoryExtraction"] = [NO_MEMORY, extraction]
    model.structured["FollowUpReading"] = [{"kind": "change"}]
    install(tmp_path, session, model, "plan_then_adjust")  # no PlanConflict scripted: it fails
    tid = new_thread(client)
    sse(post_message(client, tid))
    events = sse(post_message(client, tid, "最近不太爱吃辣的"))
    assert of(events, "message") == [{"role": "assistant", "text": MEMORY_REPLY["zh"]}]


def test_mixed_message_still_replans(client, tmp_path, session, recipe):
    extraction = {"items": [NOTE], "only_memory": False}
    model, tid, events, _ = after_plan(
        client, tmp_path, session, recipe, extraction, reading="change", text="太咸了，换一个"
    )
    assert "plan" in names(events)
    assert MEMORY_REPLY["zh"] not in [m["text"] for m in of(events, "message")]
    assert prompt_calls(model, load_conflict_prompt()) == 0


def test_rule_is_not_gated(client, tmp_path, session, recipe):
    extraction = {"items": [RULE], "only_memory": True}
    _, _, events, _ = after_plan(
        client, tmp_path, session, recipe, extraction, reading="change", text="我不吃香菜"
    )
    assert "plan" in names(events)


def test_mixed_message_and_rule_replan_on_new_meal_too(client, tmp_path, session, recipe):
    mixed = {"items": [NOTE], "only_memory": False}
    _, _, events, _ = after_plan(client, tmp_path, session, recipe, mixed, reading="new_meal")
    assert "plan" in names(events)
    rule = {"items": [RULE], "only_memory": True}
    _, _, events, _ = after_plan(client, tmp_path, session, recipe, rule, reading="new_meal")
    assert "plan" in names(events)


def test_rule_mixed_with_a_note_is_not_gated(client, tmp_path, session, recipe):
    extraction = {"items": [NOTE, RULE], "only_memory": True}
    _, _, events, _ = after_plan(
        client, tmp_path, session, recipe, extraction, reading="new_meal"
    )
    assert "plan" in names(events)


def test_failed_extraction_keeps_decided_intent(client, tmp_path, session, recipe):
    model = plan_model(recipe)
    model.structured["FollowUpReading"] = [{"kind": "new_meal"}]
    install(tmp_path, session, model, "plan_then_adjust")
    tid = new_thread(client)
    sse(post_message(client, tid))
    del model.structured["MemoryExtraction"]
    events = sse(post_message(client, tid, "第一个菜很咸"))
    assert "plan" in names(events) and "error" not in names(events)


def test_accept_is_not_gated(client, tmp_path, session, recipe):
    extraction = {"items": [NOTE], "only_memory": True}
    _, _, events, _ = after_plan(client, tmp_path, session, recipe, extraction, reading="accept")
    assert "plan" not in names(events)
    assert MEMORY_REPLY["zh"] not in [m["text"] for m in of(events, "message")]


def test_no_card_plain_memory_reply(client, tmp_path, session, recipe):
    model = ScriptedChatModel(
        structured={
            "Intent": [{"intent": "plan"}],
            "MemoryExtraction": [{"items": [PREFERENCE], "only_memory": True}],
        }
    )
    install(tmp_path, session, model, "plan_then_adjust")
    tid = new_thread(client)
    events = sse(post_message(client, tid, "最近不太爱吃辣的"))
    assert of(events, "message") == [{"role": "assistant", "text": MEMORY_REPLY["zh"]}]
    assert "plan" not in names(events)
    assert prompt_calls(model, load_conflict_prompt()) == 0
    session.expire_all()
    assert session.scalar(select(MemoryWrite).where(MemoryWrite.thread_id == tid)) is not None


def test_a_good_rating_does_not_ask_to_swap(client, tmp_path, session, recipe):
    rating = {"type": "rating", "dish": "清炒白菜", "recipe_id": None, "score": 5}
    extraction = {"items": [rating], "only_memory": True}
    _, _, events, _ = after_plan(
        client, tmp_path, session, recipe, extraction, text="清炒白菜很好吃"
    )
    assert of(events, "message") == [{"role": "assistant", "text": MEMORY_REPLY["zh"]}]


def test_find_plan_conflicts_keeps_only_card_ids_once(tmp_path, session):
    from minemydinner.memory.conflict import find_plan_conflicts
    from minemydinner.memory.extraction import RecentDish
    from tests.agentfakes import make_llm_client
    from tests.planningfakes import rollback_session_factory

    model = ScriptedChatModel(structured={"PlanConflict": [{"recipe_ids": [999, 7, 7]}]})
    client = make_llm_client(tmp_path, rollback_session_factory(session), model)
    dishes = [
        RecentDish(recipe_id=7, title="辣子鸡", saved_on=None),
        RecentDish(recipe_id=8, title="清炒白菜", saved_on=None),
    ]
    assert find_plan_conflicts(client, "memory_conflict", ["不爱吃辣"], dishes) == [7]


UNKNOWN_NOTE = {"type": "note", "dish": "酸菜鱼", "recipe_id": None, "text": "少放盐",
                "complaint": False, "action": "add"}


def test_unknown_dish_only_gets_the_not_found_reply(client, tmp_path, session, recipe):
    extraction = {"items": [UNKNOWN_NOTE], "only_memory": True}
    _, _, events, _ = after_plan(
        client, tmp_path, session, recipe, extraction, text="酸菜鱼要少放盐"
    )
    assert of(events, "message") == [{"role": "assistant", "text": NOT_FOUND_REPLY["zh"]}]
    assert NOT_FOUND_REPLY["zh"] == "这道菜不在菜谱库里，所以没有记下。"
    assert "plan" not in names(events)


def test_not_found_reply_in_english(client, tmp_path, session, recipe):
    extraction = {"items": [UNKNOWN_NOTE], "only_memory": True}
    model = plan_model(recipe)
    model.structured["MemoryExtraction"] = [NO_MEMORY, extraction]
    model.structured["FollowUpReading"] = [{"kind": "change"}]
    install(tmp_path, session, model, "plan_then_adjust")
    tid = new_thread(client)
    sse(post_message(client, tid, "dinner", "en"))
    events = sse(post_message(client, tid, "less salt in the sauerkraut fish", "en"))
    assert of(events, "message") == [
        {"role": "assistant", "text": "That dish isn't in your library, so I didn't note it."}
    ]


def test_a_written_decision_keeps_the_memory_reply(client, tmp_path, session, recipe):
    preference = {"type": "preference", "text": "不太爱吃辣", "action": "add", "target": None}
    extraction = {"items": [UNKNOWN_NOTE, preference], "only_memory": True}
    _, _, events, _ = after_plan(
        client, tmp_path, session, recipe, extraction, conflict={"recipe_ids": []}
    )
    assert of(events, "message") == [{"role": "assistant", "text": MEMORY_REPLY["zh"]}]
    assert "plan" not in names(events)


def test_no_replacement_means_no_question(client, tmp_path, session, recipe):
    drop_replacement(session)
    extraction = {"items": [NOTE], "only_memory": True}
    _, _, events, _ = after_plan(client, tmp_path, session, recipe, extraction)
    assert of(events, "message") == [{"role": "assistant", "text": MEMORY_REPLY["zh"]}]
    assert "plan" not in names(events)


def test_no_replacement_for_a_preference_conflict_either(client, tmp_path, session, recipe):
    drop_replacement(session)
    extraction = {"items": [PREFERENCE], "only_memory": True}
    _, _, events, _ = after_plan(
        client, tmp_path, session, recipe, extraction, conflict={"recipe_ids": [recipe.id]}
    )
    assert of(events, "message") == [{"role": "assistant", "text": MEMORY_REPLY["zh"]}]


def test_only_dishes_with_a_replacement_are_named(client, tmp_path, session, recipe):
    from tests.agentfakes import final_proposal, tool_call

    stock(session, "五花肉", level="plenty")
    meat = make_recipe(session, "红烧肉", "meat dish", [L("五花肉", role="main")], servings=2)
    model = plan_model(recipe)
    model.replies = [
        tool_call("get_recipe", {"recipe_id": recipe.id}),
        final_proposal([recipe.id, meat.id]),
    ]
    model.structured["MemoryExtraction"] = [
        NO_MEMORY, {"items": [PREFERENCE], "only_memory": True}
    ]
    model.structured["FollowUpReading"] = [{"kind": "change"}]
    model.structured["PlanConflict"] = [{"recipe_ids": [recipe.id, meat.id]}]
    install(tmp_path, session, model, "plan_then_adjust")
    tid = new_thread(client)
    first = sse(post_message(client, tid))
    assert "plan" in names(first)
    events = sse(post_message(client, tid, "最近不太爱吃辣的"))
    [message] = of(events, "message")
    # The meat dish has no other meat dish to swap to; the vegetable dish has one.
    assert "“清炒白菜”" in message["text"] and "红烧肉" not in message["text"]


def test_a_failed_replacement_check_asks_as_before(
    client, tmp_path, session, recipe, monkeypatch
):
    from minemydinner.memory import conflict as conflict_module

    def boom(*_args, **_kwargs):
        raise RuntimeError("down")

    drop_replacement(session)
    monkeypatch.setattr(conflict_module, "search_recipes", boom)
    rating = {"type": "rating", "dish": "清炒白菜", "recipe_id": None, "score": 1}
    extraction = {"items": [rating], "only_memory": True}
    _, _, events, _ = after_plan(client, tmp_path, session, recipe, extraction)
    assert of(events, "message") == [
        {"role": "assistant", "text": "好的，记下了。要把“清炒白菜”换掉吗？"}
    ]


def add_by_hand(client, session):
    """Adds the spare vegetable dish to the card by hand (a locked dish); a third vegetable
    dish stays in the library as a replacement for either."""
    from minemydinner.models import Recipe
    from tests.test_plan_edits_api import edit

    make_recipe(session, "小白菜汤", "vegetable dish", [L("小白菜")], servings=2)
    spare = session.scalar(select(Recipe).where(Recipe.title == "蒜蓉小白菜"))

    def lock(tid):
        assert edit(client, tid, "add", recipe_id=spare.id, confirm=[]).status_code == 200

    return spare, lock


def test_preference_conflict_on_a_locked_dish_is_not_asked(client, tmp_path, session, recipe):
    spare, lock = add_by_hand(client, session)
    extraction = {"items": [PREFERENCE], "only_memory": True}
    _, _, events, _ = after_plan(
        client, tmp_path, session, recipe, extraction, conflict={"recipe_ids": [spare.id]},
        between=lock,
    )
    assert of(events, "message") == [{"role": "assistant", "text": MEMORY_REPLY["zh"]}]


def test_preference_names_only_the_unlocked_dish(client, tmp_path, session, recipe):
    spare, lock = add_by_hand(client, session)
    extraction = {"items": [PREFERENCE], "only_memory": True}
    _, _, events, _ = after_plan(
        client, tmp_path, session, recipe, extraction,
        conflict={"recipe_ids": [recipe.id, spare.id]}, between=lock,
    )
    [message] = of(events, "message")
    assert "“清炒白菜”" in message["text"] and "蒜蓉小白菜" not in message["text"]


def test_a_low_rating_on_a_locked_dish_still_asks_to_swap(client, tmp_path, session, recipe):
    spare, lock = add_by_hand(client, session)
    rating = {"type": "rating", "dish": "蒜蓉小白菜", "recipe_id": spare.id, "score": 1}
    extraction = {"items": [rating], "only_memory": True}
    _, _, events, _ = after_plan(client, tmp_path, session, recipe, extraction, between=lock)
    assert of(events, "message") == [
        {"role": "assistant", "text": "好的，记下了。要把“蒜蓉小白菜”换掉吗？"}
    ]


def restated(client, tmp_path, session, recipe, conflict_ids, between=None):
    """A thread whose active preference is restated ("same") after the plan."""
    from minemydinner.memory.store import add_taste_preference

    stored = add_taste_preference(client_store(), "不太爱吃辣", None)
    same = {"type": "preference", "text": "最近不太能吃辣了", "action": "same",
            "target": stored.key}
    extraction = {"items": [same], "only_memory": True}
    return after_plan(
        client, tmp_path, session, recipe, extraction, conflict={"recipe_ids": conflict_ids},
        text="最近不太能吃辣了", between=between,
    )


def client_store():
    from minemydinner.api.deps import get_store
    from minemydinner.main import app

    return app.dependency_overrides[get_store]()


def test_restated_preference_asks_on_conflict(client, tmp_path, session, recipe):
    model, _, events, _ = restated(client, tmp_path, session, recipe, [recipe.id])
    [message] = of(events, "message")
    assert message["text"].startswith("好的，记下了。现在的方案里“清炒白菜”")
    sent = [c for c in model.sent if c and c[0].content == load_conflict_prompt()]
    assert "不太爱吃辣" in sent[0][1].content


def test_restated_preference_without_conflict_gets_the_plain_reply(
    client, tmp_path, session, recipe
):
    _, _, events, _ = restated(client, tmp_path, session, recipe, [])
    assert of(events, "message") == [{"role": "assistant", "text": "好的，之前已经记过了。"}]


def test_restated_preference_on_a_locked_dish_gets_the_plain_reply(
    client, tmp_path, session, recipe
):
    spare, lock = add_by_hand(client, session)
    _, _, events, _ = restated(client, tmp_path, session, recipe, [spare.id], between=lock)
    assert of(events, "message") == [{"role": "assistant", "text": "好的，之前已经记过了。"}]


def line(kind, state, **extra):
    return {"kind": kind, "state": state, **extra}


CHOOSE = line("note", "choose", dish="酸菜鱼")
OFFERED = line("allergy", "offered")
WRITTEN_NOTE = line("note", "applied", recipe_id=1)
RATING = line("rating", "applied", recipe_id=1, score=4)
SAME_NOTE = line("note", "known", action="same", recipe_id=1)
REPLACED_NOTE = line("note", "applied", action="replaces", recipe_id=1)
KNOWN = line("rule", "known")
SAME = line("preference", "applied", action="same")
HINT = line("diet_word", "hint", food="素")


@pytest.mark.parametrize(
    "decisions, zh, en",
    [
        ([CHOOSE], "记给哪道菜？请在下面选。", "Which dish is it for? Choose below."),
        ([OFFERED], "要记为过敏吗？请在下面确认。", "Save it as an allergy? Confirm below."),
        (
            [CHOOSE, OFFERED],
            "记给哪道菜、要不要记为过敏，请在下面选。",
            "Pick the dish and confirm the allergy below.",
        ),
        ([KNOWN], "好的，之前已经记过了。", "Got it, I already had that."),
        ([SAME], "好的，之前已经记过了。", "Got it, I already had that."),
        ([KNOWN, SAME], "好的，之前已经记过了。", "Got it, I already had that."),
        # A hint was never stored, so "already had that" would be wrong for it alone.
        ([HINT], MEMORY_REPLY["zh"], MEMORY_REPLY["en"]),
        ([KNOWN, HINT], "好的，之前已经记过了。", "Got it, I already had that."),
        ([line("note", "not_found")], NOT_FOUND_REPLY["zh"], NOT_FOUND_REPLY["en"]),
        # Nothing written and nothing waits, but a line found no dish: not-found takes precedence.
        ([KNOWN, line("note", "not_found")], NOT_FOUND_REPLY["zh"], NOT_FOUND_REPLY["en"]),
        ([SAME, line("note", "not_found")], NOT_FOUND_REPLY["zh"], NOT_FOUND_REPLY["en"]),
        ([RATING], MEMORY_REPLY["zh"], MEMORY_REPLY["en"]),
        ([KNOWN, RATING], MEMORY_REPLY["zh"], MEMORY_REPLY["en"]),
        ([SAME_NOTE], "好的，之前已经记过了。", "Got it, I already had that."),
        ([SAME_NOTE, SAME], "好的，之前已经记过了。", "Got it, I already had that."),
        # A replacing note wrote something.
        ([REPLACED_NOTE], MEMORY_REPLY["zh"], MEMORY_REPLY["en"]),
        ([SAME_NOTE, REPLACED_NOTE], MEMORY_REPLY["zh"], MEMORY_REPLY["en"]),
    ],
)
def test_memory_turn_reply_follows_the_line_states(decisions, zh, en):
    assert memory_turn_reply(decisions, "zh") == zh
    assert memory_turn_reply(decisions, "en") == en


def test_written_note_and_waiting_choice_gets_waiting_reply():
    # A written line does not hide the line that still waits for the user.
    assert memory_turn_reply([WRITTEN_NOTE, CHOOSE], "zh") == "记给哪道菜？请在下面选。"


def test_rating_and_allergy_offer_gets_offer_reply():
    assert memory_turn_reply([RATING, OFFERED], "zh") == "要记为过敏吗？请在下面确认。"


def test_a_new_preference_is_not_already_known():
    new = line("preference", "applied", action="add")
    assert memory_turn_reply([SAME, new], "zh") == MEMORY_REPLY["zh"]


def test_non_complaint_note_asks_nothing(client, tmp_path, session, recipe):
    extraction = {"items": [NOTE], "only_memory": True}
    _, _, events, _ = after_plan(client, tmp_path, session, recipe, extraction)
    assert of(events, "message") == [{"role": "assistant", "text": "好的，记下了。"}]


def test_complaint_note_on_card_dish_asks_swap(client, tmp_path, session, recipe):
    extraction = {"items": [{**NOTE, "complaint": True}], "only_memory": True}
    _, _, events, _ = after_plan(client, tmp_path, session, recipe, extraction)
    assert of(events, "message") == [
        {"role": "assistant", "text": "好的，记下了。要把“清炒白菜”换掉吗？"}
    ]


def test_same_note_asks_nothing(client, tmp_path, session, recipe):
    add_note(client_store(), recipe.id, "咸了，减盐", "page", None)
    # The card's one dish is the only listed dish, so its note is n1.
    same = {**NOTE, "recipe_id": recipe.id, "text": "有点咸", "complaint": True,
            "action": "same", "target": "n1"}
    extraction = {"items": [same], "only_memory": True}
    _, _, events, _ = after_plan(client, tmp_path, session, recipe, extraction)
    assert of(events, "message") == [{"role": "assistant", "text": "好的，之前已经记过了。"}]
    assert [note.text for note in list_notes(client_store(), recipe.id)] == ["咸了，减盐"]


def _complaint(recipe_id, **extra):
    return {"kind": "note", "state": "applied", "action": "add", "recipe_id": recipe_id,
            "title": "x", "text": "太咸了", "complaint": True, "note_key": "k", **extra}


CARD = [RecentDish(recipe_id=1, title="清炒白菜", saved_on=None)]


def test_complaint_on_recent_not_card_asks_nothing():
    # Dish 2 is a recent dish, not on the card; no preference, so no model call (client None).
    assert plan_conflicts(None, "memory_conflict", [_complaint(2)], CARD) == []


def test_replacing_complaint_asks_and_a_known_or_unmarked_note_does_not():
    asks = [{"recipe_id": 1, "title": "清炒白菜", "reason": "dish"}]
    replaced = _complaint(1, action="replaces")
    assert plan_conflicts(None, "memory_conflict", [replaced], CARD) == asks
    known = _complaint(1, state="known", action="same")
    assert plan_conflicts(None, "memory_conflict", [known], CARD) == []
    unmarked = _complaint(1, complaint=None)
    assert plan_conflicts(None, "memory_conflict", [unmarked], CARD) == []


def test_low_rating_on_card_dish_still_asks(client, tmp_path, session, recipe):
    rating = {"type": "rating", "dish": "清炒白菜", "recipe_id": None, "score": 2}
    extraction = {"items": [rating], "only_memory": True}
    _, _, events, _ = after_plan(
        client, tmp_path, session, recipe, extraction, text="清炒白菜太难吃了"
    )
    assert of(events, "message") == [
        {"role": "assistant", "text": "好的，记下了。要把“清炒白菜”换掉吗？"}
    ]
