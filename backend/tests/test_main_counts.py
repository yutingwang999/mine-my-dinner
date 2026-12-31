"""The counts module of the main agent: the meal's target, the one function that changes it, and
the gaps and surplus of a plan against it. Pure: no model and no database."""

import pytest
from pydantic import ValidationError

from minemydinner.agent.default_table import BUILTIN_TABLE
from minemydinner.agent.main.counts import (
    AddCounts,
    CountProblem,
    FewerDishes,
    HandAdd,
    HandRemove,
    HeadcountChange,
    MealTarget,
    RelaxSplit,
    RemoveCounts,
    SetCounts,
    SwapSide,
    apply_count_change,
    count_view,
    request_counts,
    spec_with_target,
    target_from_spec,
)
from minemydinner.planning.composition import ranges_for
from minemydinner.planning.validate import PlanSpec


def target(dishes, meat=None, veg=None, meat_bound=None, veg_bound=None, from_defaults=False, **extra):
    """A target; a stated side with no bound given is exact."""
    return MealTarget(
        dishes=dishes,
        meat_dishes=meat,
        vegetable_dishes=veg,
        meat_bound=meat_bound or ("exact" if meat is not None else None),
        vegetable_bound=veg_bound or ("exact" if veg is not None else None),
        from_defaults=from_defaults,
        **extra,
    )


def present(meat=0, veg=0, soups=0, staples=0, desserts=0, snacks=0):
    """The present counts of a plan, keyed like `count_categories`."""
    return {
        "dishes": meat + veg,
        "soups": soups,
        "meat_dishes": meat,
        "vegetable_dishes": veg,
        "staples": staples,
        "desserts": desserts,
        "snacks": snacks,
    }


def apply(t, op, now=None, table=BUILTIN_TABLE):
    return apply_count_change(t, op, now if now is not None else present(), table)


# The spec's table of relative changes (decision 3), from 3 dishes: 1 meat, 2 vegetable.


def test_add_meat_grows_the_total():
    out = apply(target(3, 1, 2), AddCounts(category="meat_dishes"), present(1, 2))
    assert out == target(4, 2, 2)


def test_remove_vegetable_shrinks_the_total():
    out = apply(target(3, 1, 2), RemoveCounts(category="vegetable_dishes"), present(1, 2))
    assert out == target(2, 1, 1)


def test_swap_keeps_the_total():
    out = apply(target(3, 1, 2), SwapSide(to="meat_dishes"), present(1, 2))
    assert out == target(3, 2, 1)


def test_swap_with_a_free_split_starts_from_the_plan():
    out = apply(target(3), SwapSide(to="vegetable_dishes"), present(2, 1))
    assert out == target(3, 1, 2)


def test_swap_without_the_other_side_is_refused():
    with pytest.raises(CountProblem) as caught:
        apply(target(2, 2, 0), SwapSide(to="meat_dishes"), present(2, 0))
    assert caught.value.code == "no_split"


def test_add_soup():
    out = apply(target(3, 1, 2), AddCounts(category="soups"), present(1, 2))
    assert out == target(3, 1, 2, soups=1)


def test_set_total_frees_the_split():
    out = apply(target(3, 1, 2), SetCounts(dishes=4), present(1, 2))
    assert out == target(4)


def test_set_from_defaults_zeroes_unnamed():
    out = apply(target(2, soups=1, from_defaults=True), SetCounts(dishes=4), present(1, 1, soups=1))
    assert out == target(4, soups=0)


def test_set_sides_without_a_total_sum_them():
    out = apply(target(2, soups=1, from_defaults=True), SetCounts(meat_dishes=1, vegetable_dishes=2))
    assert out == target(3, 1, 2)
    # A side kept from the target counts in the sum.
    assert apply(target(3, 1, 2), SetCounts(meat_dishes=2)) == target(4, 2, 2)


