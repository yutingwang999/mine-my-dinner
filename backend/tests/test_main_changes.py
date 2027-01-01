"""The main agent's change tool: `change_plan` edits the current plan by ids, and with
`confirm` asks the user before a blocked dish enters the plan (guarantee 1)."""

import json

import pytest
from langchain_core.messages import AIMessage

from minemydinner.models import Diner
from tests.agentfakes import final_proposal
from tests.planningfakes import L, make_recipe, rule, self_diner, stock
from tests.recipefakes import by_zh, seeded  # noqa: F401
from minemydinner.agent.diners import SettledDiners
from minemydinner.agent.main import turn
from minemydinner.agent.main.candidates import refill_marks
from minemydinner.agent.main.tools import ALL_TOOLS
from minemydinner.agent.request import ACTION_MESSAGES
from tests.test_main_conditions import beef, conditions_call, greens, plan_state  # noqa: F401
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
    veg,
)


def planned(env, dish, dishes: int = 2) -> dict:
    """A one-dish plan for the user, made through `make_plan`; then the user asks for
    `dishes` dishes (`change_counts`), so the change tools may add dishes within the target."""
    replies = [make_plan_call(), final_proposal([dish.id]), AIMessage("Here.")]
    out = say(env, "one dish for me", replies)
    if dishes == 1:
        return out
    counts = calls(call("change_counts", {"changes": [{"op": "set", "dishes": dishes}]}))
    return say(env, f"make it {dishes} dishes", [counts, AIMessage("Which ones?")])


def change(**args) -> AIMessage:
    return calls(call("change_plan", args))


def confirm(**args) -> AIMessage:
    return calls(call("change_plan", {**args, "confirm": True}))


def result(out: dict, name: str) -> dict:
    return json.loads(tool_results(out, name)[-1].content)


def accept(env, paused: dict) -> dict:
    """Resume the pause with the user's confirmation of the conflicts the question showed."""
    (asked,) = paused["__interrupt__"]
    return resume(env, {"confirm": asked.value["conflicts"]})


def ids(plan: dict) -> list[int]:
    return [r["id"] for r in plan["recipes"]]


def test_replace_by_ids_makes_model_version(env, veg, meat):
    first = planned(env, veg)
    out = say(
        env,
        "swap the cabbage for the stew",
        [change(replace=[{"out": veg.id, "in": meat.id}]), AIMessage("Swapped.")],
    )
    payload = result(out, "change_plan")
    assert payload["status"] == "changed"
    assert [d["id"] for d in payload["dishes"]] == [meat.id]
    assert payload["refused"] == []
    assert ids(out["current_plan"]) == [meat.id]
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1
    newest = out["plan_versions"][-1]
    assert newest == out["current_plan"]
    assert newest["edited"] is False
    assert newest["model_version"] == len(out["plan_versions"]) - 1
    assert out["turn_card"] == out["current_plan"]
    assert out["reply_plans"][final(out).id] == out["current_plan"]


def test_change_plan_confirm_false_returns_needs_confirmation(env, session, veg):
    me = self_diner(session)
    rule(session, me.id, "allergy", allergen="crustaceans")
    stock(session, "海米", level="plenty")
    crab = make_recipe(session, "葱姜炒河蟹", "meat dish", [L("海米")])
    first = planned(env, veg)
    out = say(env, "add the crab", [change(add=[crab.id]), AIMessage("It needs your OK.")])
    payload = result(out, "change_plan")
    assert payload["status"] == "needs_confirmation"
    # The counts of the plan as it is: nothing changed.
    assert payload["target"] == {"dishes": 2}
    assert payload["present"] == {"dishes": 1, "vegetable_dishes": 1}
    assert payload["count_gaps"] == {"dishes": 1}
    (conflict,) = payload["conflicts"]
    assert conflict["recipe_id"] == crab.id
    assert conflict["kind"] == "allergen" and conflict["allergen"] == "crustaceans"
    assert conflict["diner"] == "Diner 1"
    assert "diner_name" not in conflict and "is_self" not in conflict
    assert out["current_plan"] == first["current_plan"]
    assert out["plan_versions"] == first["plan_versions"]
    assert out["reply_plans"] == first["reply_plans"]
    assert out["turn_card"] is None


def _crab_setup(env, session, veg, dishes: int = 2):
    me = self_diner(session)
    rule(session, me.id, "allergy", allergen="crustaceans")
    stock(session, "海米", level="plenty")
    crab = make_recipe(session, "葱姜炒河蟹", "meat dish", [L("海米")])
    return me, crab, planned(env, veg, dishes)


def test_change_plan_confirm_true_interrupts_with_conflicts(env, session, veg):
    me, crab, first = _crab_setup(env, session, veg)
    out = say(env, "add the crab anyway", [confirm(add=[crab.id]), AIMessage("Added.")])
    (asked,) = out["__interrupt__"]
    assert asked.value["kind"] == "confirm_conflicts"
    (conflict,) = asked.value["conflicts"]
    assert conflict["is_self"] is True and conflict["allergen"] == "crustaceans"
    assert asked.value["titles"] == {crab.id: "葱姜炒河蟹"}
    out = accept(env, out)
    assert "__interrupt__" not in out
    assert result(out, "change_plan")["status"] == "changed"
    plan = out["current_plan"]
    assert ids(plan) == [veg.id, crab.id]
    overrides = plan["edit"]["overrides"]
    assert [(o["recipe_id"], o["diner_key"], o["allergen"]) for o in overrides] == [
        (crab.id, f"diner:{me.id}", "crustaceans")
    ]
    assert crab.id in plan["locked"]
    assert plan["edit"]["conflicts"] == []
    assert out["reply_plans"][final(out).id] == plan


