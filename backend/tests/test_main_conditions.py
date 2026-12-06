"""`condition_change`: a change of conditions on the current plan, in code. Unlocked dishes that
now break a rule leave; locked ones stay as open conflicts; stock, cookware and time problems
are warnings only."""

import json

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import delete

from minemydinner.agent.edits import Add, Remove, Restore, apply_edit, recheck
from minemydinner.agent.follow_up import FollowUpReading
from minemydinner.agent.main import turn
from minemydinner.agent.main.conditions import condition_change
from minemydinner.agent.main.tools_conditions import condition_update
from minemydinner.agent.plan_card import meal_constraints
from minemydinner.agent.saving_flow import save_newest
from minemydinner.models import Diner, Inventory
from minemydinner.planning.context import load_planning_context
from tests.agentfakes import final_proposal
from tests.planningfakes import L, make_recipe, rule, self_diner, stock
from tests.recipefakes import by_zh, seeded  # noqa: F401
from tests.test_main_engine import (  # noqa: F401
    call,
    calls,
    env,
    final,
    make_plan_call,
    meat,
    resume,
    say,
    tool_results,
    turn_run,
    veg,
)


@pytest.fixture
def beef(session, seeded):  # noqa: F811
    stock(session, "牛肉", level="plenty")
    return make_recipe(session, "青椒炒牛肉", "meat dish", [L("牛肉", "main")])


def plan_state(env, dishes, **request) -> dict:
    """The thread's state after `make_plan` proposed `dishes`; `request` adds to its request."""
    wanted = [d.id for d in dishes]
    args = {
        "brief": "Dinner for one, as the user asked.",
        "request": {"dishes": len(wanted), "soups": 0, **request},
    }
    say(env, "dinner", [make_plan_call(args), final_proposal(wanted), AIMessage("Here.")])
    values = dict(env.graph.get_state(env.config).values)
    assert ids(values["current_plan"]) == wanted
    return values


def without_stock(session, name: str) -> None:
    session.execute(delete(Inventory).where(Inventory.ingredient_id == by_zh(session, name).id))
    session.flush()


def reading(**fields) -> FollowUpReading:
    return FollowUpReading.model_validate({"kind": "change", **fields})


def ids(card: dict) -> list[int]:
    return [r["id"] for r in card["recipes"]]


def test_meal_avoid_removes_unlocked_breaker(env, session, beef, veg):
    values = plan_state(env, [beef, veg])
    out = condition_change(session, values, reading=reading(meal_avoid=["牛肉"]), locale="en")
    assert [(d.recipe_id, d.title, d.reason) for d in out.removed] == [
        (beef.id, "青椒炒牛肉", "meal_avoid")
    ]
    assert out.removed[0].rule == "This meal: beef"
    assert out.kept_conflicts == []
    assert ids(out.card) == [veg.id]
    assert out.count_gaps == {"dishes": 1, "meat_dishes": 1}
    assert out.constraints["meal_avoid"] == ["牛肉"]
    assert out.card["meal_avoid"] == ["牛肉"]
    assert out.card["spec"] == out.spec
    assert out.card["request"] == out.request and out.request["meal_avoid"] == ["牛肉"]
    assert out.card["plan_kept"] is True
    assert out.card["model_version"] == len(values["plan_versions"])
    assert out.problem is None


def test_locked_breaker_is_kept_as_conflict(env, session, beef, veg):
    values = plan_state(env, [veg])
    ctx = load_planning_context(session, meal_constraints(values))
    _, update = apply_edit(session, ctx, values, Add(recipe_id=beef.id), "en")
    values.update(update)
    assert beef.id in values["current_plan"]["locked"]
    out = condition_change(session, values, reading=reading(meal_avoid=["牛肉"]), locale="en")
    assert out.removed == []
    assert [(d.recipe_id, d.reason) for d in out.kept_conflicts] == [(beef.id, "meal_avoid")]
    assert ids(out.card) == [veg.id, beef.id]
    conflicts = out.card["edit"]["conflicts"]
    assert [(c["recipe_id"], c["diner_key"]) for c in conflicts] == [(beef.id, "meal")]
    assert out.card["passed"] is False
    assert beef.id in out.card["locked"]
    # The open conflict offers no button: neither can resolve a hand-added rule breaker.
    assert out.spec["mode"] == "fridge_only"
    assert "switch_to_shopping" not in out.card["next_actions"]
    assert "fewer_dishes" not in out.card["next_actions"]