def test_set_sides_with_a_total_keep_both():
    out = apply(target(3), SetCounts(dishes=4, meat_dishes=1, vegetable_dishes=1))
    assert out == target(4, 1, 1)
    # A side the set leaves out is freed with the new total.
    assert apply(target(3, 1, 2), SetCounts(dishes=4, meat_dishes=2)) == target(4, 2)


def test_add_side_with_free_split():
    out = apply(target(3), AddCounts(category="meat_dishes"), present(1, 2))
    assert out == target(4, 2, meat_bound="at_least")


def test_remove_side_with_free_split():
    out = apply(target(3), RemoveCounts(category="vegetable_dishes"), present(1, 2))
    assert out == target(2, veg=1, veg_bound="at_most")


def test_remove_free_side_on_a_short_plan():
    # The free vegetable side starts from its range (3 - 1 = 2), not from the short plan's 0.
    out = apply(target(3, 1), RemoveCounts(category="vegetable_dishes"), present(1, 0))
    assert out == target(2, 1, 1, veg_bound="at_most")


def test_remove_free_side_keeps_ranges_valid():
    out = apply(target(4, 2), RemoveCounts(category="vegetable_dishes"), present(2, 1))
    assert out == target(3, 2, 1, veg_bound="at_most")
    ranges = ranges_for(3, 2, "exact", 1, "at_most")
    assert all(low <= high for low, high in ranges.values())


def test_an_empty_side_range_is_refused():
    # No op reaches empty ranges from a valid target (the clip and the free-side start prevent
    # it), so the check is shown on a target that already has them: at most 1 + 1 of 3 dishes.
    broken = target(3, 1, 1, meat_bound="at_most", veg_bound="at_most")
    with pytest.raises(CountProblem) as caught:
        apply(broken, AddCounts(category="soups"))
    assert caught.value.code == "split_conflict"


def test_add_total_frees_the_split():
    assert apply(target(3, 1, 2), AddCounts(category="dishes", n=2)) == target(5)


def test_sides_never_pass_the_total():
    # The swapped-to side keeps its place; the other side is lowered first.
    out = apply(target(2), SwapSide(to="meat_dishes"), present(2, 1))
    assert out == target(2, 2, 0)
    # A set naming sides above its total is refused, not clipped (the user's numbers
    # contradict).
    with pytest.raises(CountProblem) as caught:
        apply(target(3), SetCounts(dishes=2, meat_dishes=2, vegetable_dishes=1))
    assert caught.value.code == "split_conflict"
    with pytest.raises(CountProblem) as caught:
        apply(target(3), SetCounts(dishes=2, meat_dishes=3))
    assert caught.value.code == "split_conflict"
    # An added side keeps its count and the other side is lowered.
    out = apply(target(3, veg=3), AddCounts(category="meat_dishes"), present(1, 2))
    assert out == target(4, 2, 2, meat_bound="at_least")
    # A removal lowers a side above the new total to the total.
    out = apply(
        target(3, 3, meat_bound="at_least"),
        RemoveCounts(category="vegetable_dishes"),
        present(2, 1),
    )
    assert out == target(2, 2, 0, meat_bound="at_least", veg_bound="at_most")


def test_fewer_dishes_takes_the_short_side():
    out = apply(target(3, 2, 1), FewerDishes(), present(1, 1))
    assert out == target(2, 1, 1)


def test_fewer_dishes_without_gap_bounds_both():
    out = apply(target(3, 2, 1), FewerDishes(), present(2, 1))
    assert out == target(2, 2, 1, meat_bound="at_most", veg_bound="at_most")


def test_fewer_dishes_with_a_free_split_keeps_it_free():
    assert apply(target(3), FewerDishes(), present(2, 1)) == target(2)


def test_fewer_dishes_at_one_is_unchanged():
    t = target(1, 1)
    assert apply(t, FewerDishes(), present(1)) == t
    t = target(1, soups=1)
    assert apply(t, FewerDishes(), present(1, soups=1)) == t


def test_relax_split_keeps_the_total():
    out = apply(target(3, 2, 1, soups=1), RelaxSplit(), present(1, 1, soups=1))
    assert out == target(3, soups=1)


