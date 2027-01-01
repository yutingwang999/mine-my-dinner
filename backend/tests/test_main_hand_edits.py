"""Hand edits on the plan card of an agent thread move the meal target as the user decided
(dish counts design, decisions 2 and 11, "Who calls it"): a dish added by hand fills a gap or
raises the target, a dish removed by hand takes a surplus or lowers it, and Restore and Keep
take the target of the version they bring back."""

import pytest
from langchain_core.messages import AIMessage

from minemydinner.agent import edits
from minemydinner.agent.edits import Add, Keep, Remove, Restore, apply_edit
from minemydinner.agent.default_table import BUILTIN_TABLE
from minemydinner.agent.main.counts import (
    CountProblem,
    SetCounts,
    apply_count_change,
    count_view,
    current_target,
)
from minemydinner.agent.main.plan_counts import present_counts
from minemydinner.agent.plan_card import meal_constraints
from minemydinner.planning.context import load_planning_context
from minemydinner.agent.saving_flow import save_newest
from tests.planningfakes import L, make_recipe, rule, self_diner
from tests.recipefakes import seeded  # noqa: F401
from tests.test_main_conditions import (  # noqa: F401
    beef,
    conditions_call,
    greens,
    ids,
    plan_state,
)
from tests.test_main_engine import env, meat, say, veg  # noqa: F401


def edit(env, values: dict, action) -> tuple[dict, dict]:
    """Apply a hand edit as the card's buttons do; returns the update and the new values."""
    ctx = load_planning_context(env.session, meal_constraints(values))
    _, update = apply_edit(env.session, ctx, values, action, "en")
    return update, {**values, **update}


def gaps(values: dict) -> dict:
    card = values["current_plan"]
    view = count_view(current_target(values), values["spec"], [r["dish_type"] for r in card["recipes"]])
    return view["count_gaps"]


def test_hand_remove_lowers_the_target(env, beef, meat, veg):
    values = plan_state(env, [beef, meat, veg])
    assert values["meal_target"]["dishes"] == 3
    update, after = edit(env, values, Remove(recipe_id=veg.id))
    # "删掉就是少做一道": the meal is one dish smaller, and the free side the edit named is stated.
    target = update["meal_target"]
    assert target["dishes"] == 2
    assert (target["vegetable_dishes"], target["vegetable_bound"]) == (0, "at_most")
    assert target["meat_dishes"] is None and target["from_defaults"] is False
    card = update["current_plan"]
    assert card["meal_target"] == target
    assert update["spec"]["dishes"] == 2 and card["spec"] == update["spec"]
    assert update["plan_request"]["dishes"] == 2
    # No gap on the card: the dish removed is not asked for again.
    assert card["count_notes"] == []
    assert gaps(after) == {}


def test_hand_add_fills_the_gap(env, beef, veg, greens):
    plan_state(env, [beef, veg])
    short = say(env, "no beef", [conditions_call(avoid_add=["牛肉"]), AIMessage("Ok.")])
    values = dict(env.graph.get_state(env.config).values)
    assert ids(short["current_plan"]) == [veg.id]
    assert gaps(values) == {"dishes": 1}
    before = values["meal_target"]
    update, after = edit(env, values, Add(recipe_id=greens.id))
    # The vegetable dish fills the gap the rule left: the target stays.
    assert update["meal_target"] == before
    assert update["current_plan"]["meal_target"] == before
    assert update["spec"]["dishes"] == 2
    assert "plan_request" not in update
    assert update["current_plan"]["count_notes"] == []
    assert gaps(after) == {}


def test_hand_add_grows_the_target(env, beef, meat, veg):
    values = plan_state(env, [beef, veg])
    update, after = edit(env, values, Add(recipe_id=meat.id))
    # No gap to fill: the meal grows by one meat dish.
    target = update["meal_target"]
    assert target["dishes"] == 3
    assert (target["meat_dishes"], target["meat_bound"]) == (2, "at_least")
    assert update["current_plan"]["meal_target"] == target
    assert (update["spec"]["dishes"], update["spec"]["meat_dishes"]) == (3, 2)
    assert update["current_plan"]["count_notes"] == []
    assert gaps(after) == {}


def test_restore_brings_back_the_version_target(env, beef, meat, veg):
    values = plan_state(env, [beef, meat, veg])
    version = values["meal_target"]
    _, edited = edit(env, values, Remove(recipe_id=veg.id))
    assert edited["meal_target"]["dishes"] == 2
    update, after = edit(env, edited, Restore())
    assert ids(after["current_plan"]) == [beef.id, meat.id, veg.id]
    # The restored version's target, not the edited one.
    assert update["meal_target"] == version
    assert update["current_plan"]["meal_target"] == version
    assert update["spec"]["dishes"] == 3
    assert update["current_plan"]["spec"] == update["spec"]
    assert update["plan_request"]["dishes"] == 3
    assert gaps(after) == {}


