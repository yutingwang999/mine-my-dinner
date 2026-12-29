"""Dish notes and taste preferences, kept in the LangGraph Store.

Notes live under `("recipe_notes", str(recipe_id))`, preferences under `("preferences",)`.
Every value carries its own timestamps (ISO strings) so the order never depends on the
Store backend.
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from langgraph.store.base import BaseStore, Item, SearchOp
from pydantic import BaseModel

PREFERENCES = ("preferences",)
# The Store's search returns 10 items unless told otherwise; one dish or one person's
# preferences never come near this.
SEARCH_LIMIT = 1000  # Tombstone collection and clear-all assume fewer entries than this.
# The newest notes planning reads for a dish (a complaint note may come as a further one).
NOTES_PER_DISH = 2


class Note(BaseModel):
    key: str
    recipe_id: int
    text: str
    created_at: datetime
    source: str


class TastePreference(BaseModel):
    key: str
    text: str
    created_at: datetime
    confirmed_at: datetime
    status: Literal["active", "replaced", "deleted"]
    replaced_by: str | None


def notes_namespace(recipe_id: int) -> tuple[str, str]:
    return ("recipe_notes", str(recipe_id))


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _same_text(left: str, right: str) -> bool:
    return left.strip().casefold() == right.strip().casefold()


def _note(recipe_id: int, key: str, value: dict[str, Any]) -> Note:
    return Note(
        key=key,
        recipe_id=recipe_id,
        text=value["text"],
        created_at=value["created_at"],
        source=value["source"],
    )


def _preference(key: str, value: dict[str, Any]) -> TastePreference:
    return TastePreference(
        key=key,
        text=value["text"],
        created_at=value["created_at"],
        confirmed_at=value["confirmed_at"],
        status=value["status"],
        replaced_by=value.get("replaced_by"),
    )


# ---- dish notes ----


def list_notes(store: BaseStore, recipe_id: int) -> list[Note]:
    """The recipe's notes, newest first."""
    items = store.search(notes_namespace(recipe_id), limit=SEARCH_LIMIT)
    notes = [_note(recipe_id, item.key, item.value) for item in items]
    return sorted(notes, key=lambda note: note.created_at, reverse=True)


def newest_notes(store: BaseStore, recipe_id: int, limit: int) -> list[Note]:
    """The recipe's `limit` newest notes, newest first."""
    return list_notes(store, recipe_id)[:limit]


def planning_notes(store: BaseStore, recipe_id: int) -> list[dict]:
    """The notes planning reads for a dish, newest first: the two newest, plus the newest note
    marked `complaint: true` when it is not among them (at most three). Each is
    `{"text": ...}` with `"complaint": bool` only when the note has a marker."""
    return _select_planning_notes(store.search(notes_namespace(recipe_id), limit=SEARCH_LIMIT))


def planning_notes_many(store: BaseStore, recipe_ids: Sequence[int]) -> dict[int, list[dict]]:
    """`planning_notes` for every id, read in one Store call (none when there is no id)."""
    if not recipe_ids:
        return {}
    results = store.batch(
        [SearchOp(notes_namespace(recipe_id), limit=SEARCH_LIMIT) for recipe_id in recipe_ids]
    )
    return {
        recipe_id: _select_planning_notes(items)
        for recipe_id, items in zip(recipe_ids, results, strict=True)
    }


def _select_planning_notes(items: Sequence[Item]) -> list[dict]:
    """The notes of one dish that `planning_notes` returns, from all of its Store items."""
    items = sorted(items, key=lambda item: item.value["created_at"], reverse=True)
    chosen = items[:NOTES_PER_DISH]
    older = items[NOTES_PER_DISH:]
    complaint = next((i for i in older if i.value.get("complaint") is True), None)
    if complaint is not None:
        chosen.append(complaint)
    out = []
    for item in chosen:
        note: dict = {"text": item.value["text"]}
        if "complaint" in item.value:
            note["complaint"] = bool(item.value["complaint"])
        out.append(note)
    return out


def get_note(store: BaseStore, recipe_id: int, key: str) -> Note | None:
    item = store.get(notes_namespace(recipe_id), key)
    return _note(recipe_id, key, item.value) if item is not None else None


def note_complaint(store: BaseStore, recipe_id: int, key: str) -> bool | None:
    """The note's complaint marker; None when it has none or the note is gone."""
    item = store.get(notes_namespace(recipe_id), key)
    return item.value.get("complaint") if item is not None else None


def add_note(
    store: BaseStore,
    recipe_id: int,
    text: str,
    source: Literal["chat", "page"],
    write_id: int | None,
    complaint: bool | None = None,
) -> Note | None:
    """Save a note; None when the recipe already has an equal one. `complaint` (whether the
    note says something was wrong with the dish) is stored only when given: notes from the
    recipe page, and notes saved before the marker existed, have none."""
    if any(_same_text(note.text, text) for note in list_notes(store, recipe_id)):
        return None
    key = uuid.uuid4().hex
    value: dict[str, Any] = {
        "text": text.strip(), "created_at": _now(), "source": source, "write_id": write_id
    }
    if complaint is not None:
        value["complaint"] = complaint
    store.put(notes_namespace(recipe_id), key, value)
    return _note(recipe_id, key, value)