def test_hand_add_fills_a_gap():
    t = target(3, 1, 2)
    assert apply(t, HandAdd(dish_type="vegetable dish"), present(1, 1)) == t
    # A free split: a dish of either side fills the total's gap.
    assert apply(target(3), HandAdd(dish_type="meat dish"), present(1, 1)) == target(3)
    t = target(2, soups=1)
    assert apply(t, HandAdd(dish_type="soup"), present(1, 1)) == t


def test_hand_add_fills_a_total_gap_with_a_stated_side():
    t = target(3, 1, meat_bound="at_least")
    assert apply(t, HandAdd(dish_type="meat dish"), present(1, 1)) == t


def test_hand_add_veg_fills_a_total_gap():
    t = target(4, 1, meat_bound="at_least")
    assert apply(t, HandAdd(dish_type="vegetable dish"), present(1, 1)) == t


def test_hand_remove_takes_a_total_surplus_with_a_stated_side():
    t = target(3, 1, meat_bound="at_most")
    assert apply(t, HandRemove(dish_type="vegetable dish"), present(1, 3)) == t


def test_hand_add_without_gap_grows():
    out = apply(target(3, 1, 2), HandAdd(dish_type="meat dish"), present(1, 2))
    assert out == target(4, 2, 2)
    # The total has a gap, but the meat side is full: the dish raises the target.
    assert apply(target(3, 1, 2), HandAdd(dish_type="meat dish"), present(1, 1)) == target(4, 2, 2)
    assert apply(target(3), HandAdd(dish_type="soup"), present(1, 2)) == target(3, soups=1)


def test_hand_add_states_a_free_side():
    out = apply(target(3), HandAdd(dish_type="meat dish"), present(1, 2))
    assert out == target(4, 2, meat_bound="at_least")


def test_hand_remove_states_a_free_side():
    out = apply(target(3), HandRemove(dish_type="vegetable dish"), present(1, 2))
    assert out == target(2, veg=1, veg_bound="at_most")


def test_hand_edits_of_uncounted_dishes_only_end_defaults():
    t = target(2, from_defaults=True)
    assert apply(t, HandAdd(dish_type="other"), present(1, 1)) == target(2)
    assert apply(t, HandRemove(dish_type="other"), present(1, 1)) == target(2)
    # A drink added by hand is a hand edit: a later headcount change leaves the target alone.
    edited = apply(t, HandAdd(dish_type="other"), present(1, 1))
    assert apply(edited, HeadcountChange(old=2, new=5), present(1, 1)) == target(2)


def test_hand_remove_takes_a_surplus():
    t = target(2)
    assert apply(t, HandRemove(dish_type="vegetable dish"), present(1, 2)) == t
    t = target(3, 1, 2)
    assert apply(t, HandRemove(dish_type="meat dish"), present(2, 1)) == t


def test_hand_remove_without_surplus_shrinks():
    out = apply(target(3, 1, 2), HandRemove(dish_type="vegetable dish"), present(1, 2))
    assert out == target(2, 1, 1)
    assert apply(target(3, soups=1), HandRemove(dish_type="soup"), present(1, 2, soups=1)) == target(3)


def test_hand_remove_never_drops_below_one():
    t = target(1, 1)
    assert apply(t, HandRemove(dish_type="meat dish"), present(1)) == t
    t = target(1, soups=0)
    assert apply(t, HandRemove(dish_type="vegetable dish"), present(0, 1)) == t


def test_headcount_moves_only_defaults():
    t = target(2, soups=0, from_defaults=True)
    out = apply(t, HeadcountChange(old=2, new=3), present(1, 1))
    assert out == target(2, soups=1, from_defaults=True)
    stated = target(2, 1, 1)
    assert apply(stated, HeadcountChange(old=2, new=3), present(1, 1)) == stated
    table = ((1, 0), (2, 0), (3, 0), (2, 1), (3, 1), (3, 1))
    out = apply(t, HeadcountChange(old=2, new=3), present(1, 1), table)
    assert out == target(3, soups=0, from_defaults=True)


