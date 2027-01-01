"""`change_counts`: the main agent's only way to change the meal's target counts, when the user
says so. The changes apply in order to the current target, all or nothing; then the same rule
check and card build as a change of conditions run with the new target."""

import json

import pytest
from langchain_core.messages import AIMessage

from minemydinner.agent.main import turn
from minemydinner.agent.main.tools_counts import CountChangeArgs, change_counts_tool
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
    tool_results,
    veg,
)

DESCRIPTION = (
    "Change how many dishes the meal asks for, only when the user says so. add/remove move "
    'the total with the side ("再加一道荤菜" = add meat_dishes 1); swap keeps the total '
    '("把一道素菜换成荤菜"); set gives stated numbers ("一共做 4 道"; "至少一道荤菜" is '
    'meat_dishes 1 with meat_bound at_least); relax_split frees meat/vegetable (any mix, '
    '"荤素都行"). When set gives an exact meat or vegetable count, give the total dishes '
    "with it (the current total if the user did not change it): a side alone sets the "
    "total to the sides, which can shrink the meal. Ask the user instead of calling this "
    "for a vague wish. A result with count_gaps carries candidates: fitting dishes per "
    "missing category (left_out no_other_dish: every dish of the type is already on the "
    "plan or was removed, or the library has none; nothing else excluded them). A "
    "candidate marked removed left the plan earlier: by_user, the user removed it in this "
    "meal; this_turn, it was removed in this turn."
)
# The thread keys a refused or empty change leaves as they were.
PLAN_KEYS = (
    "current_plan",
    "plan_versions",
    "constraints",
    "spec",
    "plan_request",
    "meal_target",
)


@pytest.fixture
def greens(session, veg):
    """A second vegetable dish (the `veg` fixture stocks its cabbage)."""
    return make_recipe(session, "蒜蓉白菜", "vegetable dish", [L("小白菜")])


def counts_call(*changes: dict) -> AIMessage:
    return calls(call("change_counts", {"changes": list(changes)}))


def tool_result(out: dict) -> dict:
    return json.loads(tool_results(out, "change_counts")[-1].content)


def target(dishes: int, meat: int | None, vegetable: int | None, bound=None) -> dict:
    return {
        "dishes": dishes,
        "meat_dishes": meat,
        "vegetable_dishes": vegetable,
        "meat_bound": bound if meat is not None else None,
        "vegetable_bound": bound if vegetable is not None else None,
        "soups": 0,
        "staples": 0,
        "desserts": 0,
        "snacks": 0,
        "from_defaults": False,
    }


def test_add_a_meat_dish(env, beef, veg, greens):
    # "再加一道荤菜" on 3 = 1 meat + 2 vegetable: 4 = 2 + 2.
    first = plan_state(env, [beef, veg, greens], meat_dishes=1, vegetable_dishes=2)
    assert first["meal_target"] == target(3, 1, 2, "exact")
    out = say(
        env,
        "再加一道荤菜",
        [counts_call({"op": "add", "category": "meat_dishes", "n": 1}), AIMessage("Ok.")],
    )
    payload = tool_result(out)
    assert payload["status"] == "changed"
    assert payload["target"] == {
        "dishes": 4,
        "meat_dishes": 2,
        "meat_bound": "exact",
        "vegetable_dishes": 2,
        "vegetable_bound": "exact",
    }
    assert payload["present"] == {"dishes": 3, "meat_dishes": 1, "vegetable_dishes": 2}
    assert payload["count_gaps"] == {"dishes": 1, "meat_dishes": 1}
    assert payload["count_surplus"] == {}
    assert payload["removed"] == [] and payload["kept_conflicts"] == []
    assert {"target_from_defaults", "must_unmet", "warnings"} <= set(payload)
    assert out["meal_target"] == target(4, 2, 2, "exact")
    assert out["current_plan"]["meal_target"] == out["meal_target"]
    assert ids(out["current_plan"]) == [beef.id, veg.id, greens.id]
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1
    assert out["plan_versions"][-1] == out["current_plan"]
    assert out["turn_card"] == out["current_plan"]
    spec = out["current_plan"]["spec"]
    assert (spec["dishes"], spec["meat_dishes"], spec["vegetable_dishes"]) == (4, 2, 2)
    assert out["spec"] == spec
    assert out["reply_plans"][final(out).id] == out["current_plan"]


def test_swap_a_vegetable_for_meat(env, beef, veg, greens):
    # "把一道素菜换成荤菜" on a total-only 3 with one meat and two vegetable dishes.
    plan_state(env, [beef, veg, greens])
    out = say(
        env,
        "把一道素菜换成荤菜",
        [counts_call({"op": "swap", "to": "meat_dishes"}), AIMessage("Ok.")],
    )
    payload = tool_result(out)
    assert payload["status"] == "changed"
    assert out["meal_target"] == target(3, 2, 1, "exact")
    assert payload["count_gaps"] == {"meat_dishes": 1}
    assert payload["count_surplus"] == {"vegetable_dishes": 1}
    assert ids(out["current_plan"]) == [beef.id, veg.id, greens.id]


