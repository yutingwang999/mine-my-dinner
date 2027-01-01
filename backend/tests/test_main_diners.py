"""`change_diners`: who eats changes on the current plan. The diner card pauses the turn; after
it, unlocked dishes that break the new people's rules leave the plan, the counts the headcount
moves show as gaps, and a plan that must mostly change is flagged for a remake."""

import json

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import select

from minemydinner.agent.default_table import save_default_table
from minemydinner.agent.edits import Add, Remove, apply_edit
from minemydinner.agent.main import engine
from minemydinner.agent.plan_card import meal_constraints
from minemydinner.agent.request import (
    REPLAN_MESSAGE,
    ParsedRequest,
    apply_defaults,
    request_problem,
)
from minemydinner.models import DietaryRule, Diner, Ingredient
from minemydinner.planning.context import load_planning_context
from minemydinner.planning.validate import PlanSpec
from tests.agentfakes import final_proposal
from tests.planningfakes import L, make_recipe, self_diner, stock
from tests.recipefakes import seeded  # noqa: F401
from tests.test_main_conditions import (  # noqa: F401
    SHORT_TARGET,
    beef,
    conditions_call,
    counts,
    ids,
    plan_state,
    short_thread,
)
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


def test_headcount_rise_reports_count_gap(env, default_plan):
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
    assert payload["defaults_moved"] is True
    assert payload["removed"] == []
    assert payload["remake_advised"] is False
    assert ids(out["current_plan"]) == ids(default_plan["current_plan"])
    assert out["constraints"]["headcount"] == 4
    assert out["settled_diners"]["headcount"] == 4
    assert out["plan_request"]["headcount"] == 4
    # The parse-only flag stays with the card's request, not the plan's.
    assert "counts_stated_now" not in out["plan_request"]
    assert "counts_stated_now" not in out["request"]


@pytest.fixture
def default_plan(env, veg, meat) -> dict:
    """A plan for two people with the default counts (two dishes, no soup), the card confirmed
    as the user and one other."""
    request = {"headcount": 2, "others_mentioned": True}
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
    me = self_diner(env.session)
    # Alex avoids shrimp, no allergy: a restriction keeps a hand-added dish.
    restriction = {"rule_type": "dietary restriction", "allergen": "crustaceans"}
    chosen = {"selected": [me.id, alex.id], "stated": {alex.id: [restriction]}, "headcount": 2}
    out = resume(env, {card.id: chosen})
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


def test_unclear_counts_change_nothing(env, alex, shrimp, veg):
    plan_state(env, [shrimp, veg])
    before = dict(env.graph.get_state(env.config).values)
    people = {"headcount": 2, "others_mentioned": True, "dishes": 1, "meat_dishes": 2}
    out = say(env, "Alex joins, one dish with two meat", [diners_call(**people), AIMessage("?")])
    (card,) = out["__interrupt__"]
    me = self_diner(env.session)
    out = resume(env, {card.id: {"selected": [me.id, alex.id], "headcount": 2}})
    assert tool_result(out) == {"status": "unclear", "problem": "split_conflicts_total"}
    for key in (
        "current_plan", "plan_versions", "spec", "settled_diners", "constraints", "plan_request",
    ):
        assert out.get(key) == before.get(key), key
    assert out["turn_card"] is None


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


def test_headcount_move_keeps_a_stated_target(env, beef, meat, veg):
    changed = short_thread(env, beef, meat, veg)
    assert changed["constraints"]["headcount"] == 1
    out = say(
        env,
        "my partner joins",
        [diners_call(headcount=2, others_mentioned=True), AIMessage("Ok.")],
    )
    (card,) = out["__interrupt__"]
    me = self_diner(env.session)
    out = resume(env, {card.id: {"selected": [me.id], "headcount": 2, "others_answer": "none"}})
    payload = tool_result(out)
    assert payload["headcount"] == {"before": 1, "after": 2}
    # The user stated the counts: a new headcount does not move them (decision 5), and the
    # meat dish missing since "no beef" is still asked for.
    assert out["meal_target"] == SHORT_TARGET
    assert counts(out["current_plan"]["spec"]) == (3, 2, 1)
    assert payload["count_gaps"] == {"dishes": 1, "meat_dishes": 1}


