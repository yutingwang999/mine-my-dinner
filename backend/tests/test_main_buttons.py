"""On agent threads the card's next-action buttons and "plan again" run in code: the turn's
first step is `apply_button`, with no model call before it. A button on a card that kept its
plan revises that plan (`condition_change`); any other button, and "plan again", plans anew
through make_plan's path."""

import json

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from minemydinner.agent.graph import button_card
from minemydinner.agent.request import (
    ACTION_MESSAGES,
    REPLAN_MESSAGE,
    ParsedRequest,
    request_problem,
)
from minemydinner.models import Inventory
from tests.agentfakes import final_proposal
from tests.planningfakes import L, make_recipe, stock
from tests.recipefakes import by_zh, seeded  # noqa: F401
from tests.test_main_conditions import (  # noqa: F401
    SHORT_TARGET,
    beef,
    conditions_call,
    ids,
    plan_state,
    short_thread,
    without_stock,
)
from tests.test_main_engine import (  # noqa: F401
    call,
    calls,
    env,
    final,
    make_plan_call,
    meat,
    say,
    tool_results,
    veg,
)


def main_calls(env) -> list[list]:
    """The main agent's model calls (its system prompt leads); planner calls are left out."""
    return [
        batch
        for batch in env.model.sent
        if batch and batch[0].type == "system" and batch[0].content.startswith("# Role")
    ]


def button_result(out: dict) -> dict:
    return json.loads(tool_results(out, "apply_button")[-1].content)


@pytest.fixture
def spinach(session, seeded):  # noqa: F811
    """A dish whose ingredient is not in stock: a fridge-only plan of it fails."""
    spinach = make_recipe(session, "清炒菠菜", "vegetable dish", [L("菠菜")])
    found = session.query(Inventory).filter_by(ingredient_id=by_zh(session, "菠菜").id).first()
    assert found is None
    return spinach


def test_shopping_button_replans_in_code(env, spinach):
    args = {"brief": "One dish from the fridge.", "request": {"dishes": 1, "soups": 0}}
    first = say(env, "做一道菜", [make_plan_call(args), AIMessage("冰箱里不够。")], locale="zh")
    card = first["current_plan"]
    assert card["recipes"] == [] and card["spec"]["mode"] == "fridge_only"
    assert "switch_to_shopping" in card["next_actions"]
    env.model.sent.clear()
    out = say(
        env,
        ACTION_MESSAGES["zh"]["switch_to_shopping"],
        [final_proposal([spinach.id]), AIMessage("可以买菜了，做清炒菠菜。")],
        locale="zh",
    )
    # The only main-model call comes after the tool, for the reply.
    (sent,) = main_calls(env)
    assert any(isinstance(m, ToolMessage) and m.name == "apply_button" for m in sent)
    asked = [m for m in out["messages"] if isinstance(m, AIMessage) and m.tool_calls][-1]
    assert [c["name"] for c in asked.tool_calls] == ["apply_button"]
    assert asked.tool_calls[0]["id"] == f"button-{out['turn_run_id']}"
    payload = button_result(out)
    assert payload["button"] == "switch_to_shopping"
    assert payload["status"] == "planned"
    assert [d["id"] for d in payload["dishes"]] == [spinach.id]
    assert out["request"]["mode"] == "shopping"
    assert out["current_plan"]["spec"]["mode"] == "shopping"
    assert ids(out["current_plan"]) == [spinach.id]
    assert final(out).content == "可以买菜了，做清炒菠菜。"
    assert out["reply_plans"][final(out).id] == out["current_plan"]


def test_button_on_kept_change_card_revises(env, beef, veg):
    first = plan_state(env, [beef, veg], meat_dishes=1, vegetable_dishes=1)
    changed = say(env, "no beef tonight", [conditions_call(avoid_add=["牛肉"]), AIMessage("Ok.")])
    card = changed["current_plan"]
    assert card["plan_kept"] is True
    assert "relax_split" in card["next_actions"]
    env.model.sent.clear()
    out = say(env, ACTION_MESSAGES["en"]["relax_split"], [AIMessage("Any mix it is.")])
    # No make_plan run: no planner call, and only the reply's main call.
    assert len(env.model.sent) == 1 and len(main_calls(env)) == 1
    assert len(tool_results(out, "make_plan")) == len(tool_results(changed, "make_plan"))
    payload = button_result(out)
    assert payload["button"] == "relax_split"
    assert payload["status"] == "changed"
    assert set(payload) == {
        "status",
        "removed",
        "kept_conflicts",
        "target",
        "target_from_defaults",
        "present",
        "count_gaps",
        "count_surplus",
        "candidates",
        "must_unmet",
        "warnings",
        "button",
    }
    # The unlocked dish that still fits stays.
    assert ids(out["current_plan"]) == [veg.id]
    assert out["current_plan"]["spec"]["meat_dishes"] is None
    # "荤素都行" keeps the target's total and frees its split (decision 7).
    assert out["request"]["meat_dishes"] is None and out["request"]["dishes"] == 2
    assert out["meal_target"]["dishes"] == 2 and out["meal_target"]["meat_dishes"] is None
    assert payload["count_gaps"] == {"dishes": 1}
    assert out["plan_request"] == out["request"]
    assert len(out["plan_versions"]) == len(changed["plan_versions"]) + 1
    assert out["constraints"]["meal_avoid"] == ["牛肉"]
    assert out["reply_plans"][final(out).id] == out["current_plan"]
    assert first["current_plan"] != out["current_plan"]


