"""Fuzzy dish matching (spec 6.4, added 2026-12-03): code retrieval, then a matching model."""

from datetime import date

import pytest
from langchain_core.messages import SystemMessage

from minemydinner.llm.client import StructuredResult
from minemydinner.memory.apply import apply_extraction, library_titles, resolve_dish
from minemydinner.memory.extraction import MemoryContext, MemoryExtraction, RecentDish
from minemydinner.memory.matching import (
    MATCH_MIN_SCORE,
    MATCH_PROMPT_VERSION,
    MATCH_TOP_K,
    DishMatch,
    dictionary_aliases,
    dish_score,
    load_match_prompt,
    make_matcher,
    match_dish,
    normalize_dish_name,
    similar_recipes,
)
from minemydinner.memory.store import list_notes
from minemydinner.memory.turns import MATCH_TASK, memory_job
from minemydinner.models import Rating
from tests.agentfakes import ScriptedChatModel, make_llm_client
from tests.planningfakes import make_recipe, rollback_session_factory
from tests.recipefakes import seeded  # noqa: F401

MODEL = "openai:match-model"


def _context() -> MemoryContext:
    return MemoryContext(
        today=date(2026, 12, 5),
        locale="zh", preferences=[], rules=[], recent=[], conversation_dishes=[]
    )


def _answer(recipe_id, sure):
    """A matcher that answers the same, and keeps what it was asked."""
    asked = []

    def match(said, candidates):
        asked.append((said, [dish.recipe_id for dish in candidates]))
        return StructuredResult(DishMatch(recipe_id=recipe_id, sure=sure), MODEL, False)

    match.asked = asked
    return match


def _never(said, candidates):
    raise AssertionError("the matcher must not be called")


def _apply(session, store, items, matcher):
    result = StructuredResult(
        MemoryExtraction.model_validate({"items": items}), "openai:test-model", False
    )
    return apply_extraction(
        session, store, "thread-1", 2, "message", "zh", result, _context(), matcher=matcher
    )


# ---- retrieval ----


def test_alias_normalization(session, seeded):
    aliases = dictionary_aliases(session)

    said = normalize_dish_name("番茄炒蛋", aliases)
    title = normalize_dish_name("西红柿炒鸡蛋", aliases)

    assert title == "番茄炒鸡蛋"
    assert dish_score(said, title) >= MATCH_MIN_SCORE
    assert normalize_dish_name(" 红烧肉（快手版） ", aliases) == "红烧肉"
    assert normalize_dish_name("Tomatoes (quick)", aliases) == "tomato"


def test_similar_recipes_top_k_and_threshold(session, seeded):
    titles = ["番茄炒蛋", "西红柿炒鸡蛋", "番茄炒蛋饭", "番茄蛋汤", "番茄炒鸡蛋盖饭", "番茄鸡蛋面"]
    made = {title: make_recipe(session, title).id for title in titles}
    unrelated = make_recipe(session, "清蒸鲈鱼")

    found = similar_recipes(session, "番茄炒蛋")

    assert len(found) == MATCH_TOP_K == 5
    assert found[0].recipe_id == made["番茄炒蛋"]
    assert {dish.title for dish in found} == set(titles) - {"番茄鸡蛋面"}
    assert unrelated.id not in {dish.recipe_id for dish in found}


# ---- resolve_dish ----


def test_exact_single_skips_matcher(session, seeded):
    dish = make_recipe(session, "红烧肉", "meat dish")
    make_recipe(session, "红烧肉（快手版）", "meat dish")

    found = resolve_dish("红烧肉", None, _context(), library_titles(session), matcher=_never)

    assert (found.kind, found.recipe.recipe_id, found.matched_from) == ("one", dish.id, None)


def test_single_containing_title_goes_to_matcher(session, seeded, memory_store):
    dish = make_recipe(session, "鱼香肉丝", "meat dish")
    matcher = _answer(dish.id, False)

    found = resolve_dish("鱼", None, _context(), library_titles(session), matcher=matcher)
    turn = _apply(session, memory_store, [
        {"type": "note", "dish": "鱼", "recipe_id": None, "text": "太咸了",
         "complaint": False, "action": "add"}
    ], matcher)

    assert matcher.asked == [("鱼", [dish.id]), ("鱼", [dish.id])]
    assert found.kind == "choose"
    assert [item.recipe_id for item in found.candidates] == [dish.id]
    assert [(line["state"], line["dish"]) for line in turn.decisions] == [("choose", "鱼")]
    assert list_notes(memory_store, dish.id) == []