def test_confirm_declined_changes_nothing(env, session, veg):
    _, crab, first = _crab_setup(env, session, veg)
    replies = [confirm(add=[crab.id]), AIMessage("Left it out.")]
    paused = say(env, "add the crab anyway", replies)
    (asked,) = paused["__interrupt__"]
    # A bare `Command(resume=None)` is no resume to LangGraph; None is sent by interrupt id.
    out = resume(env, {asked.id: None})
    assert result(out, "change_plan") == {"status": "declined"}
    assert out["current_plan"] == first["current_plan"]
    assert out["plan_versions"] == first["plan_versions"]
    assert out["turn_card"] is None


def test_confirm_resumed_with_a_non_dict_is_declined(env, session, veg):
    _, crab, first = _crab_setup(env, session, veg)
    say(env, "add the crab anyway", [confirm(add=[crab.id]), AIMessage("Left it out.")])
    out = resume(env, "yes")
    assert result(out, "change_plan") == {"status": "declined"}
    assert out["current_plan"] == first["current_plan"]
    assert out["plan_versions"] == first["plan_versions"]
    assert out["turn_card"] is None


def test_confirm_resumed_with_no_conflicts_asks_again(env, session, veg):
    _, crab, first = _crab_setup(env, session, veg)
    say(env, "add the crab anyway", [confirm(add=[crab.id]), AIMessage("Not yet.")])
    out = resume(env, {"confirm": []})
    payload = result(out, "change_plan")
    assert payload["status"] == "needs_confirmation"
    assert [c["recipe_id"] for c in payload["conflicts"]] == [crab.id]
    assert out["current_plan"] == first["current_plan"]
    assert out["plan_versions"] == first["plan_versions"]
    assert out["turn_card"] is None


def test_rule_and_unknown_allergen_both_listed(env, session, veg):
    me = self_diner(session)
    rule(session, me.id, "allergy", allergen="crustaceans")
    friend = Diner(display_name="小王", is_self=False)
    session.add(friend)
    session.flush()
    rule(session, friend.id, "dietary restriction", ingredient="猪肉")
    odd = make_recipe(session, "神秘炖肉", "meat dish", [L("猪肉"), L("某种酱", linked=False)])
    first = planned(env, veg)
    # The meal now has the friend too.
    constraints = {**first["constraints"], "diner_ids": [me.id, friend.id]}
    env.graph.update_state(env.config, {"constraints": constraints})
    out = say(
        env,
        "add the mystery stew",
        [
            change(add=[odd.id], quote="mystery stew"),
            confirm(add=[odd.id], quote="mystery stew"),
            AIMessage("Added."),
        ],
    )
    # The model sees labels only.
    asked_model = json.loads(tool_results(out, "change_plan")[0].content)
    assert asked_model["status"] == "needs_confirmation"
    assert {c["diner"] for c in asked_model["conflicts"]} == {"Diner 2", "all diners"}
    assert "小王" not in json.dumps(asked_model, ensure_ascii=False)
    # The user sees names.
    (asked,) = out["__interrupt__"]
    conflicts = asked.value["conflicts"]
    by_kind = {c["kind"]: c for c in conflicts}
    assert set(by_kind) == {"ingredient", "unknown_allergens"}
    assert by_kind["ingredient"]["diner_name"] == "小王"
    assert by_kind["unknown_allergens"]["lines"] == ["某种酱"]
    out = accept(env, out)
    overrides = out["current_plan"]["edit"]["overrides"]
    pork = by_zh(session, "猪肉").id
    assert sorted(
        (o["diner_key"], o["ingredient_id"], o["unknown_allergens"]) for o in overrides
    ) == sorted([(f"diner:{friend.id}", pork, False), ("*", None, True)])
    assert all(o["recipe_id"] == odd.id for o in overrides)
    assert odd.id in ids(out["current_plan"])


def test_locked_dish_needs_quote(env, session, veg, meat):
    planned(env, veg)
    out = say(env, "add the stew", [change(add=[meat.id]), AIMessage("Added.")])
    # The cabbage was added by hand.
    env.graph.update_state(
        env.config, {"current_plan": {**out["current_plan"], "locked": [veg.id]}}
    )
    message = "please drop the cabbage"
    out = say(env, message, [change(remove=[veg.id]), AIMessage("It is locked.")])
    payload = result(out, "change_plan")
    assert payload["refused"] == [
        {"id": veg.id, "title": "清炒白菜", "reason": "locked_without_quote"}
    ]
    assert ids(out["current_plan"]) == [veg.id, meat.id]
    out = say(
        env,
        message,
        [change(remove=[veg.id], quote="drop the cabbage"), AIMessage("Dropped.")],
    )
    assert result(out, "change_plan")["status"] == "changed"
    assert ids(out["current_plan"]) == [meat.id]


def test_not_in_library_refused(env, veg):
    first = planned(env, veg)
    out = say(env, "add dish 99999", [change(add=[99999]), AIMessage("No such dish.")])
    payload = result(out, "change_plan")
    assert payload["refused"] == [{"id": 99999, "title": None, "reason": "not_in_library"}]
    assert out["current_plan"] == first["current_plan"]


def test_no_plan(env):
    out = say(env, "add dish 1", [change(add=[1]), AIMessage("No plan yet.")])
    assert result(out, "change_plan") == {"status": "no_plan"}
    out = say(env, "add it anyway", [confirm(add=[1]), AIMessage("No plan yet.")])
    assert "__interrupt__" not in out
    assert result(out, "change_plan") == {"status": "no_plan"}


def test_confirm_conflicts_no_longer_a_tool():
    assert "confirm_conflicts" not in {t.name for t in ALL_TOOLS}


