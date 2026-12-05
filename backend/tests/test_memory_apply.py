from datetime import UTC, date, datetime, timedelta

import pytest
from langgraph.store.memory import InMemoryStore
from sqlalchemy import select

from minemydinner.llm.client import StructuredResult
from minemydinner.memory.apply import apply_extraction, client_memory, library_titles, resolve_dish
from minemydinner.memory.extraction import (
    MEMORY_PROMPT_VERSION,
    MemoryContext,
    MemoryExtraction,
    RecentDish,
    recent_dishes,
)
from minemydinner.memory.store import (
    add_note,
    add_taste_preference,
    list_notes,
    list_taste_preferences,
)
from minemydinner.models import DietaryRule, MealPlan, MealPlanItem, MemoryWrite, Rating
from minemydinner.settings import Settings, local_date
from tests.planningfakes import make_recipe, rule, self_diner
from tests.recipefakes import by_zh, count, seeded  # noqa: F401


def _context(store=None, recent=(), conversation=()) -> MemoryContext:
    return MemoryContext(
        today=date(2026, 12, 5),
        locale="zh",
        preferences=list_taste_preferences(store) if store is not None else [],
        rules=[],
        recent=list(recent),
        conversation_dishes=list(conversation),
    )


def _dish(recipe) -> RecentDish:
    return RecentDish(recipe_id=recipe.id, title=recipe.title, saved_on=None)


def _apply(session, store, items, context=None, text="message"):
    result = StructuredResult(
        MemoryExtraction.model_validate({"items": items}), "openai:test-model", False
    )
    return apply_extraction(
        session, store, "thread-1", 2, text, "zh", result, context or _context(store)
    )


def _rules(session, diner_id):
    return list(session.scalars(select(DietaryRule).where(DietaryRule.diner_id == diner_id)))


# ---- ratings and notes ----


