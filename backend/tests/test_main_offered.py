"""An allergy the agent offered counts as the user's hard rule in its thread while its line is
`offered` (spec "The offered allergy"): in every rule check of an agent thread, in the
planner's own search, and in a hand edit through the API; never on a workflow thread."""

import json

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from minemydinner.agent.main.offered import current_offered_thread, offered_rules, offered_scope
from minemydinner.agent.request import MAIN_PROMPT_VERSION
from minemydinner.memory.apply import _allergy_decision
from minemydinner.memory.lines import confirm_line
from minemydinner.models import MemoryWrite
from minemydinner.planning.context import MealConstraints, load_planning_context
from tests.agentfakes import final_proposal, tool_call
from tests.planningfakes import L, make_recipe, rule, self_diner, stock
from tests.recipefakes import seeded  # noqa: F401
from tests.recorded import runs_in_test
from tests.test_chat_api import new_thread, of, post_message, sse
from tests.test_chat_api_engine import (  # noqa: F401
    agent_thread,
    dish_ids,
    engine_setting,
    model,
    plan_turn,
    runtime,
)
from tests.test_main_engine import call, calls, final, make_plan_call, say, tool_results
from tests.test_main_engine import env, veg  # noqa: F401

THREAD = "main-1"


def offer(session, thread_id: str, state: str = "offered") -> MemoryWrite:
    """A memory line of the thread offering the user a peanut allergy, as `offer_allergy`
    writes it; `state` other than "offered" is the line after the user answered."""
    decision = {**_allergy_decision(session, "花生", []), "state": state}
    row = MemoryWrite(
        thread_id=thread_id,
        user_index=0,
        message="我对花生过敏",
        locale="zh",
        prompt_version="test",
        model="test",
        extraction={},
        decisions=[decision],
    )
    session.add(row)
    session.flush()
    return row


@pytest.fixture
def me(session, seeded):  # noqa: F811
    return self_diner(session)


@pytest.fixture
def peanut(session, seeded):  # noqa: F811
    stock(session, "花生", level="plenty")
    return make_recipe(session, "油炸花生", "vegetable dish", [L("花生")], servings=2)


def peanut_rules(session, diner_id: int) -> list:
    ctx = load_planning_context(session, MealConstraints(diner_ids=(diner_id,)))
    return [r for r in ctx.rules if r.allergen == "peanut"]


def test_offered_rules_read_from_lines(session, me):
    offer(session, THREAD)
    (found,) = offered_rules(session, THREAD)
    assert (found.diner_key, found.rule_type, found.allergen) == (
        f"diner:{me.id}", "allergy", "peanut",
    )
    assert (found.ingredient_id, found.text) == (None, None)
    assert offered_rules(session, "another-thread") == ()
    offer(session, "declined-thread", state="declined")
    offer(session, "confirmed-thread", state="confirmed")
    assert offered_rules(session, "declined-thread") == ()
    assert offered_rules(session, "confirmed-thread") == ()


def test_scope_adds_offered_rules(session, me):
    offer(session, THREAD)
    assert current_offered_thread() is None
    with offered_scope(THREAD):
        assert current_offered_thread() == THREAD
        assert len(peanut_rules(session, me.id)) == 1
        # Only when the user eats this meal.
        assert peanut_rules(session, me.id + 1000) == []
    assert current_offered_thread() is None
    assert peanut_rules(session, me.id) == []


def test_offered_allergy_reaches_the_planner(env, session, me, peanut, veg):
    offer(session, THREAD)
    out = say(
        env,
        "one dish for me",
        [
            make_plan_call(),
            # The planner's own search runs in a pool thread: it must leave the dish out.
            tool_call("search_recipes", {}),
            final_proposal([peanut.id]),
            final_proposal([veg.id]),
            AIMessage("Here is your dinner."),
        ],
    )
    final(out)
    assert [r["id"] for r in out["current_plan"]["recipes"]] == [veg.id]
    found = next(
        json.loads(m.content)
        for sent in env.model.sent
        for m in sent
        if isinstance(m, ToolMessage) and m.name == "search_recipes"
    )
    hit_ids = [hit["id"] for hit in found["hits"]]
    assert veg.id in hit_ids and peanut.id not in hit_ids
    # The peanut dish failed validation and the planner tried again.
    (result,) = tool_results(out, "make_plan")
    assert json.loads(result.content)["status"] == "planned"
    (planner,) = [r for r in runs_in_test(session) if r.prompt_version != MAIN_PROMPT_VERSION]
    assert planner.retries == 1 and planner.final_passed is True