def test_time_limit_keeps_meal_avoid(env, session, veg):
    slow = make_recipe(
        session, "红烧白菜", "vegetable dish", [L("小白菜")], time_min=90, time_source="stated"
    )
    values = plan_state(env, [veg, slow], meal_avoid=["虾"])
    assert values["current_plan"]["meal_avoid"] == ["虾"]
    change = reading(conditions={"time_limit_min": 30}, meal_avoid=["虾"])
    out = condition_change(session, values, reading=change, locale="en")
    assert out.constraints["meal_avoid"] == ["虾"]
    assert out.card["meal_avoid"] == ["虾"]
    assert out.spec["time_limit_min"] == 30
    assert out.removed == []
    assert ids(out.card) == [veg.id, slow.id]
    assert any("红烧白菜" in w and "90" in w for w in out.warnings)
    assert "drop_time_limit" in out.card["next_actions"]


def test_mode_shopping_clears_stock_warnings(env, session, veg):
    values = plan_state(env, [veg])
    assert values["current_plan"]["spec"]["mode"] == "fridge_only"
    without_stock(session, "小白菜")
    still = condition_change(
        session, values, reading=reading(conditions={"time_limit_min": 120}), locale="en"
    )
    assert any("小白菜" in w for w in still.warnings)
    assert "switch_to_shopping" in still.card["next_actions"]
    out = condition_change(
        session, values, reading=reading(conditions={"mode": "shopping"}), locale="en"
    )
    assert out.spec["mode"] == "shopping" and out.card["spec"]["mode"] == "shopping"
    assert out.warnings == []
    assert ids(out.card) == [veg.id]


def test_contradictory_counts_change_nothing(env, session, beef, veg):
    values = plan_state(env, [beef, veg])
    change = reading(counts={"dishes": 1, "meat_dishes": 2})
    out = condition_change(session, values, reading=change, locale="en")
    assert out.card is None
    assert out.problem == "split_conflicts_total"
    assert out.removed == []


def test_all_dishes_break(env, session, beef):
    other = make_recipe(session, "土豆烧牛肉", "meat dish", [L("牛肉", "main")])
    values = plan_state(env, [beef, other])
    out = condition_change(session, values, reading=reading(meal_avoid=["牛肉"]), locale="en")
    assert sorted(d.recipe_id for d in out.removed) == sorted([beef.id, other.id])
    assert out.card is not None and out.card["recipes"] == []
    assert out.count_gaps["dishes"] == 2


def test_lowered_counts_show_a_surplus(env, session, beef, veg):
    values = plan_state(env, [beef, veg])
    out = condition_change(session, values, reading=reading(counts={"dishes": 1}), locale="en")
    # Code removes no dish for a lower count: the agent does, with change_plan.
    assert ids(out.card) == [beef.id, veg.id]
    assert out.count_surplus == {"dishes": 1}
    assert out.count_gaps == {}
    split = reading(counts={"dishes": 1, "vegetable_dishes": 1})
    out = condition_change(session, values, reading=split, locale="en")
    # The meat dish is over its side's high end (0) as well as over the total.
    assert out.count_surplus == {"dishes": 1, "meat_dishes": 1}
    assert out.count_gaps == {}


def test_no_surplus_when_counts_are_met(env, session, beef, veg):
    values = plan_state(env, [beef, veg])
    out = condition_change(session, values, reading=reading(meal_avoid=["牛肉"]), locale="en")
    assert out.count_surplus == {}


def test_button_request_is_used_as_is(env, session, veg):
    values = plan_state(env, [veg])
    without_stock(session, "小白菜")
    request = {**values["plan_request"], "mode": "shopping"}
    out = condition_change(session, values, request=request, locale="en")
    assert out.request == request
    assert out.card["request"]["mode"] == "shopping"
    assert out.spec["mode"] == "shopping"
    assert "switch_to_shopping" not in out.card["next_actions"]
    assert out.warnings == []


def test_nothing_changed_gives_no_card(env, session, veg):
    values = plan_state(env, [veg])
    out = condition_change(session, values, request=dict(values["plan_request"]), locale="en")
    assert out.card is None and out.problem is None


