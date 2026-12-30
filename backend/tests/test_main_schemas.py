"""The main agent owns its tool argument schemas (A1): copies of the workflow's models, so a
change to one side never moves the other's version. The copies send the same schema and
behave the same."""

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
    (schemas.ParsedRequest, request.ParsedRequest),
    (schemas.ReadConditions, follow_up.ReadConditions),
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
    assert main == workflow
    # The unknown allergen is dropped by both, not a failure.
    assert main["guests"][0]["allergens"] == ["peanut"]
    assert schemas.ReadConditions.model_validate(CONDITION_CHANGE).model_dump() == (
        follow_up.ReadConditions.model_validate(CONDITION_CHANGE).model_dump()
    )


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param({"dishes": -1}, id="negative_count"),
        pytest.param({"headcount": 0}, id="headcount_below_one"),
        pytest.param({"guests": [{"avoid": [{"name": "", "kind": "dislike"}]}]}, id="empty_avoid"),
        pytest.param({"self_rules": {"allergens": "peanut"}}, id="allergens_not_a_list"),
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


def test_change_diners_schema_unchanged():
    people = change_diners_tool.args_schema.model_fields["people"].annotation
    assert json.dumps(people.model_json_schema(), ensure_ascii=False) == json.dumps(
        request.ParsedRequest.model_json_schema(), ensure_ascii=False
    )


def test_plan_request_has_favourites():
    plan = make_plan_tool.args_schema.model_fields["request"].annotation.model_json_schema()
    workflow = request.ParsedRequest.model_json_schema()
    favourites = plan["properties"].pop("favourites")
    assert favourites["default"] is None
    assert favourites["anyOf"] == [
        {"enum": ["liked", "often", "both"], "type": "string"},
        {"type": "null"},
    ]
    # Nothing else the model reads moves; only the model's own name differs.
    assert plan.pop("title") == "PlanRequest" and workflow.pop("title") == "ParsedRequest"
    assert json.dumps(plan, ensure_ascii=False) == json.dumps(workflow, ensure_ascii=False)


def test_workflow_request_ignores_favourites():
    parsed = request.ParsedRequest.model_validate({**FULL_REQUEST, "favourites": "liked"})
    assert not hasattr(parsed, "favourites")
    assert "favourites" not in parsed.model_dump()