def test_no_plan_payloads(env, beef):
    # Each tool that needs a plan, called with none, returns today's payload.
    model_calls = {
        "change_plan": {"add": [1]},
        "change_conditions": {"avoid_add": ["牛肉"]},
        "change_counts": {"changes": [{"op": "add", "category": "meat_dishes"}]},
        "change_diners": {"people": {"headcount": 2}},
    }
    for name, args in model_calls.items():
        out = say(env, "change it", [calls(call(name, args)), AIMessage("No plan yet.")])
        assert result(out, name) == {"status": "no_plan"}, name
        assert not out.get("current_plan"), name
    # apply_button: a kept card over a plan with no dish.
    plan_state(env, [beef])
    changed = say(env, "no beef tonight", [conditions_call(avoid_add=["牛肉"]), AIMessage("Ok.")])
    assert changed["current_plan"]["recipes"] == [] and changed["current_plan"]["plan_kept"]
    out = say(env, ACTION_MESSAGES["en"]["fewer_dishes"], [AIMessage("Nothing to change.")])
    assert result(out, "apply_button") == {"status": "no_plan", "button": "fewer_dishes"}


def test_confirm_resume_writes_once(env, session, veg):
    _, crab, first = _crab_setup(env, session, veg)
    paused = say(env, "add the crab anyway", [confirm(add=[crab.id]), AIMessage("Added.")])
    out = accept(env, paused)
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1
    assert len(tool_results(out, "change_plan")) == 1


def test_confirm_grants_only_the_conflicts_the_user_saw(env, session, veg):
    me, crab, first = _crab_setup(env, session, veg)
    paused = say(env, "add the crab anyway", [confirm(add=[crab.id]), AIMessage("Not yet.")])
    # Another tab adds a rule the crab breaks before the user answers.
    rule(session, me.id, "dietary restriction", ingredient="海米")
    out = accept(env, paused)
    payload = result(out, "change_plan")
    assert payload["status"] == "needs_confirmation"
    assert {c["kind"] for c in payload["conflicts"]} == {"allergen", "ingredient"}
    assert out["current_plan"] == first["current_plan"]
    assert out["plan_versions"] == first["plan_versions"]


def test_confirm_one_of_two_blocked_dishes_adds_nothing(env, session, veg):
    # Room for both dishes in the target.
    me, crab, first = _crab_setup(env, session, veg, dishes=3)
    shrimp = make_recipe(session, "白灼虾", "meat dish", [L("海米")])
    paused = say(
        env, "add both", [confirm(add=[crab.id, shrimp.id]), AIMessage("Not yet.")]
    )
    (asked,) = paused["__interrupt__"]
    assert {c["recipe_id"] for c in asked.value["conflicts"]} == {crab.id, shrimp.id}
    crab_only = [c for c in asked.value["conflicts"] if c["recipe_id"] == crab.id]
    out = resume(env, {"confirm": crab_only})
    assert result(out, "change_plan")["status"] == "needs_confirmation"
    assert out["current_plan"] == first["current_plan"]
    assert out["plan_versions"] == first["plan_versions"]


def test_blocked_replacement_needs_confirmation(env, session, veg):
    _, crab, first = _crab_setup(env, session, veg)
    out = say(
        env,
        "swap the cabbage for the crab",
        [change(replace=[{"out": veg.id, "in": crab.id}]), AIMessage("It needs your OK.")],
    )
    payload = result(out, "change_plan")
    assert payload["status"] == "needs_confirmation"
    assert [c["recipe_id"] for c in payload["conflicts"]] == [crab.id]
    assert out["current_plan"] == first["current_plan"]
    assert out["plan_versions"] == first["plan_versions"]


def test_open_conflict_from_before_does_not_undo_a_change(env, session, veg, meat):
    planned(env, veg)
    say(env, "add the stew", [change(add=[meat.id]), AIMessage("Added.")])
    # A rule added after the plan was made: the cabbage now has an open conflict.
    rule(session, self_diner(session).id, "dietary restriction", ingredient="小白菜")
    out = say(env, "drop the stew", [change(remove=[meat.id]), AIMessage("Dropped.")])
    assert final(out).content == "Dropped."
    assert ids(out["current_plan"]) == [veg.id]
    assert result(out, "change_plan")["status"] == "changed"


def test_check_guarantees_counts_only_new_conflicts(env, session, veg, meat):
    planned(env, veg)
    out = say(env, "add the stew", [change(add=[meat.id]), AIMessage("Added.")])
    values = dict(out)
    rule(session, self_diner(session).id, "dietary restriction", ingredient="小白菜")
    plan = values["current_plan"]
    # The cabbage was already in the plan when the turn began: not the turn's doing.
    assert turn.check_guarantees(session, values, {"current_plan": plan}) == []
    # A plan without the cabbage at the turn's start: the conflict is new.
    without = {**plan, "recipes": [r for r in plan["recipes"] if r["id"] != veg.id]}
    assert turn.check_guarantees(session, values, {"current_plan": without}) == [
        "unconfirmed_rule"
    ]
    assert turn.check_guarantees(session, values) == ["unconfirmed_rule"]


def _snapshot(out: dict) -> dict:
    return {key: out[key] for key in turn.TURN_SNAPSHOT_KEYS if key in out}


def _with_friend(session, out: dict, kind: str, **fields) -> dict:
    """The thread's values with a second diner, who has one rule, added to the meal."""
    friend = Diner(display_name="阿明", is_self=False)
    session.add(friend)
    session.flush()
    rule(session, friend.id, kind, **fields)
    diner_ids = [*out["constraints"]["diner_ids"], friend.id]
    return {**out, "constraints": {**out["constraints"], "diner_ids": diner_ids}}