def test_rating_upserts_and_keeps_previous(session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    context = _context(recent=[_dish(dish)])
    item = {"type": "rating", "dish": "红烧肉", "recipe_id": dish.id}

    first = _apply(session, memory_store, [{**item, "score": 4}], context)
    second = _apply(session, memory_store, [{**item, "score": 2}], context)

    assert session.get(Rating, dish.id).score == 2
    assert first.decisions[0]["previous"] is None
    assert second.decisions == [
        {"kind": "rating", "state": "applied", "recipe_id": dish.id, "title": "红烧肉",
         "score": 2, "previous": 4}
    ]


def test_note_is_saved_with_the_write_id(session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    item = {"type": "note", "dish": "红烧肉", "recipe_id": None, "text": "咸了，减盐",
            "complaint": False, "action": "add"}

    turn = _apply(session, memory_store, [item])

    [note] = list_notes(memory_store, dish.id)
    assert turn.decisions == [
        {"kind": "note", "state": "applied", "recipe_id": dish.id, "title": "红烧肉",
         "text": "咸了，减盐", "note_key": note.key}
    ]
    stored = memory_store.get(("recipe_notes", str(dish.id)), note.key)
    assert stored.value["write_id"] == turn.write_id


def test_note_equal_text_is_known(session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    add_note(memory_store, dish.id, "咸了，减盐", "page", None)
    item = {"type": "note", "dish": "红烧肉", "recipe_id": None, "text": " 咸了，减盐",
            "complaint": False, "action": "add"}

    turn = _apply(session, memory_store, [item])

    assert turn.decisions[0]["state"] == "known"
    assert turn.decisions[0]["kind"] == "note"
    assert len(list_notes(memory_store, dish.id)) == 1


# ---- preferences ----


def test_preference_add(session, seeded, memory_store):
    turn = _apply(session, memory_store, [
        {"type": "preference", "text": "最近不太爱吃甜的", "action": "add", "target": None}
    ])

    [added] = list_taste_preferences(memory_store)
    assert turn.decisions == [
        {"kind": "preference", "state": "applied", "action": "add", "text": "最近不太爱吃甜的",
         "key": added.key, "replaced_key": None, "replaced_text": None,
         "previous_confirmed_at": None}
    ]


def _aged(store, preference, confirmed_at="2026-01-01T00:00:00+00:00"):
    value = store.get(("preferences",), preference.key).value
    store.put(("preferences",), preference.key, {**value, "confirmed_at": confirmed_at})
    return next(p for p in list_taste_preferences(store) if p.key == preference.key)


def test_preference_same_restates(session, seeded, memory_store):
    old = _aged(memory_store, add_taste_preference(memory_store, "不爱吃辣", None))

    turn = _apply(session, memory_store, [
        {"type": "preference", "text": "不爱吃辣", "action": "same", "target": old.key}
    ])

    [kept] = list_taste_preferences(memory_store)
    assert kept.key == old.key and kept.confirmed_at > old.confirmed_at
    decision = turn.decisions[0]
    assert decision["action"] == "same" and decision["key"] == old.key
    assert decision["previous_confirmed_at"] == old.confirmed_at.isoformat()


def test_preference_replaces(session, seeded, memory_store):
    old = add_taste_preference(memory_store, "不爱吃辣", None)

    turn = _apply(session, memory_store, [
        {"type": "preference", "text": "最近爱吃辣", "action": "replaces", "target": old.key}
    ])

    [new] = list_taste_preferences(memory_store)
    assert new.text == "最近爱吃辣"
    assert turn.decisions == [
        {"kind": "preference", "state": "applied", "action": "replaces", "text": "最近爱吃辣",
         "key": new.key, "replaced_key": old.key, "replaced_text": "不爱吃辣",
         "previous_confirmed_at": None}
    ]
    replaced = memory_store.get(("preferences",), old.key).value
    assert replaced["status"] == "replaced" and replaced["replaced_by"] == new.key


def test_an_add_equal_to_an_active_preference_restates_it(session, seeded, memory_store):
    old = _aged(memory_store, add_taste_preference(memory_store, "不爱吃辣", None))

    turn = _apply(session, memory_store, [
        {"type": "preference", "text": " 不爱吃辣", "action": "add", "target": None}
    ])

    assert [p.key for p in list_taste_preferences(memory_store)] == [old.key]
    assert turn.decisions[0]["action"] == "same"
    assert turn.decisions[0]["previous_confirmed_at"] == "2026-01-01T00:00:00+00:00"


def test_replaces_equal_to_another_preference_restates_it(session, seeded, memory_store):
    target = add_taste_preference(memory_store, "不爱吃辣", None)
    other = _aged(memory_store, add_taste_preference(memory_store, "最近爱吃辣", None))

    turn = _apply(session, memory_store, [
        {"type": "preference", "text": "最近爱吃辣", "action": "replaces", "target": target.key}
    ])

    assert {p.key for p in list_taste_preferences(memory_store)} == {target.key, other.key}
    assert memory_store.get(("preferences",), target.key).value["status"] == "active"
    decision = turn.decisions[0]
    assert (decision["action"], decision["key"], decision["replaced_key"]) == (
        "same", other.key, None
    )


def test_unknown_target_is_add(session, seeded, memory_store):
    turn = _apply(session, memory_store, [
        {"type": "preference", "text": "爱吃酸的", "action": "replaces", "target": "nope"}
    ])

    [added] = list_taste_preferences(memory_store)
    assert turn.decisions[0]["action"] == "add"
    assert turn.decisions[0]["key"] == added.key
    assert turn.decisions[0]["replaced_key"] is None


# ---- rules ----


def test_rule_written_to_self_and_known_on_repeat(session, seeded, memory_store):
    me = self_diner(session)
    item = {"type": "rule", "food": "香菜", "kind": "restriction"}

    first = _apply(session, memory_store, [item])
    [row] = _rules(session, me.id)
    assert (row.rule_type, row.ingredient_id) == ("dietary restriction", by_zh(session, "香菜").id)
    assert first.decisions == [
        {"kind": "rule", "state": "applied", "rule_id": row.id,
         "rule_type": "dietary restriction", "ingredient_id": row.ingredient_id, "text": None,
         "shown": "香菜", "upgraded_from": None}
    ]

    second = _apply(session, memory_store, [{**item, "kind": "dislike"}])
    assert second.decisions[0]["state"] == "known"
    assert len(_rules(session, me.id)) == 1


def test_rule_unknown_food_is_a_text_rule(session, seeded, memory_store):
    me = self_diner(session)

    turn = _apply(session, memory_store, [
        {"type": "rule", "food": "某种不在词典的果子", "kind": "dislike"}
    ])

    [row] = _rules(session, me.id)
    assert (row.rule_type, row.text) == ("dislike", "某种不在词典的果子")
    assert turn.decisions[0]["shown"] == "某种不在词典的果子"


def test_allergy_is_offered_not_written(session, seeded, memory_store):
    me = self_diner(session)

    turn = _apply(session, memory_store, [{"type": "rule", "food": "花生", "kind": "allergy"}])

    assert _rules(session, me.id) == []
    assert turn.decisions == [
        {"kind": "allergy", "state": "offered", "food": "花生", "target": "allergen",
         "allergen": "peanut", "existing_rule_id": None, "existing_rule_type": None}
    ]


def test_allergy_english_allergen_name(session, seeded, memory_store):
    self_diner(session)
    turn = _apply(session, memory_store, [{"type": "rule", "food": " Tree Nut", "kind": "allergy"}])
    assert turn.decisions[0]["allergen"] == "tree nut"


def test_allergy_dictionary_food_targets_ingredient(session, seeded, memory_store):
    self_diner(session)

    turn = _apply(session, memory_store, [{"type": "rule", "food": "芒果", "kind": "allergy"}])

    assert turn.decisions == [
        {"kind": "allergy", "state": "offered", "food": "芒果", "target": "ingredient",
         "ingredient_id": by_zh(session, "芒果").id, "ingredient_name": "芒果",
         "existing_rule_id": None, "existing_rule_type": None}
    ]


def test_allergy_unknown_food_targets_text(session, seeded, memory_store):
    me = self_diner(session)

    turn = _apply(session, memory_store, [
        {"type": "rule", "food": "某种不在词典的果子", "kind": "allergy"}
    ])

    assert _rules(session, me.id) == []
    assert turn.decisions == [
        {"kind": "allergy", "state": "offered", "food": "某种不在词典的果子", "target": "text",
         "existing_rule_id": None, "existing_rule_type": None}
    ]


def test_allergy_known_when_rule_exists(session, seeded, memory_store):
    me = self_diner(session)
    saved = rule(session, me.id, "allergy", allergen="peanut")

    turn = _apply(session, memory_store, [{"type": "rule", "food": "花生", "kind": "allergy"}])

    assert turn.decisions == [
        {"kind": "allergy", "state": "known", "food": "花生", "target": "allergen",
         "allergen": "peanut", "existing_rule_id": saved.id,
         "existing_rule_type": "allergy"}
    ]


def test_restriction_upgrades_dislike(session, seeded, memory_store):
    me = self_diner(session)
    first = _apply(session, memory_store, [{"type": "rule", "food": "香菜", "kind": "dislike"}])

    second = _apply(session, memory_store, [
        {"type": "rule", "food": "香菜", "kind": "restriction"}
    ])

    [row] = _rules(session, me.id)
    assert row.id == first.decisions[0]["rule_id"] == second.decisions[0]["rule_id"]
    assert row.rule_type == "dietary restriction"
    assert second.decisions[0]["state"] == "applied"
    assert second.decisions[0]["rule_type"] == "dietary restriction"
    assert second.decisions[0]["upgraded_from"] == "dislike"


def test_dislike_over_restriction_is_known(session, seeded, memory_store):
    me = self_diner(session)
    rule(session, me.id, "dietary restriction", ingredient="香菜")

    turn = _apply(session, memory_store, [{"type": "rule", "food": "香菜", "kind": "dislike"}])

    assert turn.decisions[0]["state"] == "known"
    [row] = _rules(session, me.id)
    assert row.rule_type == "dietary restriction"


def test_allergy_over_dislike_is_offered(session, seeded, memory_store):
    me = self_diner(session)
    saved = rule(session, me.id, "dislike", ingredient="芒果")

    turn = _apply(session, memory_store, [{"type": "rule", "food": "芒果", "kind": "allergy"}])

    assert turn.decisions == [
        {"kind": "allergy", "state": "offered", "food": "芒果", "target": "ingredient",
         "ingredient_id": by_zh(session, "芒果").id, "ingredient_name": "芒果",
         "existing_rule_id": saved.id, "existing_rule_type": "dislike"}
    ]
    [row] = _rules(session, me.id)
    assert row.rule_type == "dislike"


def test_allergy_on_a_text_food_is_known_over_a_text_restriction(session, seeded, memory_store):
    me = self_diner(session)
    rule(session, me.id, "dietary restriction", text="某种不在词典的果子")

    turn = _apply(session, memory_store, [
        {"type": "rule", "food": "某种不在词典的果子", "kind": "allergy"}
    ])

    assert turn.decisions[0]["state"] == "known"


def test_diet_word_is_hint(session, seeded, memory_store):
    me = self_diner(session)

    turn = _apply(session, memory_store, [{"type": "rule", "food": "吃素", "kind": "restriction"}])

    assert turn.decisions == [{"kind": "diet_word", "state": "hint", "food": "吃素"}]
    assert _rules(session, me.id) == []


# ---- which dish ----


def test_exact_title_wins(session, seeded):
    first = make_recipe(session, "红烧肉", "meat dish")
    make_recipe(session, "红烧肉（快手版）", "meat dish")

    found = resolve_dish("红烧肉", None, _context(), library_titles(session))

    assert found.kind == "one"
    assert found.recipe.recipe_id == first.id


def test_contained_title_two_matches_choose(session, seeded):
    first = make_recipe(session, "红烧肉", "meat dish")
    second = make_recipe(session, "红烧肉（快手版）", "meat dish")

    found = resolve_dish("红烧", None, _context(), library_titles(session))

    assert found.kind == "choose"
    assert {dish.recipe_id for dish in found.candidates} == {first.id, second.id}


def test_recent_id_wins_over_name(session, seeded):
    dish = make_recipe(session, "红烧肉", "meat dish")
    recent = _dish(dish)

    found = resolve_dish("那个肉", dish.id, _context(recent=[recent]), library_titles(session))

    assert (found.kind, found.recipe) == ("one", recent)


def test_deictic_dish_uses_conversation_card(session, seeded, memory_store):
    card_dish = make_recipe(session, "清炒白菜")
    recent = make_recipe(session, "红烧肉", "meat dish")
    context = _context(recent=[_dish(recent)], conversation=[_dish(card_dish)])

    found = resolve_dish("这个菜", None, context, library_titles(session))
    assert (found.kind, found.recipe.recipe_id) == ("one", card_dish.id)

    turn = _apply(session, memory_store, [
        {"type": "rating", "dish": "", "recipe_id": None, "score": 5}
    ], context)
    assert turn.decisions[0]["recipe_id"] == card_dish.id


def test_deictic_dish_with_several_recent_dishes_is_a_choice(session, seeded, memory_store):
    one = make_recipe(session, "清炒白菜")
    two = make_recipe(session, "红烧肉", "meat dish")
    context = _context(recent=[_dish(one), _dish(two)])

    turn = _apply(session, memory_store, [
        {"type": "note", "dish": "这个菜", "recipe_id": None, "text": "少放油",
         "complaint": False, "action": "add"}
    ], context)

    assert turn.decisions == [
        {"kind": "note", "state": "choose", "dish": "这个菜", "text": "少放油",
         "complaint": False, "action": "add", "target": None,
         "candidates": [
             {"recipe_id": one.id, "title": "清炒白菜", "saved_on": None, "on_card": False},
             {"recipe_id": two.id, "title": "红烧肉", "saved_on": None, "on_card": False}]}
    ]
    assert list_notes(memory_store, one.id) == [] and list_notes(memory_store, two.id) == []


def _nameless_note(session, store, context):
    turn = _apply(session, store, [
        {"type": "note", "dish": "", "recipe_id": None, "text": "少放油",
         "complaint": False, "action": "add"}
    ], context)
    [decision] = turn.decisions
    return decision


def test_nameless_candidates_all_kept_with_plan(session, seeded, memory_store):
    plans = [date(2026, 12, 3), date(2026, 12, 3), date(2026, 12, 3), date(2026, 12, 1),
             date(2026, 12, 1), date(2026, 12, 1), date(2026, 11, 28), date(2026, 11, 28)]
    recent = [
        RecentDish(recipe_id=make_recipe(session, f"菜{index}").id, title=f"菜{index}",
                   saved_on=saved_on)
        for index, saved_on in enumerate(plans)
    ]

    decision = _nameless_note(session, memory_store, _context(recent=recent))

    assert decision["state"] == "choose"
    assert decision["candidates"] == [
        {"recipe_id": dish.recipe_id, "title": dish.title,
         "saved_on": dish.saved_on.isoformat(), "on_card": False}
        for dish in recent
    ]
    assert len(decision["candidates"]) == 8


def test_nameless_candidates_card_first(session, seeded, memory_store):
    card = [make_recipe(session, "清炒白菜"), make_recipe(session, "番茄蛋汤")]
    recent = make_recipe(session, "红烧肉", "meat dish")
    context = _context(
        recent=[RecentDish(recipe_id=recent.id, title="红烧肉", saved_on=date(2026, 12, 3))],
        conversation=[_dish(dish) for dish in card],
    )

    decision = _nameless_note(session, memory_store, context)

    assert decision["candidates"] == [
        {"recipe_id": dish.id, "title": dish.title, "saved_on": None, "on_card": True}
        for dish in card
    ]


def test_recent_dish_in_two_plans_listed_once(session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    other = make_recipe(session, "清炒白菜")
    plans = []
    for days_ago, recipes in ((3, [dish, other]), (1, [dish])):
        plan = MealPlan(
            thread_id="t", constraints={}, confirmed_at=datetime.now(UTC) - timedelta(days=days_ago)
        )
        session.add(plan)
        session.flush()
        for recipe in recipes:
            session.add(MealPlanItem(plan_id=plan.id, recipe_id=recipe.id, recipe_title=recipe.title))
        plans.append(plan)
    session.flush()
    session.expire_all()
    zone = Settings(_env_file=None, app_time_zone="Asia/Shanghai")
    older, newer = (local_date(plan.confirmed_at, zone).isoformat() for plan in plans)

    recent = recent_dishes(session, zone)
    decision = _nameless_note(session, memory_store, _context(recent=recent))

    assert [(item["recipe_id"], item["saved_on"]) for item in decision["candidates"]] == [
        (dish.id, newer), (other.id, older)
    ]


def test_unknown_dish_not_found_writes_nothing_but_row(session, seeded, memory_store):
    before = count(session, Rating)

    turn = _apply(session, memory_store, [
        {"type": "rating", "dish": "酸菜鱼", "recipe_id": None, "score": 2}
    ], text="酸菜鱼不好吃")

    assert count(session, Rating) == before
    assert turn.decisions == [{"kind": "rating", "state": "not_found", "dish": "酸菜鱼"}]
    row = session.get(MemoryWrite, turn.write_id)
    assert (row.thread_id, row.user_index, row.message, row.locale) == (
        "thread-1", 2, "酸菜鱼不好吃", "zh"
    )
    assert row.prompt_version == MEMORY_PROMPT_VERSION
    assert row.model == "openai:test-model"
    assert row.extraction["items"][0]["dish"] == "酸菜鱼"
    assert row.decisions == turn.decisions


class _FailingStore(InMemoryStore):
    def put(self, *args, **kwargs):
        raise RuntimeError("store down")


def test_a_failed_store_write_rolls_back_the_row_and_the_db_writes(session, seeded):
    me = self_diner(session)
    dish = make_recipe(session, "红烧肉", "meat dish")
    session.commit()
    ratings, rules, writes = count(session, Rating), len(_rules(session, me.id)), count(
        session, MemoryWrite
    )

    with pytest.raises(RuntimeError, match="store down"):
        _apply(session, _FailingStore(), [
            {"type": "rating", "dish": "红烧肉", "recipe_id": None, "score": 4},
            {"type": "rule", "food": "香菜", "kind": "restriction"},
            {"type": "note", "dish": "红烧肉", "recipe_id": None, "text": "少放盐",
             "complaint": False, "action": "add"},
        ])

    assert count(session, Rating) == ratings
    assert session.get(Rating, dish.id) is None
    assert len(_rules(session, me.id)) == rules
    assert count(session, MemoryWrite) == writes


def test_no_items_no_row(session, seeded, memory_store):
    before = count(session, MemoryWrite)
    assert _apply(session, memory_store, []) is None
    assert count(session, MemoryWrite) == before


def test_client_memory_numbers_the_lines(session, seeded, memory_store):
    turn = _apply(session, memory_store, [
        {"type": "rule", "food": "吃素", "kind": "restriction"},
        {"type": "preference", "text": "爱吃酸的", "action": "add", "target": None},
    ])

    shown = client_memory(session.get(MemoryWrite, turn.write_id))

    assert shown["type"] == "memory"
    assert (shown["write_id"], shown["user_index"]) == (turn.write_id, 2)
    assert [line["index"] for line in shown["lines"]] == [0, 1]
    assert shown["lines"][0]["kind"] == "diet_word"