def test_single_containing_title_sure_match_is_written_with_said(session, seeded, memory_store):
    dish = make_recipe(session, "鱼香肉丝", "meat dish")

    turn = _apply(session, memory_store, [
        {"type": "note", "dish": "鱼", "recipe_id": None, "text": "太咸了",
         "complaint": False, "action": "add"}
    ], _answer(dish.id, True))

    [decision] = turn.decisions
    assert (decision["state"], decision["recipe_id"]) == ("applied", dish.id)
    assert decision["said"] == "鱼"
    assert decision["match"] == {"prompt_version": MATCH_PROMPT_VERSION, "model": MODEL}
    assert [note.text for note in list_notes(memory_store, dish.id)] == ["太咸了"]


def test_exact_title_still_single(session, seeded):
    dish = make_recipe(session, "红烧肉", "meat dish")
    make_recipe(session, "红烧肉炖土豆", "meat dish")

    found = resolve_dish("红烧肉", None, _context(), library_titles(session), matcher=_never)

    assert (found.kind, found.recipe.recipe_id) == ("one", dish.id)


def test_latin_name_matches_whole_words(session, seeded):
    make_recipe(session, "Garlic Eggplant")
    scrambled = make_recipe(session, "Scrambled Eggs")
    fried = make_recipe(session, "Egg Fried Rice")

    found = library_titles(session)("egg")

    # A whole word, case folded; a plural ("Eggs") counts, a longer word ("Eggplant") does not.
    assert found.single is None
    assert {dish.recipe_id for dish in found.candidates} == {scrambled.id, fried.id}


def test_mixed_script_name_is_plain_containment(session, seeded):
    wings = make_recipe(session, "BBQ鸡翅饭")
    make_recipe(session, "BBQ Ribs")

    found = library_titles(session)("BBQ鸡翅")

    # A name with a Chinese character is plain containment, even beside Latin letters.
    assert found.single is None
    assert [dish.recipe_id for dish in found.candidates] == [wings.id]


def test_chinese_name_inside_two_titles(session, seeded, memory_store):
    spicy = make_recipe(session, "鱼香肉丝", "meat dish")
    steamed = make_recipe(session, "清蒸鱼", "meat dish")

    unsure = _apply(session, memory_store, [
        {"type": "note", "dish": "鱼", "recipe_id": None, "text": "太咸了",
         "complaint": False, "action": "add"}
    ], _answer(spicy.id, False))
    without_matcher = _apply(session, memory_store, [
        {"type": "note", "dish": "鱼", "recipe_id": None, "text": "太咸了",
         "complaint": False, "action": "add"}
    ], None)

    for turn in (unsure, without_matcher):
        [decision] = turn.decisions
        assert decision["state"] == "choose"
        assert {item["recipe_id"] for item in decision["candidates"]} == {spicy.id, steamed.id}
    assert list_notes(memory_store, spicy.id) == [] and list_notes(memory_store, steamed.id) == []


def test_sure_match_applies_and_records_said(session, seeded, memory_store):
    dish = make_recipe(session, "土豆炖牛肉", "meat dish")
    matcher = _answer(dish.id, True)

    turn = _apply(session, memory_store, [
        {"type": "rating", "dish": "土豆烧牛肉", "recipe_id": None, "score": 5}
    ], matcher)

    assert session.get(Rating, dish.id).score == 5
    assert matcher.asked == [("土豆烧牛肉", [dish.id])]
    assert turn.decisions == [
        {"kind": "rating", "state": "applied", "recipe_id": dish.id, "title": "土豆炖牛肉",
         "score": 5, "previous": None, "said": "土豆烧牛肉",
         "match": {"prompt_version": MATCH_PROMPT_VERSION, "model": MODEL}}
    ]


def test_sure_match_on_a_note_records_said(session, seeded, memory_store):
    dish = make_recipe(session, "土豆炖牛肉", "meat dish")

    turn = _apply(session, memory_store, [
        {"type": "note", "dish": "土豆烧牛肉", "recipe_id": None, "text": "多炖一会",
         "complaint": False, "action": "add"}
    ], _answer(dish.id, True))

    decision = turn.decisions[0]
    assert (decision["state"], decision["recipe_id"]) == ("applied", dish.id)
    assert decision["said"] == "土豆烧牛肉"
    assert decision["match"] == {"prompt_version": "match_v1", "model": MODEL}


def test_unsure_match_asks_user(session, seeded, memory_store):
    stew = make_recipe(session, "土豆炖牛肉", "meat dish")
    braise = make_recipe(session, "红烧牛肉", "meat dish")

    turn = _apply(session, memory_store, [
        {"type": "rating", "dish": "土豆烧牛肉", "recipe_id": None, "score": 4}
    ], _answer(stew.id, False))

    assert session.get(Rating, stew.id) is None
    [decision] = turn.decisions
    assert set(decision) == {"kind", "state", "dish", "score", "candidates"}
    assert (decision["kind"], decision["state"], decision["dish"], decision["score"]) == (
        "rating", "choose", "土豆烧牛肉", 4
    )
    assert {item["recipe_id"] for item in decision["candidates"]} == {stew.id, braise.id}
    assert all(
        set(item) == {"recipe_id", "title", "saved_on", "on_card"}
        for item in decision["candidates"]
    )
    assert all(item["saved_on"] is None and item["on_card"] is False
               for item in decision["candidates"])