# The stored request after a diner change holds the meal target's counts (none while the
# target came from the defaults), so "plan again" plans the target.


@pytest.fixture
def soup(session, seeded):  # noqa: F811
    stock(session, "鸡蛋", level="plenty")
    return make_recipe(session, "番茄蛋汤", "soup", [L("鸡蛋")])


def headcount_to(env, headcount: int) -> dict:
    """Others join so the headcount becomes `headcount`; the card is confirmed as asked."""
    out = say(
        env,
        "more people are coming",
        [diners_call(headcount=headcount, others_mentioned=True), AIMessage("Ok.")],
    )
    (card,) = out["__interrupt__"]
    me = self_diner(env.session)
    chosen = {"selected": [me.id], "headcount": headcount, "others_answer": "none"}
    return resume(env, {card.id: chosen})


def stored_spec(request: dict) -> PlanSpec:
    spec, _, _, _ = apply_defaults(ParsedRequest.model_validate(request))
    return spec


def test_two_to_three_people_from_defaults(env, default_plan):
    assert default_plan["meal_target"]["from_defaults"] is True
    out = headcount_to(env, 3)
    payload = tool_result(out)
    # No count stated: the new headcount takes the new defaults (two dishes, one soup), and
    # the result says the defaults moved the target (decision 5).
    target = out["meal_target"]
    assert (target["dishes"], target["soups"], target["from_defaults"]) == (2, 1, True)
    assert payload["defaults_moved"] is True
    assert payload["target_from_defaults"] is True
    assert payload["count_gaps"] == {"soups": 1}
    assert out["current_plan"]["meal_target"] == target


def two_dishes_and_a_soup(env, meat, veg, soup) -> dict:
    """"两菜一汤" for two people: the counts are stated."""
    request = {"headcount": 2, "others_mentioned": True, "dishes": 2, "soups": 1}
    out = say(
        env,
        "两个人，两菜一汤",
        [
            make_plan_call({"brief": "两菜一汤.", "request": request}),
            final_proposal([meat.id, veg.id, soup.id]),
            AIMessage("Here."),
        ],
    )
    (card,) = out["__interrupt__"]
    me = self_diner(env.session)
    out = resume(env, {card.id: {"selected": [me.id], "headcount": 2, "others_answer": "none"}})
    assert out["meal_target"]["from_defaults"] is False
    return out


def test_two_to_three_people_with_stated_counts(env, meat, veg, soup):
    planned = two_dishes_and_a_soup(env, meat, veg, soup)
    out = headcount_to(env, 3)
    payload = tool_result(out)
    # A friend joins: the stated target does not move, and no second soup is asked for.
    assert out["meal_target"] == planned["meal_target"]
    assert payload["count_gaps"] == {}
    assert payload["count_surplus"] == {}
    assert "defaults_moved" not in payload
    assert (out["current_plan"]["spec"]["dishes"], out["current_plan"]["spec"]["soups"]) == (2, 1)
    assert (out["plan_request"]["dishes"], out["plan_request"]["soups"]) == (2, 1)


def test_saved_table_moves_the_defaults(env, default_plan):
    # The user's own table: three people get three dishes and a soup.
    save_default_table(env.session, ((1, 0), (2, 0), (3, 1), (3, 1), (4, 1), (4, 1)))
    out = headcount_to(env, 3)
    payload = tool_result(out)
    assert (out["meal_target"]["dishes"], out["meal_target"]["soups"]) == (3, 1)
    assert payload["defaults_moved"] is True
    assert payload["count_gaps"] == {"dishes": 1, "soups": 1}


AT_LEAST_ONE_MEAT = {
    "headcount": 3, "others_mentioned": True, "meat_dishes": 1, "meat_bound": "at_least",
}