def _crab_confirmed(env, session, veg, dishes: int = 2):
    _, crab, _ = _crab_setup(env, session, veg, dishes)
    out = accept(env, say(env, "add the crab anyway", [confirm(add=[crab.id]), AIMessage("Ok.")]))
    assert crab.id in ids(out["current_plan"])
    return crab, out


def test_kept_dish_breaking_a_new_rule_passes(env, session, veg):
    crab, out = _crab_confirmed(env, session, veg)
    before = _snapshot(out)
    # The turn adds a diner allergic to crustaceans: the kept crab is locked, so it stays.
    after = _with_friend(session, out, "allergy", allergen="crustaceans")
    assert turn.check_guarantees(session, after, before) == []
    # Without the snapshot the same plan is judged whole.
    assert turn.check_guarantees(session, after) == ["unconfirmed_rule"]


def test_guarantee_counts_conflict_with_new_rule(env, session, veg):
    out = planned(env, veg)
    values = dict(out)
    rule(session, self_diner(session).id, "dietary restriction", ingredient="小白菜")
    before = _snapshot(out)
    # The cabbage was on the plan before the turn, unlocked: exempt under rule (a) ...
    assert turn.check_guarantees(session, values, before) == []
    # ... unless the turn wrote the rule it breaks.
    new_rules = {(None, by_zh(session, "小白菜").id, None)}
    assert turn.check_guarantees(session, values, before, new_rules=new_rules) == [
        "unconfirmed_rule"
    ]


def test_guarantee_counts_allergen_conflict_with_new_rule(env, session, veg):
    _, crab, first = _crab_setup(env, session, veg)
    # The crab entered unlocked, without an override (a rule check that missed it).
    plan = first["current_plan"]
    entry = {"id": crab.id, "title": "葱姜炒河蟹", "dish_type": "meat dish"}
    with_crab = {**plan, "recipes": [*plan["recipes"], entry]}
    values = {**first, "current_plan": with_crab}
    before = {"current_plan": with_crab}
    # The crab's conflicts were open before the turn: exempt under rule (a) ...
    assert turn.check_guarantees(session, values, before) == []
    # ... unless the turn wrote the allergy it breaks.
    new_rules = {("crustaceans", None, None)}
    assert turn.check_guarantees(session, values, before, new_rules=new_rules) == [
        "unconfirmed_rule"
    ]


def test_kept_locked_dish_passes_with_new_rule(env, session, veg):
    crab, out = _crab_confirmed(env, session, veg)
    after = _with_friend(session, out, "allergy", allergen="crustaceans")
    # Rule (b) is unchanged: a locked dish the turn kept stays exempt.
    new_rules = {("crustaceans", None, None)}
    assert turn.check_guarantees(session, after, _snapshot(out), new_rules=new_rules) == []


def test_unlocked_kept_dish_with_new_conflict_fails(env, session, veg):
    out = planned(env, veg)
    after = _with_friend(session, out, "dietary restriction", ingredient="小白菜")
    assert turn.check_guarantees(session, after, _snapshot(out)) == ["unconfirmed_rule"]


def test_replaced_plan_dropping_an_override_fails(env, session, veg):
    crab, out = _crab_confirmed(env, session, veg)
    # A plan as make_plan writes it: the same dish again, no edit and no overrides.
    fresh = {k: v for k, v in out["current_plan"].items() if k != "edit"}
    fresh["locked"] = []
    after = {**out, "current_plan": fresh}
    assert turn.check_guarantees(session, after, _snapshot(out)) == ["unconfirmed_rule"]


def test_readded_dish_without_override_fails(env, session, veg):
    crab, out = _crab_confirmed(env, session, veg)
    plan = out["current_plan"]
    stripped = {**plan, "edit": {**plan["edit"], "overrides": []}, "locked": []}
    after = {**out, "current_plan": stripped}
    assert turn.check_guarantees(session, after, _snapshot(out)) == ["unconfirmed_rule"]


def test_no_plan_before_counts_every_dish(env, session, veg):
    _, crab, first = _crab_setup(env, session, veg)
    before = {"current_plan": None}
    after = _with_friend(session, first, "dietary restriction", ingredient="小白菜")
    assert turn.check_guarantees(session, after, before) == ["unconfirmed_rule"]


def test_added_dish_breaking_a_rule_fails(env, session, veg):
    _, crab, first = _crab_setup(env, session, veg)
    before = first["current_plan"]
    entry = {"id": crab.id, "title": "葱姜炒河蟹", "dish_type": "meat dish"}
    after = {**before, "recipes": [*before["recipes"], entry]}
    values = {**first, "current_plan": after}
    assert turn.check_guarantees(session, values, {"current_plan": before}) == [
        "unconfirmed_rule"
    ]


def test_added_dish_with_override_passes(env, session, veg):
    _, crab, first = _crab_setup(env, session, veg)
    out = accept(env, say(env, "add the crab anyway", [confirm(add=[crab.id]), AIMessage("Ok.")]))
    assert crab.id in ids(out["current_plan"])
    before = first["current_plan"]
    assert turn.check_guarantees(session, dict(out), {"current_plan": before}) == []


