"""The order of one model message's calls (plan 2b spec "Memory before the plan, in one
message"): a rule or allergy call runs first and the message's plan-writing and solo calls are
refused, the other memory calls run beside anything, and a turn resumed after an interrupt
writes no second line, note or rating (spec "Safety: no line written twice"). A graph resume
does not run the sibling calls again (LangGraph keeps their writes); the tests call the tool's
`.func` again with the same call id to stand in for a crash after its commit but before the
task's writes were saved."""

import json

import pytest
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage
from sqlalchemy import func, select

from minemydinner.agent.labels import labels_scope
from minemydinner.agent.main import turn
from minemydinner.agent.main.offered import offered_scope
from minemydinner.agent.main.tools_memory import save_note
from minemydinner.agent.main.turn import MEMORY_FIRST_REPLY, PLAN_WRITING_TOOLS, RULE_TOOLS
from minemydinner.memory.store import list_notes, list_taste_preferences
from minemydinner.models import MealPlanItem, Rating
from tests.agentfakes import final_proposal
from tests.planningfakes import L, make_recipe, rule, self_diner, stock
from tests.recipefakes import seeded  # noqa: F401
from tests.test_main_changes import planned
from tests.test_main_engine import (  # noqa: F401
    PLAN_ARGS,
    call,
    calls,
    env,
    final,
    meat,
    resume,
    say,
    tool_results,
    veg,
)
from tests.test_main_memory_tools import rows

NOTE = {"recipe_id": 0, "text": "少放盐", "complaint": True, "action": "add", "target": None}
NOT_RUN = "Not run: call this after the memory tools have returned."


@pytest.fixture
def peanut(session, seeded):  # noqa: F811
    stock(session, "花生", level="plenty")
    return make_recipe(session, "油炸花生", "vegetable dish", [L("花生")], servings=2)


@pytest.fixture
def pork(session, meat):  # noqa: F811
    # The stew's fixture stocks the pork.
    return make_recipe(session, "红烧肉", "meat dish", [L("猪肉")])


def ids(plan: dict) -> list[int]:
    return [r["id"] for r in plan["recipes"]]


def payload(out: dict, name: str, index: int = -1) -> dict:
    return json.loads(tool_results(out, name)[index].content)


def note_on(dish) -> dict:
    return {**NOTE, "recipe_id": dish.id}


def test_rule_tools_write_the_plan():
    assert RULE_TOOLS == frozenset({"save_rule", "offer_allergy"})
    assert RULE_TOOLS <= PLAN_WRITING_TOOLS
    assert MEMORY_FIRST_REPLY == NOT_RUN


def test_rule_call_goes_before_make_plan(env, session, veg, peanut):
    both = calls(call("make_plan", PLAN_ARGS), call("offer_allergy", {"food": "花生"}))
    out = say(
        env,
        "我对花生过敏，帮我做个晚饭",
        [
            both,
            calls(call("make_plan", PLAN_ARGS)),
            # The planner tries the peanut dish first: the offered allergy refuses it.
            final_proposal([peanut.id]),
            final_proposal([veg.id]),
            AIMessage("Here is your dinner."),
        ],
    )
    final(out)
    assert payload(out, "offer_allergy")["line"]["state"] == "offered"
    refused, made = tool_results(out, "make_plan")
    assert refused.content == NOT_RUN
    assert json.loads(made.content)["status"] == "planned"
    assert ids(out["current_plan"]) == [veg.id]
    assert peanut.id not in [r["id"] for v in out["plan_versions"] for r in v["recipes"]]