def test_keep_carries_the_target(env, beef, meat, veg):
    values = plan_state(env, [beef, meat, veg])
    version = values["meal_target"]
    _, edited = edit(env, values, Remove(recipe_id=veg.id))
    lowered = edited["meal_target"]
    # Keep on the edited card (its conflict gone): the edited target stays.
    update, after = edit(env, edited, Keep(recipe_id=meat.id))
    assert update["meal_target"] == lowered
    assert update["current_plan"]["meal_target"] == lowered
    assert update["spec"]["dishes"] == 2
    # Keep on a restored card with its conflict gone: the card is the version's again, with
    # the version's target even when the thread's target has moved since.
    _, restored = edit(env, after, Restore())
    moved = {**version, "dishes": 5}
    restored = {**restored, "meal_target": moved}
    update, _ = edit(env, restored, Keep(recipe_id=meat.id))
    assert update["current_plan"]["edited"] is False
    assert update["meal_target"] == version != moved
    assert update["current_plan"]["meal_target"] == version
    assert update["spec"]["dishes"] == 3
    assert update["plan_request"]["dishes"] == 3


def blocked_after_hand_add(env, beef, veg) -> tuple[dict, dict]:
    """A beef dish added by hand, then a rule against beef: the save is blocked and the card
    is written back with the new conflict marked (`recheck`). Returns the state and the
    target the hand add left."""
    values = plan_state(env, [veg])
    _, values = edit(env, values, Add(recipe_id=beef.id))
    grown = values["meal_target"]
    assert grown["dishes"] == 2
    rule(env.session, self_diner(env.session).id, "dietary restriction", ingredient="牛肉")
    outcome = save_newest(env.session, "main-1", values, "en")
    assert outcome.status == "blocked" and outcome.rewritten
    values = {**values, **outcome.update}
    card = values["current_plan"]
    assert [c["recipe_id"] for c in card["edit"]["conflicts"]] == [beef.id]
    assert card["meal_target"] == grown and values["meal_target"] == grown
    return values, grown


def test_keep_after_a_blocked_save(env, beef, veg):
    values, grown = blocked_after_hand_add(env, beef, veg)
    ctx = load_planning_context(env.session, meal_constraints(values))
    asked, _ = apply_edit(env.session, ctx, values, Keep(recipe_id=beef.id), "en")
    assert [c.recipe_id for c in asked.needs_confirmation] == [beef.id]
    update, after = edit(env, values, Keep(recipe_id=beef.id, confirm=asked.needs_confirmation))
    # Keeping the dish moves no count.
    assert after["current_plan"]["edit"]["conflicts"] == []
    assert update["meal_target"] == grown
    assert update["current_plan"]["meal_target"] == grown
    assert "plan_request" not in update


def test_remove_after_a_blocked_save(env, beef, veg):
    values, grown = blocked_after_hand_add(env, beef, veg)
    update, after = edit(env, values, Remove(recipe_id=beef.id))
    # The dish added by hand is removed by hand: the meal is one dish again.
    assert ids(after["current_plan"]) == [veg.id]
    assert update["meal_target"]["dishes"] == 1
    assert update["current_plan"]["meal_target"] == update["meal_target"]
    assert update["spec"]["dishes"] == 1
    assert gaps(after) == {}


def test_hand_remove_never_empties_the_meal(env, beef, veg):
    values = plan_state(env, [beef, veg])
    _, one = edit(env, values, Remove(recipe_id=beef.id))
    assert one["meal_target"]["dishes"] == 1
    update, after = edit(env, one, Remove(recipe_id=veg.id))
    # The last dish removed: the meal still asks for one dish, shown as a gap. The meat side
    # the first removal stated (none) leaves a vegetable dish.
    assert after["current_plan"]["recipes"] == []
    assert update["meal_target"] == one["meal_target"]
    assert update["spec"]["dishes"] == 1
    assert gaps(after) == {"dishes": 1, "vegetable_dishes": 1}


