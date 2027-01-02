"""Reading the main agent's judged turn for the planning evaluation."""

import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from minemydinner.agent.main.turn import GUARANTEE_REPLY, LIMIT_REPLY
from minemydinner.evaluation.agent_turn import (
    AgentTurn,
    ToolUse,
    agent_count_failures,
    agent_gap_failures,
    agent_gap_unfillable,
    agent_refused_all,
    agent_question,
    agent_tool_failures,
    agent_turn_kind,
    copied_card,
    read_agent_turn,
    turn_from_json,
    turn_to_json,
)


def _ai(*calls: tuple[str, str], invalid: list[dict] | None = None) -> AIMessage:
    return AIMessage(
        "",
        tool_calls=[
            {"name": name, "args": {}, "id": call_id, "type": "tool_call"}
            for name, call_id in calls
        ],
        invalid_tool_calls=invalid or [],
    )


def _result(call_id: str, payload: object) -> ToolMessage:
    content = payload if isinstance(payload, str) else json.dumps(payload)
    return ToolMessage(content, tool_call_id=call_id)


def _turn(*uses: tuple[str, dict | None]) -> AgentTurn:
    return AgentTurn(
        tuple(ToolUse(name, result, message) for message, (name, result) in enumerate(uses))
    )


def test_calls_and_results_are_paired_by_id():
    messages = [
        HumanMessage("dinner"),
        _ai(("search_recipes", "a"), ("make_plan", "b")),
        _result("b", {"status": "ok"}),
        _result("a", {"found": 2}),
    ]
    assert read_agent_turn(messages, 1).uses == (
        ToolUse("search_recipes", {"found": 2}, 1),
        ToolUse("make_plan", {"status": "ok"}, 1),
    )


def test_messages_before_start_are_ignored():
    messages = [
        HumanMessage("first"),
        _ai(("change_plan", "a")),
        _result("a", {"status": "ok"}),
        AIMessage("done"),
        HumanMessage("second"),
        _ai(("search_recipes", "b")),
        _result("b", {}),
    ]
    assert read_agent_turn(messages, 5).called() == ("search_recipes",)


def test_a_call_without_a_result_still_counts():
    turn = read_agent_turn([HumanMessage("x"), _ai(("change_diners", "a"))], 1)
    assert turn.called() == ("change_diners",)
    assert turn.uses[0].result is None


def test_a_result_that_is_not_an_object_is_none():
    messages = [
        _ai(("change_plan", "a"), ("change_counts", "b")),
        _result("a", "tool failed"),
        _result("b", "[1, 2]"),
    ]
    turn = read_agent_turn(messages, 0)
    assert turn.called() == ("change_plan", "change_counts")
    assert [use.result for use in turn.uses] == [None, None]


def test_invalid_tool_calls_count_as_called():
    invalid = [{"name": "change_counts", "args": "{bad", "id": "x", "error": "..."}]
    turn = read_agent_turn([_ai(invalid=invalid)], 0)
    assert "change_counts" in turn.called()
    assert turn.uses[0].result is None


def test_kind_and_route():
    assert agent_turn_kind(_turn(("change_plan", None), ("make_plan", None))) == (
        "plan",
        "plan",
    )
    assert agent_turn_kind(_turn(("apply_button", None))) == ("revision", "revise")
    assert agent_turn_kind(_turn(("search_recipes", None))) == ("none", "other")
    assert agent_turn_kind(_turn()) == ("none", "other")


def test_legacy_confirm_conflicts_still_a_change_turn():
    # Saved runs that are judged again hold the old tool's name.
    assert agent_turn_kind(_turn(("confirm_conflicts", None))) == ("revision", "revise")


def test_questions():
    needs = _turn(("make_plan", {"status": "needs_answers"}))
    assert agent_question(needs, "好的。") == "needs_answers"
    assert agent_question(_turn(), "来几位朋友？") == "text"
    assert agent_question(_turn(("change_plan", None)), "来几位朋友？") is None
    assert agent_question(_turn(("save_rating", None)), "Anything else?") == "text"
    assert agent_question(_turn(), "好的。") is None


def _counts(from_defaults: bool, gaps: dict, surplus: dict) -> dict:
    return {
        "target": {"dishes": 2},
        "target_from_defaults": from_defaults,
        "present": {"dishes": 3},
        "count_gaps": gaps,
        "count_surplus": surplus,
    }