def three_people_turn(env, people: dict) -> dict:
    """`change_diners` with `people`; the card is confirmed for three."""
    out = say(env, "three of us now", [diners_call(**people), AIMessage("Ok.")])
    (card,) = out["__interrupt__"]
    me = self_diner(env.session)
    return resume(env, {card.id: {"selected": [me.id], "headcount": 3, "others_answer": "none"}})


def test_counts_stated_with_the_people_read_as_make_plan(env, default_plan):
    out = three_people_turn(env, AT_LEAST_ONE_MEAT)
    target = out["meal_target"]
    # "At least one meat dish" with no total: the total is the three-person default (two), the
    # meat side keeps its bound, and the soup the defaults would add is 0 (decision 4).
    assert (target["dishes"], target["meat_dishes"], target["meat_bound"]) == (2, 1, "at_least")
    assert target["vegetable_dishes"] is None
    assert (target["soups"], target["from_defaults"]) == (0, False)
    assert "defaults_moved" not in tool_result(out)


def test_people_counts_give_the_make_plan_target(env, default_plan, meat, veg):
    by_diners = three_people_turn(env, AT_LEAST_ONE_MEAT)["meal_target"]
    planned = say(
        env,
        "dinner for three, at least one meat dish",
        [
            make_plan_call({"brief": "Dinner for three.", "request": AT_LEAST_ONE_MEAT}),
            final_proposal([meat.id, veg.id]),
            AIMessage("Here."),
        ],
    )
    if "__interrupt__" in planned:
        (card,) = planned["__interrupt__"]
        me = self_diner(env.session)
        chosen = {"selected": [me.id], "headcount": 3, "others_answer": "none"}
        planned = resume(env, {card.id: chosen})
    assert planned["meal_target"] == by_diners


def test_people_counts_of_only_zeros_take_the_defaults(env, default_plan):
    # Only zeros stated: as make_plan, the meal takes the headcount's defaults, never empty.
    people = {"headcount": 3, "others_mentioned": True, "dishes": 0, "soups": 0}
    out = three_people_turn(env, people)
    target = out["meal_target"]
    assert (target["dishes"], target["soups"], target["from_defaults"]) == (2, 1, False)
    assert tool_result(out)["status"] == "changed"


def test_too_many_people_counts_change_no_count(env, default_plan):
    before = default_plan["meal_target"]
    out = three_people_turn(env, {"headcount": 3, "others_mentioned": True, "dishes": 13})
    payload = tool_result(out)
    assert payload == {"status": "unclear", "problem": "too_many"}
    assert out["meal_target"] == before
    assert out["current_plan"] == default_plan["current_plan"]
    assert out["constraints"]["headcount"] == 2


def test_two_to_three_people_then_plan_again(env, default_plan, meat, veg, soup):
    out = headcount_to(env, 3)
    payload = tool_result(out)
    assert payload["count_gaps"] == {"soups": 1}
    assert (out["current_plan"]["spec"]["dishes"], out["current_plan"]["spec"]["soups"]) == (2, 1)
    spec = stored_spec(out["plan_request"])
    assert (spec.dishes, spec.soups) == (2, 1)
    wanted = [meat.id, veg.id, soup.id]
    again = say(env, REPLAN_MESSAGE["en"], [final_proposal(wanted), AIMessage("Again.")])
    assert json.loads(tool_results(again, "apply_button")[-1].content)["status"] == "planned"
    planned = again["current_plan"]["spec"]
    assert (planned["dishes"], planned["soups"]) == (2, 1)
    assert sorted(ids(again["current_plan"])) == sorted(wanted)


def flow_requests(monkeypatch) -> list[dict]:
    """The request of every plan flow run from here on, in order."""
    sent: list[dict] = []
    build = engine.build_plan_flow

    def build_recording(deps):
        flow = build(deps)
        invoke = flow.invoke

        def record(flow_input, *args, **kwargs):
            sent.append(flow_input["request"])
            return invoke(flow_input, *args, **kwargs)

        flow.invoke = record
        return flow

    monkeypatch.setattr(engine, "build_plan_flow", build_recording)
    return sent