def test_drop_time_limit_request_clears_the_limit(env, session, veg):
    values = plan_state(env, [veg], time_limit_min=30)
    assert values["current_plan"]["spec"]["time_limit_min"] == 30
    request = {**values["plan_request"], "time_limit_min": None}
    out = condition_change(session, values, request=request, locale="en")
    assert out.spec["time_limit_min"] is None
    assert out.card is not None


def test_diner_rule_breaker_is_named_by_label(env, session, beef, veg):
    values = plan_state(env, [beef, veg])
    rule(session, self_diner(session).id, "dietary restriction", ingredient="牛肉")
    out = condition_change(session, values, request=dict(values["plan_request"]), locale="en")
    (removed,) = out.removed
    assert removed.recipe_id == beef.id and removed.reason == "diner_rule"
    assert removed.rule.startswith("Diner 1")


def test_unknown_allergen_dish_is_removed(env, session, veg):
    odd = make_recipe(session, "神秘小菜", "vegetable dish", [L("神秘酱", linked=False)])
    # Shopping mode: the unlinked line is never in stock.
    values = plan_state(env, [veg, odd], mode="shopping")
    rule(session, self_diner(session).id, "allergy", allergen="crustaceans")
    out = condition_change(session, values, request=dict(values["plan_request"]), locale="en")
    (removed,) = out.removed
    assert removed.recipe_id == odd.id and removed.reason == "diner_rule"
    assert removed.rule == "all diners: unknown allergens (神秘酱)"
    assert ids(out.card) == [veg.id]


def test_hand_added_dish_with_open_conflict_is_removed(env, session, beef, veg):
    values = plan_state(env, [veg])
    ctx = load_planning_context(session, meal_constraints(values))
    _, update = apply_edit(session, ctx, values, Add(recipe_id=beef.id), "en")
    values.update(update)
    # A rule added after the hand-add: the card shows an open, unconfirmed conflict.
    rule(session, self_diner(session).id, "dietary restriction", ingredient="牛肉")
    ctx = load_planning_context(session, meal_constraints(values))
    _, update = recheck(session, ctx, values, "en")
    values.update(update)
    assert values["current_plan"]["edit"]["conflicts"]
    change = reading(conditions={"time_limit_min": 120})
    out = condition_change(session, values, reading=change, locale="en")
    assert [(d.recipe_id, d.reason) for d in out.removed] == [(beef.id, "diner_rule")]
    assert out.kept_conflicts == []
    assert ids(out.card) == [veg.id]


def friend_set(session, values: dict) -> tuple[Diner, dict]:
    """A friend who avoids beef, and the constraints with the friend eating too."""
    friend = Diner(display_name="Alex", is_self=False)
    session.add(friend)
    session.flush()
    rule(session, friend.id, "dietary restriction", ingredient="牛肉")
    constraints = values["constraints"]
    people = {
        **constraints,
        "diner_ids": [*constraints["diner_ids"], friend.id],
        "headcount": int(constraints["headcount"]) + 1,
    }
    return friend, people


def test_people_set_removes_the_new_persons_breaker(env, session, beef, veg):
    values = plan_state(env, [beef, veg])
    friend, people = friend_set(session, values)
    out = condition_change(
        session, values, request=dict(values["plan_request"]), people_set=people, locale="en"
    )
    assert friend.id in out.constraints["diner_ids"]
    assert out.constraints["headcount"] == people["headcount"]
    (removed,) = out.removed
    assert removed.recipe_id == beef.id and removed.reason == "diner_rule"
    assert removed.rule.startswith("Diner ") and "Alex" not in removed.rule
    assert ids(out.card) == [veg.id]


def test_contradiction_keeps_the_confirmed_people(env, session, beef, veg):
    values = plan_state(env, [beef, veg], meal_avoid=["虾"])
    friend, people = friend_set(session, values)
    change = {**values["plan_request"], "dishes": 1, "meat_dishes": 2, "counts_stated_now": True}
    out = condition_change(session, values, request=change, people_set=people, locale="en")
    assert out.card is None and out.problem == "split_conflicts_total"
    assert friend.id in out.constraints["diner_ids"]
    assert out.constraints["meal_avoid"] == ["虾"]
    assert out.spec == values["current_plan"]["spec"]


