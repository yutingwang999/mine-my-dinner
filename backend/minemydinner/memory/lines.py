"""Acting on one line of a memory write (spec 6.5): undo what it wrote, choose the dish a
waiting rating or note is for, or answer an allergy offer.

Each function locks the `memory_writes` row, checks the line, writes, stores the line's new
state in a new decisions list (so the JSONB column is seen as changed), commits, and returns
the row. Rules are only ever the user's own (the self diner's).
"""

from typing import Any

from langgraph.store.base import BaseStore
from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.agent.diners import same_target
from minemydinner.memory.apply import apply_note, apply_rating, covers, strongest_equal
from minemydinner.memory.extraction import RecentDish
from minemydinner.memory.store import (
    PREFERENCES,
    delete_note,
    delete_taste_preference,
    get_note,
    reactivate_taste_preference,
    replace_note,
    restate_taste_preference,
)
from minemydinner.models import DietaryRule, Ingredient, MemoryWrite, Rating, Recipe
from minemydinner.seed import ensure_self_diner

# The states whose write an undo reverses.
UNDOABLE = {"applied", "confirmed"}


class LineError(Exception):
    """A line action the API refuses: the HTTP status and the error code."""

    def __init__(self, status_code: int, code: str) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code


def _changed() -> LineError:
    return LineError(409, "memory_changed")


def _line(session: Session, write_id: int, index: int) -> tuple[MemoryWrite, dict[str, Any]]:
    write = session.get(MemoryWrite, write_id, with_for_update=True)
    if write is None or not 0 <= index < len(write.decisions):
        raise LineError(404, "not_found")
    return write, write.decisions[index]


def _save(session: Session, write: MemoryWrite, index: int, line: dict[str, Any]) -> MemoryWrite:
    decisions = list(write.decisions)
    decisions[index] = line
    write.decisions = decisions
    session.commit()
    return write


def _self_rule(session: Session, rule_id: int | None) -> DietaryRule | None:
    """The user's own rule with this id, or None."""
    if rule_id is None:
        return None
    me = ensure_self_diner(session)
    rule = session.get(DietaryRule, rule_id)
    return rule if rule is not None and rule.diner_id == me.id else None


# ---- undo ----


def _undo_rating(session: Session, line: dict[str, Any]) -> None:
    rating = session.get(Rating, line["recipe_id"])
    if rating is None or rating.score != line["score"]:
        raise _changed()
    if line["previous"] is None:
        session.delete(rating)
    else:
        rating.score = line["previous"]


def _undo_note(store: BaseStore, line: dict[str, Any]) -> None:
    """An added note goes; a replaced one gets its old text back, and its old marker or (it
    had none) no marker. A line saved before notes had an action is an add."""
    note = get_note(store, line["recipe_id"], line["note_key"])
    if note is None or note.text != line["text"]:
        raise _changed()
    if line.get("action") == "replaces":
        complaint = line["replaced_complaint"] if line["replaced_marked"] else None
        replace_note(store, line["recipe_id"], line["note_key"], line["replaced_text"], complaint)
        return
    delete_note(store, line["recipe_id"], line["note_key"])


def _active_with_text(store: BaseStore, key: str | None, text: str) -> bool:
    item = store.get(PREFERENCES, key) if key is not None else None
    return item is not None and item.value["status"] == "active" and item.value["text"] == text


def _undo_preference(store: BaseStore, line: dict[str, Any]) -> None:
    if not _active_with_text(store, line["key"], line["text"]):
        raise _changed()
    if line["action"] == "same":
        restate_taste_preference(store, line["key"], line["previous_confirmed_at"])
        return
    if line["action"] == "replaces":
        old = store.get(PREFERENCES, line["replaced_key"])
        if old is None or old.value["status"] != "replaced" or old.value.get("replaced_by") != line["key"]:
            raise _changed()
        # Reactivate first: the old entry no longer points to the new one, so deleting the
        # new one leaves no tombstone.
        reactivate_taste_preference(store, line["replaced_key"])
        delete_taste_preference(store, line["key"])
        return
    delete_taste_preference(store, line["key"])


def _undo_rule(session: Session, line: dict[str, Any]) -> None:
    """A rule line, or a confirmed allergy line: the rule it wrote goes, or a rule it
    upgraded in place goes back to its old type. Refused when the rule is gone or its type
    is no longer the one the line wrote."""
    rule = _self_rule(session, line["rule_id"])
    if rule is None or rule.rule_type != line["rule_type"]:
        raise _changed()
    if line.get("upgraded_from"):
        rule.rule_type = line["upgraded_from"]
    else:
        session.delete(rule)


