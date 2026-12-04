"""The user's memory (T1.6 spec 6.5-6.7): the chat's memory lines (undo, choose the dish,
answer an allergy offer), a recipe's notes and rating, and the taste preferences.

Writes from the recipe page and the people page are not recorded in `memory_writes`: they
are not extractions. Taste preferences live under `/api/memory/preferences`; the app
preferences under `/api/preferences` are unrelated.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from langgraph.store.base import BaseStore
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.orm import Session

from minemydinner.api.deps import ApiError, StoreDep
from minemydinner.db import get_session
from minemydinner.memory.apply import client_memory
from minemydinner.memory.lines import LineError, choose_line, confirm_line, undo_line
from minemydinner.memory.store import (
    Note,
    TastePreference,
    add_note,
    add_taste_preference,
    clear_replaced_taste_preferences,
    delete_note,
    delete_taste_preference,
    list_notes,
    list_taste_preferences,
    note_counts,
    restate_taste_preference,
    update_note,
    update_taste_preference,
)
from minemydinner.models import Rating, Recipe

router = APIRouter(prefix="/api/memory")

SessionDep = Annotated[Session, Depends(get_session)]

# A note or a preference: trimmed, 1-200 characters.
MemoryText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class TextIn(BaseModel):
    text: MemoryText


class ChooseIn(BaseModel):
    recipe_id: int | None


class ConfirmIn(BaseModel):
    accept: bool


class RatingIn(BaseModel):
    score: Annotated[int, Field(ge=1, le=5)] | None


class RatingOut(BaseModel):
    score: int | None


class TastePreferenceOut(TastePreference):
    # For a replaced preference: the text of the one that replaced it.
    replaced_text: str | None = None
    # True when the preference that replaced this one was deleted (a tombstone).
    replaced_deleted: bool = False


def _same_text(left: str, right: str) -> bool:
    return left.strip().casefold() == right.strip().casefold()


# ---- memory lines ----


def _line_error(error: LineError) -> ApiError:
    return ApiError(error.status_code, error.code)


@router.post("/writes/{write_id}/lines/{index}/undo")
def undo(write_id: int, index: int, session: SessionDep, store: StoreDep) -> dict[str, Any]:
    try:
        return client_memory(undo_line(session, store, write_id, index))
    except LineError as error:
        raise _line_error(error) from error


@router.post("/writes/{write_id}/lines/{index}/choose")
def choose(
    write_id: int, index: int, body: ChooseIn, session: SessionDep, store: StoreDep
) -> dict[str, Any]:
    try:
        return client_memory(choose_line(session, store, write_id, index, body.recipe_id))
    except LineError as error:
        raise _line_error(error) from error


@router.post("/writes/{write_id}/lines/{index}/confirm")
def confirm(write_id: int, index: int, body: ConfirmIn, session: SessionDep) -> dict[str, Any]:
    try:
        return client_memory(confirm_line(session, write_id, index, body.accept))
    except LineError as error:
        raise _line_error(error) from error


# ---- notes ----


def _recipe(session: Session, recipe_id: int) -> Recipe:
    recipe = session.get(Recipe, recipe_id)
    if recipe is None:
        raise ApiError(404, "not_found")
    return recipe


@router.get("/recipes/{recipe_id}/notes")
def get_notes(recipe_id: int, session: SessionDep, store: StoreDep) -> list[Note]:
    _recipe(session, recipe_id)
    return list_notes(store, recipe_id)


@router.post("/recipes/{recipe_id}/notes", status_code=201)
def post_note(recipe_id: int, body: TextIn, session: SessionDep, store: StoreDep) -> Note:
    _recipe(session, recipe_id)
    note = add_note(store, recipe_id, body.text, "page", None)
    if note is None:
        raise ApiError(409, "duplicate_note")
    return note


@router.patch("/recipes/{recipe_id}/notes/{key}")
def patch_note(
    recipe_id: int, key: str, body: TextIn, session: SessionDep, store: StoreDep
) -> Note:
    _recipe(session, recipe_id)
    others = [note for note in list_notes(store, recipe_id) if note.key != key]
    if any(_same_text(note.text, body.text) for note in others):
        raise ApiError(409, "duplicate_note")
    note = update_note(store, recipe_id, key, body.text)
    if note is None:
        raise ApiError(404, "not_found")
    return note


@router.delete("/recipes/{recipe_id}/notes/{key}", status_code=204)
def remove_note(recipe_id: int, key: str, store: StoreDep) -> Response:
    if not delete_note(store, recipe_id, key):
        raise ApiError(404, "not_found")
    return Response(status_code=204)


@router.get("/notes/counts")
def get_note_counts(store: StoreDep, recipe_ids: str = "") -> dict[str, int]:
    """The number of notes per recipe, for the ids given as "1,2,3"; recipes without
    notes are left out."""
    try:
        ids = [int(part) for part in recipe_ids.split(",") if part.strip()]
    except ValueError as error:
        raise ApiError(422, "invalid_recipe_ids") from error
    return {str(recipe_id): n for recipe_id, n in note_counts(store, ids).items() if n}


# ---- rating ----


@router.put("/recipes/{recipe_id}/rating")
def put_rating(recipe_id: int, body: RatingIn, session: SessionDep) -> RatingOut:
    """Set the recipe's rating; null clears it (the row is deleted)."""
    _recipe(session, recipe_id)
    rating = session.get(Rating, recipe_id)
    if body.score is None:
        if rating is not None:
            session.delete(rating)
    elif rating is None:
        session.add(Rating(recipe_id=recipe_id, score=body.score))
    else:
        rating.score = body.score
    session.commit()
    return RatingOut(score=body.score)