def test_card_with_a_count_gap_can_be_saved(env, session, beef, veg):
    values = plan_state(env, [beef, veg])
    out = condition_change(session, values, reading=reading(meal_avoid=["牛肉"]), locale="en")
    assert out.count_gaps and out.card["edit"]["conflicts"] == []
    reply_id = "after-change"
    state = {
        **values,
        "spec": out.spec,
        "constraints": out.constraints,
        "current_plan": out.card,
        "plan_versions": [*values["plan_versions"], out.card],
        "reply_plans": {**values["reply_plans"], reply_id: out.card},
        "messages": [*values["messages"], AIMessage("Removed the beef.", id=reply_id)],
    }
    saved = save_newest(session, "main-1", state, "en")
    assert saved.status == "saved"


def conditions_call(**args) -> AIMessage:
    return calls(call("change_conditions", args))


def tool_result(out: dict) -> dict:
    return json.loads(tool_results(out, "change_conditions")[-1].content)


def test_change_conditions_tool_removes_breaker(env, beef, veg):
    first = plan_state(env, [beef, veg])
    out = say(env, "no beef tonight", [conditions_call(avoid_add=["牛肉"]), AIMessage("Done.")])
    payload = tool_result(out)
    assert payload["status"] == "changed"
    assert payload["removed"] == [
        {
            "recipe_id": beef.id,
            "title": "青椒炒牛肉",
            "reason": "meal_avoid",
            "rule": "This meal: beef",
        }
    ]
    assert payload["kept_conflicts"] == []
    assert payload["count_gaps"] == {"dishes": 1, "meat_dishes": 1}
    assert payload["count_surplus"] == {}
    assert {"must_unmet", "warnings"} <= set(payload)
    assert ids(out["current_plan"]) == [veg.id]
    assert out["turn_card"] == out["current_plan"]
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1
    assert out["plan_versions"][-1] == out["current_plan"]
    assert out["constraints"]["meal_avoid"] == ["牛肉"]
    assert out["plan_request"]["meal_avoid"] == ["牛肉"]
    assert out["request"] == out["plan_request"]
    assert out["spec"] == out["current_plan"]["spec"]
    assert out["reply_plans"][final(out).id] == out["current_plan"]


def test_change_conditions_message_has_no_names(env, session, beef, veg):
    first = plan_state(env, [beef, veg])
    friend, people = friend_set(session, first)
    env.graph.update_state(env.config, {"constraints": people})
    out = say(
        env, "Alex eats too", [conditions_call(time_limit_min=120), AIMessage("Done.")]
    )
    (message,) = tool_results(out, "change_conditions")
    payload = json.loads(message.content)
    (removed,) = payload["removed"]
    assert removed["recipe_id"] == beef.id and removed["reason"] == "diner_rule"
    assert removed["rule"].startswith("Diner 2")
    assert "Alex" not in message.content
    assert set(payload) == {
        "status",
        "removed",
        "kept_conflicts",
        "count_gaps",
        "count_surplus",
        "must_unmet",
        "warnings",
    }


def test_change_conditions_then_change_plan_refills(env, beef, veg, meat):
    plan_state(env, [beef, veg])
    replies = [
        conditions_call(avoid_add=["牛肉"]),
        calls(call("change_plan", {"add": [meat.id]})),
        AIMessage("Swapped the beef for the stew."),
    ]
    out = say(env, "no beef tonight", replies)
    assert final(out).content == "Swapped the beef for the stew."
    assert ids(out["current_plan"]) == [veg.id, meat.id]
    assert out["constraints"]["meal_avoid"] == ["牛肉"]
    assert not [e for e in turn_run(env.session).events if e.get("kind") == "guarantee"]
    assert turn.check_guarantees(env.session, dict(out), out["turn_before"]) == []


def test_avoid_remove_takes_back_an_avoidance(env, veg):
    plan_state(env, [veg], meal_avoid=["虾"])
    out = say(env, "shrimp is fine again", [conditions_call(avoid_remove=["虾"]), AIMessage("Ok.")])
    assert tool_result(out)["status"] == "changed"
    assert out["constraints"]["meal_avoid"] == []
    assert out["current_plan"]["meal_avoid"] == []
    assert ids(out["current_plan"]) == [veg.id]