def test_labels_are_the_same_in_context_and_tools(env, session, veg):
    me = self_diner(session)
    first_friend = Diner(display_name="阿明", is_self=False)
    second_friend = Diner(display_name="小红", is_self=False)
    session.add_all([first_friend, second_friend])
    session.flush()
    rule(session, second_friend.id, "dietary restriction", ingredient="猪肉")
    stock(session, "猪肉", level="plenty")
    stew = make_recipe(session, "红烧肉", "meat dish", [L("猪肉")])
    first = planned(env, veg)
    constraints = {
        **first["constraints"],
        "diner_ids": [me.id, first_friend.id, second_friend.id],
    }
    settled = SettledDiners(
        diner_ids=constraints["diner_ids"],
        meal_rules=[],
        guest_names={},
        others=0,
        others_answer=None,
        headcount=3,
    )
    update = {"constraints": constraints, "settled_diners": settled.to_state()}
    env.graph.update_state(env.config, update)
    env.model.sent.clear()
    out = say(env, "add the pork", [change(add=[stew.id]), AIMessage("It needs your OK.")])
    label = out["diner_labels"]["labels"][f"diner:{second_friend.id}"]
    assert label == "Diner 3"
    assert out["diner_labels"]["labels"][f"diner:{first_friend.id}"] == "Diner 2"
    (conflict,) = result(out, "change_plan")["conflicts"]
    assert conflict["diner"] == label
    block = env.model.sent[0][1].content
    assert f"- {label}: dietary restriction" in block


def test_change_plan_card_has_request_and_actions(env, session, veg):
    planned(env, veg)
    # Not in stock: the user names it, and in fridge-only mode it leaves a stock warning.
    stew = make_recipe(session, "红烧牛肉", "meat dish", [L("牛肉", "main")])
    add = change(add=[stew.id], quote="beef stew")
    out = say(env, "add the beef stew", [add, AIMessage("Added.")])
    assert result(out, "change_plan")["status"] == "changed"
    card = out["current_plan"]
    assert card["spec"]["mode"] == "fridge_only"
    assert card["request"] == out["plan_request"]
    assert card["plan_kept"] is True
    assert "switch_to_shopping" in card["next_actions"]
    assert out["reply_plans"][final(out).id] == card


def test_change_card_actions_leave_out_conflicts(env, session, veg, meat):
    # A confirmed conflict: the crab is in stock, so only its rule could offer a button.
    # A target of three dishes: room for the crab and then the stew.
    crab, out = _crab_confirmed(env, session, veg, dishes=3)
    card = out["current_plan"]
    assert card["plan_kept"] is True and card["spec"]["mode"] == "fridge_only"
    # Only the missing dish's count rule (H4) offers buttons; no shopping switch.
    assert card["next_actions"] == ["fewer_dishes", "import_recipes"]
    # An open conflict of a dish kept from before (H2) offers no button either.
    rule(session, self_diner(session).id, "dietary restriction", ingredient="小白菜")
    out = say(env, "add the stew", [change(add=[meat.id]), AIMessage("Added.")])
    assert result(out, "change_plan")["status"] == "changed"
    assert out["current_plan"]["edit"]["conflicts"]
    assert "switch_to_shopping" not in out["current_plan"]["next_actions"]
    assert "fewer_dishes" not in out["current_plan"]["next_actions"]


# The meal target (dish counts design, decisions 6, 10, 11 and 12): the agent's own change
# stays within it; a removal the user asked for counts as one dish fewer.


def target_of(out: dict) -> dict:
    return out["meal_target"]


def test_add_past_the_target_is_refused(env, beef, meat, veg, greens):
    first = plan_state(env, [beef, meat, veg])
    out = say(env, "add the garlic cabbage", [change(add=[greens.id]), AIMessage("Ask first.")])
    payload = result(out, "change_plan")
    assert payload["status"] == "unchanged"
    assert payload["refused"] == [
        {"id": greens.id, "title": "蒜蓉白菜", "reason": "past_target", "category": "dishes"}
    ]
    assert payload["target"] == {"dishes": 3}
    assert payload["count_surplus"] == {}
    assert out["current_plan"] == first["current_plan"]
    assert out["plan_versions"] == first["plan_versions"]


def test_fill_a_gap_is_allowed(env, beef, meat, veg, greens):
    plan_state(env, [beef, meat, veg])
    out = say(env, "drop the beef", [change(remove=[beef.id]), AIMessage("Dropped.")])
    assert result(out, "change_plan")["count_gaps"] == {"dishes": 1}
    out = say(env, "fill it", [change(add=[greens.id]), AIMessage("Filled.")])
    payload = result(out, "change_plan")
    assert payload["status"] == "changed" and payload["refused"] == []
    assert ids(out["current_plan"]) == [meat.id, veg.id, greens.id]
    assert payload["count_gaps"] == {} and payload["count_surplus"] == {}
    # A removal and an add in one change keep the total: also within the target.
    out = say(
        env,
        "swap the stew for the beef",
        [change(remove=[meat.id], add=[beef.id]), AIMessage("Done.")],
    )
    assert result(out, "change_plan")["refused"] == []
    assert ids(out["current_plan"]) == [veg.id, greens.id, beef.id]


def test_swap_across_a_stated_split_is_refused(env, beef, meat, veg, greens):
    first = plan_state(env, [beef, meat, veg], meat_dishes=2, vegetable_dishes=1)
    out = say(
        env,
        "something lighter instead of the stew",
        [change(replace=[{"out": meat.id, "in": greens.id}]), AIMessage("Ask first.")],
    )
    payload = result(out, "change_plan")
    assert payload["status"] == "unchanged"
    assert payload["refused"] == [
        {"id": greens.id, "title": "蒜蓉白菜", "reason": "breaks_split", "category": "vegetable_dishes"}
    ]
    assert out["current_plan"] == first["current_plan"]


def test_swap_across_a_default_split_is_allowed(env, veg, meat):
    # No count stated: the target comes from the defaults (one dish for one), sides free.
    args = {"brief": "Dinner for one, as the user asked.", "request": {}}
    replies = [make_plan_call(args), final_proposal([veg.id]), AIMessage("Here.")]
    first = say(env, "dinner", replies)
    assert first["meal_target"]["from_defaults"] is True
    out = say(
        env,
        "meat instead",
        [change(replace=[{"out": veg.id, "in": meat.id}]), AIMessage("Swapped.")],
    )
    payload = result(out, "change_plan")
    assert payload["status"] == "changed" and payload["refused"] == []
    assert ids(out["current_plan"]) == [meat.id]
    assert payload["target_from_defaults"] is True