def test_search_marks_offered_allergy_blocked(env, session, me, peanut, veg):
    offer(session, THREAD)
    out = say(env, "what can I cook?", [calls(call("search_recipes", {})), AIMessage("Ok.")])
    (result,) = tool_results(out, "search_recipes")
    by_id = {hit["id"]: hit for hit in json.loads(result.content)["hits"]}
    assert by_id[peanut.id]["blocked"] == [{"diner": "Diner 1", "rule": "peanut"}]
    assert by_id[veg.id]["blocked"] == []


def test_refused_offer_stops_counting(session, me):
    row = offer(session, THREAD)
    with offered_scope(THREAD):
        assert len(peanut_rules(session, me.id)) == 1
    confirm_line(session, row.id, 0, accept=False)
    with offered_scope(THREAD):
        assert peanut_rules(session, me.id) == []


def test_confirmed_offer_counts_once(session, me):
    row = offer(session, THREAD)
    confirm_line(session, row.id, 0, accept=True)
    with offered_scope(THREAD):
        assert len(peanut_rules(session, me.id)) == 1


def test_offered_rule_equal_to_a_saved_rule_counts_once(session, me):
    rule(session, me.id, "allergy", allergen="peanut")
    offer(session, THREAD)
    with offered_scope(THREAD):
        assert len(peanut_rules(session, me.id)) == 1


def test_hand_add_sees_offered_allergy(client, session, model, agent_thread, peanut, veg):
    (plan,) = of(plan_turn(client, model, agent_thread, [veg]), "plan")
    offer(session, agent_thread)
    body = {
        "reply_id": plan["reply_id"],
        "card_version": plan["version"],
        "recipe_id": peanut.id,
        "confirm": [],
        "locale": "en",
    }
    response = client.post(f"/api/chat/threads/{agent_thread}/plan/add", json=body)
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "needs_confirmation"
    (conflict,) = response.json()["conflicts"]
    assert conflict["recipe_id"] == peanut.id


def test_save_button_sees_offered_allergy(client, session, model, agent_thread, peanut):
    # A card made before the offer: saving it now is blocked by the offered allergy.
    (plan,) = of(plan_turn(client, model, agent_thread, [peanut]), "plan")
    offer(session, agent_thread)
    body = {"reply_id": plan["reply_id"], "card_version": plan["version"], "locale": "en"}
    response = client.post(f"/api/chat/threads/{agent_thread}/plan/save", json=body)
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "unresolved_conflicts"


def test_workflow_context_ignores_offered_lines(client, session, model, runtime, peanut):
    tid = new_thread(client)
    offer(session, tid)
    model.structured.update(
        {
            "Intent": [{"intent": "plan"}],
            "FollowUpReading": [{"kind": "new_meal"}],
            "ParsedRequest": [{"dishes": 1}],
        }
    )
    model.replies = [final_proposal([peanut.id])]
    # The workflow plans with its own context: the offer does not count there.
    (plan,) = of(sse(post_message(client, tid, "今晚吃什么")), "plan")
    assert dish_ids(plan) == [peanut.id]
    # Nor in a hand edit on its card.
    body = {"reply_id": plan["reply_id"], "query": "花生", "locale": "zh"}
    response = client.post(f"/api/chat/threads/{tid}/plan/search", json=body)
    assert response.status_code == 200, response.text
    (hit,) = [h for h in response.json()["hits"] if h["id"] == peanut.id]
    assert hit["conflicts"] == []