@pytest.mark.parametrize("diners_between", [False, True])
def test_plan_again_keeps_favourites(env, monkeypatch, meat, veg, diners_between):
    sent = flow_requests(monkeypatch)
    plan_state(env, [meat, veg], favourites="liked")
    assert sent[-1]["favourites"] == "liked"
    if diners_between:
        out = headcount_to(env, 2)
        assert tool_result(out)["status"] == "changed"
        assert out["request"]["favourites"] == "liked"
        assert out["plan_request"]["favourites"] == "liked"
    before = len(sent)
    again = say(env, REPLAN_MESSAGE["en"], [final_proposal([meat.id, veg.id]), AIMessage("Again.")])
    assert json.loads(tool_results(again, "apply_button")[-1].content)["status"] == "planned"
    assert len(sent) == before + 1 and sent[-1]["favourites"] == "liked"
    assert again["plan_request"]["favourites"] == "liked"


def test_three_to_five_people_keeps_the_soup(env, meat, veg, soup):
    request = {"headcount": 3, "others_mentioned": True}
    planned = say(
        env,
        "dinner for three",
        [
            make_plan_call({"brief": "Dinner for three.", "request": request}),
            final_proposal([meat.id, veg.id, soup.id]),
            AIMessage("Here."),
        ],
    )
    # Three people with others mentioned: the new plan asks who eats first.
    (card,) = planned["__interrupt__"]
    me = self_diner(env.session)
    planned = resume(
        env, {card.id: {"selected": [me.id], "headcount": 3, "others_answer": "none"}}
    )
    assert planned["constraints"]["headcount"] == 3
    out = headcount_to(env, 5)
    payload = tool_result(out)
    # Counts from the defaults: three to five people moves the dishes from two to three; the
    # soup stays one.
    assert payload["count_gaps"] == {"dishes": 1}
    assert (out["meal_target"]["dishes"], out["meal_target"]["soups"]) == (3, 1)
    spec = stored_spec(out["plan_request"])
    assert (spec.dishes, spec.soups) == (3, 1)


def test_people_facts_counts_replace_the_stored_counts(env, veg, meat):
    plan_state(env, [meat, veg], meat_dishes=1, vegetable_dishes=1)
    out = say(
        env,
        "my partner joins, three dishes",
        [diners_call(headcount=2, others_mentioned=True, dishes=3), AIMessage("Ok.")],
    )
    (card,) = out["__interrupt__"]
    me = self_diner(env.session)
    out = resume(env, {card.id: {"selected": [me.id], "headcount": 2, "others_answer": "none"}})
    stored = out["plan_request"]
    # The stated total replaces the whole count group: the old split is gone.
    assert stored["dishes"] == 3
    assert stored["meat_dishes"] is None and stored["vegetable_dishes"] is None
    assert not stored["soups"]
    assert tool_result(out)["count_gaps"] == {"dishes": 1}


