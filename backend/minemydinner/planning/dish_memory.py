"""What the user's memory says about a dish, for the agent engine's planning: the rating and
the newest notes. Facts come by code (search hits and the shortlist), never through a tool."""

import logging
from collections.abc import Callable, Sequence
from typing import TypeVar

from langgraph.store.base import BaseStore
from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.memory.store import NOTES_PER_DISH, planning_notes_many
from minemydinner.models.planning import Rating
from minemydinner.text_lines import one_line

NOTE_TEXT_MAX = 60
__all__ = [
    "NOTES_PER_DISH",
    "NOTE_TEXT_MAX",
    "DishMemory",
    "dish_memory",
    "dish_ratings",
    "hit_notes",
    "memory_fields",
    "read_memory",
]

logger = logging.getLogger(__name__)
T = TypeVar("T")


def read_memory(read: Callable[[], T]) -> T | None:
    """`read()`, or None when it raises: a Store read that fails leaves the step without
    memory instead of failing it. Only the exception's type is logged, never its text, which
    may hold a URL. Wrap Store calls only, so session and SQL errors still fail the step."""
    try:
        return read()
    except Exception as exc:
        logger.warning("memory read failed: %s", type(exc).__name__)
        return None


class DishMemory(dict[int, dict]):
    """`dish_memory`'s result: a dict by recipe id, with `unavailable` true when the notes
    could not be read (every dish then has its rating and no notes)."""

    def __init__(self, *args, unavailable: bool = False, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.unavailable = unavailable


def dish_ratings(session: Session, recipe_ids: Sequence[int]) -> dict[int, int]:
    """The user's score of each rated dish among `recipe_ids`, in one query."""
    if not recipe_ids:
        return {}
    rows = session.execute(
        select(Rating.recipe_id, Rating.score).where(Rating.recipe_id.in_(recipe_ids))
    )
    return {recipe_id: score for recipe_id, score in rows}


def dish_memory(
    session: Session, store: BaseStore, recipe_ids: Sequence[int]
) -> DishMemory:
    """For every id, `{"rating": int | None, "notes": [...]}`. Notes are those of
    `planning_notes`, each text on one line cut to NOTE_TEXT_MAX characters; one query reads
    all the ratings and one Store call all the notes. When the Store call fails, every dish
    has `"notes": []` and the result is marked `unavailable`."""
    ids = list(dict.fromkeys(recipe_ids))
    scores = dish_ratings(session, ids)
    notes_by_id = read_memory(lambda: planning_notes_many(store, ids))
    out = DishMemory(unavailable=notes_by_id is None)
    for recipe_id in ids:
        notes = [
            {**note, "text": one_line(note["text"], NOTE_TEXT_MAX)}
            for note in (notes_by_id[recipe_id] if notes_by_id is not None else [])
        ]
        out[recipe_id] = {"rating": scores.get(recipe_id), "notes": notes}
    return out


def hit_notes(memory: dict[int, dict], recipe_id: int) -> dict:
    """What a search hit carries from `dish_memory`'s result: spread last into the hit."""
    return {"notes": memory[recipe_id]["notes"]}


def memory_fields(memory: DishMemory) -> dict:
    """What a search result carries at its top level from `dish_memory`'s result: spread last.
    Nothing when the notes were read."""
    return {"memory_unavailable": True} if memory.unavailable else {}