def test_replan_reuses_request(env, veg):
    first = plan_state(env, [veg])
    env.model.sent.clear()
    out = say(env, REPLAN_MESSAGE["en"], [final_proposal([veg.id]), AIMessage("Again.")])
    # One planner call and the reply's main call; nothing is parsed.
    assert len(env.model.sent) == 2 and len(main_calls(env)) == 1
    payload = button_result(out)
    assert payload["button"] == "replan"
    assert payload["status"] == "planned"
    # The thread's request with the target's counts: "plan again" plans the target (one dish,
    # every other count 0, the split free).
    counts = {
        "dishes": 1, "soups": 0, "staples": 0, "desserts": 0, "snacks": 0,
        "meat_dishes": None, "vegetable_dishes": None, "meat_bound": None,
        "vegetable_bound": None, "range_fields": [],
    }
    assert out["request"] == {**first["request"], **counts}
    assert out["meal_target"] == first["meal_target"]
    assert ids(out["current_plan"]) == [veg.id]
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1


def test_button_without_request_card(env):
    text = ACTION_MESSAGES["en"]["fewer_dishes"]
    # A fixed text on a thread with no request is the model's, as in the workflow.
    out = say(env, text, [AIMessage("What should I plan?")])
    assert len(main_calls(env)) == 1
    assert not tool_results(out, "apply_button")
    env.graph.update_state(env.config, {"request": {"dishes": 2}})
    env.model.sent.clear()
    out = say(env, text, [AIMessage("There is no plan to change yet.")])
    assert button_result(out) == {"status": "no_card"}
    (sent,) = main_calls(env)
    assert any(isinstance(m, ToolMessage) and m.name == "apply_button" for m in sent)
    assert final(out).content == "There is no plan to change yet."
    assert out.get("current_plan") is None and not out.get("plan_versions")
    assert out["request"] == {"dishes": 2}
    assert not out.get("reply_plans")


def test_replan_after_change_with_sides_below_total(env, beef, veg, meat):
    plan_state(env, [beef, veg], meat_dishes=1, vegetable_dishes=1)
    # The target "three dishes" set on the thread, then applied to the card by a rule change.
    three = {**SHORT_TARGET, "dishes": 3, "meat_dishes": 1, "vegetable_dishes": 1}
    env.graph.update_state(env.config, {"meal_target": three})
    changed = say(env, "three dishes", [conditions_call(time_limit_min=120), AIMessage("Ok.")])
    stored = ParsedRequest.model_validate(changed["request"])
    # The stored request writes the target's exact sides below its total as the minimums they
    # are (`planned_request`), so even a new meal from it asks nothing.
    assert (stored.meat_bound, stored.vegetable_bound) == ("at_least", "at_least")
    assert request_problem(stored, exact_sides_below_total=True) is None
    wanted = [beef.id, veg.id, meat.id]
    out = say(env, REPLAN_MESSAGE["en"], [final_proposal(wanted), AIMessage("Again.")])
    payload = button_result(out)
    assert payload["status"] == "planned" and payload["button"] == "replan"
    assert sorted(ids(out["current_plan"])) == sorted(wanted)
    assert out["request"] == changed["request"]


def test_button_skips_diner_card_for_stated_rules(env, veg):
    plan_state(env, [veg])
    values = env.graph.get_state(env.config).values
    reply_id, card = next(iter(values["reply_plans"].items()))
    stated = {**card["request"], "self_rules": {"allergens": ["peanut"]}}
    reply_plans = {reply_id: {**card, "request": stated}}
    env.graph.update_state(env.config, {"reply_plans": reply_plans, "request": stated})
    out = say(
        env,
        ACTION_MESSAGES["en"]["switch_to_shopping"],
        [final_proposal([veg.id]), AIMessage("You may shop now.")],
    )
    # As the workflow's button turn: the card's people stand, no diner card.
    assert "__interrupt__" not in out
    assert button_result(out)["status"] == "planned"
    assert out["request"]["mode"] == "shopping"
    # The same request typed as a new meal does show the diner card.
    args = {"brief": "Dinner, I am allergic to peanuts.", "request": stated}
    out = say(env, "dinner, I am allergic to peanuts", [make_plan_call(args)])
    (asked,) = out["__interrupt__"]
    assert asked.value["kind"] == "diners"