def test_stored_sides_below_the_total_are_minimums(env, beef, veg):
    request = {
        "dishes": 2, "soups": 0, "meat_dishes": 1, "vegetable_dishes": 1,
        "headcount": 2, "others_mentioned": True,
    }
    planned = say(
        env,
        "dinner for two",
        [
            make_plan_call({"brief": "Dinner for two.", "request": request}),
            final_proposal([beef.id, veg.id]),
            AIMessage("Here."),
        ],
    )
    # Two people with others mentioned: the new plan asks who eats first.
    (card,) = planned["__interrupt__"]
    me = self_diner(env.session)
    resume(env, {card.id: {"selected": [me.id], "headcount": 2, "others_answer": "none"}})
    # The target "three dishes" set on the thread, then applied to the card by a rule change.
    three = {
        **SHORT_TARGET, "dishes": 3, "meat_dishes": 1, "vegetable_dishes": 1,
    }
    env.graph.update_state(env.config, {"meal_target": three})
    changed = say(
        env, "three dishes", [conditions_call(time_limit_min=120), AIMessage("Ok.")]
    )
    spec = changed["current_plan"]["spec"]
    # Two exact sides below the total: one dish of either kind is owed.
    assert (spec["dishes"], spec["meat_dishes"], spec["vegetable_dishes"]) == (3, 1, 1)
    out = headcount_to(env, 3)
    stored = out["plan_request"]
    # Stated counts: the new headcount adds no soup (decision 5).
    assert (stored["dishes"], stored["soups"]) == (3, 0)
    assert (stored["meat_dishes"], stored["vegetable_dishes"]) == (1, 1)
    assert stored["meat_bound"] == stored["vegetable_bound"] == "at_least"
    # A new meal from this request is no contradiction, and asks the same counts.
    parsed = ParsedRequest.model_validate(stored)
    assert request_problem(parsed) is None
    assert (stored_spec(stored).dishes, stored_spec(stored).soups) == (3, 0)


def test_second_headcount_move_keeps_a_stated_target(env, beef, meat, veg):
    short_thread(env, beef, meat, veg)
    first = headcount_to(env, 2)
    assert first["current_plan"]["meal_target"] == SHORT_TARGET
    out = headcount_to(env, 3)
    spec = out["current_plan"]["spec"]
    # Stated counts: neither move adds a dish or a soup; the missing meat dish stays.
    assert (spec["dishes"], spec["soups"]) == (3, 0)
    assert out["meal_target"] == SHORT_TARGET
    assert tool_result(out)["count_gaps"] == {"dishes": 1, "meat_dishes": 1}


def test_diner_card_proposes_no_own_allergy(env, alex, veg):
    # The rule call and the plan call go in separate messages (memory before the plan).
    request = {
        "headcount": 2,
        "others_mentioned": True,
        "dishes": 1,
        "self_rules": {"allergens": ["peanut"]},
        "friend_rules": [{"code": "Diner 2", "allergens": ["crustaceans"]}],
    }
    out = say(
        env,
        "我对花生过敏，和Alex吃饭",
        [
            calls(call("offer_allergy", {"food": "花生"})),
            make_plan_call({"brief": "Dinner with Alex.", "request": request}),
        ],
    )
    (card,) = out["__interrupt__"]
    assert card.value["kind"] == "diners"
    me = next(row for row in card.value["rows"] if row["is_self"])
    # `self_rules` takes only diet words: the user's own allergy stays with the memory line
    # that offered it, even when the model passes it to the plan tool.
    assert me["proposed"] == []
    friend_rows = [row for row in card.value["rows"] if not row["is_self"]]
    assert all(not p["memory_line"] for row in friend_rows for p in row["proposed"])


def test_change_diners_result_names_moved_allergens(env, veg):
    plan_state(env, [veg])
    guests = [{"allergens": ["peanut", "芒果"]}]
    out = say(
        env,
        "a friend is coming, allergic to peanuts and mango",
        [diners_call(headcount=2, others_mentioned=True, guests=guests), AIMessage("Ok.")],
    )
    (card,) = out["__interrupt__"]
    (guest,) = card.value["guests"]
    # The name outside the allergen list reaches the card as a food to avoid.
    (peanut, mango) = guest["proposed"]
    assert (peanut["rule_type"], peanut["allergen"]) == ("allergy", "peanut")
    assert mango["rule_type"] == "dietary restriction" and mango["allergen"] is None
    assert "芒果" in (mango["ingredient_name"], mango["text"])
    me = self_diner(env.session)
    chosen = {
        "selected": [me.id],
        "guests": [{"name": None, "rules": [peanut, mango]}],
        "headcount": 2,
    }
    out = resume(env, {card.id: chosen})
    assert tool_result(out)["not_on_allergen_list"] == ["芒果"]


