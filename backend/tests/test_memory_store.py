from langgraph.store.memory import InMemoryStore

from minemydinner.memory.store import (
    add_note,
    add_taste_preference,
    clear_replaced_taste_preferences,
    delete_note,
    delete_recipe_notes,
    delete_taste_preference,
    list_notes,
    list_taste_preferences,
    note_counts,
    reactivate_taste_preference,
    replace_note,
    replace_taste_preference,
    restate_taste_preference,
    update_taste_preference,
)


def test_add_note_skips_equal_text() -> None:
    store = InMemoryStore()
    first = add_note(store, 1, "咸了，减盐", "chat", None)
    assert first is not None
    assert add_note(store, 1, "  咸了，减盐 ", "chat", None) is None
    assert len(list_notes(store, 1)) == 1


def _value(store, recipe_id, key):
    return store.get(("recipe_notes", str(recipe_id)), key).value


def test_add_note_stores_the_complaint_marker_only_when_given() -> None:
    store = InMemoryStore()
    marked = add_note(store, 1, "太咸了", "chat", None, complaint=True)
    unmarked = add_note(store, 1, "多放葱", "page", None)
    assert _value(store, 1, marked.key)["complaint"] is True
    assert "complaint" not in _value(store, 1, unmarked.key)


def test_replace_note_in_place_returns_the_previous_value() -> None:
    store = InMemoryStore()
    old = add_note(store, 1, "减盐", "chat", 3, complaint=True)
    before = _value(store, 1, old.key)

    previous = replace_note(store, 1, old.key, " 盐刚好 ", False)

    assert previous == before
    [note] = list_notes(store, 1)
    assert (note.key, note.text, note.created_at) == (old.key, "盐刚好", old.created_at)
    assert _value(store, 1, old.key)["complaint"] is False
    # None removes the marker (an undo back to a note that had none).
    replace_note(store, 1, old.key, "减盐", None)
    assert "complaint" not in _value(store, 1, old.key)
    assert replace_note(store, 1, "missing", "x", True) is None


def test_notes_newest_first() -> None:
    store = InMemoryStore()
    add_note(store, 1, "first", "chat", None)
    add_note(store, 1, "second", "page", 7)
    notes = list_notes(store, 1)
    assert [note.text for note in notes] == ["second", "first"]
    assert notes[0].source == "page"
    assert notes[0].recipe_id == 1


def test_delete_recipe_notes_removes_all() -> None:
    store = InMemoryStore()
    for index in range(12):
        add_note(store, 1, f"note {index}", "chat", None)
    add_note(store, 2, "other recipe", "chat", None)
    delete_recipe_notes(store, 1)
    assert list_notes(store, 1) == []
    assert len(list_notes(store, 2)) == 1


def test_note_counts() -> None:
    store = InMemoryStore()
    add_note(store, 1, "a", "chat", None)
    add_note(store, 1, "b", "chat", None)
    add_note(store, 2, "c", "chat", None)
    assert note_counts(store, [1, 2, 3]) == {1: 2, 2: 1, 3: 0}


def test_replace_preference_marks_old_replaced() -> None:
    store = InMemoryStore()
    old = add_taste_preference(store, "likes spicy", None)
    new = replace_taste_preference(store, old.key, "prefers mild", 3)
    assert new is not None
    both = {item.key: item for item in list_taste_preferences(store, include_replaced=True)}
    assert both[old.key].status == "replaced"
    assert both[old.key].replaced_by == new.key
    assert [item.key for item in list_taste_preferences(store)] == [new.key]
    assert len(both) == 2


def test_restate_updates_confirmed_at() -> None:
    store = InMemoryStore()
    preference = add_taste_preference(store, "likes spicy", None)
    restated = restate_taste_preference(store, preference.key)
    assert restated is not None
    assert restated.confirmed_at > preference.confirmed_at
    assert restated.created_at == preference.created_at
    assert restate_taste_preference(store, "missing") is None


def test_reactivate_restores_replaced() -> None:
    store = InMemoryStore()
    old = add_taste_preference(store, "likes spicy", None)
    replace_taste_preference(store, old.key, "prefers mild", None)
    assert reactivate_taste_preference(store, old.key) is True
    restored = {item.key: item for item in list_taste_preferences(store)}[old.key]
    assert restored.status == "active"
    assert restored.replaced_by is None
    assert reactivate_taste_preference(store, "missing") is False


def test_delete_note() -> None:
    store = InMemoryStore()
    note = add_note(store, 1, "a", "chat", None)
    assert delete_note(store, 1, note.key) is True
    assert delete_note(store, 1, note.key) is False
    assert list_notes(store, 1) == []


def test_update_and_delete_taste_preference() -> None:
    store = InMemoryStore()
    preference = add_taste_preference(store, "likes spicy", None)
    updated = update_taste_preference(store, preference.key, " likes mild ")
    assert updated is not None and updated.text == "likes mild"
    assert update_taste_preference(store, "missing", "x") is None
    assert delete_taste_preference(store, preference.key) is True
    assert delete_taste_preference(store, preference.key) is False
    assert list_taste_preferences(store, include_replaced=True) == []


# ---- history: tombstones ----


def _chain(store):
    one = add_taste_preference(store, "一", None)
    two = replace_taste_preference(store, one.key, "二", None)
    three = replace_taste_preference(store, two.key, "三", None)
    return one, two, three


def _all(store):
    return {item.key: item for item in list_taste_preferences(store, include_replaced=True)}


def test_delete_pointed_to_entry_leaves_a_tombstone() -> None:
    store = InMemoryStore()
    one, two, three = _chain(store)

    assert delete_taste_preference(store, two.key)

    every = _all(store)
    assert every[two.key].status == "deleted" and every[two.key].text == ""
    assert every[one.key].replaced_by == two.key and every[one.key].status == "replaced"
    assert every[three.key].status == "active"
    assert [item.key for item in list_taste_preferences(store)] == [three.key]

    assert delete_taste_preference(store, one.key)
    assert set(_all(store)) == {three.key}


def test_delete_in_the_other_order_ends_the_same() -> None:
    store = InMemoryStore()
    one, two, three = _chain(store)

    assert delete_taste_preference(store, one.key)
    assert set(_all(store)) == {two.key, three.key}
    assert delete_taste_preference(store, two.key)

    assert set(_all(store)) == {three.key}


def test_delete_active_pointed_to_becomes_tombstone_then_is_collected() -> None:
    store = InMemoryStore()
    one, two, three = _chain(store)

    assert delete_taste_preference(store, three.key)
    every = _all(store)
    assert every[three.key].status == "deleted" and every[two.key].replaced_by == three.key

    assert delete_taste_preference(store, one.key)
    assert delete_taste_preference(store, two.key)
    assert _all(store) == {}


def test_a_tombstone_cannot_be_deleted_edited_or_restated() -> None:
    store = InMemoryStore()
    one, two, _ = _chain(store)
    delete_taste_preference(store, two.key)

    assert not delete_taste_preference(store, two.key)
    assert update_taste_preference(store, two.key, "x") is None
    assert restate_taste_preference(store, two.key) is None
    assert not reactivate_taste_preference(store, two.key)


def test_clear_replaced_keeps_active() -> None:
    store = InMemoryStore()
    one, two, three = _chain(store)
    delete_taste_preference(store, two.key)

    assert clear_replaced_taste_preferences(store) == 2

    assert set(_all(store)) == {three.key}