# ---- taste preferences ----


def _preference_out(
    preference: TastePreference, by_key: dict[str, TastePreference]
) -> TastePreferenceOut:
    replacement = by_key.get(preference.replaced_by) if preference.replaced_by else None
    gone = replacement is not None and replacement.status == "deleted"
    return TastePreferenceOut(
        **preference.model_dump(),
        replaced_text=replacement.text if replacement and not gone else None,
        replaced_deleted=gone,
    )


@router.get("/preferences")
def get_preferences(store: StoreDep, include_replaced: bool = False) -> list[TastePreferenceOut]:
    every = list_taste_preferences(store, include_replaced=True)
    by_key = {preference.key: preference for preference in every}
    shown = every if include_replaced else [p for p in every if p.status == "active"]
    return [_preference_out(preference, by_key) for preference in shown]


def _check_new_text(store: BaseStore, text: str, key: str | None = None) -> None:
    active = list_taste_preferences(store)
    if any(p.key != key and _same_text(p.text, text) for p in active):
        raise ApiError(409, "duplicate_preference")


@router.post("/preferences", status_code=201)
def post_preference(body: TextIn, store: StoreDep) -> TastePreference:
    _check_new_text(store, body.text)
    return add_taste_preference(store, body.text, None)


@router.patch("/preferences/{key}")
def patch_preference(key: str, body: TextIn, store: StoreDep) -> TastePreference:
    # Only an active preference can be edited; a replaced one or a tombstone is "not found".
    if not any(p.key == key for p in list_taste_preferences(store)):
        raise ApiError(404, "not_found")
    _check_new_text(store, body.text, key)
    preference = update_taste_preference(store, key, body.text)
    if preference is None:
        raise ApiError(404, "not_found")
    return preference


# Declared before `/preferences/{key}` so "replaced" is not read as a key.
@router.delete("/preferences/replaced")
def clear_replaced(store: StoreDep) -> dict[str, int]:
    """Delete the replaced preferences and tombstones; the active ones stay."""
    return {"deleted": clear_replaced_taste_preferences(store)}


@router.delete("/preferences/{key}", status_code=204)
def remove_preference(key: str, store: StoreDep) -> Response:
    if not delete_taste_preference(store, key):
        raise ApiError(404, "not_found")
    return Response(status_code=204)


@router.post("/preferences/{key}/keep")
def keep_preference(key: str, store: StoreDep) -> TastePreference:
    """Still applies: `confirmed_at` becomes now."""
    preference = restate_taste_preference(store, key)
    if preference is None:
        raise ApiError(404, "not_found")
    return preference