def test_skipped_card_result_names_no_moved_allergen(env, veg):
    plan_state(env, [veg])
    guests = [{"allergens": ["芒果"]}]
    out = say(
        env,
        "a friend is coming, allergic to mango",
        [diners_call(headcount=2, others_mentioned=True, guests=guests), AIMessage("Ok.")],
    )
    (card,) = out["__interrupt__"]
    out = resume(env, {card.id: None})
    assert tool_result(out) == {"status": "skipped"}


@pytest.mark.parametrize("skip", [False, True])
def test_meal_avoid_inside_people_is_named_as_not_used(env, veg, skip):
    plan_state(env, [veg])
    people = {"headcount": 2, "others_mentioned": True, "meal_avoid": ["牛肉"]}
    out = say(env, "two of us, no beef tonight", [diners_call(**people), AIMessage("Ok.")])
    (card,) = out["__interrupt__"]
    me = self_diner(env.session)
    chosen = {"selected": [me.id], "headcount": 2, "others_answer": "none"}
    out = resume(env, {card.id: None if skip else chosen})
    payload = tool_result(out)
    assert payload["meal_avoid_not_used"] == ["牛肉"]
    assert payload["status"] == ("skipped" if skip else "changed")
    assert out["constraints"].get("meal_avoid", []) == []


def test_change_diners_result_has_no_empty_allergen_note(env, default_plan):
    out = headcount_to(env, 3)
    assert "not_on_allergen_list" not in tool_result(out)
    assert "meal_avoid_not_used" not in tool_result(out)


def test_make_plan_result_names_moved_allergens(env, veg, meat):
    request = {
        "headcount": 2,
        "others_mentioned": True,
        "guests": [{"allergens": ["芒果"]}],
    }
    out = say(
        env,
        "dinner with a friend who is allergic to mango",
        [
            make_plan_call({"brief": "Dinner for two.", "request": request}),
            final_proposal([meat.id, veg.id]),
            AIMessage("Here."),
        ],
    )
    (card,) = out["__interrupt__"]
    (guest,) = card.value["guests"]
    (mango,) = guest["proposed"]
    assert "芒果" in (mango["ingredient_name"], mango["text"])
    me = self_diner(env.session)
    chosen = {"selected": [me.id], "guests": [{"name": None, "rules": [mango]}], "headcount": 2}
    out = resume(env, {card.id: chosen})
    (result,) = tool_results(out, "make_plan")
    assert json.loads(result.content)["not_on_allergen_list"] == ["芒果"]


def test_change_diners_takes_own_diet_words_alone(env, veg):
    plan_state(env, [veg])
    # Only diet words are left in `self_rules`: the workflow's diner flow still reads them.
    out = say(
        env,
        "我吃素",
        [diners_call(self_rules={"diet_words": ["吃素"]}), AIMessage("Ok.")],
    )
    (card,) = out["__interrupt__"]
    (me,) = [row for row in card.value["rows"] if row["is_self"]]
    assert me["diet_words"] == ["吃素"]
    assert me["proposed"] == []


# An allergy that comes with a diner change (a joining diner's saved one, a joining guest's, one
# confirmed on the card for this meal) removes even a hand-added dish, as the workflow's people
# turn replaces a locked dish that breaks a diner rule (`build_frame`).


def save_rule_row(env, diner, **rule) -> None:
    env.session.add(DietaryRule(diner_id=diner.id, **rule))
    env.session.flush()


def hand_added_shrimp(env, shrimp, veg) -> None:
    plan_state(env, [veg])
    hand_edit(env, Add(recipe_id=shrimp.id))


def join(env, *diners, headcount: int = 2) -> dict:
    """`diners` eat with the user; the card is confirmed with their saved rules."""
    people = {"headcount": headcount, "others_mentioned": True}
    out = say(env, "more are coming", [diners_call(**people), AIMessage("Ok.")])
    (card,) = out["__interrupt__"]
    me = self_diner(env.session)
    chosen = {
        "selected": [me.id, *(d.id for d in diners)],
        "headcount": headcount,
        "others_answer": "none",
    }
    return resume(env, {card.id: chosen})