def test_change_conditions_unchanged_and_unclear(env, beef, veg):
    first = plan_state(env, [beef, veg])
    out = say(env, "same again", [conditions_call(), AIMessage("Nothing to change.")])
    assert tool_result(out) == {"status": "unchanged"}
    out = say(
        env,
        "one dish, two meat",
        [conditions_call(counts={"dishes": 1, "meat_dishes": 2}), AIMessage("Which?")],
    )
    assert tool_result(out) == {"status": "unclear", "problem": "split_conflicts_total"}
    for key in ("current_plan", "plan_versions", "constraints", "spec", "plan_request"):
        assert out[key] == first[key], key
    assert out["turn_card"] is None


def test_change_conditions_without_plan(env):
    out = say(env, "no beef", [conditions_call(avoid_add=["牛肉"]), AIMessage("No plan yet.")])
    assert tool_result(out) == {"status": "no_plan"}
    for key in ("current_plan", "plan_versions", "constraints", "spec", "turn_card"):
        assert not out.get(key), key


def test_avoid_remove_by_the_name_the_model_sees(env, beef, veg):
    plan_state(env, [veg])
    out = say(env, "no beef", [conditions_call(avoid_add=["牛肉"]), AIMessage("Ok.")])
    assert out["constraints"]["meal_avoid"] == ["牛肉"]
    out = say(env, "beef is fine", [conditions_call(avoid_remove=["Beef"]), AIMessage("Ok.")])
    payload = tool_result(out)
    assert payload["status"] == "changed" and "not_avoided" not in payload
    assert out["constraints"]["meal_avoid"] == []


def test_avoid_remove_of_a_word_not_avoided(env, veg):
    first = plan_state(env, [veg], meal_avoid=["虾"])
    out = say(env, "pork is fine", [conditions_call(avoid_remove=["pork"]), AIMessage("Ok.")])
    assert tool_result(out) == {"status": "unchanged", "not_avoided": ["pork"]}
    assert out["constraints"] == first["constraints"]


def test_two_plan_writers_in_one_message(env, beef, veg, meat):
    first = plan_state(env, [beef, veg])
    both = calls(
        call("change_conditions", {"avoid_add": ["牛肉"]}, "one"),
        call("change_plan", {"add": [meat.id]}, "two"),
    )
    out = say(env, "no beef, and add the stew", [both, AIMessage("Done.")])
    assert final(out).content == "Done."
    assert tool_result(out)["status"] == "changed"
    (skipped,) = tool_results(out, "change_plan")
    assert skipped.content == "Not run: call this after change_conditions has returned."
    assert ids(out["current_plan"]) == [veg.id]
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1


# A count the plan was short of before a change stays owed (browser check of plan 2a): a
# change that states no count keeps it, a hand removal never becomes one.


def short_thread(env, beef, meat, veg) -> dict:
    """Two meat dishes and one vegetable dish, then "no beef": the plan is one meat dish short
    and nothing refilled it."""
    plan_state(env, [beef, meat, veg], meat_dishes=2, vegetable_dishes=1)
    out = say(env, "no beef tonight", [conditions_call(avoid_add=["牛肉"]), AIMessage("Ok.")])
    assert ids(out["current_plan"]) == [meat.id, veg.id]
    assert tool_result(out)["count_gaps"] == {"dishes": 1, "meat_dishes": 1}
    assert counts(out["current_plan"]["spec"]) == (3, 2, 1)
    return out


def counts(spec: dict) -> tuple:
    return spec["dishes"], spec["meat_dishes"], spec["vegetable_dishes"]


def test_owed_count_stays_on_a_change_that_states_none(env, beef, meat, veg):
    short_thread(env, beef, meat, veg)
    out = say(
        env, "no pork either", [conditions_call(avoid_add=["猪肉"]), AIMessage("Ok.")]
    )
    payload = tool_result(out)
    assert [d["recipe_id"] for d in payload["removed"]] == [meat.id]
    # The meat dish owed since "no beef" is still asked for, with the one just removed.
    assert counts(out["current_plan"]["spec"]) == (3, 2, 1)
    assert out["current_plan"]["spec"]["meat_bound"] == "exact"
    assert payload["count_gaps"] == {"dishes": 2, "meat_dishes": 2}
    assert payload["count_surplus"] == {}