def test_ops_refuse_an_empty_or_oversized_meal():
    cases = [
        (target(1), RemoveCounts(category="dishes"), "empty_meal"),
        (target(2, soups=1, from_defaults=True), SetCounts(soups=0), "empty_meal"),
        (target(3), AddCounts(category="soups", n=10), "too_many"),
        (target(3), SetCounts(dishes=13), "too_many"),
        (target(3), RemoveCounts(category="soups"), "below_zero"),
        (target(3, 1, 2), RemoveCounts(category="meat_dishes", n=2), "below_zero"),
        (target(3), RemoveCounts(category="meat_dishes"), "below_zero"),
    ]
    for t, op, code in cases:
        with pytest.raises(CountProblem) as caught:
            apply(t, op, present())
        assert caught.value.code == code, op


def test_every_op_but_headcount_ends_defaults():
    t = target(2, soups=1, from_defaults=True)
    now = present(1, 1, soups=1)
    ops = [
        SetCounts(dishes=3),
        AddCounts(category="soups"),
        RemoveCounts(category="soups"),
        SwapSide(to="meat_dishes"),
        FewerDishes(),
        RelaxSplit(),
        HandAdd(dish_type="meat dish"),
        HandRemove(dish_type="soup"),
    ]
    for op in ops:
        assert apply(t, op, now).from_defaults is False, op
    assert apply(t, HeadcountChange(old=3, new=2), now).from_defaults is True


def test_spec_with_target_round_trip():
    spec = PlanSpec(
        mode="shopping",
        dishes=3,
        soups=1,
        meat_dishes=1,
        meat_bound="at_least",
        time_limit_min=40,
        must_use=["鸡蛋"],
    ).model_dump()
    t = target_from_spec(spec, from_defaults=False)
    assert t == target(3, 1, meat_bound="at_least", soups=1)
    assert spec_with_target(spec, t) == spec
    changed = spec_with_target(spec, target(4, 2, 2, desserts=1))
    assert changed == {
        **spec,
        "dishes": 4,
        "soups": 0,
        "meat_dishes": 2,
        "vegetable_dishes": 2,
        "meat_bound": "exact",
        "vegetable_bound": "exact",
        "desserts": 1,
    }
    # A stated side with no bound reads as exact.
    loose = {**spec, "meat_bound": None}
    assert target_from_spec(loose, from_defaults=True).meat_bound == "exact"


def test_request_counts_states_the_target():
    assert request_counts(target(2, soups=1, from_defaults=True)) == {}
    assert request_counts(target(3, 1, meat_bound="at_least")) == {
        "dishes": 3,
        "soups": 0,
        "meat_dishes": 1,
        "vegetable_dishes": None,
        "meat_bound": "at_least",
        "vegetable_bound": None,
        "staples": 0,
        "desserts": 0,
        "snacks": 0,
    }


def test_count_view_reports_gap_and_surplus():
    spec = PlanSpec(mode="fridge_only", dishes=2, soups=0).model_dump()
    t = target(3, 1, 2, soups=1)
    view = count_view(t, spec, ["meat dish", "meat dish", "vegetable dish", "other"])
    assert view == {
        "target": {
            "dishes": 3,
            "soups": 1,
            "meat_dishes": 1,
            "meat_bound": "exact",
            "vegetable_dishes": 2,
            "vegetable_bound": "exact",
        },
        "target_from_defaults": False,
        "present": {"dishes": 3, "meat_dishes": 2, "vegetable_dishes": 1},
        "count_gaps": {"soups": 1, "vegetable_dishes": 1},
        "count_surplus": {"meat_dishes": 1},
    }
    view = count_view(target(2, from_defaults=True), spec, ["meat dish"])
    assert view["target"] == {"dishes": 2}
    assert view["target_from_defaults"] is True
    assert view["count_gaps"] == {"dishes": 1}
    assert view["count_surplus"] == {}