def test_set_four_dishes(env, beef, veg):
    # "一共做 4 道": total 4, the split free.
    first = plan_state(env, [beef, veg])
    out = say(env, "一共做 4 道", [counts_call({"op": "set", "dishes": 4}), AIMessage("Ok.")])
    payload = tool_result(out)
    assert payload["status"] == "changed"
    assert payload["target"] == {"dishes": 4}
    assert payload["count_gaps"] == {"dishes": 2}
    assert out["meal_target"] == target(4, None, None)
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1


def test_changes_apply_in_order(env, beef, veg, greens):
    # "再加一道荤菜，再加个汤": both apply, the second on the first's result.
    plan_state(env, [beef, veg, greens], meat_dishes=1, vegetable_dishes=2)
    out = say(
        env,
        "再加一道荤菜，再加个汤",
        [
            counts_call(
                {"op": "add", "category": "meat_dishes"},
                {"op": "add", "category": "soups"},
            ),
            AIMessage("Ok."),
        ],
    )
    assert out["meal_target"] == {**target(4, 2, 2, "exact"), "soups": 1}
    assert tool_result(out)["count_gaps"] == {"dishes": 1, "meat_dishes": 1, "soups": 1}


def test_change_counts_refuses_an_empty_meal(env, beef, veg, greens):
    first = plan_state(env, [beef, veg, greens])
    out = say(
        env,
        "一道都不要",
        [counts_call({"op": "remove", "category": "dishes", "n": 3}), AIMessage("Ok.")],
    )
    assert tool_result(out) == {"status": "problem", "problem": "empty_meal"}
    for key in PLAN_KEYS:
        assert out[key] == first[key], key
    assert out["turn_card"] is None


def test_a_refused_change_drops_the_whole_call(env, beef, veg, greens):
    # All or nothing: the add before the refused remove is not kept either.
    first = plan_state(env, [beef, veg, greens])
    out = say(
        env,
        "more meat, and no vegetables",
        [
            counts_call(
                {"op": "add", "category": "meat_dishes"},
                {"op": "remove", "category": "vegetable_dishes", "n": 5},
            ),
            AIMessage("Ok."),
        ],
    )
    assert tool_result(out) == {"status": "problem", "problem": "below_zero"}
    for key in PLAN_KEYS:
        assert out[key] == first[key], key


def test_change_counts_unchanged(env, beef, veg):
    first = plan_state(env, [beef, veg])
    out = say(env, "two dishes", [counts_call({"op": "set", "dishes": 2}), AIMessage("Ok.")])
    assert tool_result(out) == {"status": "unchanged"}
    for key in PLAN_KEYS:
        assert out[key] == first[key], key
    assert out["turn_card"] is None


def test_change_counts_without_plan(env):
    out = say(
        env,
        "再加一道荤菜",
        [counts_call({"op": "add", "category": "meat_dishes"}), AIMessage("No plan yet.")],
    )
    assert tool_result(out) == {"status": "no_plan"}
    for key in ("current_plan", "plan_versions", "constraints", "spec", "turn_card"):
        assert not out.get(key), key


def test_change_counts_is_a_plan_writer(env, beef, veg, meat):
    first = plan_state(env, [beef, veg])
    both = calls(
        call("change_counts", {"changes": [{"op": "set", "dishes": 3}]}, "one"),
        call("change_plan", {"add": [meat.id]}, "two"),
    )
    out = say(env, "three dishes, add the stew", [both, AIMessage("Done.")])
    assert final(out).content == "Done."
    assert tool_result(out)["status"] == "changed"
    (skipped,) = tool_results(out, "change_plan")
    assert skipped.content == "Not run: call this after change_counts has returned."
    assert ids(out["current_plan"]) == [beef.id, veg.id]
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1
    assert "change_counts" in turn.PLAN_WRITING_TOOLS


def test_change_counts_surface():
    assert change_counts_tool.name == "change_counts"
    assert change_counts_tool.description == DESCRIPTION
    schema = CountChangeArgs.model_json_schema()
    ops = {
        definition["properties"]["op"]["const"]
        for definition in schema["$defs"].values()
        if "op" in definition.get("properties", {})
    }
    # No button and no hand ops.
    assert ops == {"set", "add", "remove", "swap", "relax_split"}


def test_set_passes_a_bound_on(env, beef, veg, greens):
    plan_state(env, [beef, veg, greens])
    change = {"op": "set", "meat_dishes": 1, "meat_bound": "at_least"}
    out = say(env, "至少一道荤菜", [counts_call(change), AIMessage("Ok.")])
    payload = tool_result(out)
    assert payload["status"] == "changed"
    assert payload["target"] == {"dishes": 3, "meat_dishes": 1, "meat_bound": "at_least"}


def test_a_bound_without_its_count_goes_back_to_the_model(env, beef, veg, greens):
    before = plan_state(env, [beef, veg, greens])["meal_target"]
    change = {"op": "set", "meat_bound": "at_least"}
    out = say(env, "至少一道荤菜", [counts_call(change), AIMessage("Ok.")])
    (message,) = tool_results(out, "change_counts")
    assert message.status == "error"
    assert "meat_bound needs meat_dishes" in message.content
    assert out["meal_target"] == before
