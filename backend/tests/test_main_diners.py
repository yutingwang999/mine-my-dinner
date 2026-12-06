"""`change_diners`: who eats changes on the current plan. The diner card pauses the turn; after
it, unlocked dishes that break the new people's rules leave the plan, the counts the headcount
moves show as gaps, and a plan that must mostly change is flagged for a remake."""

import json

import pytest
from langchain_core.messages import AIMessage

from minemydinner.agent.edits import Add, Remove, apply_edit
from minemydinner.agent.plan_card import meal_constraints
from minemydinner.models import Diner
from minemydinner.planning.context import load_planning_context
from tests.agentfakes import final_proposal
from tests.planningfakes import L, make_recipe, self_diner, stock
from tests.recipefakes import seeded  # noqa: F401
from tests.test_main_conditions import ids, plan_state
from tests.test_main_engine import (  # noqa: F401
    call,
    calls,
    env,
    make_plan_call,
    meat,
    resume,
    say,
    tool_results,
    veg,
)

SHRIMP_ALLERGY = {"rule_type": "allergy", "allergen": "crustaceans"}


@pytest.fixture
def shrimp(session, seeded):  # noqa: F811
    stock(session, "虾", level="plenty")
    return make_recipe(session, "油焖大虾", "meat dish", [L("虾", "main")])


@pytest.fixture
def alex(session, seeded):  # noqa: F811
    diner = Diner(display_name="Alex", is_self=False)
    session.add(diner)
    session.flush()
    return diner


def diners_call(**people) -> AIMessage:
    return calls(call("change_diners", {"people": people}))


def tool_result(out: dict) -> dict:
    return json.loads(tool_results(out, "change_diners")[-1].content)


def alex_joins(env, alex) -> dict:
    """Alex joins and is allergic to shrimp: the turn pauses at the diner card."""
    people = {
        "headcount": 2,
        "others_mentioned": True,
        "friend_rules": [{"code": "Diner 2", "allergens": ["crustaceans"]}],
    }
    out = say(
        env,
        "Alex is joining us, he is allergic to shrimp",
        [diners_call(**people), AIMessage("Done.")],
    )
    (card,) = out["__interrupt__"]
    assert card.value["kind"] == "diners"
    assert alex.id in [r["diner_id"] for r in card.value["rows"] if r["selected"]]
    return card


def confirm_alex(env, card, alex) -> dict:
    me = self_diner(env.session)
    chosen = {
        "selected": [me.id, alex.id],
        "stated": {alex.id: [SHRIMP_ALLERGY]},
        "headcount": 2,
    }
    return resume(env, {card.id: chosen})


def test_friend_with_rule_removes_breaker(env, alex, shrimp, veg):
    first = plan_state(env, [shrimp, veg])
    card = alex_joins(env, alex)
    out = confirm_alex(env, card, alex)
    assert "__interrupt__" not in out
    payload = tool_result(out)
    assert payload["status"] == "changed"
    (removed,) = payload["removed"]
    assert removed["recipe_id"] == shrimp.id and removed["reason"] == "diner_rule"
    assert removed["rule"] == "Diner 2: crustaceans"
    assert "Alex" not in tool_results(out, "change_diners")[-1].content
    assert payload["headcount"] == {"before": 1, "after": 2}
    assert payload["remake_advised"] is False
    assert ids(out["current_plan"]) == [veg.id]
    assert alex.id in out["settled_diners"]["diner_ids"]
    assert alex.id in out["constraints"]["diner_ids"]
    assert out["constraints"]["headcount"] == 2
    assert out["plan_request"]["headcount"] == 2
    assert out["turn_card"] == out["current_plan"]
    assert len(out["plan_versions"]) == len(first["plan_versions"]) + 1
    assert len(tool_results(out, "change_diners")) == 1