def test_user_removal_lowers_the_target(env, beef, meat, veg):
    plan_state(env, [beef, meat, veg])
    out = say(
        env,
        "去掉牛肉",
        [change(remove=[beef.id], user_removes=[beef.id]), AIMessage("Dropped.")],
        locale="zh",
    )
    payload = result(out, "change_plan")
    assert ids(out["current_plan"]) == [meat.id, veg.id]
    # One dish fewer; the free side the dish came from is bound by the removal (`HandRemove`).
    assert payload["target"] == {"dishes": 2, "meat_dishes": 1, "meat_bound": "at_most"}
    assert payload["count_gaps"] == {}
    assert target_of(out)["dishes"] == 2 and target_of(out)["from_defaults"] is False
    assert out["current_plan"]["meal_target"] == target_of(out)
    assert out["current_plan"]["spec"]["dishes"] == 2
    # The state's spec and request follow the new target, as the card's do.
    assert out["spec"] == out["current_plan"]["spec"]
    assert out["plan_request"] == out["current_plan"]["request"]
    assert out["plan_request"]["dishes"] == 2


def test_user_removal_alone_also_removes(env, beef, meat, veg):
    # An id in user_removes but not in remove is removed too.
    plan_state(env, [beef, meat, veg])
    out = say(env, "去掉牛肉", [change(user_removes=[beef.id]), AIMessage("Dropped.")])
    assert ids(out["current_plan"]) == [meat.id, veg.id]
    assert target_of(out)["dishes"] == 2


def test_agent_removal_leaves_a_gap(env, beef, meat, veg):
    plan_state(env, [beef, meat, veg])
    out = say(env, "the beef is off", [change(remove=[beef.id]), AIMessage("Dropped.")])
    payload = result(out, "change_plan")
    assert ids(out["current_plan"]) == [meat.id, veg.id]
    assert payload["target"] == {"dishes": 3}
    assert payload["count_gaps"] == {"dishes": 1}
    assert target_of(out)["dishes"] == 3


def test_user_removal_of_a_surplus_keeps_the_target(env, beef, meat, veg):
    plan_state(env, [beef, meat, veg])
    counts = calls(call("change_counts", {"changes": [{"op": "set", "dishes": 2}]}))
    out = say(env, "only two dishes", [counts, AIMessage("Which one goes?")])
    assert target_of(out)["dishes"] == 2
    out = say(
        env,
        "去掉牛肉",
        [change(remove=[beef.id], user_removes=[beef.id]), AIMessage("Dropped.")],
    )
    payload = result(out, "change_plan")
    # Decision 11: the removal takes the surplus first; the target stays.
    assert target_of(out)["dishes"] == 2
    assert payload["count_gaps"] == {} and payload["count_surplus"] == {}


def test_change_plan_reports_counts(env, beef, meat, veg, greens):
    plan_state(env, [beef, meat, veg], meat_dishes=2, vegetable_dishes=1)
    out = say(
        env,
        "beef for the stew",
        [change(replace=[{"out": meat.id, "in": beef.id}]), AIMessage("Hm.")],
    )
    # Refused (already in the plan): nothing changed, and the counts are still shown.
    payload = result(out, "change_plan")
    assert payload["status"] == "unchanged"
    assert payload["target"] == {
        "dishes": 3,
        "meat_dishes": 2,
        "meat_bound": "exact",
        "vegetable_dishes": 1,
        "vegetable_bound": "exact",
    }
    out = say(env, "drop the cabbage", [change(remove=[veg.id]), AIMessage("Dropped.")])
    payload = result(out, "change_plan")
    assert payload["status"] == "changed"
    assert payload["target_from_defaults"] is False
    assert payload["present"] == {"dishes": 2, "meat_dishes": 2}
    assert payload["count_gaps"] == {"dishes": 1, "vegetable_dishes": 1}
    assert payload["count_surplus"] == {}


def test_removing_a_replacements_new_dish_is_refused(env, beef, meat, veg, greens):
    plan_state(env, [beef, meat, veg], meat_dishes=2, vegetable_dishes=1)
    args = {
        "replace": [{"out": meat.id, "in": greens.id}],
        "remove": [greens.id, beef.id],
    }
    out = say(env, "drop the beef", [change(**args), AIMessage("Ok.")])
    payload = result(out, "change_plan")
    # The new dish of a replacement was never on the plan: its removal is refused, and the
    # replacement itself breaks the stated split. The beef's removal stands.
    assert payload["refused"] == [
        {"id": greens.id, "title": "蒜蓉白菜", "reason": "not_in_plan"},
        {
            "id": greens.id,
            "title": "蒜蓉白菜",
            "reason": "breaks_split",
            "category": "vegetable_dishes",
        },
    ]
    assert ids(out["current_plan"]) == [meat.id, veg.id]
    assert payload["count_gaps"] == {"dishes": 1, "meat_dishes": 1}


def test_user_removal_of_a_replaced_dish_is_shown_refused(env, beef, meat, veg, greens):
    plan_state(env, [beef, meat, veg])
    args = {"replace": [{"out": veg.id, "in": greens.id}], "user_removes": [veg.id]}
    out = say(env, "去掉白菜", [change(**args), AIMessage("Ok.")])
    payload = result(out, "change_plan")
    assert payload["refused"] == [{"id": veg.id, "title": "清炒白菜", "reason": "not_in_plan"}]
    assert ids(out["current_plan"]) == [beef.id, meat.id, greens.id]
    assert target_of(out)["dishes"] == 3


