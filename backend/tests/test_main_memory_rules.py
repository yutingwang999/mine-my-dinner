"""A rule or allergy the agent writes fixes the current plan in the same tool call (plan 2b spec
"A new rule against the current plan"): code removes the unlocked dishes that break it (a new
plan version, the target unchanged), keeps locked ones as `kept_conflicts`, and undo never puts
a dish back."""

import json

import pytest
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage
from langgraph.types import Command

from minemydinner.agent.change_text import open_conflict_ids
from minemydinner.agent.labels import labels_scope
from minemydinner.agent.main import tools_memory, turn
from minemydinner.agent.main.offered import offered_scope
from minemydinner.agent.main.tools_memory import save_rule
from minemydinner.memory.lines import undo_line
from tests.agentfakes import final_proposal
from tests.planningfakes import L, make_recipe, self_diner, stock
from tests.planningfakes import rule as saved_rule
from tests.recipefakes import seeded  # noqa: F401
from tests.test_main_engine import call, calls, final, make_plan_call, say, tool_results
from tests.test_main_engine import env, meat, veg  # noqa: F401
from tests.test_main_memory_tools import rows

RESTRICT_PORK = {"food": "猪肉", "kind": "restriction"}


@pytest.fixture
def peanut(session, seeded):  # noqa: F811
    stock(session, "花生", level="plenty")
    return make_recipe(session, "油炸花生", "vegetable dish", [L("花生")], servings=2)


def plan_turn(env, *dishes) -> dict:
    request = {"dishes": len(dishes), "soups": 0}
    out = say(
        env,
        "dinner",
        [
            make_plan_call({"brief": "Dinner.", "request": request}),
            final_proposal([dish.id for dish in dishes]),
            AIMessage("Here is your dinner."),
        ],
    )
    assert ids(out["current_plan"]) == [d.id for d in dishes]
    return out


def ids(plan: dict) -> list[int]:
    return [r["id"] for r in plan["recipes"]]


def remember(env, text: str, *items: dict) -> dict:
    out = say(env, text, [calls(*items), AIMessage("Noted.")])
    final(out)
    return out


def result(out: dict, name: str) -> dict:
    return json.loads(tool_results(out, name)[-1].content)


def gaps(payload: dict) -> int:
    return sum(payload["count_gaps"].values())


def test_rule_removes_unlocked_breaker(env, veg, meat):
    first = plan_turn(env, veg, meat)
    out = remember(env, "我不吃猪肉", call("save_rule", RESTRICT_PORK))
    payload = result(out, "save_rule")
    assert payload["line"]["state"] == "applied"
    assert [(d["recipe_id"], d["reason"]) for d in payload["removed"]] == [
        (meat.id, "diner_rule")
    ]
    assert payload["removed"][0]["rule"].startswith("Diner 1: ")
    assert payload["kept_conflicts"] == []
    assert gaps(payload) == 1
    assert ids(out["current_plan"]) == [veg.id]
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1
    assert out["meal_target"] == first["meal_target"]
    # The guarantee check passed: the turn kept the fixed plan.
    assert final(out).content == "Noted."


def test_offered_allergy_removes_breaker(env, session, veg, peanut):
    first = plan_turn(env, veg, peanut)
    out = remember(env, "我对花生过敏", call("offer_allergy", {"food": "花生"}))
    payload = result(out, "offer_allergy")
    assert payload["line"]["state"] == "offered"
    assert [d["recipe_id"] for d in payload["removed"]] == [peanut.id]
    assert gaps(payload) == 1
    assert ids(out["current_plan"]) == [veg.id]
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1
    assert out["meal_target"] == first["meal_target"]


def test_locked_breaker_is_kept(env, veg, meat):
    first = plan_turn(env, veg, meat)
    # The stew was added by hand.
    env.graph.update_state(
        env.config, {"current_plan": {**first["current_plan"], "locked": [meat.id]}}
    )
    out = remember(env, "我不吃猪肉", call("save_rule", RESTRICT_PORK))
    payload = result(out, "save_rule")
    assert payload["removed"] == []
    assert [d["recipe_id"] for d in payload["kept_conflicts"]] == [meat.id]
    # A new version with the same dishes and target, the stew marked as an open conflict.
    plan = out["current_plan"]
    assert ids(plan) == [veg.id, meat.id]
    assert open_conflict_ids(plan) == {meat.id}
    assert meat.id in plan["locked"]
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1
    assert out["meal_target"] == first["meal_target"]
    assert final(out).content == "Noted."
    # Run again on the state that holds the marked version: no further version.
    (message,) = tool_results(out, "save_rule")
    again = _rerun(env, dict(out), message.tool_call_id)
    assert again == {"line": payload["line"], "kept_conflicts": payload["kept_conflicts"]}


def test_removal_and_locked_breaker(env, session, veg, meat):
    pork = make_recipe(session, "回锅肉", "meat dish", [L("猪肉")])
    first = plan_turn(env, veg, meat, pork)
    env.graph.update_state(
        env.config, {"current_plan": {**first["current_plan"], "locked": [pork.id]}}
    )
    out = remember(env, "我不吃猪肉", call("save_rule", RESTRICT_PORK))
    payload = result(out, "save_rule")
    assert [d["recipe_id"] for d in payload["removed"]] == [meat.id]
    assert [d["recipe_id"] for d in payload["kept_conflicts"]] == [pork.id]
    plan = out["current_plan"]
    assert ids(plan) == [veg.id, pork.id]
    assert open_conflict_ids(plan) == {pork.id}
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1