def test_counts_stated_and_default():
    over = _counts(False, {}, {"dishes": 1})
    failures = agent_count_failures(_turn(("change_plan", over)))
    assert len(failures) == 1
    assert "stated counts not met" in failures[0]

    by_default = _counts(True, {}, {"dishes": 1})
    assert agent_count_failures(_turn(("change_plan", by_default))) == []

    assert agent_count_failures(_turn(("search_recipes", {}), ("change_plan", None))) is None

    met = _counts(False, {}, {})
    assert agent_count_failures(_turn(("make_plan", over), ("change_counts", met))) == []
    assert len(agent_count_failures(_turn(("make_plan", met), ("change_counts", over)))) == 1


def test_tool_checks():
    failures = agent_tool_failures(_turn(("change_counts", None)), ["change_counts"])
    assert failures == ["tools called that the scenario rules out: ['change_counts']"]

    no_plan = ("make_plan", {"status": "no_plan"})
    search = ("search_recipes", {})
    assert agent_tool_failures(_turn(no_plan, search), []) == [
        "search_recipes called after make_plan reported no_plan"
    ]
    assert agent_tool_failures(_turn(search, no_plan), []) == []


def test_a_search_in_the_same_message_as_make_plan_is_not_after_its_result():
    messages = [
        _ai(("make_plan", "a"), ("search_recipes", "b")),
        _result("a", {"status": "no_plan"}),
    ]
    assert agent_tool_failures(read_agent_turn(messages, 0), []) == []

    messages.append(_ai(("search_recipes", "c")))
    assert agent_tool_failures(read_agent_turn(messages, 0), []) == [
        "search_recipes called after make_plan reported no_plan"
    ]


def test_json_round_trip():
    turn = _turn(("make_plan", {"status": "ok", "count_gaps": {}}), ("change_plan", None))
    items = turn_to_json(turn)
    assert turn_from_json(json.loads(json.dumps(items))) == turn


def _gaps(**gaps: int) -> dict:
    return {"status": "changed", "count_gaps": gaps}


SHORT = ["gap_left_unfilled: {'meat_dishes': 1}"]
_EMPTY = {"dishes": {"dishes": [], "left_out": {"not_in_stock": 3}}}
_SHOPPING = ("offer_action", {"status": "offered", "action": "switch_to_shopping"})


def test_gap_unfillable_needs_empty_candidates_and_a_condition_button():
    empty = {**_gaps(dishes=1), "candidates": _EMPTY}
    assert agent_gap_unfillable(_turn(("change_counts", empty), _SHOPPING))
    # The last result with gaps is read: a refused add after it keeps the gap and its list.
    assert agent_gap_unfillable(_turn(("change_counts", empty), ("change_plan", empty), _SHOPPING))
    # A candidate that fits, no gap left, no button, an import button, or a button not shown.
    some = {**_gaps(dishes=1), "candidates": {"dishes": {"dishes": [{"id": 1}], "left_out": {}}}}
    assert not agent_gap_unfillable(_turn(("change_counts", some), _SHOPPING))
    filled = _turn(("change_counts", empty), ("change_plan", _gaps()), _SHOPPING)
    assert not agent_gap_unfillable(filled)
    assert not agent_gap_unfillable(_turn(("change_counts", empty)))
    imported = ("offer_action", {"status": "offered", "action": "import_recipes", "dish": "x"})
    assert not agent_gap_unfillable(_turn(("change_counts", empty), imported))
    hidden = ("offer_action", {"status": "not_applicable", "action": "switch_to_shopping"})
    assert not agent_gap_unfillable(_turn(("change_counts", empty), hidden))
    # A gap with no candidate lists at all, and a turn that planned anew, are not read.
    assert not agent_gap_unfillable(_turn(("change_counts", _gaps(dishes=1)), _SHOPPING))
    assert not agent_gap_unfillable(_turn(("make_plan", {}), ("change_counts", empty), _SHOPPING))


def test_gap_left_unfilled_counts_a_miss():
    turn = _turn(("change_plan", _gaps(meat_dishes=1)))
    assert agent_gap_failures(turn, "换好了。", False) == SHORT
    # The last result that shows gaps is the one read.
    filled = _turn(("change_counts", _gaps(meat_dishes=1)), ("change_plan", _gaps()))
    assert agent_gap_failures(filled, "换好了。", False) == []
    refused = _turn(("change_counts", _gaps(meat_dishes=1)), ("change_plan", None))
    assert agent_gap_failures(refused, "换好了。", False) == SHORT


