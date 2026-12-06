"""The main agent's change tools: `change_plan` edits the current plan by ids, and
`confirm_conflicts` asks the user before a blocked dish enters the plan (guarantee 1)."""

import json

from langchain_core.messages import AIMessage

from minemydinner.models import Diner
from tests.agentfakes import final_proposal
from tests.planningfakes import L, make_recipe, rule, self_diner, stock
from tests.recipefakes import by_zh, seeded  # noqa: F401
from minemydinner.agent.diners import SettledDiners
from minemydinner.agent.main import turn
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


def planned(env, dish) -> dict:
    """A one-dish plan for the user, made through `make_plan`."""
    replies = [make_plan_call(), final_proposal([dish.id]), AIMessage("Here.")]
    return say(env, "one dish for me", replies)


def change(**args) -> AIMessage:
    return calls(call("change_plan", args))


def confirm(**args) -> AIMessage:
    return calls(call("confirm_conflicts", args))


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


def test_blocked_add_needs_confirmation_and_changes_nothing(env, session, veg):
    me = self_diner(session)
    rule(session, me.id, "allergy", allergen="crustaceans")
    crab = make_recipe(session, "葱姜炒河蟹", "meat dish", [L("海米")])
    first = planned(env, veg)
    out = say(env, "add the crab", [change(add=[crab.id]), AIMessage("It needs your OK.")])
    payload = result(out, "change_plan")
    assert payload["status"] == "needs_confirmation"
    (conflict,) = payload["conflicts"]
    assert conflict["recipe_id"] == crab.id
    assert conflict["kind"] == "allergen" and conflict["allergen"] == "crustaceans"
    assert conflict["diner"] == "Diner 1"
    assert "diner_name" not in conflict and "is_self" not in conflict
    assert out["current_plan"] == first["current_plan"]
    assert out["plan_versions"] == first["plan_versions"]
    assert out["reply_plans"] == first["reply_plans"]
    assert out["turn_card"] is None


def _crab_setup(env, session, veg):
    me = self_diner(session)
    rule(session, me.id, "allergy", allergen="crustaceans")
    crab = make_recipe(session, "葱姜炒河蟹", "meat dish", [L("海米")])
    return me, crab, planned(env, veg)


def test_confirm_conflicts_confirm_records_override(env, session, veg):
    me, crab, first = _crab_setup(env, session, veg)
    out = say(env, "add the crab anyway", [confirm(add=[crab.id]), AIMessage("Added.")])
    (asked,) = out["__interrupt__"]
    assert asked.value["kind"] == "confirm_conflicts"
    (conflict,) = asked.value["conflicts"]
    assert conflict["is_self"] is True and conflict["allergen"] == "crustaceans"
    assert asked.value["titles"] == {crab.id: "葱姜炒河蟹"}
    out = accept(env, out)
    assert "__interrupt__" not in out
    assert result(out, "confirm_conflicts")["status"] == "changed"
    plan = out["current_plan"]
    assert ids(plan) == [veg.id, crab.id]
    overrides = plan["edit"]["overrides"]
    assert [(o["recipe_id"], o["diner_key"], o["allergen"]) for o in overrides] == [
        (crab.id, f"diner:{me.id}", "crustaceans")
    ]
    assert crab.id in plan["locked"]
    assert plan["edit"]["conflicts"] == []
    assert out["reply_plans"][final(out).id] == plan


def test_confirm_conflicts_decline_keeps_plan(env, session, veg):
    _, crab, first = _crab_setup(env, session, veg)
    replies = [confirm(add=[crab.id]), AIMessage("Left it out.")]
    paused = say(env, "add the crab anyway", replies)
    (asked,) = paused["__interrupt__"]
    # A bare `Command(resume=None)` is no resume to LangGraph; None is sent by interrupt id.
    out = resume(env, {asked.id: None})
    assert result(out, "confirm_conflicts") == {"status": "declined"}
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
        [change(add=[odd.id]), confirm(add=[odd.id]), AIMessage("Added.")],
    )
    # The model sees labels only.
    asked_model = result(out, "change_plan")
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
    assert payload["refused"] == [{"id": veg.id, "reason": "locked_without_quote"}]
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
    assert payload["refused"] == [{"id": 99999, "reason": "not_in_library"}]
    assert out["current_plan"] == first["current_plan"]


