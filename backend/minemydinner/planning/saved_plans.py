"""The saved plans, read in one place: the recency filter of the search and the favourites
share what a saved plan is, its date and the thread's own plan left out."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import Select, select

from minemydinner.models.planning import MealPlan, MealPlanItem


def saved_plan_items(since: datetime, own_plan_id: int | None) -> Select:
    """`(recipe_id, plan id, confirmed_at)` for every dish of the plans saved at or after
    `since`. Lines whose recipe is gone and the plan `own_plan_id` are left out. A dish
    listed twice in a plan gives two rows."""
    query = (
        select(MealPlanItem.recipe_id, MealPlan.id, MealPlan.confirmed_at)
        .join(MealPlan, MealPlan.id == MealPlanItem.plan_id)
        .where(MealPlan.confirmed_at >= since, MealPlanItem.recipe_id.is_not(None))
    )
    if own_plan_id is not None:
        query = query.where(MealPlan.id != own_plan_id)
    return query


def recent_recipe_ids(exclude_recent_days: int, own_plan_id: int | None) -> Select:
    """The recipe ids of the plans saved in the last `exclude_recent_days` days, the plan
    `own_plan_id` left out: what "cooked recently" means."""
    since = datetime.now(timezone.utc) - timedelta(days=exclude_recent_days)
    items = saved_plan_items(since, own_plan_id).subquery()
    return select(items.c.recipe_id)