def test_no_plan_no_change(env):
    out = remember(env, "我不吃猪肉", call("save_rule", RESTRICT_PORK))
    payload = result(out, "save_rule")
    assert set(payload) == {"line"}
    assert not out.get("current_plan") and not out.get("plan_versions")


def test_hint_touches_no_plan(env, veg, meat):
    first = plan_turn(env, veg, meat)
    out = remember(env, "我吃素食", call("save_rule", {"food": "素食", "kind": "restriction"}))
    assert set(result(out, "save_rule")) == {"line"}
    assert out["plan_versions"] == first["plan_versions"]


def test_known_rule_still_fixes_plan(env, session, veg, meat):
    first = plan_turn(env, veg, meat)
    # Saved after the plan was made: the stew stayed under the old exemption.
    saved_rule(session, self_diner(session).id, "dietary restriction", ingredient="猪肉")
    out = remember(env, "我不吃猪肉", call("save_rule", RESTRICT_PORK))
    payload = result(out, "save_rule")
    assert payload["line"]["state"] == "known"
    assert [d["recipe_id"] for d in payload["removed"]] == [meat.id]
    assert ids(out["current_plan"]) == [veg.id]
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1


def test_undo_does_not_restore_dishes(env, session, veg, meat):
    plan_turn(env, veg, meat)
    out = remember(env, "我不吃猪肉", call("save_rule", RESTRICT_PORK))
    row = rows(session)[-1]
    undo_line(session, env.store, row.id, 0)
    session.expire_all()
    assert session.get(type(row), row.id).decisions[0]["state"] == "undone"
    values = env.graph.get_state(env.config).values
    assert ids(values["current_plan"]) == [veg.id]
    assert values["plan_versions"] == out["plan_versions"]


def _rerun(env, values: dict, call_id: str):
    """`save_rule` run again with the same call id on `values` (a turn resumed)."""
    runtime = ToolRuntime(
        state=values,
        context=env.context(),
        config=env.config,
        stream_writer=lambda _: None,
        tool_call_id=call_id,
        store=None,
    )
    _, ctx = turn._labels(env.deps, values)
    with offered_scope("main-1"), labels_scope(ctx):
        return save_rule.func(runtime, **RESTRICT_PORK)


def test_rerun_writes_no_second_line_or_version(env, session, veg, meat):
    first = plan_turn(env, veg, meat)
    out = remember(env, "我不吃猪肉", call("save_rule", RESTRICT_PORK))
    (message,) = tool_results(out, "save_rule")
    line = result(out, "save_rule")["line"]
    # Run again on the state it ran on (the plan before it, the turn's messages up to the
    # call): the same line and the same one new version.
    upto = next(i for i, m in enumerate(out["messages"]) if m.id == message.id)
    plan_keys = {key: first.get(key) for key in turn.TURN_SNAPSHOT_KEYS}
    before = {**out, **plan_keys, "messages": out["messages"][:upto]}
    again = _rerun(env, before, message.tool_call_id)
    assert isinstance(again, Command)
    assert json.loads(again.update["messages"][0].content)["line"] == line
    assert len(again.update["plan_versions"]) == len(first["plan_versions"]) + 1
    # Run again after its update was kept: the line only, no plan version.
    again = _rerun(env, dict(out), message.tool_call_id)
    assert again == {"line": line}
    assert [len(row.decisions) for row in rows(session)] == [1]


def test_turn_rule_targets_are_the_turns_new_rules(env, session, seeded):  # noqa: F811
    # One rule call per model message (the first rule call of a message runs alone).
    out = say(
        env,
        "我不吃猪肉，我对花生过敏",
        [
            calls(call("save_rule", RESTRICT_PORK)),
            calls(call("offer_allergy", {"food": "花生"})),
            AIMessage("Noted."),
        ],
    )
    final(out)
    pork = result(out, "save_rule")["line"]["ingredient_id"]
    targets = turn.turn_rule_targets(session, "main-1", out["messages"])
    assert targets == {(None, pork, None), ("peanut", None, None)}
    # A rule already known is not new to the turn.
    out = remember(env, "我不吃猪肉", call("save_rule", RESTRICT_PORK))
    assert turn.turn_rule_targets(session, "main-1", out["messages"]) == set()


def test_problem_reaches_the_agent(env, veg, meat, monkeypatch):
    first = plan_turn(env, veg, meat)
    real = tools_memory.condition_change

    def contradictory(*args, **kwargs):
        # The plan's request cannot be run again as it stands.
        change = real(*args, **kwargs)
        return change.model_copy(update={"problem": "too_many", "card": None, "removed": []})

    monkeypatch.setattr(tools_memory, "condition_change", contradictory)
    out = remember(env, "我不吃猪肉", call("save_rule", RESTRICT_PORK))
    payload = result(out, "save_rule")
    assert payload["line"]["state"] == "applied"
    assert payload["problem"] == "too_many"
    assert out["plan_versions"] == first["plan_versions"]
