"""The main agent owns its tool argument schemas (A1): copies of the workflow's models, so a
change to one side never moves the other's version. The copies send the same schema and
behave the same, except where the main agent keeps one entry per job: `self_rules` takes only
diet words, the conditions have no `any_mix`, and an allergen outside the fixed list is kept as
an avoided food."""

import json

import pytest
from pydantic import ValidationError

from minemydinner.agent import follow_up, request
from minemydinner.agent.main import schemas
from minemydinner.agent.main.tools_conditions import ConditionArgs
from minemydinner.agent.main.tools_diners import change_diners_tool
from minemydinner.agent.main.tools_plan import make_plan_tool

PAIRS = [
    (schemas.AvoidItem, request.AvoidItem),
    (schemas.StatedRules, request.StatedRules),
    (schemas.StatedGuest, request.StatedGuest),
    (schemas.StatedFriendRules, request.StatedFriendRules),
    (schemas.ReadAvoidGroup, request.ReadAvoidGroup),
]

FULL_REQUEST = {
    "others_mentioned": True,
    "headcount": 4,
    "dishes": 3,
    "soups": 1,
    "meat_dishes": 2,
    "vegetable_dishes": 1,
    "meat_bound": "at_least",
    "vegetable_bound": "exact",
    "staples": 1,
    "desserts": 0,
    "snacks": 0,
    "range_fields": ["dishes"],
    "mode": "shopping",
    "time_limit_min": 40,
    "query": "想吃点清淡的",
    "must_use": ["鸡蛋"],
    "prefer_use": ["西红柿"],
    "all_use": [],
    "exclude_recent_days": 3,
    "meal_avoid": ["肉"],
    "avoid_groups": [{"word": "肉", "category": "meat"}],
    "counts_stated_now": True,
    "guests": [
        {
            "name": "小王",
            "already_eating": False,
            "allergens": ["peanut", "not an allergen"],
            "avoid": [{"name": "香菜", "kind": "dislike"}],
            "diet_words": [],
        }
    ],
    "friend_rules": [
        {"code": "Diner 2", "allergens": ["fish"], "avoid": [], "diet_words": ["吃素"]}
    ],
    "self_rules": {"allergens": [], "avoid": [{"name": "羊肉", "kind": "restriction"}]},
}

CONDITION_CHANGE = {
    "mode": "fridge_only",
    "time_limit_min": 30,
    "clear_time_limit": False,
    "must_use": ["土豆"],
    "prefer_use": [],
    "any_mix": True,
    "no_longer_must_use": ["鸡蛋"],
}


def test_main_schemas_are_main_owned():
    assert make_plan_tool.args_schema.model_fields["request"].annotation is not (
        request.ParsedRequest
    )
    assert make_plan_tool.args_schema.model_fields["request"].annotation is (
        schemas.PlanRequest
    )
    assert issubclass(schemas.PlanRequest, schemas.ParsedRequest)
    assert not issubclass(schemas.PlanRequest, request.ParsedRequest)
    people = change_diners_tool.args_schema.model_fields["people"].annotation
    assert people is schemas.ParsedRequest and people is not request.ParsedRequest
    assert not issubclass(ConditionArgs, follow_up.ReadConditions)
    assert issubclass(ConditionArgs, schemas.ReadConditions)


@pytest.mark.parametrize("main, workflow", PAIRS, ids=lambda m: m.__name__)
def test_copies_have_identical_json_schema(main, workflow):
    assert main is not workflow
    assert json.dumps(main.model_json_schema(), ensure_ascii=False) == json.dumps(
        workflow.model_json_schema(), ensure_ascii=False
    )


def test_copies_dump_the_same_dict():
    main = schemas.ParsedRequest.model_validate(FULL_REQUEST).model_dump()
    workflow = request.ParsedRequest.model_validate(FULL_REQUEST).model_dump()
    # The unknown allergen is not a failure: the workflow drops it, the main agent avoids it.
    assert main["guests"][0]["allergens"] == workflow["guests"][0]["allergens"] == ["peanut"]
    assert main["guests"][0].pop("avoid") == [
        *workflow["guests"][0].pop("avoid"),
        {"name": "not an allergen", "kind": "restriction"},
    ]
    assert main.pop("self_rules") == {"diet_words": []}
    del workflow["self_rules"]
    assert main == workflow
    conditions = follow_up.ReadConditions.model_validate(CONDITION_CHANGE).model_dump()
    del conditions["any_mix"]
    assert schemas.ReadConditions.model_validate(CONDITION_CHANGE).model_dump() == conditions


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param({"dishes": -1}, id="negative_count"),
        pytest.param({"headcount": 0}, id="headcount_below_one"),
        pytest.param({"guests": [{"avoid": [{"name": "", "kind": "dislike"}]}]}, id="empty_avoid"),
        pytest.param({"guests": [{"allergens": "peanut"}]}, id="allergens_not_a_list"),
    ],
)
def test_copies_reject_the_same_input(bad):
    with pytest.raises(ValidationError) as main_error:
        schemas.ParsedRequest.model_validate(bad)
    with pytest.raises(ValidationError) as workflow_error:
        request.ParsedRequest.model_validate(bad)
    assert main_error.value.errors(include_url=False) == workflow_error.value.errors(
        include_url=False
    )


