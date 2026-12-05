from datetime import date

from sqlalchemy import select

from minemydinner.llm.client import StructuredResult
from minemydinner.memory.apply import apply_extraction
from minemydinner.memory.extraction import (
    MemoryContext,
    MemoryExtraction,
    RecentDish,
    labelled_dish_notes,
)
from minemydinner.memory.store import (
    add_note,
    add_taste_preference,
    list_notes,
    list_taste_preferences,
    replace_taste_preference,
)
from minemydinner.models import DietaryRule, MemoryWrite, Rating
from tests.planningfakes import make_recipe, rule, self_diner
from tests.recipefakes import by_zh, seeded  # noqa: F401


def _context(recent=(), store=None) -> MemoryContext:
    return MemoryContext(
        today=date(2026, 12, 5),
        locale="zh", preferences=[], rules=[], recent=list(recent), conversation_dishes=[],
        dish_notes=labelled_dish_notes(store, list(recent)) if store is not None else {},
    )


def _dish(recipe) -> RecentDish:
    return RecentDish(recipe_id=recipe.id, title=recipe.title, saved_on=None)


def _apply(session, store, items, context=None):
    result = StructuredResult(
        MemoryExtraction.model_validate({"items": items}), "openai:test-model", False
    )
    return apply_extraction(
        session, store, "thread-1", 0, "message", "zh", result, context or _context()
    )


def _rules(session, diner_id):
    return list(session.scalars(select(DietaryRule).where(DietaryRule.diner_id == diner_id)))


def _line(client, write_id, index, action, body=None):
    return client.post(f"/api/memory/writes/{write_id}/lines/{index}/{action}", json=body)


def _stored(session, write_id):
    session.expire_all()
    return session.get(MemoryWrite, write_id).decisions


def _rate(session, store, recipe, score):
    item = {"type": "rating", "dish": recipe.title, "recipe_id": recipe.id, "score": score}
    return _apply(session, store, [item], _context([_dish(recipe)]))


def _choose_turn(session, store, item):
    one = make_recipe(session, "清炒白菜")
    two = make_recipe(session, "红烧肉", "meat dish")
    turn = _apply(session, store, [item], _context([_dish(one), _dish(two)]))
    assert turn.decisions[0]["state"] == "choose"
    return turn, one, two


# ---- undo ----