@pytest.mark.parametrize("reply", ["没有能做的了，要不要去买菜？", "Shall I add one?"])
def test_gap_with_question_mark_is_not_a_miss(reply):
    turn = _turn(("change_plan", _gaps(meat_dishes=1)))
    assert agent_gap_failures(turn, reply, False) == []


def test_gap_with_pausing_card_is_not_a_miss():
    turn = _turn(("change_diners", _gaps(meat_dishes=1)))
    assert agent_gap_failures(turn, "换好了。", True) == []


def test_default_target_gap_counts():
    result = {**_gaps(meat_dishes=1), "target_from_defaults": True}
    assert agent_gap_failures(_turn(("change_plan", result)), "换好了。", False) == SHORT


def test_make_plan_turn_not_checked():
    turn = _turn(("make_plan", {"status": "planned"}), ("change_plan", _gaps(meat_dishes=1)))
    assert agent_gap_failures(turn, "好了。", False) == []


@pytest.mark.parametrize("reply", list(GUARANTEE_REPLY.values()))
def test_a_rolled_back_change_has_no_gap(reply):
    turn = _turn(("change_plan", _gaps(meat_dishes=1)))
    assert agent_gap_failures(turn, reply, False) == []


@pytest.mark.parametrize("reply", list(LIMIT_REPLY.values()))
def test_gap_check_skips_limit_ended_turn(reply):
    # A turn a limit ended never finished: its last result is a midway state.
    turn = _turn(("change_plan", _gaps(meat_dishes=1)))
    assert agent_gap_failures(turn, reply, False) == []


def test_gap_check_skips_resumed_card_turn():
    # A card that paused the turn and was answered is still a question, whatever came after.
    turn = _turn(("change_diners", {"status": "changed"}), ("change_plan", _gaps(meat_dishes=1)))
    assert agent_gap_failures(turn, "换好了。", True) == []


_REFUSED = {
    "status": "unchanged",
    "refused": [{"id": 24, "title": "酸辣土豆丝", "reason": "not_in_stock", "missing": ["干辣椒"]}],
}


def test_refused_all_counts_as_wish_unmet():
    assert agent_refused_all(_turn(("search_recipes", {}), ("change_plan", _REFUSED)))
    assert agent_refused_all(_turn(("change_plan", _REFUSED), ("change_plan", _REFUSED)))
    # A later change that made a card: the wish may have been met.
    assert not agent_refused_all(
        _turn(("change_plan", _REFUSED), ("change_plan", {"status": "changed", "refused": []}))
    )
    assert not agent_refused_all(
        _turn(("change_plan", _REFUSED), ("change_counts", {"status": "changed"}))
    )
    # A rule tool whose rule line changed the plan made a card too.
    assert not agent_refused_all(
        _turn(("change_plan", _REFUSED), ("save_rule", {"status": "changed"}))
    )
    # No change_plan call, or one that refused nothing or had no result.
    assert not agent_refused_all(_turn(("search_recipes", {})))
    assert not agent_refused_all(_turn(("change_plan", {"status": "unchanged", "refused": []})))
    assert not agent_refused_all(_turn(("change_plan", _REFUSED), ("change_plan", None)))
    assert not agent_refused_all(_turn(("change_plan", {**_REFUSED, "status": "declined"})))
    assert not agent_refused_all(_turn(("make_plan", {"status": "planned"}),
                                       ("change_plan", _REFUSED)))


@pytest.mark.parametrize("name", ["save_rule", "offer_allergy"])
def test_rule_tool_gap_counts(name):
    turn = _turn((name, _gaps(meat_dishes=1)))
    assert agent_gap_failures(turn, "记下了。", False) == SHORT


def test_a_copied_card_is_an_offer_without_a_card_of_the_turn():
    assert copied_card({"turn_actions": ["import_recipes"], "turn_card": None})
    assert not copied_card({"turn_actions": ["import_recipes"], "turn_card": {"recipes": []}})
    assert not copied_card({"turn_actions": [], "turn_card": None})
    assert not copied_card({})