def undo_line(session: Session, store: BaseStore, write_id: int, index: int) -> MemoryWrite:
    """Reverse exactly what the line wrote. 409 `already_undone` for an undone line,
    `not_undoable` for a line that wrote nothing (known, offered, waiting, ...), and
    `memory_changed` when the memory changed since the line wrote it."""
    try:
        write, line = _line(session, write_id, index)
        if line["state"] == "undone":
            raise LineError(409, "already_undone")
        if line["state"] not in UNDOABLE:
            raise LineError(409, "not_undoable")
        kind = line["kind"]
        if kind == "rating":
            _undo_rating(session, line)
        elif kind == "note":
            _undo_note(store, line)
        elif kind == "preference":
            _undo_preference(store, line)
        elif kind in ("rule", "allergy"):
            _undo_rule(session, line)
        else:
            raise LineError(409, "not_undoable")
        return _save(session, write, index, {**line, "state": "undone"})
    except Exception:
        session.rollback()
        raise


# ---- choose ----


def choose_line(
    session: Session, store: BaseStore, write_id: int, index: int, recipe_id: int | None
) -> MemoryWrite:
    """Apply a waiting rating or note to the chosen candidate, as the extraction would have
    applied it (a note as an add, with its complaint marker; a line saved before notes had
    a marker stores none); None dismisses the line. 409 `not_choosable` for a line that is
    not waiting, 422 `not_a_candidate`, 404 `not_found` for a recipe deleted since."""
    try:
        write, line = _line(session, write_id, index)
        if line["state"] != "choose":
            raise LineError(409, "not_choosable")
        if recipe_id is None:
            return _save(session, write, index, {**line, "state": "dismissed"})
        if recipe_id not in {candidate["recipe_id"] for candidate in line["candidates"]}:
            raise LineError(422, "not_a_candidate")
        recipe = session.get(Recipe, recipe_id)
        if recipe is None:
            raise LineError(404, "not_found")
        dish = RecentDish(recipe_id=recipe.id, title=recipe.title, saved_on=None)
        if line["kind"] == "rating":
            decision = apply_rating(session, dish, line["score"])
        else:
            decision = apply_note(store, dish, line["text"], write.id, line.get("complaint"))
        return _save(session, write, index, decision)
    except Exception:
        session.rollback()
        raise


# ---- confirm ----


def _offered_rule(session: Session, line: dict[str, Any], diner_id: int) -> DietaryRule:
    """The rule the offer names, not yet saved: an allergy on the allergen or the dictionary
    entry, or (a food in neither) a restriction on the text. 404 `not_found` when the
    dictionary entry was deleted since the offer."""
    if line["target"] == "allergen":
        return DietaryRule(diner_id=diner_id, rule_type="allergy", allergen=line["allergen"])
    if line["target"] == "ingredient":
        if session.get(Ingredient, line["ingredient_id"]) is None:
            raise LineError(404, "not_found")
        return DietaryRule(
            diner_id=diner_id, rule_type="allergy", ingredient_id=line["ingredient_id"]
        )
    return DietaryRule(diner_id=diner_id, rule_type="dietary restriction", text=line["food"])


def _confirm(session: Session, line: dict[str, Any]) -> dict[str, Any]:
    """Write the offered rule. An equal-target rule at least as strong saved since makes the
    line known. A weaker equal-target rule is upgraded in place: the one the offer named
    (`existing_rule_id`) when it still exists with the same target, else the strongest one
    saved now (one added since the offer), so no second rule on the same target is added.
    Otherwise a new rule is added."""
    me = ensure_self_diner(session)
    candidate = _offered_rule(session, line, me.id)
    saved = list(session.scalars(select(DietaryRule).where(DietaryRule.diner_id == me.id)))
    strongest = strongest_equal(candidate, saved)
    if covers(strongest, candidate.rule_type):
        assert strongest is not None
        return {**line, "state": "known", "existing_rule_id": strongest.id,
                "existing_rule_type": strongest.rule_type}
    existing = next(
        (
            rule
            for rule in saved
            if rule.id == line.get("existing_rule_id") and same_target(rule, candidate)
        ),
        strongest,
    )
    if existing is not None:
        previous = existing.rule_type
        existing.rule_type = candidate.rule_type
        session.flush()
        rule_id, upgraded_from = existing.id, previous
    else:
        session.add(candidate)
        session.flush()
        rule_id, upgraded_from = candidate.id, None
    return {
        **line,
        "state": "confirmed",
        "rule_id": rule_id,
        "rule_type": candidate.rule_type,
        "upgraded_from": upgraded_from,
    }


def confirm_line(
    session: Session, write_id: int, index: int, accept: bool
) -> MemoryWrite:
    """Answer an allergy offer: accepted writes the rule, declined writes nothing. 409
    `not_offered` for any other line."""
    try:
        write, line = _line(session, write_id, index)
        if line["kind"] != "allergy" or line["state"] != "offered":
            raise LineError(409, "not_offered")
        if not accept:
            return _save(session, write, index, {**line, "state": "declined"})
        return _save(session, write, index, _confirm(session, line))
    except Exception:
        session.rollback()
        raise
