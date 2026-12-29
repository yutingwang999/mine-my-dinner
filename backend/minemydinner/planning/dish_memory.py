"""What the user's memory says about a dish, for the agent engine's planning: the rating and
the newest notes. Facts come by code (search hits and the shortlist), never through a tool."""

from collections.abc import Sequence

from langgraph.store.base import BaseStore
from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.memory.store import NOTES_PER_DISH, planning_notes_many
from minemydinner.models.planning import Rating
from minemydinner.text_lines import one_line

NOTE_TEXT_MAX = 60
__all__ = ["NOTES_PER_DISH", "NOTE_TEXT_MAX", "dish_memory", "hit_notes"]


def dish_memory(
    session: Session, store: BaseStore, recipe_ids: Sequence[int]
) -> dict[int, dict]:
    """For every id, `{"rating": int | None, "notes": [...]}`. Notes are those of
    `planning_notes`, each text on one line cut to NOTE_TEXT_MAX characters; one query reads
    all the ratings and one Store call all the notes."""
    ids = list(dict.fromkeys(recipe_ids))
    scores: dict[int, int | None] = {}
    if ids:
        rows = session.execute(
            select(Rating.recipe_id, Rating.score).where(Rating.recipe_id.in_(ids))
        )
        scores = {recipe_id: score for recipe_id, score in rows}
    notes_by_id = planning_notes_many(store, ids)
    out: dict[int, dict] = {}
    for recipe_id in ids:
        notes = [
            {**note, "text": one_line(note["text"], NOTE_TEXT_MAX)}
            for note in notes_by_id[recipe_id]
        ]
        out[recipe_id] = {"rating": scores.get(recipe_id), "notes": notes}
    return out


def hit_notes(memory: dict[int, dict], recipe_id: int) -> dict:
    """What a search hit carries from `dish_memory`'s result: spread last into the hit."""
    return {"notes": memory[recipe_id]["notes"]}