def test_joining_saved_allergy_removes_hand_added_dish(env, alex, shrimp, veg):
    save_rule_row(env, alex, **SHRIMP_ALLERGY)
    hand_added_shrimp(env, shrimp, veg)
    out = join(env, alex)
    payload = tool_result(out)
    assert payload["status"] == "changed"
    (removed,) = payload["removed"]
    assert (removed["recipe_id"], removed["reason"]) == (shrimp.id, "diner_rule")
    assert removed["rule"] == "Diner 2: crustaceans"
    assert payload["kept_conflicts"] == []
    assert ids(out["current_plan"]) == [veg.id]
    assert shrimp.id not in out["current_plan"]["locked"]


def test_joining_saved_allergy_keeps_dish_confirmed_for_that_conflict(env, alex, shrimp, veg):
    save_rule_row(env, alex, **SHRIMP_ALLERGY)
    plan_state(env, [veg])
    join(env, alex)
    # Alex eats, so the hand add asks; the user confirms that conflict.
    values = dict(env.graph.get_state(env.config).values)
    ctx = load_planning_context(env.session, meal_constraints(values))
    outcome, _ = apply_edit(env.session, ctx, values, Add(recipe_id=shrimp.id), "en")
    hand_edit(env, Add(recipe_id=shrimp.id, confirm=outcome.needs_confirmation))
    # Alex leaves, then joins again.
    join(env, headcount=1)
    out = join(env, alex)
    payload = tool_result(out)
    assert payload["removed"] == [] and payload["kept_conflicts"] == []
    assert shrimp.id in ids(out["current_plan"])


def test_saved_allergy_of_a_diner_already_eating_keeps_hand_added_dish(env, alex, shrimp, veg):
    hand_added_shrimp(env, shrimp, veg)
    join(env, alex)
    # Saved after Alex joined: the next diner change is not Alex joining.
    save_rule_row(env, alex, **SHRIMP_ALLERGY)
    out = join(env, alex, headcount=3)
    payload = tool_result(out)
    assert payload["removed"] == []
    assert [d["recipe_id"] for d in payload["kept_conflicts"]] == [shrimp.id]


def test_joining_saved_restriction_keeps_hand_added_dish(env, session, alex, shrimp, veg):
    shrimp_id = session.scalars(select(Ingredient.id).where(Ingredient.name_zh == "虾")).one()
    save_rule_row(env, alex, rule_type="dietary restriction", ingredient_id=shrimp_id)
    hand_added_shrimp(env, shrimp, veg)
    out = join(env, alex)
    payload = tool_result(out)
    assert payload["removed"] == []
    assert [d["recipe_id"] for d in payload["kept_conflicts"]] == [shrimp.id]
    assert sorted(ids(out["current_plan"])) == sorted([veg.id, shrimp.id])


def test_joining_saved_dislike_keeps_hand_added_dish(env, session, alex, shrimp, veg):
    shrimp_id = session.scalars(select(Ingredient.id).where(Ingredient.name_zh == "虾")).one()
    save_rule_row(env, alex, rule_type="dislike", ingredient_id=shrimp_id)
    hand_added_shrimp(env, shrimp, veg)
    out = join(env, alex)
    payload = tool_result(out)
    assert payload["removed"] == []
    assert sorted(ids(out["current_plan"])) == sorted([veg.id, shrimp.id])


def test_offered_allergy_keeps_hand_added_dish(env, shrimp, veg):
    hand_added_shrimp(env, shrimp, veg)
    # The user does not eat yet, so the offer marks no conflict on the dish; then joins, with
    # the allergy still only offered.
    constraints = env.graph.get_state(env.config).values["constraints"]
    env.graph.update_state(env.config, {"constraints": {**constraints, "diner_ids": []}})
    say(env, "我对虾过敏", [calls(call("offer_allergy", {"food": "虾"})), AIMessage("Ok.")])
    out = join(env, headcount=1)
    payload = tool_result(out)
    assert payload["removed"] == []
    assert [d["recipe_id"] for d in payload["kept_conflicts"]] == [shrimp.id]
    assert shrimp.id in ids(out["current_plan"])