def test_headcount_rise_reports_count_gap(env, beef_free_plan):
    out = say(env, "two more people are coming", [diners_call(headcount=4), AIMessage("Ok.")])
    (card,) = out["__interrupt__"]
    assert card.value["kind"] == "diners"
    me = self_diner(env.session)
    out = resume(env, {card.id: {"selected": [me.id], "headcount": 4, "others_answer": "none"}})
    payload = tool_result(out)
    assert payload["status"] == "changed"
    assert payload["headcount"] == {"before": 2, "after": 4}
    # Two to four people: the default soup count moves from none to one.
    assert payload["count_gaps"] == {"soups": 1}
    assert payload["removed"] == []
    assert payload["remake_advised"] is False
    assert ids(out["current_plan"]) == ids(beef_free_plan["current_plan"])
    assert out["constraints"]["headcount"] == 4
    assert out["settled_diners"]["headcount"] == 4
    assert out["plan_request"]["headcount"] == 4
    # The parse-only flag stays with the card's request, not the plan's.
    assert "counts_stated_now" not in out["plan_request"]
    assert "counts_stated_now" not in out["request"]


@pytest.fixture
def beef_free_plan(env, veg, meat) -> dict:
    """A plan of two dishes for two people, the card confirmed as the user and one other."""
    request = {"dishes": 2, "soups": 0, "headcount": 2, "others_mentioned": True}
    out = say(
        env,
        "dinner for two",
        [
            make_plan_call({"brief": "Dinner for two.", "request": request}),
            final_proposal([meat.id, veg.id]),
            AIMessage("Here."),
        ],
    )
    if "__interrupt__" in out:
        (card,) = out["__interrupt__"]
        me = self_diner(env.session)
        out = resume(
            env, {card.id: {"selected": [me.id], "headcount": 2, "others_answer": "none"}}
        )
    assert out["constraints"]["headcount"] == 2
    assert ids(out["current_plan"]) == [meat.id, veg.id]
    return out


def test_skipped_card_changes_nothing(env, alex, shrimp, veg):
    plan_state(env, [shrimp, veg])
    before = dict(env.graph.get_state(env.config).values)
    card = alex_joins(env, alex)
    out = resume(env, {card.id: None})
    assert tool_result(out) == {"status": "skipped"}
    for key in ("current_plan", "plan_versions", "settled_diners", "constraints", "plan_request"):
        assert out.get(key) == before.get(key), key
    assert out["turn_card"] is None


def test_remake_advised_when_most_dishes_break(env, session, alex, shrimp, veg):
    others = [
        make_recipe(session, title, "meat dish", [L("虾", "main")])
        for title in ("白灼虾", "虾仁炒蛋")
    ]
    plan_state(env, [shrimp, *others, veg])
    card = alex_joins(env, alex)
    out = confirm_alex(env, card, alex)
    payload = tool_result(out)
    assert payload["status"] == "changed"
    assert sorted(d["recipe_id"] for d in payload["removed"]) == sorted(
        [shrimp.id, *(o.id for o in others)]
    )
    assert payload["remake_advised"] is True
    assert ids(out["current_plan"]) == [veg.id]


def test_guest_breaker_is_named_by_the_cards_label(env, shrimp, veg):
    plan_state(env, [shrimp, veg])
    # Kim comes first on the card, so the card gives Kim the next label before Sam.
    guests = [{"name": "Kim"}, {"name": "Sam", "allergens": ["crustaceans"]}]
    out = say(
        env,
        "Kim and Sam are coming too, Sam is allergic to shrimp",
        [diners_call(headcount=3, others_mentioned=True, guests=guests), AIMessage("Ok.")],
    )
    (card,) = out["__interrupt__"]
    me = self_diner(env.session)
    chosen = {
        "selected": [me.id],
        "guests": [{"name": "Kim", "rules": []}, {"name": "Sam", "rules": [SHRIMP_ALLERGY]}],
        "headcount": 3,
    }
    out = resume(env, {card.id: chosen})
    content = tool_results(out, "change_diners")[-1].content
    (removed,) = json.loads(content)["removed"]
    assert removed["recipe_id"] == shrimp.id
    names = out["settled_diners"]["guest_names"]
    (sam_key,) = [key for key, name in names.items() if name == "Sam"]
    label = out["diner_labels"]["labels"][sam_key]
    assert removed["rule"] == f"{label}: crustaceans"
    assert "Sam" not in content and "Kim" not in content
    labels = list(out["diner_labels"]["labels"].values())
    assert len(labels) == len(set(labels))


