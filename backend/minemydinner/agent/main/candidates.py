"""Refill candidates: the facts a result with a count gap or surplus carries (decoupling
design, Scope 3).

For each category the plan lacks, the dishes of the library that fit the meal (the diners'
rules, this meal's avoidances, the stock mode, the time limit, the owned cookware, the recently
cooked dishes to leave out, the ingredients every dish must use) with what the agent needs to
choose, or why none fit; for a surplus, the dishes that could go. A candidate removed
earlier carries how (`refill_marks`) and is listed after the others. Code only reports: it
adds and removes no dish because of these."""

from collections.abc import Mapping, Sequence
from typing import Literal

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
# What `left_out`'s `no_other_dish` means, for the description of each tool that can return it.
NO_OTHER_DISH_NOTE = (
    "left_out no_other_dish: every dish of the type is already on the plan or was removed, or "
    "the library has none; nothing else excluded them"
)
# What a candidate's `removed` mark means, as its own sentence after the candidates.
REMOVED_MARK_NOTE = (
    "A candidate marked removed left the plan earlier: by_user, the user removed it in this "
    "meal; this_turn, it was removed in this turn."
)


class Candidate(BaseModel):
    id: int
    title: str
    dish_type: str
    time_min: int | None
    missing: list[str]
    rating: int | None
    # How the dish left the plan earlier (`refill_marks`); None: it did not. The tool payload
    # carries the key only when set (`refill_payload`).
    removed: Literal["by_user", "this_turn"] | None = None


class CategoryCandidates(BaseModel):
    dishes: list[Candidate] = Field(default_factory=list)
    # Why none fit: reason -> how many dishes of the category's types not on the plan, each
    # under its first reason; or `no_other_dish` -> how many are on the plan or were removed,
    # when there is no other (0: the library has none). Filled only when `dishes` is empty.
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
    """The categories of `count_gaps` or `count_surplus` to act on. A side's gap or surplus
    is counted in the `dishes` total too, so `dishes` stands only for the dishes no side
    accounts for."""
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
    """How many dishes of `dish_types` each reason leaves out, a dish under its first one;
    `no_other_dish` when every such dish is in `exclude_ids` or there is none."""
    every = search_recipes(
        session,
        None,
        ctx,
        dish_types=dish_types,
        limit=None,
        show_blocked=True,
    ).hits
    excluded = set(exclude_ids)
    hits = [hit for hit in every if hit.id not in excluded]
    if not hits:
        return {"no_other_dish": len(every)}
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


def _ids(card: Mapping | None) -> set[int]:
    return {r["id"] for r in (card or {}).get("recipes") or []}


def refill_marks(values: Mapping) -> dict[int, str]:
    """For each dish removed earlier, its mark from its latest removal: `by_user` when that
    removal was the user's, else `this_turn` when the dish left the plan in this turn.

    The user's removals are the `remove` entries of the edit logs with `by` `user` or no `by`
    (a hand edit's), in the `plan_versions` after the newest card with `new_meal` and in the
    current plan. Each entry counts once by its action, `recipe_id` and `at`: an edited card
    is both the current plan and the newest version, and a hand edit's log carries the earlier
    entries of its manual version (the action too, so a remove and an add at the same moment
    both count). A later removal by the agent replaces a user's removal; a later card that
    holds the dish again (an add, a restore, a rebuild) cancels it.

    In this turn: on the plan the turn began with (`turn_before`), or on the newest card with
    `new_meal` this turn added, and not on the current plan; no `turn_before`, none. A new
    meal's card drops the old meal's dishes without removing them. Facts only: the agent
    decides what the marks mean."""
    versions = list(values.get("plan_versions") or [])
    start = next(
        (i for i in range(len(versions) - 1, -1, -1) if versions[i].get("new_meal")), -1
    )
    current = values.get("current_plan")
    cards = [*versions[start + 1 :], *([current] if current else [])]
    seen: set[tuple] = set()
    by_user: dict[int, bool] = {}
    for card in cards:
        for entry in (card.get("edit") or {}).get("log") or []:
            key = (entry.get("action"), entry.get("recipe_id"), entry.get("at"))
            if key in seen or entry.get("recipe_id") is None:
                continue
            seen.add(key)
            if entry.get("action") == "remove":
                by_user[entry["recipe_id"]] = entry.get("by", "user") == "user"
        # A card's dishes follow its log: a dish on it came back after any removal above.
        for recipe_id in _ids(card):
            by_user.pop(recipe_id, None)
    turn_before = values.get("turn_before") or {}
    before = turn_before.get("current_plan")
    if turn_before.get("plan_versions") is not None:
        added = versions[len(turn_before["plan_versions"]) :]
        before = next((c for c in reversed(added) if c.get("new_meal")), before)
    this_turn = _ids(before) - _ids(current)
    marks = {recipe_id: "by_user" for recipe_id, user in by_user.items() if user}
    for recipe_id in this_turn:
        marks.setdefault(recipe_id, "this_turn")
    return marks


def refill_candidates(
    session: Session,
    client: LLMClient | None,
    ctx: PlanningContext,
    spec: dict,
    request: dict,
    gaps: dict[str, int],
    exclude_ids: Sequence[int],
    marks: Mapping[int, str] | None = None,
) -> dict[str, CategoryCandidates]:
    """Up to `CANDIDATE_LIMIT` fitting dishes per category the plan lacks, in the search's
    order. The request's query only ranks: a dish it does not reach is ranked last, never
    dropped. The request's recent days and the spec's `all_use` filter, and its `must_use` and
    `prefer_use` rank, as in the shortlist. `exclude_ids`: the plan's dishes and the ones this
    change removed, never listed. `marks` (`refill_marks`): a dish removed earlier is listed
    with its mark in `removed`, after the unmarked dishes of its category (each group in the
    search's order), before the `CANDIDATE_LIMIT` cut."""
    marks = marks or {}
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
                removed=marks.get(hit.id),
            )
            for hit in hits
            if not hit.missing_cookware
        ]
        # Stable: each group keeps the search's order.
        dishes = sorted(dishes, key=lambda dish: dish.removed is not None)[:CANDIDATE_LIMIT]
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
    """The unlocked plan dishes of the categories with a surplus, in the plan's order. A
    surplus on a side is not also one of either side (`_wanted`)."""
    dish_types = {kind for category in _wanted(surplus) for kind in _dish_types(category)}
    locked = locked_ids(plan)
    return [
        {"id": r["id"], "title": r["title"], "dish_type": r["dish_type"]}
        for r in plan["recipes"]
        if r["dish_type"] in dish_types and r["id"] not in locked
    ]