def assert_shrimp_removed(env, out, veg, shrimp, who: str) -> None:
    payload = tool_result(out)
    assert payload["status"] == "changed"
    (removed,) = payload["removed"]
    assert (removed["recipe_id"], removed["reason"]) == (shrimp.id, "diner_rule")
    assert removed["rule"] == f"{who}: crustaceans"
    assert payload["kept_conflicts"] == []
    assert ids(out["current_plan"]) == [veg.id]


def test_joining_guest_allergy_removes_hand_added_dish(env, shrimp, veg):
    hand_added_shrimp(env, shrimp, veg)
    guests = [{"allergens": ["crustaceans"]}]
    out = say(
        env,
        "a friend is coming, allergic to shrimp",
        [diners_call(headcount=2, others_mentioned=True, guests=guests), AIMessage("Ok.")],
    )
    (card,) = out["__interrupt__"]
    me = self_diner(env.session)
    chosen = {
        "selected": [me.id],
        "guests": [{"name": None, "rules": [SHRIMP_ALLERGY]}],
        "headcount": 2,
    }
    out = resume(env, {card.id: chosen})
    (key,) = out["settled_diners"]["guest_names"]
    assert_shrimp_removed(env, out, veg, shrimp, out["diner_labels"]["labels"][key])


def test_this_meal_allergy_confirmed_on_the_card_removes_hand_added_dish(env, alex, shrimp, veg):
    plan_state(env, [veg])
    # Alex already eats; the allergy stated now is confirmed for this meal only.
    join(env, alex)
    values = dict(env.graph.get_state(env.config).values)
    assert alex.id in values["constraints"]["diner_ids"]
    hand_edit(env, Add(recipe_id=shrimp.id))
    card = alex_joins(env, alex)
    out = confirm_alex(env, card, alex)
    assert_shrimp_removed(env, out, veg, shrimp, "Diner 2")
    assert session_rules(env, alex) == []


def session_rules(env, diner) -> list:
    query = select(DietaryRule).where(DietaryRule.diner_id == diner.id)
    return list(env.session.scalars(query))


def test_joining_allergy_removes_dish_kept_against_another_conflict(
    env, session, alex, shrimp, veg
):
    shrimp_id = session.scalars(select(Ingredient.id).where(Ingredient.name_zh == "虾")).one()
    save_rule_row(
        env, self_diner(session), rule_type="dietary restriction", ingredient_id=shrimp_id
    )
    save_rule_row(env, alex, **SHRIMP_ALLERGY)
    plan_state(env, [veg])
    values = dict(env.graph.get_state(env.config).values)
    ctx = load_planning_context(env.session, meal_constraints(values))
    outcome, _ = apply_edit(env.session, ctx, values, Add(recipe_id=shrimp.id), "en")
    hand_edit(env, Add(recipe_id=shrimp.id, confirm=outcome.needs_confirmation))
    out = join(env, alex)
    # The override covers Diner 1's restriction, not Diner 2's allergy.
    assert_shrimp_removed(env, out, veg, shrimp, "Diner 2")


def test_allergy_saved_on_the_card_for_a_diner_already_eating_removes_hand_added_dish(
    env, alex, shrimp, veg
):
    plan_state(env, [veg])
    join(env, alex)
    hand_edit(env, Add(recipe_id=shrimp.id))
    card = alex_joins(env, alex)
    me = self_diner(env.session)
    stated = {alex.id: [{**SHRIMP_ALLERGY, "save": True}]}
    out = resume(env, {card.id: {"selected": [me.id, alex.id], "stated": stated, "headcount": 2}})
    assert_shrimp_removed(env, out, veg, shrimp, "Diner 2")
    assert [r.allergen for r in session_rules(env, alex)] == ["crustaceans"]