def test_a_change_may_keep_an_existing_surplus(env, beef, meat, veg, greens):
    plan_state(env, [beef, meat, veg])
    counts = calls(call("change_counts", {"changes": [{"op": "set", "dishes": 2}]}))
    out = say(env, "only two dishes", [counts, AIMessage("Which one goes?")])
    assert result(out, "change_counts")["count_surplus"] == {"dishes": 1}
    out = say(
        env,
        "the garlic cabbage instead of the beef",
        [change(remove=[beef.id], add=[greens.id]), AIMessage("Done.")],
    )
    payload = result(out, "change_plan")
    assert payload["refused"] == []
    assert ids(out["current_plan"]) == [meat.id, veg.id, greens.id]
    assert payload["count_surplus"] == {"dishes": 1}


def test_replacement_into_a_category_not_asked_for_is_refused(env, session, beef, meat, veg):
    soup = make_recipe(session, "白菜汤", "soup", [L("小白菜")])
    first = plan_state(env, [beef, meat, veg])
    out = say(
        env,
        "a soup instead of the stew",
        [change(replace=[{"out": meat.id, "in": soup.id}]), AIMessage("Ask first.")],
    )
    payload = result(out, "change_plan")
    assert payload["status"] == "unchanged"
    assert payload["refused"] == [
        {"id": soup.id, "title": "白菜汤", "reason": "past_target", "category": "soups"}
    ]
    assert out["current_plan"] == first["current_plan"]


def test_add_after_a_user_removal_is_refused(env, beef, meat, veg, greens):
    plan_state(env, [beef, meat, veg])
    args = {"user_removes": [beef.id], "add": [greens.id]}
    out = say(env, "去掉牛肉", [change(**args), AIMessage("Dropped.")])
    payload = result(out, "change_plan")
    # The user's removal lowered the target: an add in the same call is past it.
    assert payload["refused"] == [
        {"id": greens.id, "title": "蒜蓉白菜", "reason": "past_target", "category": "dishes"}
    ]
    assert ids(out["current_plan"]) == [meat.id, veg.id]
    assert target_of(out)["dishes"] == 2


def test_user_removal_of_the_last_dish_keeps_the_target(env, veg):
    planned(env, veg, dishes=1)
    out = say(env, "去掉白菜", [change(user_removes=[veg.id]), AIMessage("Dropped.")])
    payload = result(out, "change_plan")
    assert payload["status"] == "changed"
    assert ids(out["current_plan"]) == []
    # A meal is never below one dish: the target stays and the card shows a gap.
    assert target_of(out)["dishes"] == 1
    assert payload["count_gaps"] == {"dishes": 1}


def test_a_refused_hand_removal_keeps_the_target(env, beef, meat, veg, monkeypatch):
    # The `CountProblem` path: the dish still goes, the target stays and the card shows a gap.
    from minemydinner.agent.main import changes
    from minemydinner.agent.main.counts import CountProblem

    def refuse(*_):
        raise CountProblem("empty_meal")

    plan_state(env, [beef, meat, veg])
    monkeypatch.setattr(changes, "apply_count_change", refuse)
    out = say(env, "去掉牛肉", [change(user_removes=[beef.id]), AIMessage("Dropped.")])
    payload = result(out, "change_plan")
    assert ids(out["current_plan"]) == [meat.id, veg.id]
    assert target_of(out)["dishes"] == 3
    assert payload["count_gaps"] == {"dishes": 1}


# Dishes the agent chose itself keep the meal's fridge-only mode (stated or default) and a
# stated time limit; a dish the user named goes through with the user's words (decoupling
# design, Scope 1).


@pytest.fixture
def wings(session, seeded):  # noqa: F811
    """A meat dish whose main ingredient is not in stock."""
    return make_recipe(session, "可乐鸡翅", "meat dish", [L("鸡翅", "main")])


def not_in_stock(dish) -> dict:
    return {"id": dish.id, "title": "可乐鸡翅", "reason": "not_in_stock", "missing": ["鸡翅"]}


def slow_dish(session):
    return make_recipe(
        session, "红烧白菜", "vegetable dish", [L("小白菜")], time_min=60, time_source="stated"
    )


def test_replace_refused_not_in_stock_on_default_fridge(env, veg, wings):
    first = plan_state(env, [veg])
    assert first["current_plan"]["spec"]["mode"] == "fridge_only"
    assert "mode" in first["current_plan"]["defaults_used"]
    out = say(
        env,
        "something with meat instead",
        [change(replace=[{"out": veg.id, "in": wings.id}]), AIMessage("Not in stock.")],
    )
    payload = result(out, "change_plan")
    assert payload["status"] == "unchanged"
    assert payload["refused"] == [not_in_stock(wings)]
    assert out["current_plan"] == first["current_plan"]
    assert out["plan_versions"] == first["plan_versions"]


def test_add_refused_over_time_limit(env, session, veg):
    slow = slow_dish(session)
    plan_state(env, [veg], time_limit_min=30)
    counts = calls(call("change_counts", {"changes": [{"op": "set", "dishes": 2}]}))
    first = say(env, "make it two dishes", [counts, AIMessage("Which one?")])
    out = say(env, "one more", [change(add=[slow.id]), AIMessage("Too slow.")])
    payload = result(out, "change_plan")
    assert payload["status"] == "unchanged"
    assert payload["refused"] == [
        {
            "id": slow.id,
            "title": "红烧白菜",
            "reason": "over_time_limit",
            "time_min": 60,
            "limit_min": 30,
        }
    ]
    assert out["current_plan"] == first["current_plan"]


