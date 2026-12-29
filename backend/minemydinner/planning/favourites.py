"""The user's favourite dishes, worked out from the ratings and the saved plans."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from minemydinner.models.planning import Rating
from minemydinner.models.recipes import Recipe
from minemydinner.planning.saved_plans import saved_plan_items

FavouriteKind = Literal["liked", "often", "both"]
LIKED_MIN_RATING = 4
OFTEN_MIN_PLANS = 2
OFTEN_WINDOW_DAYS = 90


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