def test_button_on_kept_card_without_dishes(env, beef):
    plan_state(env, [beef])
    changed = say(env, "no beef tonight", [conditions_call(avoid_add=["牛肉"]), AIMessage("Ok.")])
    assert changed["current_plan"]["recipes"] == [] and changed["current_plan"]["plan_kept"]
    env.model.sent.clear()
    out = say(env, ACTION_MESSAGES["en"]["fewer_dishes"], [AIMessage("Nothing to change.")])
    assert button_result(out) == {"status": "no_plan", "button": "fewer_dishes"}
    assert len(env.model.sent) == 1
    assert out["current_plan"] == changed["current_plan"]
    assert out["plan_versions"] == changed["plan_versions"]


def slow_plan(env, session, veg) -> dict:
    """A two-dish plan whose change card has a time warning, so it offers "fewer dishes"."""
    slow = make_recipe(
        session, "红烧白菜", "vegetable dish", [L("小白菜")], time_min=90, time_source="stated"
    )
    plan_state(env, [veg, slow])
    changed = say(
        env, "only 30 minutes", [conditions_call(time_limit_min=30), AIMessage("Ok.")]
    )
    card = changed["current_plan"]
    assert card["plan_kept"] is True
    assert "fewer_dishes" in card["next_actions"]
    return changed


def test_fewer_dishes_on_change_card_reports_the_surplus(env, session, veg):
    changed = slow_plan(env, session, veg)
    env.model.sent.clear()
    out = say(env, ACTION_MESSAGES["en"]["fewer_dishes"], [AIMessage("One too many.")])
    payload = button_result(out)
    assert payload["button"] == "fewer_dishes"
    assert payload["status"] == "changed"
    # Code removes no dish; the agent is told which categories have one too many: both
    # dishes are vegetable dishes, so the vegetable side is over its high end as well.
    assert payload["count_surplus"] == {"dishes": 1, "vegetable_dishes": 1}
    assert payload["count_gaps"] == {}
    assert out["current_plan"]["spec"]["dishes"] == 1
    assert ids(out["current_plan"]) == ids(changed["current_plan"])


def test_model_call_of_apply_button_on_a_button_turn_does_nothing(env, session, veg):
    changed = slow_plan(env, session, veg)
    out = say(
        env,
        ACTION_MESSAGES["en"]["fewer_dishes"],
        [calls(call("apply_button")), AIMessage("Done.")],
    )
    first, second = [json.loads(m.content) for m in tool_results(out, "apply_button")[-2:]]
    assert first["status"] == "changed"
    assert second == {"status": "no_card"}
    # The button ran once: one new version, and the count lowered once.
    assert len(out["plan_versions"]) == len(changed["plan_versions"]) + 1
    assert out["current_plan"]["spec"]["dishes"] == 1


def test_fewer_dishes_counts_from_the_target(env, beef, meat, veg):
    changed = short_thread(env, beef, meat, veg)
    assert "fewer_dishes" in changed["current_plan"]["next_actions"]
    out = say(env, ACTION_MESSAGES["en"]["fewer_dishes"], [AIMessage("Fewer it is.")])
    payload = button_result(out)
    assert payload["status"] == "changed"
    # The button counts from the target (3 = 2 + 1), not from the two dishes shown: the side
    # with a gap (meat) loses the dish, so the short card now passes its counts.
    assert out["meal_target"]["dishes"] == 2
    assert (out["meal_target"]["meat_dishes"], out["meal_target"]["vegetable_dishes"]) == (1, 1)
    assert out["current_plan"]["spec"]["dishes"] == 2
    assert payload["count_gaps"] == {}
    assert payload["count_surplus"] == {}
    assert ids(out["current_plan"]) == ids(changed["current_plan"])


