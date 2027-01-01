"""`offer_action`: the agent shows the import button under this turn's reply; code only adds
it to the reply's card, and no plan version is made."""

import json

from langchain_core.messages import AIMessage

from minemydinner.agent.main.tools_action import offer_action_tool
from minemydinner.agent.main.turn import LIMIT_REPLY
from minemydinner.evaluation.agent_turn import copied_card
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
    assert reply_card(out) == with_import(before["current_plan"])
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
    assert action.get("enum", [action.get("const")]) == ["import_recipes"]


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