def test_rule_call_beside_change_plan(env, session, veg, meat, pork):
    # Three dishes asked for: the pork dish would fit, so change_plan would write the plan.
    planned(env, veg, dishes=3)
    first = say(
        env,
        "add the stew",
        [calls(call("change_plan", {"add": [meat.id]})), AIMessage("Added.")],
    )
    assert ids(first["current_plan"]) == [veg.id, meat.id]
    both = calls(
        call("change_plan", {"add": [pork.id]}),
        call("save_rule", {"food": "猪肉", "kind": "restriction"}),
    )
    out = say(env, "我不吃猪肉，再加个红烧肉", [both, AIMessage("No pork, then.")])
    final(out)
    rule_result = payload(out, "save_rule")
    assert rule_result["line"]["state"] == "applied"
    assert [d["recipe_id"] for d in rule_result["removed"]] == [meat.id]
    assert tool_results(out, "change_plan")[-1].content == NOT_RUN
    assert ids(out["current_plan"]) == [veg.id]
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1
    # The guarantee check passed: the turn kept the fixed plan.
    assert final(out).content == "No pork, then."


def test_two_rule_calls_run_one_at_a_time(env, session, veg, meat, peanut):
    planned(env, veg)
    both = calls(
        call("save_rule", {"food": "猪肉", "kind": "restriction"}),
        call("offer_allergy", {"food": "花生"}),
    )
    out = say(env, "我不吃猪肉，对花生过敏", [both, AIMessage("Noted.")])
    final(out)
    assert payload(out, "save_rule")["line"]["state"] == "applied"
    (skipped,) = tool_results(out, "offer_allergy")
    assert skipped.content == NOT_RUN
    (row,) = rows(session)
    assert [d["kind"] for d in row.decisions] == ["rule"]


def test_memory_beside_change_diners_runs(env, session, veg):
    planned(env, veg, dishes=1)
    both = calls(
        call("change_diners", {"people": {"headcount": 2}}),
        call("save_rating", {"recipe_id": veg.id, "score": 5}),
    )
    out = say(env, "白菜很好吃，今晚两个人吃", [both, AIMessage("Ok.")])
    (card,) = out["__interrupt__"]
    assert card.value["kind"] == "diners"
    out = resume(env, {card.id: None})
    final(out)
    assert payload(out, "save_rating")["line"]["state"] == "applied"
    assert json.loads(tool_results(out, "change_diners")[-1].content) == {"status": "skipped"}
    (row,) = rows(session)
    assert [d["kind"] for d in row.decisions] == ["rating"]
    assert session.get(Rating, veg.id).score == 5


def test_parallel_memory_calls_one_row(env, session, veg):
    out = say(
        env,
        "白菜太咸了，下次少放盐；我爱吃辣",
        [
            calls(
                call("save_rating", {"recipe_id": veg.id, "score": 2}),
                call("save_note", note_on(veg)),
                call("save_preference", {"text": "爱吃辣", "action": "add"}),
            ),
            AIMessage("Noted."),
        ],
    )
    final(out)
    (row,) = rows(session)
    assert [d["kind"] for d in row.decisions] == ["rating", "note", "preference"]
    assert [d["state"] for d in row.decisions] == ["applied"] * 3
    assert len({d["call_id"] for d in row.decisions}) == 3
    assert [n.text for n in list_notes(env.store, veg.id)] == ["少放盐"]
    assert len(list_taste_preferences(env.store)) == 1


def _rerun_note(env, values: dict, call_id: str, dish) -> dict:
    """`save_note` run again with the same call id on `values`. A graph resume does not do
    this (LangGraph keeps the finished sibling's writes); it stands in for a crash after the
    call's commit but before the task's writes were saved."""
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
        return save_note.func(runtime, **note_on(dish))


def _turn_lines(session) -> list[dict]:
    """The lines of the newest turn's row."""
    return rows(session)[-1].decisions


def _one_note_line(env, session, out: dict, dish, kinds: list[str]) -> None:
    """The turn wrote one line per memory call (`kinds`) and one Store note, and running the
    note call again with its call id returns its line and writes nothing."""
    assert [d["kind"] for d in _turn_lines(session)] == kinds
    assert [n.text for n in list_notes(env.store, dish.id)] == ["少放盐"]
    (message,) = tool_results(out, "save_note")
    line = json.loads(message.content)["line"]
    assert line["state"] == "applied"
    assert _rerun_note(env, dict(out), message.tool_call_id, dish) == {"line": line}
    assert [d["kind"] for d in _turn_lines(session)] == kinds
    assert [n.text for n in list_notes(env.store, dish.id)] == ["少放盐"]


