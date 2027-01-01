"""`offer_action`: the agent shows the import button or a condition button under this turn's
reply; code checks the button applies and adds it to the reply's card, and no plan version is
made."""

import json

import pytest
from langchain_core.messages import AIMessage

from minemydinner.agent.main.tools_action import offer_action_tool
from minemydinner.agent.main.turn import LIMIT_REPLY, _with_actions
from minemydinner.agent.request import ACTION_MESSAGES
from minemydinner.evaluation.agent_turn import copied_card
from minemydinner.evaluation.planning import _last_card
from tests.planningfakes import L, make_recipe
from tests.recipefakes import seeded  # noqa: F401
from tests.test_main_conditions import beef, ids, plan_state  # noqa: F401
from tests.test_main_engine import (  # noqa: F401
    call,
    calls,
    env,
    final,
    meat,
    say,
    search_call,
    tool_results,
    veg,
)

DISH = "鱼香茄子"
OFFER = call("offer_action", {"action": "import_recipes", "dish": DISH})


def reply_card(out: dict) -> dict | None:
    return (out.get("reply_plans") or {}).get(final(out).id)


def with_import(card: dict) -> dict:
    return {**card, "next_actions": [*card["next_actions"], "import_recipes"]}


def copy_with_import(card: dict) -> dict:
    """The copy of the current plan: it kept its plan, so a button on it revises the plan."""
    return {**with_import(card), "plan_kept": True}


def test_offer_action_shows_import_on_kept_card(env, beef, veg):  # noqa: F811
    before = plan_state(env, [beef, veg])
    assert "import_recipes" not in before["current_plan"]["next_actions"]
    out = say(env, f"换成{DISH}", [calls(OFFER), AIMessage("Not in the library.")])
    (result,) = tool_results(out, "offer_action")
    assert json.loads(result.content) == {
        "status": "offered",
        "action": "import_recipes",
        "dish": DISH,
    }
    assert reply_card(out) == copy_with_import(before["current_plan"])
    assert out["turn_card"] is None
    assert copied_card(out)
    assert out["current_plan"] == before["current_plan"]
    assert out["plan_versions"] == before["plan_versions"]
    # The earlier reply's card is left as it was.
    assert len(out["reply_plans"]) == len(before["reply_plans"]) + 1
    for reply_id, card in before["reply_plans"].items():
        assert out["reply_plans"][reply_id] == card


def test_the_offer_lasts_one_turn(env, beef, veg):  # noqa: F811
    plan_state(env, [beef, veg])
    say(env, f"换成{DISH}", [calls(OFFER), AIMessage("Not in the library.")])
    out = say(env, "thanks", [AIMessage("You are welcome.")])
    assert out["turn_actions"] == []
    assert reply_card(out) is None


def test_offer_action_twice_shows_one_button(env, beef, veg):  # noqa: F811
    plan_state(env, [beef, veg])
    out = say(env, f"换成{DISH}", [calls(OFFER, OFFER), AIMessage("Not in the library.")])
    assert reply_card(out)["next_actions"].count("import_recipes") == 1


def test_offer_action_adds_to_turn_card(env, beef, veg):  # noqa: F811
    before = plan_state(env, [beef, veg])
    remove = call("change_plan", {"user_removes": [beef.id]})
    out = say(
        env,
        f"drop the beef, add {DISH}",
        [calls(remove), calls(OFFER), AIMessage("Done.")],
    )
    assert ids(out["current_plan"]) == [veg.id]
    assert reply_card(out) == with_import(out["turn_card"])
    assert not copied_card(out)
    assert "import_recipes" not in out["current_plan"]["next_actions"]
    assert len(out["plan_versions"]) == len(before["plan_versions"]) + 1


def test_offer_action_beside_change_plan_in_one_message(env, beef, veg):  # noqa: F811
    plan_state(env, [beef, veg])
    remove = call("change_plan", {"user_removes": [beef.id]})
    out = say(env, f"drop the beef, add {DISH}", [calls(remove, OFFER), AIMessage("Done.")])
    (result,) = tool_results(out, "offer_action")
    assert json.loads(result.content)["status"] == "offered"
    assert ids(reply_card(out)) == [veg.id]
    assert "import_recipes" in reply_card(out)["next_actions"]


def test_offer_action_shows_nothing_once_the_dishes_are_gone(env, beef, veg):  # noqa: F811
    plan_state(env, [beef, veg])
    remove = call("change_plan", {"user_removes": [beef.id, veg.id]})
    out = say(env, "drop both", [calls(OFFER), calls(remove), AIMessage("Empty now.")])
    assert reply_card(out)["recipes"] == []
    assert "import_recipes" not in reply_card(out)["next_actions"]


