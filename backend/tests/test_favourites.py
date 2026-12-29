from datetime import datetime, timedelta, timezone

from minemydinner.models import MealPlan, MealPlanItem, Rating
from minemydinner.planning.favourites import find_favourites
from tests.planningfakes import make_recipe


def dish(session, title, rating=None):
    recipe = make_recipe(session, title)
    if rating is not None:
        session.add(Rating(recipe_id=recipe.id, score=rating))
        session.flush()
    return recipe


def saved_plan(session, days_ago, *recipes):
    """A plan confirmed `days_ago` days ago; a None recipe is a line whose recipe is gone."""
    confirmed_at = datetime.now(timezone.utc) - timedelta(days=days_ago)
    plan = MealPlan(thread_id="t", constraints={}, confirmed_at=confirmed_at)
    session.add(plan)
    session.flush()
    for recipe in recipes:
        session.add(
            MealPlanItem(
                plan_id=plan.id,
                recipe_id=None if recipe is None else recipe.id,
                recipe_title="gone" if recipe is None else recipe.title,
            )
        )
    session.flush()
    return plan


def find(session, kind, own_plan_id=None):
    return find_favourites(session, kind, own_plan_id)


def ids(favourites):
    return [f.id for f in favourites]


def test_liked_is_rated_4_or_5(session):
    four = dish(session, "four", 4)
    five = dish(session, "five", 5)
    dish(session, "three", 3)
    dish(session, "unrated")
    result = find(session, "liked")
    assert ids(result) == [five.id, four.id]
    first = result[0]
    assert (first.title, first.dish_type, first.rating) == ("five", "vegetable dish", 5)
    assert (first.saved_plans_90d, first.last_saved) == (0, None)


def test_often_counts_plans_in_90_days(session):
    a = dish(session, "A")
    b = dish(session, "B")
    newest = saved_plan(session, 10, a)
    saved_plan(session, 80, a)
    saved_plan(session, 100, b)
    saved_plan(session, 5, b)
    result = find(session, "often")
    assert ids(result) == [a.id]
    assert result[0].saved_plans_90d == 2
    assert result[0].last_saved == newest.confirmed_at


def test_often_counts_any_rating(session):
    unrated = dish(session, "unrated")
    low = dish(session, "low", 2)
    saved_plan(session, 3, unrated, low)
    saved_plan(session, 4, unrated, low)
    result = find(session, "often")
    assert [(f.id, f.rating) for f in result] == [(low.id, 2), (unrated.id, None)]


def test_same_dish_twice_in_one_plan_counts_once(session):
    a = dish(session, "A")
    saved_plan(session, 3, a, a, None)
    saved_plan(session, 4, a, None)
    result = find(session, "often")
    assert [(f.id, f.saved_plans_90d) for f in result] == [(a.id, 2)]


def test_own_plan_is_not_counted(session):
    a = dish(session, "A")
    saved_plan(session, 3, a)
    second = saved_plan(session, 1, a)
    assert ids(find(session, "often")) == [a.id]
    assert find(session, "often", own_plan_id=second.id) == []


def test_both_is_the_union_in_order(session):
    liked = dish(session, "liked", 5)
    both = dish(session, "both", 4)
    often = dish(session, "often")
    saved_plan(session, 3, both, often)
    saved_plan(session, 4, both, often)
    result = find(session, "both")
    assert [(f.id, f.saved_plans_90d) for f in result] == [
        (liked.id, 0),
        (both.id, 2),
        (often.id, 2),
    ]


def test_order_is_rating_then_count_then_newest_then_id(session):
    older = dish(session, "older")
    newer = dish(session, "newer")
    more = dish(session, "more")
    rated = dish(session, "rated", 1)
    twin = dish(session, "twin")
    saved_plan(session, 30, older, more, rated, twin)
    saved_plan(session, 20, older, rated, twin)
    saved_plan(session, 10, newer)
    saved_plan(session, 40, newer, more)
    saved_plan(session, 50, more)
    assert ids(find(session, "often")) == [rated.id, more.id, newer.id, older.id, twin.id]