def test_owed_count_without_a_removal(env, beef, meat, veg):
    short_thread(env, beef, meat, veg)
    out = say(env, "within two hours", [conditions_call(time_limit_min=120), AIMessage("Ok.")])
    assert counts(out["current_plan"]["spec"]) == (3, 2, 1)
    assert tool_result(out)["count_gaps"] == {"dishes": 1, "meat_dishes": 1}
    # The owed count is no change of its own: the same conditions again change nothing.
    again = say(env, "same again", [conditions_call(), AIMessage("Nothing to change.")])
    assert tool_result(again) == {"status": "unchanged"}


def test_refill_settles_the_owed_count(env, session, beef, meat, veg):
    short_thread(env, beef, meat, veg)
    stock(session, "鸡蛋", level="plenty")
    stew = make_recipe(session, "番茄炒蛋", "meat dish", [L("鸡蛋")])
    filled = say(
        env, "add the eggs", [calls(call("change_plan", {"add": [stew.id]})), AIMessage("Ok.")]
    )
    assert ids(filled["current_plan"]) == [meat.id, veg.id, stew.id]
    assert not filled["current_plan"].get("count_owed")
    # The plan is full: a later hand removal is not owed (test below), a rule removal is.
    out = say(env, "no pork", [conditions_call(avoid_add=["猪肉"]), AIMessage("Ok.")])
    assert counts(out["current_plan"]["spec"]) == (3, 2, 1)
    assert tool_result(out)["count_gaps"] == {"dishes": 1, "meat_dishes": 1}


def test_grown_plan_keeps_its_size(env, session, beef, meat, veg):
    values = plan_state(env, [beef, veg])
    ctx = load_planning_context(session, meal_constraints(values))
    _, update = apply_edit(session, ctx, values, Add(recipe_id=meat.id), "en")
    values.update(update)
    assert values["current_plan"]["spec"]["dishes"] == 2
    out = condition_change(session, values, reading=reading(meal_avoid=["牛肉"]), locale="en")
    # Three dishes by hand: the plan's own size stands, as the exact counts of its dishes.
    assert counts(out.spec) == (3, 2, 1)
    assert out.count_gaps == {"dishes": 1, "meat_dishes": 1}
    values.update(condition_update(values, out))
    later = condition_change(
        session, values, reading=reading(conditions={"time_limit_min": 120}, meal_avoid=["牛肉"]),
        locale="en",
    )
    assert counts(later.spec) == (3, 2, 1)
    assert later.count_gaps == {"dishes": 1, "meat_dishes": 1}


def test_stated_count_replaces_an_owed_count(env, beef, meat, veg):
    short_thread(env, beef, meat, veg)
    out = say(env, "two dishes is fine", [conditions_call(counts={"dishes": 2}), AIMessage("Ok.")])
    spec = out["current_plan"]["spec"]
    assert counts(spec) == (2, None, None)
    assert tool_result(out)["count_gaps"] == {}
    assert not out["current_plan"].get("count_owed")


def test_hand_removal_is_not_owed(env, beef, meat, veg):
    plan_state(env, [beef, meat, veg], meat_dishes=2, vegetable_dishes=1)
    removed = say(
        env, "drop the beef", [calls(call("change_plan", {"remove": [beef.id]})), AIMessage("Ok.")]
    )
    # A hand removal leaves the plan's spec as it was: the plan is one meat dish short of it.
    assert counts(removed["current_plan"]["spec"]) == (3, 2, 1)
    assert ids(removed["current_plan"]) == [meat.id, veg.id]
    out = say(env, "within two hours", [conditions_call(time_limit_min=120), AIMessage("Ok.")])
    assert counts(out["current_plan"]["spec"]) == (2, 1, 1)
    assert tool_result(out)["count_gaps"] == {}


def test_hand_removal_keeps_the_count_owed_before(env, beef, meat, veg):
    short_thread(env, beef, meat, veg)
    removed = say(
        env, "drop the cabbage", [calls(call("change_plan", {"remove": [veg.id]})), AIMessage("Ok.")]
    )
    assert ids(removed["current_plan"]) == [meat.id]
    out = say(env, "within two hours", [conditions_call(time_limit_min=120), AIMessage("Ok.")])
    # The meat dish owed since "no beef" stays; the cabbage removed by hand does not come back.
    assert counts(out["current_plan"]["spec"]) == (2, 2, 0)
    assert tool_result(out)["count_gaps"] == {"dishes": 1, "meat_dishes": 1}


