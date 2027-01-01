"""`refill_candidates` and `surplus_dishes`: the facts a result with gaps carries. Code adds and
removes no dish because of them."""

import json
from datetime import datetime, timezone

from minemydinner.agent.main.candidates import (
    CANDIDATE_LIMIT,
    refill_candidates,
    surplus_dishes,
)
from minemydinner.agent.main.conditions import condition_change
from minemydinner.agent.main.counts import MealTarget
from minemydinner.models import MealPlan, MealPlanItem, Rating
from minemydinner.planning.search import search_recipes
from tests.planningfakes import L, ctx_for, make_recipe, rule, self_diner, stock
from tests.recipefakes import seeded  # noqa: F401
from tests.test_main_conditions import beef, plan_state, reading  # noqa: F401
from tests.test_main_engine import env, veg  # noqa: F401

SPEC = {"mode": None, "time_limit_min": None}


def candidates(session, gaps, spec=SPEC, request=None, exclude_ids=()):
    ctx = ctx_for(session, self_diner(session).id)
    return refill_candidates(session, None, ctx, spec, request or {}, gaps, exclude_ids)


def titles(found) -> list[str]:
    return [c.title for c in found.dishes]


def meat_dish(session, title, **kwargs):
    return make_recipe(session, title, "meat dish", [L("牛肉", "main")], **kwargs)


def test_candidates_per_gap_category(session, seeded):  # noqa: F811
    stock(session, "牛肉", level="plenty")
    stock(session, "小白菜", level="plenty")
    for number in range(7):
        meat_dish(session, f"牛肉菜{number}")
    make_recipe(session, "白菜汤", "soup", [L("小白菜", "main")])
    found = candidates(session, {"dishes": 1, "meat_dishes": 1, "soups": 1})
    # The `dishes` gap is the one meat dish (`count_gaps` counts a side in the total too).
    assert set(found) == {"meat_dishes", "soups"}
    ranked = search_recipes(
        session, None, ctx_for(session, self_diner(session).id), dish_types=["meat dish"]
    )
    assert [c.id for c in found["meat_dishes"].dishes] == [
        h.id for h in ranked.hits[:CANDIDATE_LIMIT]
    ]
    assert titles(found["soups"]) == ["白菜汤"]
    assert found["soups"].left_out == {}


def test_candidates_free_dishes_gap_searches_both_sides(session, seeded):  # noqa: F811
    stock(session, "牛肉", level="plenty")
    stock(session, "小白菜", level="plenty")
    meat_dish(session, "炒牛肉")
    make_recipe(session, "清炒白菜", "vegetable dish", [L("小白菜", "main")])
    make_recipe(session, "白菜汤", "soup", [L("小白菜", "main")])
    found = candidates(session, {"dishes": 2, "meat_dishes": 1})
    assert set(found) == {"dishes", "meat_dishes"}
    assert sorted(titles(found["dishes"])) == ["清炒白菜", "炒牛肉"]
    # One dish can stand under both categories; main_v5 says to add it once.
    assert titles(found["meat_dishes"]) == ["炒牛肉"]


def test_candidates_query_ranks_and_keeps_the_rest(session, seeded):  # noqa: F811
    stock(session, "牛肉", level="plenty")
    meat_dish(session, "清淡牛肉")
    meat_dish(session, "红烧牛肉")
    found = candidates(session, {"meat_dishes": 1}, request={"query": "清淡"})
    assert titles(found["meat_dishes"]) == ["清淡牛肉", "红烧牛肉"]


def test_candidates_fridge_only_default_leaves_out_missing_stock(session, seeded):  # noqa: F811
    stock(session, "小白菜", level="plenty")
    make_recipe(session, "清炒白菜", "vegetable dish", [L("小白菜", "main")])
    make_recipe(session, "白菜土豆", "vegetable dish", [L("土豆", "main")])
    for mode in (None, "fridge_only"):
        found = candidates(session, {"vegetable_dishes": 1}, spec={**SPEC, "mode": mode})
        assert titles(found["vegetable_dishes"]) == ["清炒白菜"]