@pytest.mark.parametrize("bound", ["at_least", "at_most"])
def test_set_bounded_side_keeps_the_total(bound):
    out = apply(target(3), SetCounts(meat_dishes=1, meat_bound=bound))
    assert out == target(3, meat=1, meat_bound=bound)


def test_set_at_least_meat_bound():
    out = apply(target(3), SetCounts(meat_dishes=1, meat_bound="at_least"))
    assert (out.dishes, out.meat_dishes, out.meat_bound) == (3, 1, "at_least")
    assert out.vegetable_dishes is None


def test_set_at_least_above_the_total_raises_it():
    out = apply(target(3, 1, 2), SetCounts(meat_dishes=2, meat_bound="at_least"))
    assert out == target(4, 2, 2, meat_bound="at_least")


def test_set_bound_beside_a_total():
    out = apply(target(3), SetCounts(dishes=2, meat_dishes=1, meat_bound="at_least"))
    assert out == target(2, meat=1, meat_bound="at_least")
    # Two "at most" sides may sum above the total.
    both = apply(
        target(3),
        SetCounts(
            dishes=3,
            meat_dishes=2,
            meat_bound="at_most",
            vegetable_dishes=2,
            vegetable_bound="at_most",
        ),
    )
    assert both == target(3, 2, 2, meat_bound="at_most", veg_bound="at_most")


def test_set_bound_reads_an_at_most_side_as_no_minimum():
    before = target(3, veg=3, veg_bound="at_most")
    out = apply(before, SetCounts(meat_dishes=1, meat_bound="at_least"))
    assert out == target(3, 1, 3, meat_bound="at_least", veg_bound="at_most")


@pytest.mark.parametrize(
    ("before", "op", "after"),
    [
        (
            target(4),
            SetCounts(
                meat_dishes=1,
                meat_bound="at_most",
                vegetable_dishes=1,
                vegetable_bound="at_most",
            ),
            target(2, 1, 1, meat_bound="at_most", veg_bound="at_most"),
        ),
        (
            target(4, meat=1),
            SetCounts(vegetable_dishes=1, vegetable_bound="at_most"),
            target(2, 1, 1, veg_bound="at_most"),
        ),
    ],
)
def test_set_upper_bounds_on_both_sides_cap_the_total(before, op, after):
    # make_plan's rule (`dish_total`): the total is at most what the two sides allow.
    assert apply(before, op) == after


@pytest.mark.parametrize("field", ["meat_bound", "vegetable_bound"])
def test_set_refuses_a_bound_without_its_count(field):
    with pytest.raises(ValidationError, match=f"{field} needs"):
        SetCounts(**{field: "at_least"})


@pytest.mark.parametrize(
    ("before", "op", "after"),
    [
        # "至少一道荤菜" on the default meal keeps its soup.
        (
            target(2, soups=1, from_defaults=True),
            SetCounts(meat_dishes=1, meat_bound="at_least"),
            target(2, meat=1, soups=1, meat_bound="at_least"),
        ),
        (
            target(3, staples=1, from_defaults=True),
            SetCounts(vegetable_dishes=1, vegetable_bound="at_most"),
            target(3, veg=1, staples=1, veg_bound="at_most"),
        ),
    ],
)
def test_set_of_bounded_sides_only_keeps_the_unstated_counts(before, op, after):
    assert apply(before, op) == after


@pytest.mark.parametrize(
    "op",
    [
        SetCounts(meat_dishes=1),
        SetCounts(meat_dishes=1, meat_bound="exact"),
        SetCounts(meat_dishes=1, vegetable_dishes=1, vegetable_bound="at_most"),
        SetCounts(meat_dishes=1, meat_bound="at_least", staples=1),
        SetCounts(dishes=2, meat_dishes=1, meat_bound="at_least"),
    ],
)
def test_set_with_another_stated_count_drops_the_unstated_ones(op):
    # Decision 4: an exact side, a total or another category states the meal.
    assert apply(target(2, soups=1, from_defaults=True), op).soups == 0