def test_offer_action_unknown_action_is_rejected(env, beef, veg):  # noqa: F811
    plan_state(env, [beef, veg])
    wrong = call("offer_action", {"action": "buy_groceries", "dish": DISH})
    out = say(env, f"换成{DISH}", [calls(wrong), AIMessage("Sorry.")])
    (result,) = tool_results(out, "offer_action")
    assert result.status == "error"
    assert reply_card(out) is None
    action = offer_action_tool.tool_call_schema.model_json_schema()["properties"]["action"]
    assert action["enum"] == ["import_recipes", *CONDITION_ACTIONS]


def test_offer_action_without_plan_shows_nothing(env, seeded):  # noqa: F811
    out = say(env, f"想吃{DISH}", [calls(OFFER), AIMessage("Not in the library.")])
    (result,) = tool_results(out, "offer_action")
    assert json.loads(result.content) == {"status": "no_plan"}
    assert not out.get("reply_plans")
    assert out["turn_actions"] == []


def test_a_limit_turn_copies_no_card_for_the_offer(env, beef, veg):  # noqa: F811
    before = plan_state(env, [beef, veg])
    # The last reply repeats, so the model calls run out.
    out = say(env, f"换成{DISH}", [calls(OFFER), search_call()])
    assert final(out).content == LIMIT_REPLY["en"]
    assert out["turn_actions"] == ["import_recipes"]
    assert out["reply_plans"] == before["reply_plans"]


def test_a_limit_turn_adds_no_offer_to_its_card(env, beef, veg):  # noqa: F811
    plan_state(env, [beef, veg])
    remove = call("change_plan", {"user_removes": [beef.id]})
    out = say(env, f"drop the beef, add {DISH}", [calls(remove), calls(OFFER), search_call()])
    assert final(out).content == LIMIT_REPLY["en"]
    assert reply_card(out) == out["turn_card"]
    assert "import_recipes" not in reply_card(out)["next_actions"]


CONDITION_ACTIONS = [
    "switch_to_shopping",
    "drop_time_limit",
    "relax_split",
    "fewer_dishes",
    "relax_named",
]


def offer(action: str, **args) -> AIMessage:
    return calls(call("offer_action", {"action": action, **args}))


def offer_result(out: dict) -> dict:
    return json.loads(tool_results(out, "offer_action")[-1].content)


def press(env, action: str) -> dict:  # noqa: F811
    return say(env, ACTION_MESSAGES["en"][action], [AIMessage("Done.")])


def with_spec(env, **spec) -> None:  # noqa: F811
    """Set conditions on the thread's current plan."""
    plan = env.graph.get_state(env.config).values["current_plan"]
    env.graph.update_state(env.config, {"current_plan": {**plan, "spec": {**plan["spec"], **spec}}})


NOT_APPLYING = {
    "switch_to_shopping": {"mode": "shopping"},
    "drop_time_limit": {"time_limit_min": None},
    "relax_split": {"meat_dishes": None, "vegetable_dishes": None},
    "fewer_dishes": {"dishes": 1, "soups": 0, "staples": 0, "desserts": 0, "snacks": 0},
    "relax_named": {"must_use": [], "all_use": []},
}
APPLYING = {
    "switch_to_shopping": {"mode": "fridge_only"},
    "drop_time_limit": {"time_limit_min": 30},
    "relax_split": {"meat_dishes": 1},
    "fewer_dishes": {"dishes": 2},
    "relax_named": {"must_use": ["牛肉"]},
}


@pytest.mark.parametrize("action", CONDITION_ACTIONS)
def test_offer_action_shows_an_applying_condition_button(env, beef, veg, action):  # noqa: F811
    plan_state(env, [beef, veg])
    with_spec(env, **APPLYING[action])
    out = say(env, "hm", [offer(action), AIMessage("Here is a button.")])
    assert offer_result(out) == {"status": "offered", "action": action}
    assert action in reply_card(out)["next_actions"]
    assert reply_card(out)["plan_kept"] is True
    assert reply_card(out)["request"] == out["plan_request"]
    assert "plan_kept" not in out["current_plan"]


def test_offer_relax_named_with_only_all_use(env, beef, veg):  # noqa: F811
    plan_state(env, [beef, veg])
    with_spec(env, must_use=[], all_use=["牛肉"])
    out = say(env, "hm", [offer("relax_named"), AIMessage("Here is a button.")])
    assert offer_result(out)["status"] == "offered"
    assert "relax_named" in reply_card(out)["next_actions"]


