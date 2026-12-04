"""Fuzzy dish matching (spec 6.4, added 2026-12-03): when the user's name for a dish finds no
single library title, code retrieves the similar titles, and a matching model says which one
the user meant, if any.

Retrieval is plain Python: titles are scored by character overlap after replacing the
dictionary's ingredient aliases with the ingredient's name, so "番茄炒蛋" finds "西红柿炒鸡蛋".
"""

import logging
import re
from collections.abc import Callable, Iterable

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.llm.client import LLMClient, StructuredResult
from minemydinner.memory.extraction import PROMPT_DIR, RecentDish
from minemydinner.models import Ingredient, Recipe

logger = logging.getLogger(__name__)

# A version any record has used is never edited; a change makes the next version.
MATCH_PROMPT_VERSION = "match_v1"
# Similar titles: those scoring at least MATCH_MIN_SCORE, best first, at most MATCH_TOP_K.
MATCH_MIN_SCORE = 0.5
MATCH_TOP_K = 5
# Shorter aliases ("蛋", "鱼") would rewrite too much of a dish name.
MIN_ALIAS_LENGTH = 2

# Brackets and what they hold ("红烧肉（快手版）"), then any whitespace.
_BRACKETS = re.compile(r"\([^()]*\)|（[^（）]*）|\[[^\[\]]*\]|【[^【】]*】")
_SPACES = re.compile(r"\s+")


def load_match_prompt(version: str = MATCH_PROMPT_VERSION) -> str:
    # The files end with one newline, which is not part of the prompt.
    text = (PROMPT_DIR / f"{version}.md").read_text(encoding="utf-8")
    return text.removesuffix("\n")


# ---- retrieval ----


def dictionary_aliases(session: Session) -> dict[str, str]:
    """Each dictionary alias (case folded, at least MIN_ALIAS_LENGTH long) and the name it
    stands for: a Chinese alias the entry's `name_zh`, an English one its `name_en`. An alias
    two entries share keeps the first entry's name."""
    rows = session.execute(
        select(
            Ingredient.name_zh,
            Ingredient.name_en,
            Ingredient.aliases_zh,
            Ingredient.user_aliases_zh,
            Ingredient.aliases_en,
            Ingredient.user_aliases_en,
        ).order_by(Ingredient.id)
    ).all()
    aliases: dict[str, str] = {}

    def add(words: Iterable[str], name: str | None) -> None:
        if not name:
            return
        for word in words:
            key = word.casefold().strip()
            if len(key) >= MIN_ALIAS_LENGTH and key != name.casefold():
                aliases.setdefault(key, name.casefold())

    for name_zh, name_en, aliases_zh, user_zh, aliases_en, user_en in rows:
        add([*(aliases_zh or []), *(user_zh or [])], name_zh)
        add([*(aliases_en or []), *(user_en or [])], name_en)
    return aliases


def normalize_dish_name(name: str, aliases: dict[str, str]) -> str:
    """Case folded, without brackets and their content or spaces, each alias replaced by its
    ingredient's name (longest alias first, in one pass, so a replacement is never rewritten)."""
    text = _SPACES.sub("", _BRACKETS.sub("", name.casefold()))
    if not aliases or not text:
        return text
    words = sorted((word for word in aliases if word in text), key=len, reverse=True)
    if not words:
        return text
    pattern = re.compile("|".join(re.escape(word) for word in words))
    return pattern.sub(lambda found: aliases[found.group(0)], text)


def dish_score(left: str, right: str) -> float:
    """Dice over the character sets of two normalized names."""
    a, b = set(left), set(right)
    if not a or not b:
        return 0.0
    return 2 * len(a & b) / (len(a) + len(b))


def rank_dishes(
    name: str, dishes: Iterable[RecentDish], aliases: dict[str, str]
) -> list[tuple[float, RecentDish]]:
    """The dishes with their score against `name`, best first (ties keep the given order)."""
    said = normalize_dish_name(name, aliases)
    scored = [
        (dish_score(said, normalize_dish_name(dish.title, aliases)), dish) for dish in dishes
    ]
    return sorted(scored, key=lambda pair: -pair[0])


def similar_recipes(
    session: Session, name: str, aliases: dict[str, str] | None = None
) -> list[RecentDish]:
    """Library titles scoring at least MATCH_MIN_SCORE against `name`, best first, at most
    MATCH_TOP_K."""
    if aliases is None:
        aliases = dictionary_aliases(session)
    rows = session.execute(select(Recipe.id, Recipe.title).order_by(Recipe.id)).all()
    dishes = [RecentDish(recipe_id=row.id, title=row.title, saved_on=None) for row in rows]
    ranked = rank_dishes(name, dishes, aliases)
    return [dish for score, dish in ranked if score >= MATCH_MIN_SCORE][:MATCH_TOP_K]


# ---- the matching model ----


class DishMatch(BaseModel):
    recipe_id: int | None = Field(
        description="The id of the candidate that is the user's dish; null when none is, or "
        "when you cannot tell between several."
    )
    sure: bool = Field(
        description="true when you are sure of the answer: the dish is that candidate, or it "
        "is none of them; false when you cannot tell."
    )


# None: the call failed.
Matcher = Callable[[str, list[RecentDish]], StructuredResult[DishMatch] | None]


def match_dish(
    client: LLMClient, task: str, said: str, candidates: list[RecentDish]
) -> StructuredResult[DishMatch]:
    listed = "\n".join(f"- {dish.recipe_id}: {dish.title}" for dish in candidates)
    messages = [
        SystemMessage(load_match_prompt()),
        HumanMessage(f"The user's name for the dish: {said}\n\nCandidates (recipe_id: title):\n"
                     f"{listed}"),
    ]
    return client.invoke_structured(task, messages, DishMatch)


def make_matcher(client: LLMClient, task: str) -> Matcher:
    """A matcher on `client` and `task`; a failed call (any error) is logged and is None."""

    def match(said: str, candidates: list[RecentDish]) -> StructuredResult[DishMatch] | None:
        try:
            return match_dish(client, task, said, candidates)
        except Exception:
            logger.exception("Dish matching failed")
            return None

    return match