def test_candidates_leave_out_blocked_over_time_and_missing_cookware(
    session, seeded  # noqa: F811
):
    stock(session, "牛肉", level="plenty")
    stock(session, "猪肉", level="plenty")
    meat_dish(session, "快手牛肉", time_min=20, time_source="stated")
    meat_dish(session, "慢炖牛肉", time_min=90, time_source="stated")
    meat_dish(session, "烤牛肉", cookware=("烤箱",))
    make_recipe(session, "炒猪肉", "meat dish", [L("猪肉", "main")])
    rule(session, self_diner(session).id, "dietary restriction", ingredient="猪肉")
    found = candidates(session, {"meat_dishes": 1}, spec={**SPEC, "time_limit_min": 30})
    assert titles(found["meat_dishes"]) == ["快手牛肉"]
    assert found["meat_dishes"].left_out == {}


def test_candidates_left_out_counts_each_dish_under_its_first_reason(
    session, seeded  # noqa: F811
):
    stock(session, "牛肉", level="plenty")
    stock(session, "猪肉", level="plenty")
    me = self_diner(session).id
    # Blocked and over time: counted once, under the rule.
    make_recipe(
        session, "慢炖猪肉", "meat dish", [L("猪肉", "main")], time_min=90, time_source="stated"
    )
    make_recipe(session, "神秘肉", "meat dish", [L("神秘酱", linked=False)])
    make_recipe(session, "清蒸鲈鱼", "meat dish", [L("鲈鱼", "main")])
    meat_dish(session, "慢炖牛肉", time_min=90, time_source="stated")
    meat_dish(session, "烤牛肉", cookware=("烤箱",))
    rule(session, me, "dietary restriction", ingredient="猪肉")
    rule(session, me, "allergy", allergen="peanut")
    found = candidates(session, {"meat_dishes": 1}, spec={**SPEC, "time_limit_min": 30})
    assert found["meat_dishes"].dishes == []
    assert found["meat_dishes"].left_out == {
        "diner_rule": 1,
        "unknown_allergens": 1,
        "not_in_stock": 1,
        "over_time_limit": 1,
        "missing_cookware": 1,
    }


def test_candidates_leave_out_plan_and_removed_dishes(env, session, beef, veg):  # noqa: F811
    values = plan_state(env, [beef, veg])
    other = meat_dish(session, "土豆烧牛肉")
    out = condition_change(
        session,
        values,
        reading=reading(meal_avoid=["小白菜"]),
        target=MealTarget(dishes=2, soups=0, from_defaults=False),
        locale="en",
    )
    assert [d.recipe_id for d in out.removed] == [veg.id]
    found = [c.id for c in out.candidates["dishes"].dishes]
    assert found == [other.id]


def test_candidates_empty_stock_default_fridge(session, seeded):  # noqa: F811
    meat_dish(session, "炒牛肉")
    found = candidates(session, {"meat_dishes": 1})
    assert found["meat_dishes"].dishes == []
    assert found["meat_dishes"].left_out["not_in_stock"] > 0


def test_candidates_carry_rating_and_missing_in_shopping_mode(session, seeded):  # noqa: F811
    dish = meat_dish(session, "炒牛肉", time_min=15, time_source="stated")
    session.add(Rating(recipe_id=dish.id, score=4))
    session.flush()
    found = candidates(session, {"meat_dishes": 1}, spec={**SPEC, "mode": "shopping"})
    assert found["meat_dishes"].model_dump()["dishes"] == [
        {
            "id": dish.id,
            "title": "炒牛肉",
            "dish_type": "meat dish",
            "time_min": 15,
            "missing": ["牛肉"],
            "rating": 4,
        }
    ]


def test_candidates_payload_size(session, seeded):  # noqa: F811
    lines = [L("牛肉", "main"), L("土豆"), L("小白菜"), L("猪肉")]
    for number in range(CANDIDATE_LIMIT):
        make_recipe(
            session, f"家常土豆白菜炖牛肉{number}", "meat dish", lines,
            time_min=45, time_source="stated",
        )
    found = candidates(session, {"meat_dishes": 1}, spec={**SPEC, "mode": "shopping"})
    assert len(found["meat_dishes"].dishes) == CANDIDATE_LIMIT
    assert len(json.dumps(found["meat_dishes"].model_dump(), ensure_ascii=False)) <= 1500