def test_contained_matches_are_ranked_and_sent_to_the_matcher(session, seeded):
    far = make_recipe(session, "红烧肉配米饭和青菜", "meat dish")
    near = make_recipe(session, "红烧肉（快手版）", "meat dish")
    matcher = _answer(near.id, True)

    found = resolve_dish("红烧肉", None, _context(), library_titles(session), matcher=matcher)

    assert matcher.asked == [("红烧肉", [near.id, far.id])]
    assert (found.kind, found.recipe.recipe_id, found.matched_from) == ("one", near.id, "红烧肉")


def test_candidates_without_a_matcher_are_a_choice(session, seeded):
    dish = make_recipe(session, "土豆炖牛肉", "meat dish")

    found = resolve_dish("土豆烧牛肉", None, _context(), library_titles(session))

    assert found.kind == "choose"
    assert [item.recipe_id for item in found.candidates] == [dish.id]


def test_rejected_match_not_found(session, seeded, memory_store):
    make_recipe(session, "红烧鱼", "meat dish")

    turn = _apply(session, memory_store, [
        {"type": "rating", "dish": "红烧肉", "recipe_id": None, "score": 2}
    ], _answer(None, True))

    assert turn.decisions == [{"kind": "rating", "state": "not_found", "dish": "红烧肉"}]


def test_id_outside_candidates_asks_user(session, seeded, memory_store):
    dish = make_recipe(session, "土豆炖牛肉", "meat dish")
    other = make_recipe(session, "清蒸鲈鱼", "meat dish")

    turn = _apply(session, memory_store, [
        {"type": "rating", "dish": "土豆烧牛肉", "recipe_id": None, "score": 5}
    ], _answer(other.id, True))

    assert session.get(Rating, other.id) is None
    assert turn.decisions[0]["state"] == "choose"
    assert turn.decisions[0]["candidates"] == [
        {"recipe_id": dish.id, "title": "土豆炖牛肉", "saved_on": None, "on_card": False}
    ]


def test_failed_match_asks_user(session, seeded, memory_store):
    dish = make_recipe(session, "土豆炖牛肉", "meat dish")

    turn = _apply(session, memory_store, [
        {"type": "note", "dish": "土豆烧牛肉", "recipe_id": None, "text": "多炖一会",
         "complaint": False, "action": "add"}
    ], lambda said, candidates: None)

    assert turn.decisions == [
        {"kind": "note", "state": "choose", "dish": "土豆烧牛肉", "text": "多炖一会",
         "complaint": False, "action": "add", "target": None,
         "candidates": [
            {"recipe_id": dish.id, "title": "土豆炖牛肉", "saved_on": None, "on_card": False}]}
    ]


class _Failing:
    def invoke_structured(self, task, messages, schema):
        raise RuntimeError("model down")


def test_make_matcher_turns_a_failed_call_into_none(caplog):
    matcher = make_matcher(_Failing(), MATCH_TASK)

    assert matcher("土豆烧牛肉", [RecentDish(recipe_id=1, title="土豆炖牛肉", saved_on=None)]) is None
    assert "Dish matching failed" in caplog.text


def test_no_candidates_no_model_call(session, seeded, memory_store):
    make_recipe(session, "红烧肉", "meat dish")

    turn = _apply(session, memory_store, [
        {"type": "rating", "dish": "酸菜鱼", "recipe_id": None, "score": 2}
    ], _never)

    assert turn.decisions == [{"kind": "rating", "state": "not_found", "dish": "酸菜鱼"}]


# ---- the model call ----


def test_match_dish_sends_said_and_candidates(tmp_path, session, seeded):
    model = ScriptedChatModel(structured={"DishMatch": [{"recipe_id": 7, "sure": True}]})
    client = make_llm_client(tmp_path, rollback_session_factory(session), model)
    candidates = [
        RecentDish(recipe_id=7, title="土豆炖牛肉", saved_on=None),
        RecentDish(recipe_id=8, title="红烧牛肉", saved_on=None),
    ]

    result = match_dish(client, MATCH_TASK, "土豆烧牛肉", candidates)

    assert result.parsed == DishMatch(recipe_id=7, sure=True)
    system, human = model.sent[-1]
    assert isinstance(system, SystemMessage)
    assert system.content == load_match_prompt()
    assert "- 7: 土豆炖牛肉" in human.content and "- 8: 红烧牛肉" in human.content
    assert "土豆烧牛肉" in human.content