def hand_edit(env, edit) -> None:
    """Apply a hand edit to the thread's plan, as the card's edit buttons do."""
    values = dict(env.graph.get_state(env.config).values)
    ctx = load_planning_context(env.session, meal_constraints(values))
    _, update = apply_edit(env.session, ctx, values, edit, "en")
    env.graph.update_state(env.config, update)


def test_locked_breaker_is_kept_and_no_remake_advised(env, alex, shrimp, veg):
    plan_state(env, [veg])
    hand_edit(env, Add(recipe_id=shrimp.id))
    hand_edit(env, Remove(recipe_id=veg.id))
    first = dict(env.graph.get_state(env.config).values)
    assert ids(first["current_plan"]) == [shrimp.id]
    assert shrimp.id in first["current_plan"]["locked"]
    card = alex_joins(env, alex)
    out = confirm_alex(env, card, alex)
    payload = tool_result(out)
    assert payload["status"] == "changed"
    assert payload["removed"] == []
    assert [d["recipe_id"] for d in payload["kept_conflicts"]] == [shrimp.id]
    assert payload["kept_conflicts"][0]["rule"] == "Diner 2: crustaceans"
    # Every dish is locked: a remake would change nothing.
    assert payload["remake_advised"] is False
    assert ids(out["current_plan"]) == [shrimp.id]


def test_stated_counts_override_the_moved_counts(env, veg, meat):
    plan_state(env, [meat, veg])
    out = say(
        env,
        "my partner joins, two dishes and a soup",
        [diners_call(headcount=2, others_mentioned=True, dishes=2, soups=1), AIMessage("Ok.")],
    )
    (card,) = out["__interrupt__"]
    me = self_diner(env.session)
    out = resume(env, {card.id: {"selected": [me.id], "headcount": 2, "others_answer": "none"}})
    payload = tool_result(out)
    assert payload["headcount"] == {"before": 1, "after": 2}
    # One to two people would move the dishes to three; the stated counts win.
    assert payload["count_gaps"] == {"soups": 1}
    assert out["current_plan"]["spec"]["dishes"] == 2
    assert out["current_plan"]["spec"]["soups"] == 1


def test_unclear_counts_still_keep_the_confirmed_people(env, alex, shrimp, veg):
    first = plan_state(env, [shrimp, veg])
    people = {"headcount": 2, "others_mentioned": True, "dishes": 1, "meat_dishes": 2}
    out = say(env, "Alex joins, one dish with two meat", [diners_call(**people), AIMessage("?")])
    (card,) = out["__interrupt__"]
    me = self_diner(env.session)
    out = resume(env, {card.id: {"selected": [me.id, alex.id], "headcount": 2}})
    payload = tool_result(out)
    assert payload == {
        "status": "unclear",
        "problem": "split_conflicts_total",
        "headcount": {"before": 1, "after": 2},
    }
    for key in ("current_plan", "plan_versions", "spec"):
        assert out[key] == first[key], key
    assert out["turn_card"] is None
    assert alex.id in out["settled_diners"]["diner_ids"]
    assert alex.id in out["constraints"]["diner_ids"]
    assert out["constraints"]["headcount"] == 2
    assert out["plan_request"]["headcount"] == 2


def test_remake_advised_counts_only_live_dishes(env, session, alex, shrimp, veg):
    other = make_recipe(session, "白灼虾", "meat dish", [L("虾", "main")])
    gone = make_recipe(session, "清炒豆苗", "vegetable dish", [L("小白菜")])
    plan_state(env, [shrimp, other, veg, gone])
    # Deleted from the library after the plan was shown: the plan now has three dishes, two
    # of which break Alex's rule, which is more than half.
    session.delete(gone)
    session.flush()
    card = alex_joins(env, alex)
    out = confirm_alex(env, card, alex)
    payload = tool_result(out)
    assert payload["status"] == "changed"
    assert sorted(d["recipe_id"] for d in payload["removed"]) == sorted([shrimp.id, other.id])
    assert payload["remake_advised"] is True
    assert ids(out["current_plan"]) == [veg.id]
