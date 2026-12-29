from datetime import datetime, timedelta, timezone

import pytest

from minemydinner.agent.request import ParsedRequest
from minemydinner.models import MealPlan, MealPlanItem, Rating
from minemydinner.planning.favourites import (
    LEFT_OUT_REASONS,
    Favourite,
    LeftOut,
    find_favourites,
    left_out_reasons,
)
from minemydinner.planning.search import over_time_limit, search_recipes
from minemydinner.planning.shortlist import ShortlistResult, build_shortlist_result
from minemydinner.planning.validate import PlanSpec
from tests.planningfakes import FakeEmbedClient, L, ctx_for, make_recipe, rule, self_diner
from tests.recipefakes import seeded  # noqa: F401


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


def favourite(recipe):
    return Favourite(recipe.id, recipe.title, recipe.dish_type, 5, 0, None)


def plan_spec(**kwargs) -> PlanSpec:
    return PlanSpec(**{"mode": "shopping", "dishes": 1, "soups": 0, **kwargs})


def reasons(session, recipes, spec=None, parsed=None, ctx=None):
    """The shortlist of a real run with `recipes` as favourites, then why each was left out."""
    spec = spec or plan_spec()
    parsed = parsed or ParsedRequest()
    ctx = ctx or ctx_for(session)
    result = build_shortlist_result(
        session,
        FakeEmbedClient(),
        ctx,
        spec,
        parsed,
        {},
        favourites=[favourite(r) for r in recipes],
    )
    return left_out_reasons(session, ctx, spec, parsed, result)


def not_reached_reasons(session, recipe, spec=None):
    """The reasons for a recipe handed over as not reached, whatever the search would say."""
    result = ShortlistResult({}, not_reached=[favourite(recipe)])
    return left_out_reasons(
        session, ctx_for(session), spec or plan_spec(), ParsedRequest(), result
    )


def allergic_ctx(session):
    me = self_diner(session).id
    rule(session, me, "allergy", allergen="egg")
    return ctx_for(session, me)


def test_reason_codes_in_order():
    assert LEFT_OUT_REASONS == (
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


def test_reason_rule(session, seeded):
    egg = make_recipe(session, "番茄炒蛋", lines=[L("鸡蛋")])
    ctx = allergic_ctx(session)
    [left] = reasons(session, [egg], ctx=ctx)
    assert (left.id, left.title, left.reason) == (egg.id, "番茄炒蛋", "rule")
    [conflict] = left.detail
    assert conflict["diner_key"] == f"diner:{self_diner(session).id}"
    assert conflict["allergen"] == "egg"


def test_reason_unknown_allergen(session, seeded):
    odd = make_recipe(session, "神秘菜", lines=[L("某种酱", linked=False)])
    [left] = reasons(session, [odd], ctx=allergic_ctx(session))
    assert left == LeftOut(odd.id, "神秘菜", "unknown_allergen", [])


def test_reason_all_use(session, seeded):
    potato = make_recipe(session, "土豆丝", lines=[L("土豆")])
    [left] = reasons(session, [potato], spec=plan_spec(all_use=["土豆", "鸡蛋"]))
    assert left == LeftOut(potato.id, "土豆丝", "all_use", ["鸡蛋"])


def test_reason_time_limit(session, seeded):
    slow = make_recipe(session, "红烧肉", time_min=90, time_source="stated")
    [left] = reasons(session, [slow], spec=plan_spec(time_limit_min=30))
    assert left == LeftOut(slow.id, "红烧肉", "time_limit", [])


def test_reason_recent(session, seeded):
    cooked = make_recipe(session, "土豆丝")
    saved_plan(session, 3, cooked)
    [left] = reasons(session, [cooked], parsed=ParsedRequest(exclude_recent_days=7))
    assert left == LeftOut(cooked.id, "土豆丝", "recent", [])


def test_own_plan_is_not_recent(session, seeded):
    cooked = make_recipe(session, "土豆丝")
    own = saved_plan(session, 3, cooked)
    result = ShortlistResult({}, not_reached=[favourite(cooked)])
    parsed = ParsedRequest(exclude_recent_days=7)

    def reason(ctx):
        [left] = left_out_reasons(session, ctx, plan_spec(), parsed, result)
        return left.reason

    assert reason(ctx_for(session)) == "recent"
    assert reason(ctx_for(session, own_plan_id=own.id)) == "other"


def test_reason_not_in_stock(session, seeded):
    egg = make_recipe(session, "蒸蛋", lines=[L("鸡蛋")])
    [left] = reasons(session, [egg], spec=plan_spec(mode="fridge_only"))
    assert left == LeftOut(egg.id, "蒸蛋", "not_in_stock", ["鸡蛋"])


def test_reason_cookware(session, seeded):
    wok = make_recipe(session, "炒白菜", cookware=["炒锅"])
    [left] = reasons(session, [wok])
    assert left == LeftOut(wok.id, "炒白菜", "cookware", ["炒锅"])


def test_reason_over_cap(session, seeded):
    made = [make_recipe(session, f"素{i}") for i in range(6)]
    [left] = reasons(session, made)
    assert left == LeftOut(made[-1].id, "素5", "over_cap", [])


def test_left_out_order(session, seeded):
    slow = make_recipe(session, "红烧肉", time_min=90, time_source="stated")
    wok = make_recipe(session, "炒白菜", cookware=["炒锅"])
    made = [make_recipe(session, f"素{i}") for i in range(6)]
    result = reasons(session, [made[0], wok, *made[1:], slow], spec=plan_spec(time_limit_min=30))
    assert [(r.id, r.reason) for r in result] == [
        (slow.id, "time_limit"),
        (wok.id, "cookware"),
        (made[-1].id, "over_cap"),
    ]


def test_nothing_left_out(session, seeded):
    assert reasons(session, [make_recipe(session, "土豆丝")]) == []


def test_time_estimate_is_not_over_limit(session, seeded):
    slow = make_recipe(session, "红烧肉", time_min=90, time_source="estimated")
    left = not_reached_reasons(session, slow, plan_spec(time_limit_min=30))
    assert [r.reason for r in left] == ["other"]


def test_first_reason_wins(session, seeded):
    both = make_recipe(session, "番茄炒蛋", lines=[L("鸡蛋")], time_min=90, time_source="stated")
    [left] = reasons(session, [both], spec=plan_spec(time_limit_min=30), ctx=allergic_ctx(session))
    assert left.reason == "rule"


def test_unexplained_is_other(session, seeded):
    plain = make_recipe(session, "土豆丝")
    assert not_reached_reasons(session, plain) == [LeftOut(plain.id, "土豆丝", "other", [])]


@pytest.mark.parametrize("source", ["stated", "user", "estimated", None])
def test_over_time_limit_matches_search(session, seeded, source):
    made = [
        make_recipe(session, f"菜{minutes}", time_min=minutes, time_source=source)
        for minutes in (20, 30, 40)
    ]
    kept = {hit.id for hit in search_recipes(session, None, ctx_for(session), max_time=30).hits}
    for recipe in made:
        dropped = recipe.id not in kept
        assert over_time_limit(recipe.time_min, recipe.time_source, 30) is dropped
        assert over_time_limit(recipe.time_min, recipe.time_source, None) is False