def test_match_prompt_version():
    assert MATCH_PROMPT_VERSION == "match_v1"
    prompt = load_match_prompt()
    assert "西红柿" in prompt and "土豆烧牛肉" in prompt


class _JobClient:
    """Extracts one rating, then matches it sure; keeps the tasks it was called with."""

    def __init__(self, recipe_id):
        self.recipe_id = recipe_id
        self.tasks = []

    def invoke_structured(self, task, messages, schema):
        self.tasks.append((task, schema.__name__))
        if schema is MemoryExtraction:
            item = {"type": "rating", "dish": "土豆烧牛肉", "recipe_id": None, "score": 4}
            return StructuredResult(schema(items=[item]), "fake:memory", False)
        return StructuredResult(DishMatch(recipe_id=self.recipe_id, sure=True), MODEL, False)


def test_the_job_matches_with_the_memory_match_task(session, seeded, memory_store):
    dish = make_recipe(session, "土豆炖牛肉", "meat dish")
    session.flush()
    client = _JobClient(dish.id)

    job = memory_job(
        rollback_session_factory(session), client, memory_store, "thread-1", 0,
        "土豆烧牛肉很好吃", "zh", {},
    )
    turn = job()

    assert MATCH_TASK == "memory_match"
    assert client.tasks == [("memory", "MemoryExtraction"), ("memory_match", "DishMatch")]
    assert turn.decisions[0]["said"] == "土豆烧牛肉"
    assert turn.decisions[0]["recipe_id"] == dish.id


@pytest.mark.parametrize("left, right", [("", ""), ("红烧肉", "")])
def test_empty_names_score_zero(left, right):
    assert dish_score(left, right) == 0.0


# ---- the job keeps saved friends' nicknames out of every model call ----


def _friend_job(tmp_path, session, memory_store, model, values, text):
    from minemydinner.agent.labels import replace_nicknames, restore_labels
    from minemydinner.models import Diner

    session.add(Diner(display_name="小王", is_self=False))
    session.flush()
    factory = rollback_session_factory(session)
    client = make_llm_client(
        tmp_path, factory, model, pre_hooks=(replace_nicknames,), post_hooks=(restore_labels,)
    )
    return memory_job(factory, client, memory_store, "thread-1", 0, text, "zh", values)


def _sent_with(model: ScriptedChatModel, prompt: str) -> list[str]:
    return [
        "\n".join(str(message.content) for message in call)
        for call in model.sent
        if call and call[0].content == prompt
    ]


def test_the_conflict_call_never_sees_a_nickname(tmp_path, session, seeded, memory_store):
    from langchain_core.messages import AIMessage

    from minemydinner.memory.conflict import load_conflict_prompt

    dish = make_recipe(session, "清炒白菜", "vegetable dish")
    session.flush()
    model = ScriptedChatModel(structured={
        "MemoryExtraction": [{
            "items": [{"type": "preference", "text": "Diner 2不太爱吃辣", "action": "add",
                       "target": None}],
            "only_memory": True,
        }],
        "PlanConflict": [{"recipe_ids": [dish.id]}],
    })
    values = {
        "messages": [AIMessage(content="plan", id="r1")],
        "reply_plans": {"r1": {"recipes": [{"id": dish.id, "title": "清炒白菜"}]}},
    }

    turn = _friend_job(tmp_path, session, memory_store, model, values, "小王不太爱吃辣")()

    sent = _sent_with(model, load_conflict_prompt())
    assert len(sent) == 1
    assert "小王" not in sent[0]
    assert "Diner 2" in sent[0]
    assert turn.conflicts and turn.conflicts[0]["recipe_id"] == dish.id


def test_the_matching_call_never_sees_a_nickname(tmp_path, session, seeded, memory_store):
    dish = make_recipe(session, "土豆炖牛肉", "meat dish")
    make_recipe(session, "土豆烧牛腩", "meat dish")
    session.flush()
    model = ScriptedChatModel(structured={
        "MemoryExtraction": [{
            "items": [{"type": "rating", "dish": "Diner 2的土豆烧牛肉", "recipe_id": None,
                       "score": 4}],
        }],
        "DishMatch": [{"recipe_id": dish.id, "sure": True}],
    })

    _friend_job(tmp_path, session, memory_store, model, {}, "小王的土豆烧牛肉很好吃")()

    sent = _sent_with(model, load_match_prompt())
    assert len(sent) == 1
    assert "小王" not in sent[0]
    assert "Diner 2" in sent[0]
