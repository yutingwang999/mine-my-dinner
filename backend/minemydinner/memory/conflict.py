"""Whether the memory a message stated touches the plan card (spec 6.3, added 2026-12-03).

On a memory-only turn that reaches the `other` node, the reply asks whether to adjust the
plan when the memory concerns a dish on the card: a bad rating of that dish, a complaint
note written about it in this turn, or a preference that a small model call finds some
dishes go against. Computed inside the memory job, so the `other` node only reads
`MemoryTurn.conflicts`.
"""

import logging
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field
from sqlalchemy import select

from minemydinner.llm.client import LLMClient
from minemydinner.memory.extraction import PROMPT_DIR, RecentDish
from minemydinner.models import Recipe
from minemydinner.planning.search import search_recipes

logger = logging.getLogger(__name__)

# A version any record has used is never edited; a change makes the next version.
CONFLICT_PROMPT_VERSION = "conflict_v1"
# The kinds of decision a memory-only message may hold and still skip planning (a rule or an
# allergy changes this meal, so it keeps the decided path).
GATED_KINDS = frozenset({"rating", "note", "preference"})
# A rating counts as a reason to swap the dish only when it is this low or lower.
SWAP_MAX_SCORE = 2

CONFLICT_REPLIES = {
    "dish": {
        "zh": "好的，记下了。要把“{titles}”换掉吗？",
        "en": "Got it. Should I swap “{titles}”?",
    },
    "preference": {
        "zh": "好的，记下了。现在的方案里“{titles}”可能不合这个口味，要按这个调整吗？",
        "en": "Got it. “{titles}” in the current plan may not suit this. "
        "Should I adjust the plan?",
    },
}


def load_conflict_prompt(version: str = CONFLICT_PROMPT_VERSION) -> str:
    text = (PROMPT_DIR / f"{version}.md").read_text(encoding="utf-8")
    return text.removesuffix("\n")


class PlanConflict(BaseModel):
    recipe_ids: list[int] = Field(
        description="Ids of the plan's dishes that clearly go against the stated taste."
    )


def gated_decisions(decisions: list[dict[str, Any]]) -> bool:
    """At least one decision, and every one a rating, note or preference."""
    return bool(decisions) and all(d.get("kind") in GATED_KINDS for d in decisions)


def find_plan_conflicts(
    client: LLMClient, task: str, texts: list[str], dishes: list[RecentDish]
) -> list[int]:
    """The ids of `dishes` the model says go against the preference `texts`; ids not among
    the dishes are dropped. A failed call is no conflict."""
    if not texts or not dishes:
        return []
    listed = "\n".join(f"- {dish.recipe_id}: {dish.title}" for dish in dishes)
    wanted = "\n".join(f"- {text}" for text in texts)
    messages = [
        SystemMessage(load_conflict_prompt()),
        HumanMessage(f"The user's new taste:\n{wanted}\n\nDishes of the plan (id: title):\n{listed}"),
    ]
    try:
        answer = client.invoke_structured(task, messages, PlanConflict)
    except Exception:
        logger.exception("Plan conflict check failed")
        return []
    on_card = {dish.recipe_id for dish in dishes}
    return [rid for rid in dict.fromkeys(answer.parsed.recipe_ids) if rid in on_card]


def asks_swap(decision: dict[str, Any]) -> bool:
    """A rating of SWAP_MAX_SCORE or lower, or a complaint note this turn wrote (added or
    replacing; a `same` note wrote nothing, and a note with no marker is no complaint)."""
    if decision.get("kind") == "rating":
        return decision.get("score", 5) <= SWAP_MAX_SCORE
    if decision.get("kind") == "note":
        return decision.get("complaint") is True and decision.get("state") == "applied"
    return False


def plan_conflicts(
    client: LLMClient,
    task: str,
    decisions: list[dict[str, Any]],
    dishes: list[RecentDish],
) -> list[dict[str, Any]]:
    """The conflicts of the turn's decisions with the card's `dishes`, as
    `{recipe_id, title, reason}` (reason "dish" or "preference")."""
    if not dishes or not gated_decisions(decisions):
        return []
    titles = {dish.recipe_id: dish.title for dish in dishes}
    found: list[dict[str, Any]] = []
    for decision in decisions:
        recipe_id = decision.get("recipe_id")
        if recipe_id not in titles or not asks_swap(decision):
            continue
        if not any(c["recipe_id"] == recipe_id for c in found):
            found.append({"recipe_id": recipe_id, "title": titles[recipe_id], "reason": "dish"})
    texts = [
        d["text"]
        for d in decisions
        # A restated preference ("same") counts too: the user's intent is the same whether or
        # not it was stored before; its text is the stored one.
        if d.get("kind") == "preference" and d.get("state") == "applied"
    ]
    for recipe_id in find_plan_conflicts(client, task, texts, dishes):
        found.append({"recipe_id": recipe_id, "title": titles[recipe_id], "reason": "preference"})
    return found


def with_replacements(
    session: Any,
    ctx: Any,
    spec: dict[str, Any],
    plan_ids: list[int],
    conflicts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """The conflicts whose dish has at least one replacement the change path could pick: a
    library recipe of the same dish type, not on the plan, that the shortlist's search keeps
    under the meal's hard conditions (`search_recipes` with no query, so no model or
    embedding call: diner rules and allergies, unknown allergens, this meal's avoidances in
    `ctx`, the time limit, and in fridge-only mode only makeable recipes)."""
    types = {
        row.id: row.dish_type
        for row in session.execute(
            select(Recipe.id, Recipe.dish_type).where(
                Recipe.id.in_([c["recipe_id"] for c in conflicts])
            )
        )
    }
    kept: list[dict[str, Any]] = []
    for conflict in conflicts:
        dish_type = types.get(conflict["recipe_id"])
        if dish_type is None:
            kept.append(conflict)
            continue
        found = search_recipes(
            session,
            None,
            ctx,
            max_time=spec.get("time_limit_min"),
            limit=1,
            dish_types=[dish_type],
            exclude_ids=[*plan_ids, conflict["recipe_id"]],
            makeable_only=spec.get("mode") == "fridge_only",
        )
        if found.hits:
            kept.append(conflict)
    return kept


def conflict_question(conflicts: list[dict[str, Any]], locale: str) -> str | None:
    """The reply asking whether to adjust the plan: a preference conflict first, else a dish;
    None when there is none."""
    key = "zh" if locale == "zh" else "en"
    for reason in ("preference", "dish"):
        titles = [c["title"] for c in conflicts if c["reason"] == reason]
        if titles:
            joined = ("、" if key == "zh" else ", ").join(titles)
            return CONFLICT_REPLIES[reason][key].format(titles=joined)
    return None