def test_undo_rating_restores_previous(client, session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    _rate(session, memory_store, dish, 4)
    turn = _rate(session, memory_store, dish, 2)

    response = _line(client, turn.write_id, 0, "undo")

    assert response.status_code == 200
    body = response.json()
    assert body["type"] == "memory" and body["write_id"] == turn.write_id
    assert body["lines"][0]["state"] == "undone" and body["lines"][0]["index"] == 0
    session.expire_all()
    assert session.get(Rating, dish.id).score == 4
    assert _stored(session, turn.write_id)[0]["state"] == "undone"


def test_undo_first_rating_deletes_the_row(client, session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    turn = _rate(session, memory_store, dish, 4)

    assert _line(client, turn.write_id, 0, "undo").status_code == 200

    session.expire_all()
    assert session.get(Rating, dish.id) is None


def test_undo_rating_changed_since_refused(client, session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    turn = _rate(session, memory_store, dish, 4)
    client.put(f"/api/memory/recipes/{dish.id}/rating", json={"score": 5})

    response = _line(client, turn.write_id, 0, "undo")

    assert response.status_code == 409 and response.json()["code"] == "memory_changed"
    session.expire_all()
    assert session.get(Rating, dish.id).score == 5


def test_undo_twice_refused(client, session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    turn = _rate(session, memory_store, dish, 4)

    assert _line(client, turn.write_id, 0, "undo").status_code == 200
    response = _line(client, turn.write_id, 0, "undo")

    assert response.status_code == 409 and response.json()["code"] == "already_undone"


def test_undo_missing_write_or_line_not_found(client, session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    turn = _rate(session, memory_store, dish, 4)

    assert _line(client, turn.write_id + 1000, 0, "undo").status_code == 404
    assert _line(client, turn.write_id, 3, "undo").status_code == 404


def test_undo_note_deletes_it(client, session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    turn = _apply(session, memory_store, [
        {"type": "note", "dish": "红烧肉", "recipe_id": None, "text": "咸了，减盐",
         "complaint": False, "action": "add"}
    ])

    assert _line(client, turn.write_id, 0, "undo").status_code == 200

    assert list_notes(memory_store, dish.id) == []


def test_undo_after_page_edit_refused(client, session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    turn = _apply(session, memory_store, [
        {"type": "note", "dish": "红烧肉", "recipe_id": None, "text": "咸了，减盐",
         "complaint": False, "action": "add"}
    ])
    key = turn.decisions[0]["note_key"]
    client.patch(f"/api/memory/recipes/{dish.id}/notes/{key}", json={"text": "咸了，少放酱油"})

    response = _line(client, turn.write_id, 0, "undo")

    assert response.status_code == 409 and response.json()["code"] == "memory_changed"
    [note] = list_notes(memory_store, dish.id)
    assert note.text == "咸了，少放酱油"
    assert _stored(session, turn.write_id)[0]["state"] == "applied"


def _note_value(store, recipe_id, key):
    return store.get(("recipe_notes", str(recipe_id)), key).value


def _replacing(session, store, complaint_before):
    """A dish whose one note ("减盐") a message replaces with "盐刚好" (a complaint)."""
    dish = make_recipe(session, "红烧肉", "meat dish")
    old = add_note(store, dish.id, "减盐", "page", None, complaint=complaint_before)
    turn = _apply(session, store, [
        {"type": "note", "dish": "红烧肉", "recipe_id": dish.id, "text": "盐刚好",
         "complaint": True, "action": "replaces", "target": "n1"}
    ], _context([_dish(dish)], store))
    assert turn.decisions[0]["action"] == "replaces"
    return dish, old, turn


def test_note_replaces_in_place_and_undo(client, session, seeded, memory_store):
    dish, old, turn = _replacing(session, memory_store, False)
    assert _note_value(memory_store, dish.id, old.key)["complaint"] is True

    response = _line(client, turn.write_id, 0, "undo")

    assert response.status_code == 200
    assert response.json()["lines"][0]["state"] == "undone"
    [note] = list_notes(memory_store, dish.id)
    assert (note.key, note.text) == (old.key, "减盐")
    assert _note_value(memory_store, dish.id, old.key)["complaint"] is False


def test_note_replaces_undo_after_page_edit_refused(client, session, seeded, memory_store):
    dish, old, turn = _replacing(session, memory_store, False)
    client.patch(f"/api/memory/recipes/{dish.id}/notes/{old.key}", json={"text": "盐少一点"})

    response = _line(client, turn.write_id, 0, "undo")

    assert response.status_code == 409 and response.json()["code"] == "memory_changed"
    [note] = list_notes(memory_store, dish.id)
    assert note.text == "盐少一点"


def test_note_replaces_unmarked_old_note_undo(client, session, seeded, memory_store):
    dish, old, turn = _replacing(session, memory_store, None)
    line = turn.decisions[0]
    assert (line["replaced_complaint"], line["replaced_marked"]) == (None, False)

    assert _line(client, turn.write_id, 0, "undo").status_code == 200

    value = _note_value(memory_store, dish.id, old.key)
    assert value["text"] == "减盐" and "complaint" not in value


def test_undo_known_note_refused(client, session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    add_note(memory_store, dish.id, "咸了，减盐", "page", None)
    turn = _apply(session, memory_store, [
        {"type": "note", "dish": "红烧肉", "recipe_id": None, "text": "咸了，减盐",
         "complaint": False, "action": "add"}
    ])

    response = _line(client, turn.write_id, 0, "undo")

    assert response.status_code == 409 and response.json()["code"] == "not_undoable"
    assert len(list_notes(memory_store, dish.id)) == 1


def test_undo_preference_add_deletes_it(client, session, seeded, memory_store):
    turn = _apply(session, memory_store, [
        {"type": "preference", "text": "最近不太爱吃甜的", "action": "add", "target": None}
    ])

    assert _line(client, turn.write_id, 0, "undo").status_code == 200

    assert list_taste_preferences(memory_store, include_replaced=True) == []


def test_undo_replace_reactivates_old(client, session, seeded, memory_store):
    old = add_taste_preference(memory_store, "不爱吃辣", None)
    turn = _apply(session, memory_store, [
        {"type": "preference", "text": "最近爱吃辣", "action": "replaces", "target": old.key}
    ])
    assert turn.decisions[0]["action"] == "replaces"

    assert _line(client, turn.write_id, 0, "undo").status_code == 200

    [back] = list_taste_preferences(memory_store, include_replaced=True)
    assert (back.key, back.status, back.replaced_by) == (old.key, "active", None)


def test_undo_same_restores_confirmed_at(client, session, seeded, memory_store):
    old = add_taste_preference(memory_store, "不爱吃辣", None)
    value = memory_store.get(("preferences",), old.key).value
    memory_store.put(
        ("preferences",), old.key, {**value, "confirmed_at": "2026-01-01T00:00:00+00:00"}
    )
    turn = _apply(session, memory_store, [
        {"type": "preference", "text": "不爱吃辣", "action": "add", "target": None}
    ])
    assert turn.decisions[0]["action"] == "same"

    assert _line(client, turn.write_id, 0, "undo").status_code == 200

    [back] = list_taste_preferences(memory_store)
    assert back.confirmed_at.isoformat() == "2026-01-01T00:00:00+00:00"


def test_undo_preference_edited_since_refused(client, session, seeded, memory_store):
    turn = _apply(session, memory_store, [
        {"type": "preference", "text": "最近不太爱吃甜的", "action": "add", "target": None}
    ])
    key = turn.decisions[0]["key"]
    client.patch(f"/api/memory/preferences/{key}", json={"text": "不爱吃甜的"})

    response = _line(client, turn.write_id, 0, "undo")

    assert response.status_code == 409 and response.json()["code"] == "memory_changed"
    assert [p.text for p in list_taste_preferences(memory_store)] == ["不爱吃甜的"]


def test_undo_replace_new_edited_since_refused(client, session, seeded, memory_store):
    old = add_taste_preference(memory_store, "不爱吃辣", None)
    turn = _apply(session, memory_store, [
        {"type": "preference", "text": "最近爱吃辣", "action": "replaces", "target": old.key}
    ])
    new_key = turn.decisions[0]["key"]
    client.patch(f"/api/memory/preferences/{new_key}", json={"text": "最近很爱吃辣"})

    response = _line(client, turn.write_id, 0, "undo")

    assert response.status_code == 409 and response.json()["code"] == "memory_changed"
    every = {p.key: p for p in list_taste_preferences(memory_store, include_replaced=True)}
    assert every[new_key].text == "最近很爱吃辣"
    assert (every[old.key].status, every[old.key].replaced_by) == ("replaced", new_key)


def test_undo_same_edited_since_refused(client, session, seeded, memory_store):
    old = add_taste_preference(memory_store, "不爱吃辣", None)
    turn = _apply(session, memory_store, [
        {"type": "preference", "text": "不爱吃辣", "action": "add", "target": None}
    ])
    assert turn.decisions[0]["action"] == "same"
    kept = list_taste_preferences(memory_store)[0].confirmed_at
    client.patch(f"/api/memory/preferences/{old.key}", json={"text": "完全不吃辣"})

    response = _line(client, turn.write_id, 0, "undo")

    assert response.status_code == 409 and response.json()["code"] == "memory_changed"
    [now] = list_taste_preferences(memory_store)
    assert (now.text, now.confirmed_at) == ("完全不吃辣", kept)


def test_undo_rule_deletes_it(client, session, seeded, memory_store):
    me = self_diner(session)
    turn = _apply(session, memory_store, [{"type": "rule", "food": "香菜", "kind": "dislike"}])

    assert _line(client, turn.write_id, 0, "undo").status_code == 200

    session.expire_all()
    assert _rules(session, me.id) == []


def test_undo_rule_upgrade_restores_old_type(client, session, seeded, memory_store):
    me = self_diner(session)
    saved = rule(session, me.id, "dislike", ingredient="香菜")
    turn = _apply(session, memory_store, [
        {"type": "rule", "food": "香菜", "kind": "restriction"}
    ])
    assert turn.decisions[0]["upgraded_from"] == "dislike"

    assert _line(client, turn.write_id, 0, "undo").status_code == 200

    session.expire_all()
    [row] = _rules(session, me.id)
    assert (row.id, row.rule_type) == (saved.id, "dislike")


def test_undo_rule_gone_refused(client, session, seeded, memory_store):
    me = self_diner(session)
    turn = _apply(session, memory_store, [{"type": "rule", "food": "香菜", "kind": "dislike"}])
    client.delete(f"/api/rules/{turn.decisions[0]['rule_id']}")

    response = _line(client, turn.write_id, 0, "undo")

    assert response.status_code == 409 and response.json()["code"] == "memory_changed"
    assert _rules(session, me.id) == []


def test_undo_upgrade_changed_since_refused(client, session, seeded, memory_store):
    me = self_diner(session)
    saved = rule(session, me.id, "dislike", ingredient="香菜")
    turn = _apply(session, memory_store, [
        {"type": "rule", "food": "香菜", "kind": "restriction"}
    ])
    saved.rule_type = "allergy"
    session.flush()

    response = _line(client, turn.write_id, 0, "undo")

    assert response.status_code == 409 and response.json()["code"] == "memory_changed"


def test_undo_offered_allergy_refused(client, session, seeded, memory_store):
    self_diner(session)
    turn = _apply(session, memory_store, [{"type": "rule", "food": "花生", "kind": "allergy"}])

    response = _line(client, turn.write_id, 0, "undo")

    assert response.status_code == 409 and response.json()["code"] == "not_undoable"


# ---- choose ----


def test_choose_writes_to_chosen_candidate(client, session, seeded, memory_store):
    turn, one, two = _choose_turn(session, memory_store, {
        "type": "note", "dish": "这个菜", "recipe_id": None, "text": "少放油",
        "complaint": False, "action": "add"
    })

    response = _line(client, turn.write_id, 0, "choose", {"recipe_id": two.id})

    assert response.status_code == 200
    line = response.json()["lines"][0]
    [note] = list_notes(memory_store, two.id)
    assert line == {
        "kind": "note", "state": "applied", "action": "add", "recipe_id": two.id,
        "title": "红烧肉", "text": "少放油", "complaint": False, "note_key": note.key,
        "index": 0,
    }
    assert list_notes(memory_store, one.id) == []
    assert memory_store.get(("recipe_notes", str(two.id)), note.key).value["write_id"] == (
        turn.write_id
    )
    assert _stored(session, turn.write_id)[0]["state"] == "applied"


def test_choose_line_note_is_add_with_marker(client, session, seeded, memory_store):
    turn, one, _ = _choose_turn(session, memory_store, {
        "type": "note", "dish": "这个菜", "recipe_id": None, "text": "太咸了",
        "complaint": True, "action": "replaces", "target": "n1"
    })
    assert "action" not in turn.decisions[0] and "target" not in turn.decisions[0]

    line = _line(client, turn.write_id, 0, "choose", {"recipe_id": one.id}).json()["lines"][0]

    [note] = list_notes(memory_store, one.id)
    assert (line["state"], line["action"], line["complaint"]) == ("applied", "add", True)
    assert _note_value(memory_store, one.id, note.key)["complaint"] is True


def test_choose_line_older_row_without_marker(client, session, seeded, memory_store):
    turn, one, _ = _choose_turn(session, memory_store, {
        "type": "note", "dish": "这个菜", "recipe_id": None, "text": "太咸了",
        "complaint": True, "action": "add"
    })
    # A choice saved before notes had a marker.
    row = session.get(MemoryWrite, turn.write_id)
    row.decisions = [{k: v for k, v in row.decisions[0].items() if k != "complaint"}]
    session.commit()

    line = _line(client, turn.write_id, 0, "choose", {"recipe_id": one.id}).json()["lines"][0]

    [note] = list_notes(memory_store, one.id)
    assert (line["state"], line["complaint"]) == ("applied", None)
    assert "complaint" not in _note_value(memory_store, one.id, note.key)


def test_choose_rating_then_undo(client, session, seeded, memory_store):
    turn, one, _ = _choose_turn(session, memory_store, {
        "type": "rating", "dish": "这个菜", "recipe_id": None, "score": 5
    })

    line = _line(client, turn.write_id, 0, "choose", {"recipe_id": one.id}).json()["lines"][0]
    assert (line["state"], line["score"], line["previous"]) == ("applied", 5, None)
    session.expire_all()
    assert session.get(Rating, one.id).score == 5

    assert _line(client, turn.write_id, 0, "undo").status_code == 200
    session.expire_all()
    assert session.get(Rating, one.id) is None


def test_choose_none_dismisses(client, session, seeded, memory_store):
    turn, one, two = _choose_turn(session, memory_store, {
        "type": "note", "dish": "这个菜", "recipe_id": None, "text": "少放油",
        "complaint": False, "action": "add"
    })

    response = _line(client, turn.write_id, 0, "choose", {"recipe_id": None})

    assert response.json()["lines"][0]["state"] == "dismissed"
    assert list_notes(memory_store, one.id) == [] and list_notes(memory_store, two.id) == []


def test_choose_deleted_recipe_not_found(client, session, seeded, memory_store):
    turn, one, _ = _choose_turn(session, memory_store, {
        "type": "note", "dish": "这个菜", "recipe_id": None, "text": "少放油",
        "complaint": False, "action": "add"
    })
    assert client.delete(f"/api/recipes/{one.id}").status_code == 204

    response = _line(client, turn.write_id, 0, "choose", {"recipe_id": one.id})

    assert response.status_code == 404 and response.json()["code"] == "not_found"
    assert _stored(session, turn.write_id)[0]["state"] == "choose"


def test_choose_non_candidate_422(client, session, seeded, memory_store):
    turn, _, _ = _choose_turn(session, memory_store, {
        "type": "note", "dish": "这个菜", "recipe_id": None, "text": "少放油",
        "complaint": False, "action": "add"
    })
    other = make_recipe(session, "清蒸鱼", "meat dish")

    response = _line(client, turn.write_id, 0, "choose", {"recipe_id": other.id})

    assert response.status_code == 422 and response.json()["code"] == "not_a_candidate"


def test_choose_twice_refused(client, session, seeded, memory_store):
    turn, one, _ = _choose_turn(session, memory_store, {
        "type": "note", "dish": "这个菜", "recipe_id": None, "text": "少放油",
        "complaint": False, "action": "add"
    })
    assert _line(client, turn.write_id, 0, "choose", {"recipe_id": one.id}).status_code == 200

    response = _line(client, turn.write_id, 0, "choose", {"recipe_id": one.id})

    assert response.status_code == 409 and response.json()["code"] == "not_choosable"


# ---- confirm ----


def test_confirm_allergy_writes_rule(client, session, seeded, memory_store):
    me = self_diner(session)
    turn = _apply(session, memory_store, [{"type": "rule", "food": "花生", "kind": "allergy"}])

    response = _line(client, turn.write_id, 0, "confirm", {"accept": True})

    assert response.status_code == 200
    line = response.json()["lines"][0]
    session.expire_all()
    [row] = _rules(session, me.id)
    assert (row.rule_type, row.allergen) == ("allergy", "peanut")
    assert (line["state"], line["rule_id"], line["upgraded_from"]) == ("confirmed", row.id, None)


def test_confirm_allergy_ingredient_target(client, session, seeded, memory_store):
    me = self_diner(session)
    turn = _apply(session, memory_store, [{"type": "rule", "food": "芒果", "kind": "allergy"}])

    assert _line(client, turn.write_id, 0, "confirm", {"accept": True}).status_code == 200

    session.expire_all()
    [row] = _rules(session, me.id)
    assert (row.rule_type, row.ingredient_id) == ("allergy", by_zh(session, "芒果").id)


def test_confirm_allergy_text_target_writes_restriction(client, session, seeded, memory_store):
    me = self_diner(session)
    turn = _apply(session, memory_store, [
        {"type": "rule", "food": "某种不在词典的果子", "kind": "allergy"}
    ])

    assert _line(client, turn.write_id, 0, "confirm", {"accept": True}).status_code == 200

    session.expire_all()
    [row] = _rules(session, me.id)
    assert (row.rule_type, row.text) == ("dietary restriction", "某种不在词典的果子")


def test_confirm_allergy_upgrades_existing_rule(client, session, seeded, memory_store):
    me = self_diner(session)
    saved = rule(session, me.id, "dislike", ingredient="芒果")
    turn = _apply(session, memory_store, [{"type": "rule", "food": "芒果", "kind": "allergy"}])

    line = _line(client, turn.write_id, 0, "confirm", {"accept": True}).json()["lines"][0]

    session.expire_all()
    [row] = _rules(session, me.id)
    assert (row.id, row.rule_type) == (saved.id, "allergy")
    assert (line["rule_id"], line["upgraded_from"]) == (saved.id, "dislike")

    assert _line(client, turn.write_id, 0, "undo").status_code == 200
    session.expire_all()
    [row] = _rules(session, me.id)
    assert (row.id, row.rule_type) == (saved.id, "dislike")


def test_confirm_existing_rule_gone_writes_new(client, session, seeded, memory_store):
    me = self_diner(session)
    saved = rule(session, me.id, "dislike", ingredient="芒果")
    turn = _apply(session, memory_store, [{"type": "rule", "food": "芒果", "kind": "allergy"}])
    client.delete(f"/api/rules/{saved.id}")

    line = _line(client, turn.write_id, 0, "confirm", {"accept": True}).json()["lines"][0]

    session.expire_all()
    [row] = _rules(session, me.id)
    assert row.rule_type == "allergy" and row.id != saved.id
    assert (line["rule_id"], line["upgraded_from"]) == (row.id, None)


def test_confirm_upgrades_weaker_rule_added_since(client, session, seeded, memory_store):
    me = self_diner(session)
    turn = _apply(session, memory_store, [{"type": "rule", "food": "芒果", "kind": "allergy"}])
    assert turn.decisions[0]["existing_rule_id"] is None
    added = rule(session, me.id, "dislike", ingredient="芒果")

    line = _line(client, turn.write_id, 0, "confirm", {"accept": True}).json()["lines"][0]

    session.expire_all()
    [row] = _rules(session, me.id)
    assert (row.id, row.rule_type) == (added.id, "allergy")
    assert (line["state"], line["rule_id"], line["upgraded_from"]) == (
        "confirmed", added.id, "dislike"
    )


def test_undo_confirmed_allergy_rule_deleted_refused(client, session, seeded, memory_store):
    me = self_diner(session)
    turn = _apply(session, memory_store, [{"type": "rule", "food": "花生", "kind": "allergy"}])
    line = _line(client, turn.write_id, 0, "confirm", {"accept": True}).json()["lines"][0]
    assert client.delete(f"/api/rules/{line['rule_id']}").status_code == 204

    response = _line(client, turn.write_id, 0, "undo")

    assert response.status_code == 409 and response.json()["code"] == "memory_changed"
    assert _stored(session, turn.write_id)[0]["state"] == "confirmed"
    assert _rules(session, me.id) == []


def test_confirm_after_allergy_saved_elsewhere_is_known(client, session, seeded, memory_store):
    me = self_diner(session)
    turn = _apply(session, memory_store, [{"type": "rule", "food": "花生", "kind": "allergy"}])
    saved = rule(session, me.id, "allergy", allergen="peanut")

    line = _line(client, turn.write_id, 0, "confirm", {"accept": True}).json()["lines"][0]

    assert (line["state"], line["existing_rule_id"]) == ("known", saved.id)
    session.expire_all()
    assert [row.id for row in _rules(session, me.id)] == [saved.id]


def test_decline_allergy_writes_nothing(client, session, seeded, memory_store):
    me = self_diner(session)
    turn = _apply(session, memory_store, [{"type": "rule", "food": "花生", "kind": "allergy"}])

    response = _line(client, turn.write_id, 0, "confirm", {"accept": False})

    assert response.json()["lines"][0]["state"] == "declined"
    session.expire_all()
    assert _rules(session, me.id) == []
    assert _line(client, turn.write_id, 0, "confirm", {"accept": True}).status_code == 409


def test_undo_confirmed_allergy_deletes_rule(client, session, seeded, memory_store):
    me = self_diner(session)
    turn = _apply(session, memory_store, [{"type": "rule", "food": "花生", "kind": "allergy"}])
    _line(client, turn.write_id, 0, "confirm", {"accept": True})

    response = _line(client, turn.write_id, 0, "undo")

    assert response.status_code == 200
    assert response.json()["lines"][0]["state"] == "undone"
    session.expire_all()
    assert _rules(session, me.id) == []


def test_confirm_deleted_dictionary_entry_not_found(client, session, seeded, memory_store):
    self_diner(session)
    turn = _apply(session, memory_store, [{"type": "rule", "food": "芒果", "kind": "allergy"}])
    row = session.get(MemoryWrite, turn.write_id)
    row.decisions = [{**row.decisions[0], "ingredient_id": 99999999}]
    session.flush()

    response = _line(client, turn.write_id, 0, "confirm", {"accept": True})

    assert response.status_code == 404 and response.json()["code"] == "not_found"


def test_confirm_non_offer_refused(client, session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    turn = _rate(session, memory_store, dish, 4)

    response = _line(client, turn.write_id, 0, "confirm", {"accept": True})

    assert response.status_code == 409 and response.json()["code"] == "not_offered"


# ---- notes ----


def test_notes_crud(client, session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    base = f"/api/memory/recipes/{dish.id}/notes"

    created = client.post(base, json={"text": " 咸了，减盐 "})
    assert created.status_code == 201
    note = created.json()
    assert (note["text"], note["source"], note["recipe_id"]) == ("咸了，减盐", "page", dish.id)
    assert [n["key"] for n in client.get(base).json()] == [note["key"]]

    edited = client.patch(f"{base}/{note['key']}", json={"text": "少放酱油"})
    assert edited.status_code == 200 and edited.json()["text"] == "少放酱油"

    assert client.delete(f"{base}/{note['key']}").status_code == 204
    assert client.get(base).json() == []
    assert client.delete(f"{base}/{note['key']}").status_code == 404
    assert client.patch(f"{base}/{note['key']}", json={"text": "x"}).status_code == 404


def test_duplicate_note_refused(client, session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    base = f"/api/memory/recipes/{dish.id}/notes"
    client.post(base, json={"text": "咸了，减盐"})

    response = client.post(base, json={"text": "咸了，减盐 "})

    assert response.status_code == 409 and response.json()["code"] == "duplicate_note"


def test_note_text_length(client, session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    base = f"/api/memory/recipes/{dish.id}/notes"

    assert client.post(base, json={"text": "  "}).status_code == 422
    assert client.post(base, json={"text": "咸" * 201}).status_code == 422
    assert client.post(base, json={"text": "咸" * 200}).status_code == 201


def test_notes_of_missing_recipe_not_found(client, session, seeded, memory_store):
    response = client.post("/api/memory/recipes/99999999/notes", json={"text": "咸了"})
    assert response.status_code == 404 and response.json()["code"] == "not_found"


def test_note_counts(client, session, seeded, memory_store):
    one = make_recipe(session, "红烧肉", "meat dish")
    two = make_recipe(session, "清炒白菜")
    add_note(memory_store, one.id, "咸了", "page", None)
    add_note(memory_store, one.id, "少放糖", "page", None)

    response = client.get(f"/api/memory/notes/counts?recipe_ids={one.id},{two.id}")

    assert response.json() == {str(one.id): 2}
    assert client.get("/api/memory/notes/counts?recipe_ids=").json() == {}
    assert client.get("/api/memory/notes/counts?recipe_ids=a").status_code == 422


def test_deleting_recipe_deletes_notes(client, session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    add_note(memory_store, dish.id, "咸了", "page", None)

    assert client.delete(f"/api/recipes/{dish.id}").status_code == 204

    assert list_notes(memory_store, dish.id) == []


def test_deleting_recipe_survives_store_error(client, session, seeded, memory_store, monkeypatch):
    dish = make_recipe(session, "红烧肉", "meat dish")

    def broken(*_args, **_kwargs):
        raise RuntimeError("store down")

    monkeypatch.setattr("minemydinner.api.recipes.delete_recipe_notes", broken)

    assert client.delete(f"/api/recipes/{dish.id}").status_code == 204
    assert client.get(f"/api/recipes/{dish.id}").status_code == 404


# ---- rating ----


def test_rating_put_and_clear(client, session, seeded, memory_store):
    dish = make_recipe(session, "红烧肉", "meat dish")
    url = f"/api/memory/recipes/{dish.id}/rating"

    assert client.put(url, json={"score": 4}).json() == {"score": 4}
    assert client.get(f"/api/recipes/{dish.id}").json()["rating"] == 4
    assert client.put(url, json={"score": 2}).json() == {"score": 2}
    assert client.put(url, json={"score": None}).json() == {"score": None}
    session.expire_all()
    assert session.get(Rating, dish.id) is None
    assert client.get(f"/api/recipes/{dish.id}").json()["rating"] is None
    assert client.put(url, json={"score": 6}).status_code == 422
    assert client.put("/api/memory/recipes/99999999/rating", json={"score": 3}).status_code == 404


# ---- preferences ----


def test_preferences_crud(client, session, seeded, memory_store):
    base = "/api/memory/preferences"

    created = client.post(base, json={"text": "最近不太爱吃甜的"})
    assert created.status_code == 201
    key = created.json()["key"]
    assert [p["text"] for p in client.get(base).json()] == ["最近不太爱吃甜的"]

    edited = client.patch(f"{base}/{key}", json={"text": "不爱吃甜的"})
    assert edited.json()["text"] == "不爱吃甜的"

    assert client.delete(f"{base}/{key}").status_code == 204
    assert client.get(base).json() == []
    assert client.delete(f"{base}/{key}").status_code == 404
    assert client.post(f"{base}/{key}/keep").status_code == 404


def test_duplicate_preference_refused(client, session, seeded, memory_store):
    client.post("/api/memory/preferences", json={"text": "不爱吃辣"})

    response = client.post("/api/memory/preferences", json={"text": " 不爱吃辣"})

    assert response.status_code == 409 and response.json()["code"] == "duplicate_preference"


def test_preference_keep_sets_confirmed_at(client, session, seeded, memory_store):
    old = add_taste_preference(memory_store, "不爱吃辣", None)
    value = memory_store.get(("preferences",), old.key).value
    memory_store.put(
        ("preferences",), old.key, {**value, "confirmed_at": "2026-01-01T00:00:00+00:00"}
    )

    response = client.post(f"/api/memory/preferences/{old.key}/keep")

    assert response.status_code == 200
    assert response.json()["confirmed_at"] > "2026-01-01T00:00:00+00:00"


def test_preferences_include_replaced(client, session, seeded, memory_store):
    old = add_taste_preference(memory_store, "不爱吃辣", None)
    _apply(session, memory_store, [
        {"type": "preference", "text": "最近爱吃辣", "action": "replaces", "target": old.key}
    ])

    active = client.get("/api/memory/preferences").json()
    every = client.get("/api/memory/preferences?include_replaced=true").json()

    assert [p["text"] for p in active] == ["最近爱吃辣"]
    replaced = next(p for p in every if p["key"] == old.key)
    assert (replaced["status"], replaced["replaced_text"]) == ("replaced", "最近爱吃辣")
    assert next(p for p in every if p["key"] != old.key)["replaced_text"] is None


# ---- history: tombstones and clear ----


def _chain(store):
    one = add_taste_preference(store, "一", None)
    two = replace_taste_preference(store, one.key, "二", None)
    three = replace_taste_preference(store, two.key, "三", None)
    return one, two, three


def _by_key(client):
    return {p["key"]: p for p in client.get("/api/memory/preferences?include_replaced=true").json()}


def test_deleting_the_replacement_shows_a_tombstone(client, session, seeded, memory_store):
    one, two, three = _chain(memory_store)
    base = "/api/memory/preferences"

    assert client.delete(f"{base}/{two.key}").status_code == 204
    shown = _by_key(client)
    assert shown[two.key]["status"] == "deleted" and shown[two.key]["text"] == ""
    assert shown[one.key]["replaced_deleted"] is True and shown[one.key]["replaced_text"] is None
    assert shown[three.key]["status"] == "active"
    assert client.delete(f"{base}/{two.key}").status_code == 404

    assert client.delete(f"{base}/{one.key}").status_code == 204
    assert set(_by_key(client)) == {three.key}


def test_deleting_the_active_one_tombstones_it(client, session, seeded, memory_store):
    one, two, three = _chain(memory_store)

    assert client.delete(f"/api/memory/preferences/{three.key}").status_code == 204

    shown = _by_key(client)
    assert shown[three.key]["status"] == "deleted"
    assert shown[two.key]["replaced_deleted"] is True
    assert client.get("/api/memory/preferences").json() == []


def test_clear_replaced_keeps_active_ones(client, session, seeded, memory_store):
    one, two, three = _chain(memory_store)
    client.delete(f"/api/memory/preferences/{two.key}")

    response = client.delete("/api/memory/preferences/replaced")

    assert response.status_code == 200 and response.json() == {"deleted": 2}
    assert set(_by_key(client)) == {three.key}


def test_undo_replace_refused_after_the_old_one_is_deleted(client, session, seeded, memory_store):
    old = add_taste_preference(memory_store, "不爱吃辣", None)
    turn = _apply(session, memory_store, [
        {"type": "preference", "text": "最近爱吃辣", "action": "replaces", "target": old.key}
    ])
    new_key = turn.decisions[0]["key"]
    # The old one is replaced and pointed to by nothing else; delete it.
    assert client.delete(f"/api/memory/preferences/{old.key}").status_code == 204
    before = _by_key(client)

    response = _line(client, turn.write_id, 0, "undo")

    assert response.status_code == 409 and response.json()["code"] == "memory_changed"
    assert _by_key(client) == before and before[new_key]["status"] == "active"


def test_undo_refused_after_the_replaced_one_is_deleted_chain(
    client, session, seeded, memory_store
):
    first = add_taste_preference(memory_store, "一", None)
    turn_two = _apply(session, memory_store, [
        {"type": "preference", "text": "二", "action": "replaces", "target": first.key}
    ])
    two_key = turn_two.decisions[0]["key"]
    turn_three = _apply(session, memory_store, [
        {"type": "preference", "text": "三", "action": "replaces", "target": two_key}
    ])
    # Delete 2 (replaced, pointed to by 1): it becomes a tombstone.
    assert client.delete(f"/api/memory/preferences/{two_key}").status_code == 204
    before = _by_key(client)

    for turn in (turn_three, turn_two):
        response = _line(client, turn.write_id, 0, "undo")
        assert response.status_code == 409 and response.json()["code"] == "memory_changed"
    assert _by_key(client) == before


def test_replaced_and_tombstone_entries_cannot_be_edited_or_kept(
    client, session, seeded, memory_store
):
    one, two, three = _chain(memory_store)
    client.delete(f"/api/memory/preferences/{two.key}")  # 2 is now a tombstone
    before = _by_key(client)

    for key in (one.key, two.key):  # replaced, then tombstone
        base = f"/api/memory/preferences/{key}"
        assert client.patch(base, json={"text": "三"}).status_code == 404
        assert client.post(f"{base}/keep").status_code == 404

    assert _by_key(client) == before