def replace_note(
    store: BaseStore, recipe_id: int, key: str, text: str, complaint: bool | None
) -> dict[str, Any] | None:
    """Change a note's text and complaint marker in place (None leaves it with no marker);
    its key, creation time and source stay. The previous value, or None when the note is
    gone."""
    item = store.get(notes_namespace(recipe_id), key)
    if item is None:
        return None
    value = {name: field for name, field in item.value.items() if name != "complaint"}
    value["text"] = text.strip()
    if complaint is not None:
        value["complaint"] = complaint
    store.put(notes_namespace(recipe_id), key, value)
    return dict(item.value)


def update_note(store: BaseStore, recipe_id: int, key: str, text: str) -> Note | None:
    item = store.get(notes_namespace(recipe_id), key)
    if item is None:
        return None
    value = {**item.value, "text": text.strip()}
    store.put(notes_namespace(recipe_id), key, value)
    return _note(recipe_id, key, value)


def delete_note(store: BaseStore, recipe_id: int, key: str) -> bool:
    if store.get(notes_namespace(recipe_id), key) is None:
        return False
    store.delete(notes_namespace(recipe_id), key)
    return True


def delete_recipe_notes(store: BaseStore, recipe_id: int) -> None:
    for item in store.search(notes_namespace(recipe_id), limit=SEARCH_LIMIT):
        store.delete(notes_namespace(recipe_id), item.key)


def note_counts(store: BaseStore, recipe_ids: list[int]) -> dict[int, int]:
    return {recipe_id: len(list_notes(store, recipe_id)) for recipe_id in recipe_ids}


# ---- taste preferences ----


def list_taste_preferences(
    store: BaseStore, include_replaced: bool = False
) -> list[TastePreference]:
    """The taste preferences, newest first; replaced ones only when asked for."""
    items = store.search(PREFERENCES, limit=SEARCH_LIMIT)
    preferences = [_preference(item.key, item.value) for item in items]
    # Replaced ones and tombstones (a deleted preference a replaced one still points to) are
    # history; they are never listed as active.
    if not include_replaced:
        preferences = [item for item in preferences if item.status == "active"]
    return sorted(preferences, key=lambda item: item.created_at, reverse=True)


def add_taste_preference(store: BaseStore, text: str, write_id: int | None) -> TastePreference:
    key = uuid.uuid4().hex
    now = _now()
    value = {
        "text": text.strip(),
        "created_at": now,
        "confirmed_at": now,
        "status": "active",
        "replaced_by": None,
        "write_id": write_id,
    }
    store.put(PREFERENCES, key, value)
    return _preference(key, value)


def restate_taste_preference(
    store: BaseStore, key: str, confirmed_at: str | None = None
) -> TastePreference | None:
    """The user said it again (or kept it): record when it was last confirmed, now unless
    `confirmed_at` (an ISO time) is given, as an undo does to restore the earlier time."""
    item = store.get(PREFERENCES, key)
    if item is None or item.value["status"] != "active":
        return None
    value = {**item.value, "confirmed_at": confirmed_at or _now()}
    store.put(PREFERENCES, key, value)
    return _preference(key, value)


def replace_taste_preference(
    store: BaseStore, old_key: str, text: str, write_id: int | None
) -> TastePreference | None:
    """Save a new preference and mark the old one replaced by it."""
    old = store.get(PREFERENCES, old_key)
    if old is None or old.value["status"] == "deleted":
        return None
    new = add_taste_preference(store, text, write_id)
    store.put(PREFERENCES, old_key, {**old.value, "status": "replaced", "replaced_by": new.key})
    return new


def update_taste_preference(store: BaseStore, key: str, text: str) -> TastePreference | None:
    item = store.get(PREFERENCES, key)
    if item is None or item.value["status"] != "active":
        return None
    value = {**item.value, "text": text.strip()}
    store.put(PREFERENCES, key, value)
    return _preference(key, value)


def _collect_tombstones(store: BaseStore) -> None:
    """Remove the tombstones no entry points to, until none is left to remove."""
    while True:
        items = store.search(PREFERENCES, limit=SEARCH_LIMIT)
        pointed = {item.value.get("replaced_by") for item in items}
        loose = [i for i in items if i.value["status"] == "deleted" and i.key not in pointed]
        if not loose:
            return
        for item in loose:
            store.delete(PREFERENCES, item.key)


def delete_taste_preference(store: BaseStore, key: str) -> bool:
    """Delete one preference. A `replaced_by` link is never rewritten: when another entry
    still points to this one it stays as a tombstone (empty text, status "deleted") and goes
    when nothing points to it any more."""
    item = store.get(PREFERENCES, key)
    if item is None or item.value["status"] == "deleted":
        return False
    pointed = any(
        other.value.get("replaced_by") == key
        for other in store.search(PREFERENCES, limit=SEARCH_LIMIT)
    )
    if pointed:
        store.put(PREFERENCES, key, {**item.value, "text": "", "status": "deleted"})
    else:
        store.delete(PREFERENCES, key)
    _collect_tombstones(store)
    return True


def clear_replaced_taste_preferences(store: BaseStore) -> int:
    """Delete every replaced preference and tombstone; the active ones stay."""
    items = [
        item
        for item in store.search(PREFERENCES, limit=SEARCH_LIMIT)
        if item.value["status"] != "active"
    ]
    for item in items:
        store.delete(PREFERENCES, item.key)
    return len(items)


def reactivate_taste_preference(store: BaseStore, key: str) -> bool:
    """Bring a replaced preference back."""
    item = store.get(PREFERENCES, key)
    if item is None or item.value["status"] != "replaced":
        return False
    store.put(PREFERENCES, key, {**item.value, "status": "active", "replaced_by": None})
    return True