def test_fewer_dishes_on_a_full_card_leaves_a_surplus(env, session, veg, meat):
    stock(session, "菠菜", level="plenty")
    greens = make_recipe(session, "清炒菠菜", "vegetable dish", [L("菠菜")])
    plan_state(env, [meat, veg, greens])
    # The spinach runs out after the plan: the card that keeps the plan shows all three
    # dishes and fails for a missing ingredient.
    without_stock(session, "菠菜")
    changed = say(
        env, "within two hours", [conditions_call(time_limit_min=120), AIMessage("Ok.")]
    )
    card = changed["current_plan"]
    assert card["plan_kept"] is True and len(card["recipes"]) == 3
    assert "fewer_dishes" in card["next_actions"]
    out = say(env, ACTION_MESSAGES["en"]["fewer_dishes"], [AIMessage("One too many.")])
    payload = button_result(out)
    assert payload["status"] == "changed"
    # The target drops by one (decision 7); code removes no dish, the agent removes one.
    assert out["meal_target"]["dishes"] == 2
    assert payload["count_surplus"] == {"dishes": 1}
    assert payload["count_gaps"] == {}
    assert ids(out["current_plan"]) == ids(card)


def test_fewer_dishes_button_at_one_dish(env, session, veg):
    slow = make_recipe(
        session, "红烧白菜", "vegetable dish", [L("小白菜")], time_min=90, time_source="stated"
    )
    plan_state(env, [slow])
    changed = say(
        env, "only 30 minutes", [conditions_call(time_limit_min=30), AIMessage("Ok.")]
    )
    assert changed["current_plan"]["plan_kept"] is True
    env.model.sent.clear()
    out = say(env, ACTION_MESSAGES["en"]["fewer_dishes"], [AIMessage("Already one dish.")])
    # A one-dish meal cannot lose a dish: nothing changes, and the result says so.
    assert button_result(out) == {"status": "unchanged", "button": "fewer_dishes"}
    assert out["meal_target"] == changed["meal_target"]
    assert out["current_plan"] == changed["current_plan"]
    assert out["plan_versions"] == changed["plan_versions"]
    assert len(env.model.sent) == 1


def test_relax_split_keeps_the_target_total(env, beef, meat, veg):
    changed = short_thread(env, beef, meat, veg)
    assert "relax_split" in changed["current_plan"]["next_actions"]
    out = say(env, ACTION_MESSAGES["en"]["relax_split"], [AIMessage("Any mix.")])
    payload = button_result(out)
    assert payload["status"] == "changed"
    # The total stays 3 (the target's, not the two dishes shown); the split is free.
    target = out["meal_target"]
    assert target["dishes"] == 3
    assert target["meat_dishes"] is None and target["vegetable_dishes"] is None
    assert payload["count_gaps"] == {"dishes": 1}
    assert out["current_plan"]["spec"]["dishes"] == 3
    assert ids(out["current_plan"]) == ids(changed["current_plan"])


def test_count_button_on_a_fresh_card_plans_again(env, session, veg):
    greens = make_recipe(session, "蒜蓉小白菜", "vegetable dish", [L("小白菜")])
    plan_state(env, [veg, greens])
    # The target moved to three away from the card's request of two (as a hand edit moves it,
    # set here directly); the card did not keep its plan.
    values = env.graph.get_state(env.config).values
    env.graph.update_state(env.config, {"meal_target": {**values["meal_target"], "dishes": 3}})
    first = dict(env.graph.get_state(env.config).values)
    # The card the button is pressed on (the newest reply's).
    card = button_card(first)
    assert not card.get("plan_kept")
    assert card["request"]["dishes"] == 2
    assert first["meal_target"]["dishes"] == 3
    out = say(
        env,
        ACTION_MESSAGES["en"]["fewer_dishes"],
        [final_proposal([veg.id, greens.id]), AIMessage("Two dishes.")],
    )
    payload = button_result(out)
    # The button counts from the target (3 - 1), not from the card's request (2 - 1), and a
    # card that did not keep its plan plans the meal again from the new target.
    assert payload["status"] == "planned" and payload["button"] == "fewer_dishes"
    assert out["meal_target"]["dishes"] == 2
    assert out["meal_target"]["from_defaults"] is False
    assert out["current_plan"]["spec"]["dishes"] == 2
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1


def test_replan_from_the_target(env, veg, meat):
    first = plan_state(env, [veg])
    assert first["request"]["dishes"] == 1
    # The target moved away from the request the thread keeps (as a hand edit moves it).
    two = {**first["meal_target"], "dishes": 2}
    env.graph.update_state(env.config, {"meal_target": two})
    out = say(
        env, REPLAN_MESSAGE["en"], [final_proposal([veg.id, meat.id]), AIMessage("Again.")]
    )
    payload = button_result(out)
    assert payload["status"] == "planned" and payload["button"] == "replan"
    # "Plan again" plans the current target, not the stored request's counts.
    assert out["current_plan"]["spec"]["dishes"] == 2
    assert out["meal_target"] == two
    assert out["request"]["dishes"] == 2
    assert sorted(ids(out["current_plan"])) == sorted([veg.id, meat.id])