def test_named_dish_with_quote_passes_and_warns(env, veg, wings):
    plan_state(env, [veg])
    out = say(
        env,
        "换成可乐鸡翅吧",
        [
            change(replace=[{"out": veg.id, "in": wings.id}], quote="可乐鸡翅"),
            AIMessage("Swapped."),
        ],
        locale="zh",
    )
    payload = result(out, "change_plan")
    assert payload["status"] == "changed" and payload["refused"] == []
    assert ids(out["current_plan"]) == [wings.id]
    assert payload["problems"] == ["可乐鸡翅：缺少 1 种食材（鸡翅）"]


def test_named_dish_over_the_time_limit_passes_and_warns(env, session, veg):
    slow = slow_dish(session)
    plan_state(env, [veg], time_limit_min=30)
    out = say(
        env,
        "换成红烧白菜吧",
        [
            change(replace=[{"out": veg.id, "in": slow.id}], quote="红烧白菜"),
            AIMessage("Swapped."),
        ],
        locale="zh",
    )
    payload = result(out, "change_plan")
    assert payload["status"] == "changed" and payload["refused"] == []
    assert ids(out["current_plan"]) == [slow.id]
    assert payload["problems"] == ["红烧白菜：需要 60 分钟，超过 30 分钟的限制"]


def test_quote_from_earlier_message_does_not_pass_stock(env, veg, wings):
    plan_state(env, [veg])
    say(env, "I like 可乐鸡翅", [AIMessage("Noted.")])
    out = say(
        env,
        "change the dish",
        [
            change(replace=[{"out": veg.id, "in": wings.id}], quote="可乐鸡翅"),
            AIMessage("Not in stock."),
        ],
    )
    assert result(out, "change_plan")["refused"] == [not_in_stock(wings)]
    assert ids(out["current_plan"]) == [veg.id]


def test_named_blocked_unstocked_dish_quote_holds_through_confirm(env, session, veg):
    rule(session, self_diner(session).id, "allergy", allergen="crustaceans")
    crab = make_recipe(session, "葱姜炒河蟹", "meat dish", [L("海米", "main")])
    first = plan_state(env, [veg])
    assert first["current_plan"]["spec"]["mode"] == "fridge_only"
    swap = confirm(replace=[{"out": veg.id, "in": crab.id}], quote="葱姜炒河蟹")
    paused = say(env, "换成葱姜炒河蟹吧", [swap, AIMessage("Swapped.")], locale="zh")
    (asked,) = paused["__interrupt__"]
    assert {c["recipe_id"] for c in asked.value["conflicts"]} == {crab.id}
    # The resumed run reads the same user text, so the quote still lets the dish through.
    out = accept(env, paused)
    payload = result(out, "change_plan")
    assert payload["status"] == "changed" and payload["refused"] == []
    assert ids(out["current_plan"]) == [crab.id]


def test_shopping_mode_does_not_refuse_missing_stock(env, veg, wings):
    first = plan_state(env, [veg], mode="shopping")
    assert first["current_plan"]["spec"]["mode"] == "shopping"
    out = say(
        env,
        "meat instead",
        [change(replace=[{"out": veg.id, "in": wings.id}]), AIMessage("Swapped.")],
    )
    payload = result(out, "change_plan")
    assert payload["status"] == "changed" and payload["refused"] == []
    assert ids(out["current_plan"]) == [wings.id]


def test_every_refusal_names_the_dish(env, beef, meat, veg, greens):
    plan_state(env, [beef, meat])
    # The cabbage is in the library but not on the plan; 99999 is in neither.
    args = {"remove": [veg.id, 99999], "add": [meat.id, greens.id]}
    out = say(env, "change it", [change(**args), AIMessage("Ok.")])
    assert result(out, "change_plan")["refused"] == [
        {"id": veg.id, "title": "清炒白菜", "reason": "not_in_plan"},
        {"id": 99999, "title": None, "reason": "not_in_plan"},
        {"id": meat.id, "title": "土豆炖肉", "reason": "already_in_plan"},
        {"id": greens.id, "title": "蒜蓉白菜", "reason": "past_target", "category": "dishes"},
    ]


def test_named_readd_not_blocked(env, beef, meat, veg):
    plan_state(env, [beef, meat, veg])
    out = say(env, "去掉牛肉", [change(user_removes=[beef.id]), AIMessage("Dropped.")])
    assert refill_marks(out) == {beef.id: "by_user"}
    counts = calls(call("change_counts", {"changes": [{"op": "set", "dishes": 3}]}))
    say(env, "还是三个菜吧", [counts, AIMessage("Which one?")])
    out = say(env, "把牛肉加回来", [change(add=[beef.id]), AIMessage("Added back.")])
    payload = result(out, "change_plan")
    assert payload["status"] == "changed" and payload["refused"] == []
    assert beef.id in ids(out["current_plan"])


def test_change_log_marks_user_removals(env, beef, meat, veg):
    plan_state(env, [beef, meat, veg])
    out = say(env, "去掉牛肉", [change(user_removes=[beef.id]), AIMessage("Dropped.")])
    assert [(e["action"], e["recipe_id"], e["by"]) for e in out["current_plan"]["edit"]["log"]] == [
        ("remove", beef.id, "user")
    ]
    out = say(env, "the stew is off", [change(remove=[meat.id]), AIMessage("Dropped.")])
    assert [(e["action"], e["recipe_id"], e["by"]) for e in out["current_plan"]["edit"]["log"]] == [
        ("remove", meat.id, "agent")
    ]
    env.graph.update_state(
        env.config, {"current_plan": {**out["current_plan"], "locked": [veg.id]}}
    )
    message = "please drop the cabbage"
    out = say(
        env,
        message,
        [change(remove=[veg.id], quote="drop the cabbage"), AIMessage("Dropped.")],
    )
    assert [(e["action"], e["recipe_id"], e["by"]) for e in out["current_plan"]["edit"]["log"]] == [
        ("remove", veg.id, "user")
    ]
