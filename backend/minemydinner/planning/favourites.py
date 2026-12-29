"""The user's favourite dishes, worked out from the ratings and the saved plans."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from minemydinner.models.planning import Rating
from minemydinner.models.recipes import Recipe
from minemydinner.planning.context import PlanningContext
from minemydinner.planning.named import recipes_using
from minemydinner.planning.saved_plans import recent_recipe_ids, saved_plan_items
from minemydinner.planning.search import BlockedHit, over_time_limit, search_recipes

if TYPE_CHECKING:
    from minemydinner.agent.request import ParsedRequest
    from minemydinner.planning.shortlist import ShortlistResult
    from minemydinner.planning.validate import PlanSpec

FavouriteKind = Literal["liked", "often", "both"]
LIKED_MIN_RATING = 4
OFTEN_MIN_PLANS = 2
OFTEN_WINDOW_DAYS = 90
# Why a favourite was not put in front; the first that applies is given.
LEFT_OUT_REASONS = (
    "rule",
    "unknown_allergen",
    "all_use",
    "time_limit",
    "recent",
    "not_in_stock",
    "cookware",
    "over_cap",
    "other",
)


@dataclass(frozen=True)
class Favourite:
    id: int
    title: str
    dish_type: str
    rating: int | None
    saved_plans_90d: int
    # The newest plan of the window that holds the dish.
    last_saved: datetime | None


def find_favourites(
    session: Session, kind: FavouriteKind, own_plan_id: int | None
) -> list[Favourite]:
    """The dishes of `kind`: "liked" is rated LIKED_MIN_RATING or more, "often" is in
    OFTEN_MIN_PLANS or more plans saved in the last OFTEN_WINDOW_DAYS days, whatever its
    rating, and "both" is either. The plan `own_plan_id` is not counted. Order: rating high
    to low (unrated last), then saved plans high to low, then newest saved, then id."""
    ratings = session.execute(
        select(Recipe.id, Recipe.title, Recipe.dish_type, Rating.score)
        .join(Rating, Rating.recipe_id == Recipe.id)
        .where(Rating.score.is_not(None))
    )
    since = datetime.now(timezone.utc) - timedelta(days=OFTEN_WINDOW_DAYS)
    items = saved_plan_items(since, own_plan_id).subquery()
    saved = session.execute(
        select(
            Recipe.id,
            Recipe.title,
            Recipe.dish_type,
            func.count(items.c.id.distinct()).label("plans"),
            func.max(items.c.confirmed_at).label("last_saved"),
        )
        .join(items, items.c.recipe_id == Recipe.id)
        .group_by(Recipe.id)
    )
    scores = {row.id: row for row in ratings}
    counts = {row.id: row for row in saved}

    liked = {i for i, row in scores.items() if row.score >= LIKED_MIN_RATING}
    often = {i for i, row in counts.items() if row.plans >= OFTEN_MIN_PLANS}
    chosen = {"liked": liked, "often": often, "both": liked | often}[kind]

    favourites = []
    for recipe_id in chosen:
        dish = scores.get(recipe_id) or counts[recipe_id]
        count = counts.get(recipe_id)
        favourites.append(
            Favourite(
                id=recipe_id,
                title=dish.title,
                dish_type=dish.dish_type,
                rating=scores[recipe_id].score if recipe_id in scores else None,
                saved_plans_90d=count.plans if count else 0,
                last_saved=count.last_saved if count else None,
            )
        )

    def order(favourite: Favourite) -> tuple:
        last = favourite.last_saved
        return (
            -(favourite.rating or 0),
            -favourite.saved_plans_90d,
            -last.timestamp() if last else float("inf"),
            favourite.id,
        )

    return sorted(favourites, key=order)


@dataclass(frozen=True)
class LeftOut:
    """A favourite that was not put in front, and why (one of LEFT_OUT_REASONS)."""

    id: int
    title: str
    reason: str
    # "rule": the conflicts of BlockedHit (diner keys, never a name). "all_use",
    # "not_in_stock", "cookware": the names that are lacking. Otherwise empty.
    detail: list


def left_out_reasons(
    session: Session,
    ctx: PlanningContext,
    spec: "PlanSpec",
    parsed: "ParsedRequest",
    result: "ShortlistResult",
) -> list[LeftOut]:
    """The favourites of `result` that were not put in front: the not reached, then those
    lacking cookware, then those past the cap, each in favourite order. A favourite not
    reached is looked up again with no filter of the request, and the request's conditions
    are then applied to it one by one."""
    ids = [favourite.id for favourite in result.not_reached]
    found = search_recipes(session, None, ctx, only_ids=ids, show_blocked=True, limit=None)
    hits = {hit.id: hit for hit in found.hits}
    users = {
        name: recipes_using(session, ctx, name, ids) for name in spec.all_use if name.strip()
    }
    recent: set[int] = set()
    if parsed.exclude_recent_days is not None:
        query = recent_recipe_ids(parsed.exclude_recent_days, ctx.constraints.own_plan_id)
        recent = set(session.scalars(query))

    def why(hit: BlockedHit) -> tuple[str, list]:
        if hit.conflicts:
            return "rule", hit.conflicts
        if hit.blocked_unknown:
            return "unknown_allergen", []
        lacking = [name for name, recipe_ids in users.items() if hit.id not in recipe_ids]
        if lacking:
            return "all_use", lacking
        if over_time_limit(hit.time_min, hit.time_source, spec.time_limit_min):
            return "time_limit", []
        if hit.id in recent:
            return "recent", []
        if spec.mode == "fridge_only" and hit.missing:
            return "not_in_stock", hit.missing
        if hit.missing_cookware:
            return "cookware", hit.missing_cookware
        return "other", []

    left_out = [LeftOut(f.id, f.title, *why(hits[f.id])) for f in result.not_reached]
    left_out += [LeftOut(f.id, f.title, "cookware", names) for f, names in result.no_cookware]
    left_out += [LeftOut(f.id, f.title, "over_cap", []) for f in result.over_cap]
    return left_out