def test_no_plan(env):
    out = say(env, "add dish 1", [change(add=[1]), AIMessage("No plan yet.")])
    assert result(out, "change_plan") == {"status": "no_plan"}


def test_resume_does_not_write_twice(env, session, veg):
    _, crab, first = _crab_setup(env, session, veg)
    paused = say(env, "add the crab anyway", [confirm(add=[crab.id]), AIMessage("Added.")])
    out = accept(env, paused)
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1
    assert len(tool_results(out, "confirm_conflicts")) == 1


def test_confirm_grants_only_the_conflicts_the_user_saw(env, session, veg):
    me, crab, first = _crab_setup(env, session, veg)
    paused = say(env, "add the crab anyway", [confirm(add=[crab.id]), AIMessage("Not yet.")])
    # Another tab adds a rule the crab breaks before the user answers.
    rule(session, me.id, "dietary restriction", ingredient="海米")
    out = accept(env, paused)
    payload = result(out, "confirm_conflicts")
    assert payload["status"] == "needs_confirmation"
    assert {c["kind"] for c in payload["conflicts"]} == {"allergen", "ingredient"}
    assert out["current_plan"] == first["current_plan"]
    assert out["plan_versions"] == first["plan_versions"]


def test_confirm_one_of_two_blocked_dishes_adds_nothing(env, session, veg):
    me, crab, first = _crab_setup(env, session, veg)
    shrimp = make_recipe(session, "白灼虾", "meat dish", [L("海米")])
    paused = say(
        env, "add both", [confirm(add=[crab.id, shrimp.id]), AIMessage("Not yet.")]
    )
    (asked,) = paused["__interrupt__"]
    assert {c["recipe_id"] for c in asked.value["conflicts"]} == {crab.id, shrimp.id}
    crab_only = [c for c in asked.value["conflicts"] if c["recipe_id"] == crab.id]
    out = resume(env, {"confirm": crab_only})
    assert result(out, "confirm_conflicts")["status"] == "needs_confirmation"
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


def _crab_confirmed(env, session, veg):
    _, crab, _ = _crab_setup(env, session, veg)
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
    # Not in stock: in fridge-only mode the stew leaves a stock warning.
    stew = make_recipe(session, "红烧牛肉", "meat dish", [L("牛肉", "main")])
    out = say(env, "add the beef stew", [change(add=[stew.id]), AIMessage("Added.")])
    assert result(out, "change_plan")["status"] == "changed"
    card = out["current_plan"]
    assert card["spec"]["mode"] == "fridge_only"
    assert card["request"] == out["plan_request"]
    assert card["plan_kept"] is True
    assert "switch_to_shopping" in card["next_actions"]
    assert out["reply_plans"][final(out).id] == card


def test_change_card_actions_leave_out_conflicts(env, session, veg, meat):
    # A confirmed conflict: the crab is in stock, so only its rule could offer a button.
    stock(session, "海米", level="plenty")
    crab, out = _crab_confirmed(env, session, veg)
    card = out["current_plan"]
    assert card["plan_kept"] is True and card["spec"]["mode"] == "fridge_only"
    # Only the extra dish's count rule (H4) offers a button; no shopping switch.
    assert card["next_actions"] == ["import_recipes"]
    # An open conflict of a dish kept from before (H2) offers no button either.
    rule(session, self_diner(session).id, "dietary restriction", ingredient="小白菜")
    out = say(env, "add the stew", [change(add=[meat.id]), AIMessage("Added.")])
    assert result(out, "change_plan")["status"] == "changed"
    assert out["current_plan"]["edit"]["conflicts"]
    assert "switch_to_shopping" not in out["current_plan"]["next_actions"]
    assert "fewer_dishes" not in out["current_plan"]["next_actions"]
