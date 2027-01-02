"""`refill_candidates` and `surplus_dishes`: the facts a result with gaps carries. Code adds and
removes no dish because of them."""

import json
from datetime import datetime, timezone

from minemydinner.agent.main.candidates import (
    CANDIDATE_LIMIT,
    refill_candidates,
    refill_marks,
    surplus_dishes,
)
from minemydinner.agent.main.conditions import condition_change
from minemydinner.agent.main.counts import MealTarget
from minemydinner.agent.main.tools_conditions import refill_payload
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
    # One dish can stand under both categories; the main prompt says to add it once.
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
    # As the tool payload carries it: no `removed` key for a dish not removed earlier.
    assert refill_payload(found, [])["candidates"]["meat_dishes"]["dishes"] == [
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


def _card(ids=(), log=(), new_meal=False) -> dict:
    card = {"recipes": [{"id": i} for i in ids], "edit": {"log": list(log)}}
    return {**card, "new_meal": True} if new_meal else card


def _entry(action, recipe_id, at, by=None) -> dict:
    entry = {"action": action, "recipe_id": recipe_id, "at": at}
    return {**entry, "by": by} if by is not None else entry


def _state(versions, turn_before_plan=None) -> dict:
    turn_before = None if turn_before_plan is None else {"current_plan": turn_before_plan}
    return {"current_plan": versions[-1], "plan_versions": versions, "turn_before": turn_before}


def marked(session, gaps, marks, exclude_ids=()):
    ctx = ctx_for(session, self_diner(session).id)
    return refill_candidates(session, None, ctx, SPEC, {}, gaps, exclude_ids, marks=marks)


def test_candidate_removed_this_turn_is_marked_and_last(session, seeded):  # noqa: F811
    stock(session, "小白菜", level="plenty")
    # Newest first is the search's tie-break: unmarked, 白粥 would come first.
    rice = make_recipe(session, "菜饭", "staple food", [L("小白菜", "main")])
    congee = make_recipe(session, "白粥", "staple food", [L("小白菜", "main")])
    assert titles(marked(session, {"staples": 1}, {})["staples"]) == ["白粥", "菜饭"]
    values = _state([_card([], new_meal=True)], turn_before_plan=_card([congee.id]))
    marks = refill_marks(values)
    assert marks == {congee.id: "this_turn"}
    found = marked(session, {"staples": 1}, marks)
    assert [(c.id, c.removed) for c in found["staples"].dishes] == [
        (rice.id, None),
        (congee.id, "this_turn"),
    ]
    # The key is in the payload only when set.
    payload = refill_payload(found, [])["candidates"]["staples"]["dishes"]
    assert "removed" not in payload[0]
    assert payload[1]["removed"] == "this_turn"


def test_candidate_user_removed_is_marked(session, seeded):  # noqa: F811
    stock(session, "牛肉", level="plenty")
    dish = meat_dish(session, "炒牛肉")
    removal = _entry("remove", dish.id, "t1", by="user")
    values = _state([_card([dish.id], new_meal=True), _card([], [removal])])
    marks = refill_marks(values)
    assert marks == {dish.id: "by_user"}
    found = marked(session, {"meat_dishes": 1}, marks)
    assert [(c.id, c.removed) for c in found["meat_dishes"].dishes] == [(dish.id, "by_user")]
    by_agent = _entry("remove", dish.id, "t1", by="agent")
    values = _state([_card([dish.id], new_meal=True), _card([], [by_agent])])
    assert refill_marks(values) == {}


def test_hand_removed_dish_marked_by_user():
    # A hand edit's log entry has no `by`: the user's.
    versions = [_card([12], new_meal=True), _card([], [_entry("remove", 12, "t1")])]
    assert refill_marks(_state(versions)) == {12: "by_user"}
    # The edited card is both the current plan and the newest version: counted once.
    assert refill_marks({**_state(versions), "current_plan": versions[-1]}) == {12: "by_user"}


def test_readded_dish_mark_follows_latest_removal():
    versions = [
        _card([12, 13], new_meal=True),
        _card([13], [_entry("remove", 12, "t1", by="user")]),
        _card([13, 12], [_entry("add", 12, "t2")]),
        _card([13], [_entry("remove", 12, "t3", by="agent")]),
    ]
    values = _state(versions, turn_before_plan=versions[2])
    assert refill_marks(values) == {12: "this_turn"}
    # Added back and not removed since: no mark.
    assert refill_marks(_state(versions[:3])) == {}


def test_user_removed_reset_by_new_meal():
    versions = [
        _card([12]),
        _card([], [_entry("remove", 12, "t1", by="user")]),
        _card([14], new_meal=True),
    ]
    assert refill_marks(_state(versions)) == {}
    # No turn_before at all: nothing is this turn's.
    assert refill_marks({"current_plan": versions[-1], "plan_versions": versions}) == {}


def test_dish_removed_by_this_call_still_excluded(env, session, beef, veg):  # noqa: F811
    values = plan_state(env, [beef, veg])
    other = meat_dish(session, "土豆烧牛肉")
    out = condition_change(
        session,
        {**values, "turn_before": {"current_plan": values["current_plan"]}},
        reading=reading(meal_avoid=["小白菜"]),
        target=MealTarget(dishes=2, soups=0, from_defaults=False),
        locale="en",
    )
    assert [d.recipe_id for d in out.removed] == [veg.id]
    # The removed dish is marked this turn, but this call's removals stay excluded.
    found = [(c.id, c.removed) for c in out.candidates["dishes"].dishes]
    assert found == [(other.id, None)]
    found = marked(session, {"dishes": 1}, {veg.id: "this_turn"}, exclude_ids=[beef.id, veg.id])
    assert [c.id for c in found["dishes"].dishes] == [other.id]


def test_new_meal_this_turn_gives_no_this_turn_marks():
    old = _card([12, 13], new_meal=True)
    fresh = _card([14, 15], new_meal=True)
    turn_before = {"current_plan": old, "plan_versions": [old]}
    values = {"current_plan": fresh, "plan_versions": [old, fresh], "turn_before": turn_before}
    # The old meal's dishes were not removed: a new meal replaced them.
    assert refill_marks(values) == {}
    # A dish of the new meal removed later in this turn is still this turn's.
    dropped = _card([15], [_entry("remove", 14, "t1", by="agent")])
    values = {**values, "current_plan": dropped, "plan_versions": [old, fresh, dropped]}
    assert refill_marks(values) == {14: "this_turn"}


def test_restored_dish_loses_by_user_mark():
    model = _card([12, 13], new_meal=True)
    # A hand removal, then Restore: the manual version keeps its log, the current plan is the
    # model's card again (empty log), holding the dish.
    manual = _card(
        [13], [_entry("remove", 12, "t1"), {"action": "restore", "recipe_id": None, "at": "t2"}]
    )
    values = {"current_plan": model | {"new_meal": False}, "plan_versions": [model, manual]}
    assert refill_marks(values) == {}
    # A rebuild card that holds the dish again cancels it too.
    rebuilt = _card([12, 13])
    values = {"current_plan": rebuilt, "plan_versions": [model, manual, rebuilt]}
    assert refill_marks(values) == {}
    # Dropped again without a log entry (a rebuild): no user removal since it came back.
    gone = _card([13])
    values = {"current_plan": gone, "plan_versions": [model, manual, rebuilt, gone]}
    assert refill_marks(values) == {}