def without_own_rules(schema: dict) -> str:
    """A request schema without what differs by design: the user's own rules (`self_rules`,
    its type, and the words of `meal_avoid` that point at them)."""
    del schema["properties"]["self_rules"]
    del schema["properties"]["meal_avoid"]["description"]
    # The workflow's self_rules type, and the main agent's.
    schema["$defs"].pop("StatedRules", None)
    schema["$defs"].pop("SelfDietWords", None)
    return json.dumps(schema, ensure_ascii=False, sort_keys=True)


def test_change_diners_schema_differs_only_in_own_rules():
    people = change_diners_tool.args_schema.model_fields["people"].annotation
    assert without_own_rules(people.model_json_schema()) == without_own_rules(
        request.ParsedRequest.model_json_schema()
    )


def test_condition_args_differ_only_in_any_mix():
    workflow = follow_up.ReadConditions.model_json_schema()
    del workflow["properties"]["any_mix"]
    assert json.dumps(schemas.ReadConditions.model_json_schema(), ensure_ascii=False) == (
        json.dumps(workflow, ensure_ascii=False)
    )


def test_self_rules_only_diet_words():
    schema = make_plan_tool.args_schema.model_fields["request"].annotation.model_json_schema()
    own = schema["$defs"]["SelfDietWords"]
    assert list(own["properties"]) == ["diet_words"]
    assert own["properties"]["diet_words"] == (
        request.StatedRules.model_json_schema()["properties"]["diet_words"]
    )
    parsed = schemas.ParsedRequest.model_validate({"self_rules": {"allergens": ["peanut"]}})
    assert parsed.self_rules.model_dump() == {"diet_words": []}


def test_unknown_allergen_becomes_avoid_item():
    parsed = schemas.ParsedRequest.model_validate(
        {"guests": [{"allergens": ["peanut", "芒果"]}]}
    )
    (guest,) = parsed.guests
    assert guest.allergens == ["peanut"]
    assert [item.model_dump() for item in guest.avoid] == [
        {"name": "芒果", "kind": "restriction"}
    ]
    assert guest.moved_allergens == ["芒果"]
    assert "moved_allergens" not in guest.model_dump()
    assert "moved_allergens" not in json.dumps(schemas.ParsedRequest.model_json_schema())


def test_moved_allergen_names_once_each_in_order():
    parsed = schemas.ParsedRequest.model_validate(
        {
            "guests": [
                {"allergens": ["芒果", " ", "榴莲"], "moved_allergens": ["made up"]},
                {"allergens": ["芒果"]},
            ],
            "friend_rules": [{"code": "Diner 2", "allergens": ["kiwi", "榴莲", "fish"]}],
        }
    )
    assert schemas.moved_allergen_names(parsed) == ["芒果", "榴莲", "kiwi"]


def test_plan_request_has_favourites():
    plan = make_plan_tool.args_schema.model_fields["request"].annotation.model_json_schema()
    workflow = request.ParsedRequest.model_json_schema()
    favourites = plan["properties"].pop("favourites")
    assert favourites["default"] is None
    assert favourites["anyOf"] == [
        {"enum": ["liked", "often", "both"], "type": "string"},
        {"type": "null"},
    ]
    # Nothing else the model reads moves but the user's own rules and the model's own name.
    assert plan.pop("title") == "PlanRequest" and workflow.pop("title") == "ParsedRequest"
    assert without_own_rules(plan) == without_own_rules(workflow)


def test_workflow_request_ignores_favourites():
    parsed = request.ParsedRequest.model_validate({**FULL_REQUEST, "favourites": "liked"})
    assert not hasattr(parsed, "favourites")
    assert "favourites" not in parsed.model_dump()