def test_resume_writes_no_second_line(env, session, veg):
    me = self_diner(session)
    request = {
        "headcount": 2,
        "others_mentioned": True,
        "dishes": 1,
        "mode": "shopping",
        "guests": [{"name": "Alex", "allergens": ["peanut"]}],
    }
    both = calls(
        call("make_plan", {"brief": "Dinner with Alex.", "request": request}),
        call("save_rating", {"recipe_id": veg.id, "score": 2}),
        call("save_note", note_on(veg)),
    )
    out = say(
        env,
        "白菜太咸了，下次少放盐；今晚我和Alex吃，他对花生过敏",
        [both, final_proposal([veg.id]), AIMessage("Dinner for two.")],
    )
    (card,) = out["__interrupt__"]
    assert card.value["kind"] == "diners"
    chosen = {
        "selected": [me.id],
        "guests": [{"name": "Alex", "rules": [{"rule_type": "allergy", "allergen": "peanut"}]}],
    }
    out = resume(env, {card.id: chosen})
    assert final(out).content == "Dinner for two."
    assert ids(out["current_plan"]) == [veg.id]
    assert payload(out, "save_rating")["line"]["state"] == "applied"
    assert session.scalar(select(func.count()).select_from(Rating)) == 1
    _one_note_line(env, session, out, veg, ["rating", "note"])


def test_resume_after_change_plan_confirm(env, session, veg):
    me = self_diner(session)
    rule(session, me.id, "allergy", allergen="crustaceans")
    stock(session, "海米", level="plenty")
    crab = make_recipe(session, "葱姜炒河蟹", "meat dish", [L("海米")])
    planned(env, veg)
    both = calls(
        call("change_plan", {"add": [crab.id], "confirm": True}),
        call("save_note", note_on(veg)),
    )
    out = say(env, "白菜下次少放盐；蟹也加上", [both, AIMessage("Added.")])
    (asked,) = out["__interrupt__"]
    assert asked.value["kind"] == "confirm_conflicts"
    out = resume(env, {"confirm": asked.value["conflicts"]})
    assert final(out).content == "Added."
    assert payload(out, "change_plan")["status"] == "changed"
    assert ids(out["current_plan"]) == [veg.id, crab.id]
    _one_note_line(env, session, out, veg, ["note"])



def test_rule_call_beside_save_plan(env, session, veg, meat):
    planned(env, veg)
    say(env, "add the stew", [calls(call("change_plan", {"add": [meat.id]})), AIMessage("Added.")])
    both = calls(
        call("save_plan", {}),
        call("save_rule", {"food": "猪肉", "kind": "restriction"}),
    )
    out = say(
        env,
        "我不吃猪肉，就这个保存吧",
        [both, calls(call("save_plan", {})), AIMessage("No pork, then.")],
    )
    final(out)
    assert [d["recipe_id"] for d in payload(out, "save_rule")["removed"]] == [meat.id]
    refused, again = tool_results(out, "save_plan")
    assert refused.content == NOT_RUN
    # The next message's save_plan sees the fixed plan: a version the user has not seen yet.
    assert json.loads(again.content) == {"status": "not_shown_yet"}
    assert out.get("saved_plan_id") is None
    assert ids(out["current_plan"]) == [veg.id]
    # Once shown, the plan saved holds no pork dish.
    out = say(env, "保存吧", [calls(call("save_plan", {})), AIMessage("Saved.")])
    assert payload(out, "save_plan") == {"status": "saved"}
    session.expire_all()
    saved = session.scalars(
        select(MealPlanItem.recipe_id).where(MealPlanItem.plan_id == out["saved_plan_id"])
    ).all()
    assert list(saved) == [veg.id]
