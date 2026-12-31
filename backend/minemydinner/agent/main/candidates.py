"""Refill candidates: the facts a result with a count gap or surplus carries (decoupling
design, Scope 3).

For each category the plan lacks, the dishes of the library that fit the meal (the diners'
rules, this meal's avoidances, the stock mode, the time limit, the owned cookware, the recently
cooked dishes to leave out, the ingredients every dish must use) with what the agent needs to
choose, or why none fit; for a surplus, the dishes that could go. Code only
reports: it adds and removes no dish because of these."""

from collections.abc import Sequence

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from minemydinner.agent.change_rules import stated_mode
from minemydinner.agent.edits import locked_ids
from minemydinner.llm.client import AllModelsFailed, LLMClient
from minemydinner.planning.composition import (
    COUNTED_DISH_TYPES,
    DISH_TYPE_OF_CATEGORY,
    SPLIT_CATEGORIES,
)
from minemydinner.planning.context import PlanningContext
from minemydinner.planning.named import recipes_using
from minemydinner.planning.saved_plans import recent_recipe_ids
from minemydinner.planning.search import BlockedHit, over_time_limit, search_recipes

CANDIDATE_LIMIT = 5


class Candidate(BaseModel):
    id: int
    title: str
    dish_type: str
    time_min: int | None
    missing: list[str]
    rating: int | None


class CategoryCandidates(BaseModel):
    dishes: list[Candidate] = Field(default_factory=list)
    # Why none fit: reason -> how many dishes of the category's types not on the plan, each
    # under its first reason. Filled only when `dishes` is empty.
    left_out: dict[str, int] = Field(default_factory=dict)


class _NoEmbeddings:
    """Stands in when there is no model client: the search then ranks a query by text."""

    def embed(self, texts: list[str], task: str = "embeddings") -> list[list[float]]:
        raise AllModelsFailed("no model client")


def _dish_types(category: str) -> list[str]:
    """The dish types of a category; `dishes` covers both sides."""
    if category == "dishes":
        return list(COUNTED_DISH_TYPES)
    return [DISH_TYPE_OF_CATEGORY[category]]


def _names(*groups: Sequence[str] | None) -> list[str]:
    """The stated names of the groups, once each (as the shortlist reads them)."""
    return list(dict.fromkeys(n for group in groups for n in group or [] if n.strip()))


def _wanted(gaps: dict[str, int]) -> list[str]:
    """The categories to search for. `count_gaps` counts a side's gap in the `dishes` total
    too, so `dishes` is searched only for the dishes no side asks for."""
    free = gaps.get("dishes", 0) - sum(gaps.get(side, 0) for side in SPLIT_CATEGORIES)
    return [name for name, gap in gaps.items() if (free if name == "dishes" else gap) > 0]


def _left_out(
    session: Session,
    ctx: PlanningContext,
    dish_types: list[str],
    exclude_ids: Sequence[int],
    fridge_only: bool,
    max_time: int | None,
    recent_days: int | None,
    all_use: list[str],
) -> dict[str, int]:
    """How many dishes of `dish_types` each reason leaves out, a dish under its first one."""
    hits = search_recipes(
        session,
        None,
        ctx,
        dish_types=dish_types,
        exclude_ids=exclude_ids,
        limit=None,
        show_blocked=True,
    ).hits
    ids = [hit.id for hit in hits]
    recent: set[int] = set()
    if recent_days is not None:
        own = ctx.constraints.own_plan_id
        recent = set(session.scalars(recent_recipe_ids(recent_days, own)))
    users = [recipes_using(session, ctx, name, ids) for name in all_use]
    counts: dict[str, int] = {}
    for hit in hits:
        assert isinstance(hit, BlockedHit)
        reasons = (
            ("diner_rule", bool(hit.conflicts)),
            ("unknown_allergens", bool(hit.blocked_unknown)),
            ("not_in_stock", fridge_only and bool(hit.missing)),
            ("over_time_limit", over_time_limit(hit.time_min, hit.time_source, max_time)),
            ("missing_cookware", bool(hit.missing_cookware)),
            ("recent", hit.id in recent),
            ("all_use", any(hit.id not in using for using in users)),
        )
        reason = next((name for name, applies in reasons if applies), None)
        if reason is not None:
            counts[reason] = counts.get(reason, 0) + 1
    return counts


def refill_candidates(
    session: Session,
    client: LLMClient | None,
    ctx: PlanningContext,
    spec: dict,
    request: dict,
    gaps: dict[str, int],
    exclude_ids: Sequence[int],
) -> dict[str, CategoryCandidates]:
    """Up to `CANDIDATE_LIMIT` fitting dishes per category the plan lacks, in the search's
    order. The request's query only ranks: a dish it does not reach is ranked last, never
    dropped. The request's recent days and the spec's `all_use` filter, and its `must_use` and
    `prefer_use` rank, as in the shortlist. `exclude_ids`: the plan's dishes and the ones this change removed."""
    fridge_only = stated_mode(spec) == "fridge_only"
    max_time = spec.get("time_limit_min")
    recent_days = request.get("exclude_recent_days")
    all_use = _names(spec.get("all_use"))
    preferred = _names(spec.get("must_use"), spec.get("prefer_use"))
    found: dict[str, CategoryCandidates] = {}
    for category in _wanted(gaps):
        dish_types = _dish_types(category)
        hits = search_recipes(
            session,
            client or _NoEmbeddings(),
            ctx,
            query=request.get("query"),
            max_time=max_time,
            must_use=all_use or None,
            prefer_use=preferred,
            exclude_recent_days=recent_days,
            dish_types=dish_types,
            exclude_ids=exclude_ids,
            limit=None,
            keep_unmatched=True,
            makeable_only=fridge_only,
        ).hits
        dishes = [
            Candidate(
                id=hit.id,
                title=hit.title,
                dish_type=hit.dish_type,
                time_min=hit.time_min,
                missing=hit.missing,
                rating=hit.rating,
            )
            for hit in hits
            if not hit.missing_cookware
        ][:CANDIDATE_LIMIT]
        left_out = (
            {}
            if dishes
            else _left_out(
                session,
                ctx,
                dish_types,
                exclude_ids,
                fridge_only,
                max_time,
                recent_days,
                all_use,
            )
        )
        found[category] = CategoryCandidates(dishes=dishes, left_out=left_out)
    return found


def surplus_dishes(plan: dict, surplus: dict[str, int]) -> list[dict]:
    """The unlocked plan dishes of the categories with a surplus, in the plan's order."""
    dish_types = {kind for category in surplus for kind in _dish_types(category)}
    locked = locked_ids(plan)
    return [
        {"id": r["id"], "title": r["title"], "dish_type": r["dish_type"]}
        for r in plan["recipes"]
        if r["dish_type"] in dish_types and r["id"] not in locked
    ]