def test_hand_removal_on_the_card_keeps_the_count_owed_before(env, session, beef, meat, veg):
    short_thread(env, beef, meat, veg)
    values = dict(env.graph.get_state(env.config).values)
    ctx = load_planning_context(session, meal_constraints(values))
    _, update = apply_edit(session, ctx, values, Remove(recipe_id=veg.id), "en")
    values.update(update)
    assert ids(values["current_plan"]) == [meat.id]
    out = condition_change(
        session, values, reading=reading(conditions={"time_limit_min": 120}, meal_avoid=["牛肉"]),
        locale="en",
    )
    assert counts(out.spec) == (2, 2, 0)
    assert out.count_gaps == {"dishes": 1, "meat_dishes": 1}


@pytest.fixture
def greens(session, veg):
    """A second vegetable dish (the `veg` fixture stocks its cabbage)."""
    return make_recipe(session, "蒜蓉白菜", "vegetable dish", [L("小白菜")])


def test_stated_side_stays_owed_with_the_total_met(env, beef, veg, greens):
    plan_state(env, [beef, veg, greens])
    out = say(
        env, "make it two meat dishes", [conditions_call(counts={"meat_dishes": 2}), AIMessage("Ok.")]
    )
    assert counts(out["current_plan"]["spec"]) == (3, 2, None)
    assert tool_result(out)["count_gaps"] == {"meat_dishes": 1}
    later = say(env, "within two hours", [conditions_call(time_limit_min=120), AIMessage("Ok.")])
    # The meat dish the user asked for is still owed; the other side is left free.
    assert counts(later["current_plan"]["spec"]) == (3, 2, None)
    payload = tool_result(later)
    assert payload["count_gaps"] == {"meat_dishes": 1}
    assert payload["count_surplus"] == {"vegetable_dishes": 1}


def test_owed_side_stays_after_a_dish_of_the_other_side(env, beef, meat, veg, greens):
    short_thread(env, beef, meat, veg)
    filled = say(
        env, "add the garlic cabbage",
        [calls(call("change_plan", {"add": [greens.id]})), AIMessage("Ok.")],
    )
    assert filled["current_plan"]["count_owed"] == {"meat_dishes": 1}
    later = say(env, "within two hours", [conditions_call(time_limit_min=120), AIMessage("Ok.")])
    assert counts(later["current_plan"]["spec"]) == (3, 2, None)
    assert tool_result(later)["count_gaps"] == {"meat_dishes": 1}


def test_restore_keeps_the_count_owed(env, session, beef, meat, veg):
    short_thread(env, beef, meat, veg)
    values = dict(env.graph.get_state(env.config).values)
    ctx = load_planning_context(session, meal_constraints(values))
    _, update = apply_edit(session, ctx, values, Remove(recipe_id=veg.id), "en")
    values.update(update)
    _, update = apply_edit(session, ctx, values, Restore(), "en")
    values.update(update)
    assert ids(values["current_plan"]) == [meat.id, veg.id]
    assert values["current_plan"]["count_owed"] == {"dishes": 1, "meat_dishes": 1}
    out = condition_change(
        session, values, reading=reading(conditions={"time_limit_min": 120}, meal_avoid=["牛肉"]),
        locale="en",
    )
    assert counts(out.spec) == (3, 2, 1)
    assert out.count_gaps == {"dishes": 1, "meat_dishes": 1}


def test_confirmed_add_carries_the_count_owed(env, session, beef, meat, veg):
    short_thread(env, beef, meat, veg)
    rule(session, self_diner(session).id, "allergy", allergen="crustaceans")
    shrimp_greens = make_recipe(session, "海米白菜", "vegetable dish", [L("海米")])
    asked = say(
        env, "add the shrimp cabbage anyway",
        [calls(call("confirm_conflicts", {"add": [shrimp_greens.id]})), AIMessage("Added.")],
    )
    (question,) = asked["__interrupt__"]
    out = resume(env, {"confirm": question.value["conflicts"]})
    assert ids(out["current_plan"]) == [meat.id, veg.id, shrimp_greens.id]
    # A vegetable dish fills the total, not the meat side owed since "no beef".
    assert out["current_plan"]["count_owed"] == {"meat_dishes": 1}