def test_count_problem_keeps_the_target(env, monkeypatch, beef, meat, veg):
    values = plan_state(env, [beef, veg])
    before = values["meal_target"]

    def refuse(*_args, **_kwargs):
        raise CountProblem("too_many")

    monkeypatch.setattr(edits, "apply_count_change", refuse)
    update, after = edit(env, values, Add(recipe_id=meat.id))
    # A hand edit is never refused for counts: the dish is added and the plan is one over.
    assert ids(after["current_plan"]) == [beef.id, veg.id, meat.id]
    assert update["meal_target"] == before
    assert update["spec"]["dishes"] == 2
    assert "plan_request" not in update


def test_seeded_first_plan_carries_the_thread_target(env, beef, meat, veg):
    # The planning evaluation's fixed first plan (`replace_first_plan`) on an agent thread: the
    # seeded card keeps the thread's target (the user's request, not the dishes shown), so a
    # hand edit, Restore and a condition change after it work as on a planned card.
    from minemydinner.evaluation.planning import AgentRunner
    from minemydinner.evaluation.revise_eval import replace_first_plan
    from tests.planningfakes import rollback_session_factory

    values = plan_state(env, [beef, meat, veg])
    target = values["meal_target"]
    runner = AgentRunner(env.graph, env.context())
    factory = rollback_session_factory(env.session)
    # Two dishes seeded for a three-dish request: the card shows the gap, the target stays.
    replace_first_plan(runner, factory, env.config, [beef.title, veg.title], "en")
    seeded_values = dict(env.graph.get_state(env.config).values)
    card = seeded_values["current_plan"]
    assert ids(card) == [beef.id, veg.id]
    assert card["meal_target"] == target == seeded_values["meal_target"]
    assert seeded_values["plan_versions"][-1]["meal_target"] == target
    reply_id = edits.newest_reply_id(seeded_values)
    assert seeded_values["reply_plans"][reply_id]["meal_target"] == target
    assert gaps(seeded_values) == {"dishes": 1}
    update, after = edit(env, seeded_values, Remove(recipe_id=veg.id))
    assert ids(after["current_plan"]) == [beef.id]
    assert update["meal_target"] == after["current_plan"]["meal_target"]
    assert update["meal_target"]["dishes"] == 2
    # Restore brings back the seeded card's target.
    update, _ = edit(env, after, Restore())
    assert update["meal_target"] == target
    assert update["current_plan"]["meal_target"] == target


def test_uncounted_dish_only_ends_the_defaults(env, veg):
    values = plan_state(env, [veg])
    rice = make_recipe(env.session, "白米饭", "staple food", [L("小白菜")])
    update, _ = edit(env, values, Add(recipe_id=rice.id))
    assert update["meal_target"]["staples"] == 1
    sauce = make_recipe(env.session, "蘸料", "other", [L("小白菜")])
    update, _ = edit(env, values, Add(recipe_id=sauce.id))
    assert update["meal_target"] == {**values["meal_target"], "from_defaults": False}


def test_hand_edits_same_after_set_bound(env, beef, meat, veg):
    # A target whose side was set "at least" moves by hand edits as any stated side does.
    values = plan_state(env, [beef, veg])
    bounded = apply_count_change(
        current_target(values),
        SetCounts(meat_dishes=1, meat_bound="at_least"),
        present_counts(values["current_plan"]["recipes"]),
        BUILTIN_TABLE,
    )
    values = {**values, "meal_target": bounded.model_dump(mode="json")}
    update, _ = edit(env, values, Add(recipe_id=meat.id))
    target = update["meal_target"]
    assert (target["dishes"], target["meat_dishes"], target["meat_bound"]) == (3, 2, "at_least")


def test_emptied_by_hand_card_offers_no_buttons(env, beef, veg):
    values = plan_state(env, [beef, veg])
    _, values = edit(env, values, Remove(recipe_id=beef.id))
    update, _ = edit(env, values, Remove(recipe_id=veg.id))
    assert update["current_plan"]["recipes"] == []
    assert update["current_plan"]["next_actions"] == []


@pytest.mark.parametrize(("chat_engine", "has_buttons"), [("agent", False), ("workflow", True)])
def test_restored_card_with_every_dish_gone(env, session, beef, veg, chat_engine, has_buttons):
    # Restore rebuilds the planned version from the library; with its dishes deleted the
    # card is empty. Only the agent's card loses its buttons.
    values = plan_state(env, [beef, veg])
    _, values = edit(env, {**values, "engine": chat_engine}, Remove(recipe_id=beef.id))
    session.delete(beef)
    session.delete(veg)
    session.flush()
    update, _ = edit(env, values, Restore())
    card = update["current_plan"]
    assert card["recipes"] == []
    assert bool(card["next_actions"]) is has_buttons