def test_surplus_dishes_lists_unlocked_only():
    def dish(recipe_id, dish_type):
        return {"id": recipe_id, "title": f"菜{recipe_id}", "dish_type": dish_type}

    plan = {
        "recipes": [dish(1, "meat dish"), dish(2, "vegetable dish"), dish(3, "soup"),
                    dish(4, "meat dish")],
        "locked": [4],
    }
    # Net of the side: the one extra dish is a meat dish.
    assert surplus_dishes(plan, {"dishes": 1, "meat_dishes": 1}) == [dish(1, "meat dish")]
    assert surplus_dishes(plan, {"dishes": 1, "vegetable_dishes": 1}) == [
        dish(2, "vegetable dish")
    ]
    # One dish over on either side besides the meat dish.
    assert surplus_dishes(plan, {"dishes": 2, "meat_dishes": 1}) == [
        dish(1, "meat dish"), dish(2, "vegetable dish")
    ]
    assert surplus_dishes(plan, {"soups": 1}) == [dish(3, "soup")]
    assert surplus_dishes(plan, {}) == []


def test_candidates_leave_out_recent_dishes(session, seeded):  # noqa: F811
    stock(session, "牛肉", level="plenty")
    recent = meat_dish(session, "昨天的牛肉")
    other = meat_dish(session, "没做过的牛肉")
    plan = MealPlan(thread_id="t", constraints={}, confirmed_at=datetime.now(timezone.utc))
    session.add(plan)
    session.flush()
    session.add(MealPlanItem(plan_id=plan.id, recipe_id=recent.id, recipe_title=recent.title))
    session.flush()
    request = {"exclude_recent_days": 7}
    found = candidates(session, {"meat_dishes": 1}, request=request)
    assert titles(found["meat_dishes"]) == [other.title]
    found = candidates(session, {"meat_dishes": 1}, request=request, exclude_ids=[other.id])
    assert found["meat_dishes"].dishes == []
    assert found["meat_dishes"].left_out == {"recent": 1}


def test_candidates_keep_all_use(session, seeded):  # noqa: F811
    stock(session, "牛肉", level="plenty")
    stock(session, "土豆", count=3)
    both = make_recipe(session, "土豆牛肉", "meat dish", [L("牛肉", "main"), L("土豆")])
    meat_dish(session, "炒牛肉")
    spec = {**SPEC, "all_use": ["土豆"]}
    found = candidates(session, {"meat_dishes": 1}, spec=spec)
    assert titles(found["meat_dishes"]) == [both.title]
    found = candidates(session, {"meat_dishes": 1}, spec=spec, exclude_ids=[both.id])
    assert found["meat_dishes"].dishes == []
    assert found["meat_dishes"].left_out == {"all_use": 1}


def test_candidates_no_other_dish_gives_a_reason(session, seeded):  # noqa: F811
    stock(session, "牛肉", level="plenty")
    found = candidates(session, {"soups": 1})
    assert found["soups"].left_out == {"no_other_dish": 0}
    only = meat_dish(session, "炒牛肉")
    found = candidates(session, {"meat_dishes": 1}, exclude_ids=[only.id])
    assert found["meat_dishes"].dishes == []
    assert found["meat_dishes"].left_out == {"no_other_dish": 1}


def test_candidates_prefer_use_ranks_first(session, seeded):  # noqa: F811
    stock(session, "牛肉", level="plenty")
    stock(session, "土豆", count=3)
    # Newest first is the search's tie-break, so the preferred dish is made first.
    make_recipe(session, "土豆牛肉", "meat dish", [L("牛肉", "main"), L("土豆")])
    meat_dish(session, "炒牛肉")
    found = candidates(session, {"meat_dishes": 1}, spec={**SPEC, "prefer_use": ["土豆"]})
    assert titles(found["meat_dishes"]) == ["土豆牛肉", "炒牛肉"]