def test_a_button_lifted_later_in_the_turn_is_not_shown(env, beef, veg):  # noqa: F811
    plan_state(env, [beef, veg])
    lift = calls(call("change_conditions", {"mode": "shopping"}))
    out = say(env, "we can shop", [offer("switch_to_shopping"), lift, AIMessage("Ok.")])
    assert offer_result(out)["status"] == "offered"
    assert out["turn_card"]["spec"]["mode"] == "shopping"
    assert reply_card(out) == out["turn_card"]
    assert "switch_to_shopping" not in reply_card(out)["next_actions"]


@pytest.mark.parametrize("action", CONDITION_ACTIONS)
def test_offer_action_refuses_a_button_that_does_not_apply(env, beef, veg, action):  # noqa: F811
    plan_state(env, [beef, veg])
    with_spec(env, **NOT_APPLYING[action])
    out = say(env, "hm", [offer(action), AIMessage("Sorry.")])
    result = offer_result(out)
    assert result.pop("reason")
    assert result == {"status": "not_applicable", "action": action}
    assert out["turn_actions"] == []
    assert reply_card(out) is None


@pytest.mark.parametrize("args", [{}, {"dish": " "}])
def test_offer_import_without_dish_offers_nothing(env, beef, veg, args):  # noqa: F811
    plan_state(env, [beef, veg])
    out = say(env, "hm", [offer("import_recipes", **args), AIMessage("Sorry.")])
    assert offer_result(out) == {
        "status": "problem",
        "problem": "dish_required",
        "action": "import_recipes",
    }
    assert reply_card(out) is None


def refused_then_offered(env, dish_id: int, action: str) -> dict:  # noqa: F811
    add = calls(call("change_plan", {"add": [dish_id]}))
    out = say(env, "one more", [add, offer(action), AIMessage("It does not fit.")])
    assert out["turn_card"] is None
    assert offer_result(out)["status"] == "offered"
    assert action in reply_card(out)["next_actions"]
    # The evaluation presses the button it finds on the newest card.
    assert action in _last_card(out)["next_actions"]
    return out


def assert_revised(env, before: dict, out: dict, action: str) -> None:  # noqa: F811
    result = json.loads(tool_results(out, "apply_button")[-1].content)
    assert (result["status"], result["button"]) == ("changed", action)
    assert len(tool_results(out, "make_plan")) == len(tool_results(before, "make_plan"))
    assert ids(out["current_plan"]) == ids(before["current_plan"])
    assert len(out["plan_versions"]) == len(before["plan_versions"]) + 1


def test_shopping_button_on_the_copy_revises_the_plan(env, session, beef, veg):  # noqa: F811
    fish = make_recipe(session, "清蒸鱼", "meat dish", [L("鲈鱼", "main")])
    plan_state(env, [beef, veg])
    before = refused_then_offered(env, fish.id, "switch_to_shopping")
    (refusal,) = json.loads(tool_results(before, "change_plan")[-1].content)["refused"]
    assert refusal["reason"] == "not_in_stock"
    assert before["current_plan"]["spec"]["mode"] == "fridge_only"
    env.model.sent.clear()
    out = press(env, "switch_to_shopping")
    assert len(env.model.sent) == 1
    assert_revised(env, before, out, "switch_to_shopping")
    assert out["current_plan"]["spec"]["mode"] == "shopping"
    assert out["request"]["mode"] == "shopping"


def test_time_button_on_the_copy_lifts_the_limit(env, session, beef, veg):  # noqa: F811
    slow = make_recipe(
        session, "红烧牛肉", "meat dish", [L("牛肉", "main")], time_min=90, time_source="stated"
    )
    plan_state(env, [beef, veg], time_limit_min=30)
    before = refused_then_offered(env, slow.id, "drop_time_limit")
    (refusal,) = json.loads(tool_results(before, "change_plan")[-1].content)["refused"]
    assert refusal["reason"] == "over_time_limit"
    out = press(env, "drop_time_limit")
    assert_revised(env, before, out, "drop_time_limit")
    assert out["current_plan"]["spec"]["time_limit_min"] is None
    assert out["request"]["time_limit_min"] is None


def test_count_button_on_the_copy_revises_the_plan(env, beef, veg):  # noqa: F811
    plan_state(env, [beef, veg])
    before = say(env, "hm", [offer("fewer_dishes"), AIMessage("One fewer?")])
    out = press(env, "fewer_dishes")
    assert_revised(env, before, out, "fewer_dishes")
    assert out["meal_target"]["dishes"] == 1


def test_offered_actions_follow_button_order():
    card = {"next_actions": ["import_recipes"]}
    assert _with_actions(card, ["switch_to_shopping"])["next_actions"] == [
        "switch_to_shopping",
        "import_recipes",
    ]
    # An action outside the button order goes last.
    assert _with_actions(card, ["later", "switch_to_shopping"])["next_actions"] == [
        "switch_to_shopping",
        "import_recipes",
        "later",
    ]
