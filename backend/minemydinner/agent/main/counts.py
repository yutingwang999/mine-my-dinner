"""The dish counts of a meal on agent threads (dish counts design, "The target" and "One function
changes the target"): the target the user asked for, the operations that change it, and the
gaps and surplus of a plan against it. Pure: no model and no database.

`present` is always the plan's counts before the change, keyed like `count_categories`."""

from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field, model_validator

from minemydinner.agent.change_rules import count_gaps
from minemydinner.agent.default_table import DefaultTable
from minemydinner.agent.request import COUNT_FIELDS, bounded_total, default_composition
from minemydinner.planning.composition import (
    CATEGORY_OF_DISH_TYPE,
    SPLIT_CATEGORIES,
    Bound,
    count_categories,
    ranges_for,
    side_ranges,
)
from minemydinner.planning.validate import MAX_TOTAL_COUNT, PlanSpec

Category = Literal[
    "meat_dishes", "vegetable_dishes", "dishes", "soups", "staples", "desserts", "snacks"
]
Side = Literal["meat_dishes", "vegetable_dishes"]

# The categories that add up to the meal's total (the sides are part of `dishes`).
_MEAL_CATEGORIES = ("dishes", "soups", "staples", "desserts", "snacks")
_BOUND_OF = {"meat_dishes": "meat_bound", "vegetable_dishes": "vegetable_bound"}
# The count fields and bounds a target owns in a spec or a request.
TARGET_FIELDS = (*COUNT_FIELDS, "meat_bound", "vegetable_bound")


class MealTarget(BaseModel):
    """What the meal asks for. A side of None is not stated (free); a stated side has a bound."""

    dishes: int
    meat_dishes: int | None = None
    vegetable_dishes: int | None = None
    meat_bound: Bound | None = None
    vegetable_bound: Bound | None = None
    soups: int = 0
    staples: int = 0
    desserts: int = 0
    snacks: int = 0
    # True while the user has stated no count and edited no dish by hand.
    from_defaults: bool

    @property
    def split_stated(self) -> bool:
        return self.meat_dishes is not None or self.vegetable_dishes is not None


def check_bounds(counts) -> None:
    """Raise `ValueError` for a meat or vegetable bound stated without its count."""
    for side, bound in _BOUND_OF.items():
        if getattr(counts, bound) is not None and getattr(counts, side) is None:
            raise ValueError(f"{bound} needs {side}: give the number of dishes it bounds")


class SetCounts(BaseModel):
    """Absolute counts: a total frees the split unless sides are given with it. A side is
    exact unless its bound says otherwise; a bound needs its side's count."""

    op: Literal["set"] = "set"
    dishes: int | None = Field(default=None, ge=0)
    meat_dishes: int | None = Field(default=None, ge=0)
    vegetable_dishes: int | None = Field(default=None, ge=0)
    meat_bound: Bound | None = None
    vegetable_bound: Bound | None = None
    soups: int | None = Field(default=None, ge=0)
    staples: int | None = Field(default=None, ge=0)
    desserts: int | None = Field(default=None, ge=0)
    snacks: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _bounds_have_counts(self) -> "SetCounts":
        check_bounds(self)
        return self


class AddCounts(BaseModel):
    op: Literal["add"] = "add"
    category: Category
    n: int = Field(default=1, ge=1)


class RemoveCounts(BaseModel):
    op: Literal["remove"] = "remove"
    category: Category
    n: int = Field(default=1, ge=1)


class SwapSide(BaseModel):
    """One dish moves to side `to` from the other side; the total is unchanged."""

    op: Literal["swap"] = "swap"
    to: Side


class FewerDishes(BaseModel):
    """The "少做一道菜" button."""

    op: Literal["fewer_dishes"] = "fewer_dishes"


class RelaxSplit(BaseModel):
    """The "荤素都行" button."""

    op: Literal["relax_split"] = "relax_split"


class HandAdd(BaseModel):
    op: Literal["hand_add"] = "hand_add"
    dish_type: str


class HandRemove(BaseModel):
    """A dish removed by hand, or a removal the user asked for in chat (decision 10)."""

    op: Literal["hand_remove"] = "hand_remove"
    dish_type: str


class HeadcountChange(BaseModel):
    op: Literal["headcount"] = "headcount"
    old: int
    new: int


CountOp = Annotated[
    Union[
        SetCounts,
        AddCounts,
        RemoveCounts,
        SwapSide,
        FewerDishes,
        RelaxSplit,
        HandAdd,
        HandRemove,
        HeadcountChange,
    ],
    Field(discriminator="op"),
]


class CountProblem(Exception):
    """A count change refused: `empty_meal`, `too_many`, `below_zero`, `no_split` or
    `split_conflict` (a meat or vegetable range of the result is empty, or a set's sides sum
    above its total)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _other(side: str) -> str:
    return "vegetable_dishes" if side == "meat_dishes" else "meat_dishes"


def _free_split(counts: dict) -> None:
    for side in SPLIT_CATEGORIES:
        counts[side] = counts[_BOUND_OF[side]] = None


def _meal_total(counts: dict) -> int:
    return sum(counts[name] for name in _MEAL_CATEGORIES)


def _ranges(counts: dict) -> dict[str, tuple[int, int]]:
    return ranges_for(
        counts["dishes"],
        counts["meat_dishes"],
        counts["meat_bound"],
        counts["vegetable_dishes"],
        counts["vegetable_bound"],
    )


def target_ranges(target: MealTarget) -> dict[str, tuple[int, int]]:
    """The range [low, high] of each side of the target (`ranges_for`)."""
    return _ranges(target.model_dump(exclude={"from_defaults"}))


def _has_gap(counts: dict, category: str, present: dict[str, int]) -> bool:
    """A dish of `category` added to the plan fills a gap (decision 11). A meat or vegetable
    dish fills one when its side is below its range, or when the total is short and the side
    stays within its range with the dish (on a free split that is the total's gap alone)."""
    have = present.get(category, 0)
    if category not in SPLIT_CATEGORIES:
        return have < counts[category]
    low, high = _ranges(counts)[category]
    return have < low or (present.get("dishes", 0) < counts["dishes"] and have + 1 <= high)


def _has_surplus(counts: dict, category: str, present: dict[str, int]) -> bool:
    """A dish of `category` removed from the plan takes a surplus (decision 11): its side is
    above its range, or the total is over and the side stays within its range without it."""
    have = present.get(category, 0)
    if category not in SPLIT_CATEGORIES:
        return have > counts[category]
    low, high = _ranges(counts)[category]
    return have > high or (present.get("dishes", 0) > counts["dishes"] and have - 1 >= low)


def _free_start(counts: dict, side: str, present: dict[str, int]) -> int:
    """Where a free side starts when an op moves it: the plan's count, raised to the low end
    of the side's range on the target before the op."""
    return max(present.get(side, 0), _ranges(counts)[side][0])


def _set(counts: dict, op: SetCounts, from_defaults: bool) -> None:
    sides = {side: getattr(op, side) for side in SPLIT_CATEGORIES if getattr(op, side) is not None}
    bounds = {side: getattr(op, _BOUND_OF[side]) or "exact" for side in sides}
    # "At most" sides may sum above a total; the others are dishes the meal must hold.
    least = sum(n for side, n in sides.items() if bounds[side] != "at_most")
    if op.dishes is not None and least > op.dishes:
        # Sides above the total they come with: the user's numbers contradict.
        raise CountProblem("split_conflict")
    kept_total = counts["dishes"]
    others = ("soups", "staples", "desserts", "snacks")
    # "At least one meat dish" states a side's limit, not the meal: the rest stays.
    bounds_only = (
        op.dishes is None
        and bool(sides)
        and "exact" not in bounds.values()
        and all(getattr(op, name) is None for name in others)
    )
    if from_defaults and not bounds_only:
        # Decision 4: once a count is stated, every count not stated is 0.
        counts.update({name: 0 for name in _MEAL_CATEGORIES})
        _free_split(counts)
    for name in others:
        if getattr(op, name) is not None:
            counts[name] = getattr(op, name)
    if op.dishes is not None:
        counts["dishes"] = op.dishes
        _free_split(counts)
    for side, n in sides.items():
        counts[side], counts[_BOUND_OF[side]] = n, bounds[side]
    if op.dishes is None and sides:
        if set(bounds.values()) == {"exact"}:
            counts["dishes"] = sum(counts[side] or 0 for side in SPLIT_CATEGORIES)
        else:
            # "At least one meat dish" says nothing of the total: it stays, within what the
            # sides' bounds allow (`make_plan`'s rule, `dish_total`).
            counts["dishes"] = bounded_total(
                kept_total,
                [(counts[side], counts[_BOUND_OF[side]]) for side in SPLIT_CATEGORIES],
            )


def _move(counts: dict, category: str, delta: int, present: dict[str, int]) -> str | None:
    """`category` moves by `delta` (add or remove); a side moves the total with it. A free side
    starts at `_free_start` and is bound by the direction. Returns the side it named."""
    if category not in SPLIT_CATEGORIES:
        counts[category] += delta
        if category == "dishes":
            _free_split(counts)
        return None
    if counts[category] is None:
        counts[category] = _free_start(counts, category, present) + delta
        counts[_BOUND_OF[category]] = "at_least" if delta > 0 else "at_most"
    else:
        counts[category] += delta
    counts["dishes"] += delta
    return category


def _swap(counts: dict, to: str, present: dict[str, int]) -> None:
    """A free side starts at `_free_start` and becomes exact; a stated one keeps its bound."""
    other = _other(to)
    starts = {side: _free_start(counts, side, present) for side in SPLIT_CATEGORIES}
    for side, delta in ((to, 1), (other, -1)):
        if counts[side] is None:
            counts[side] = starts[side]
            counts[_BOUND_OF[side]] = "exact"
        counts[side] += delta
    if counts[other] < 0:
        raise CountProblem("no_split")


def _fewer(counts: dict, present: dict[str, int]) -> None:
    if counts["dishes"] <= 1:
        return
    counts["dishes"] -= 1
    both_exact = all(
        counts[side] is not None and counts[_BOUND_OF[side]] == "exact" for side in SPLIT_CATEGORIES
    )
    if not both_exact or sum(counts[side] for side in SPLIT_CATEGORIES) <= counts["dishes"]:
        return
    gaps = {side: counts[side] - present.get(side, 0) for side in SPLIT_CATEGORIES}
    short = max(SPLIT_CATEGORIES, key=gaps.__getitem__)
    if gaps[short] > 0:
        counts[short] -= 1
        return
    for side in SPLIT_CATEGORIES:
        counts[side] = min(counts[side], counts["dishes"])
        counts[_BOUND_OF[side]] = "at_most"


def _clip_sides(counts: dict, keep: str | None) -> None:
    """Sides never above `dishes`: each side at most the total, and the low ends (exact and at
    least sides) summing to at most the total, lowering the side the op did not name first."""
    for side in SPLIT_CATEGORIES:
        if counts[side] is not None:
            counts[side] = min(counts[side], counts["dishes"])
    lows = [
        side
        for side in ("vegetable_dishes", "meat_dishes")
        if counts[side] is not None and counts[_BOUND_OF[side]] != "at_most"
    ]
    over = sum(counts[side] for side in lows) - counts["dishes"]
    for side in sorted(lows, key=lambda side: side == keep):
        cut = min(max(over, 0), counts[side])
        counts[side] -= cut
        over -= cut


def apply_count_change(
    target: MealTarget, op: CountOp, present: dict[str, int], table: DefaultTable
) -> MealTarget:
    """The target after `op` (design "One function changes the target"). Every op but
    `HeadcountChange` ends `from_defaults`. Raises `CountProblem` when the meal would be empty
    or above MAX_TOTAL_COUNT, a count below 0, a swap without a dish on the other side, a
    `SetCounts` whose sides sum above the total it gives, or a meat or vegetable range of the
    result empty."""
    if isinstance(op, HeadcountChange):
        if not target.from_defaults:
            return target
        dishes, soups = default_composition(op.new, table)
        return MealTarget(dishes=dishes, soups=soups, from_defaults=True)
    keep = None
    counts = target.model_dump(exclude={"from_defaults"})
    if isinstance(op, SetCounts):
        _set(counts, op, target.from_defaults)
    elif isinstance(op, AddCounts):
        keep = _move(counts, op.category, op.n, present)
    elif isinstance(op, RemoveCounts):
        keep = _move(counts, op.category, -op.n, present)
    elif isinstance(op, SwapSide):
        _swap(counts, op.to, present)
        keep = op.to
    elif isinstance(op, FewerDishes):
        _fewer(counts, present)
    elif isinstance(op, RelaxSplit):
        _free_split(counts)
    else:
        # Decision 11: a hand edit meets a gap or a surplus first; otherwise it counts as an
        # add or a remove of one dish of its category. Any hand edit ends the defaults.
        category = CATEGORY_OF_DISH_TYPE.get(op.dish_type)
        if category is None:
            return target.model_copy(update={"from_defaults": False})
        if isinstance(op, HandAdd):
            if not _has_gap(counts, category, present):
                keep = _move(counts, category, 1, present)
        elif not _has_surplus(counts, category, present) and _meal_total(counts) > 1:
            keep = _move(counts, category, -1, present)
    if any(counts[name] is not None and counts[name] < 0 for name in COUNT_FIELDS):
        raise CountProblem("below_zero")
    _clip_sides(counts, keep)
    total = _meal_total(counts)
    if total < 1:
        raise CountProblem("empty_meal")
    if total > MAX_TOTAL_COUNT:
        raise CountProblem("too_many")
    if any(low > high for low, high in _ranges(counts).values()):
        raise CountProblem("split_conflict")
    return MealTarget(**counts, from_defaults=False)


def current_target(values: dict) -> MealTarget:
    """The thread's target (`values["meal_target"]`). An agent thread with a plan always has
    one (no fallback for older threads); raises `ValueError` when there is none."""
    dump = values.get("meal_target")
    if dump is None:
        raise ValueError("The thread has no meal target")
    return MealTarget.model_validate(dump)


def target_from_spec(spec: dict, from_defaults: bool) -> MealTarget:
    """The target of a spec dump. A stated side with no bound is exact."""
    values = {name: spec.get(name) for name in TARGET_FIELDS}
    for name in ("soups", "staples", "desserts", "snacks"):
        values[name] = values[name] or 0
    for side, bound in _BOUND_OF.items():
        values[bound] = (values[bound] or "exact") if values[side] is not None else None
    return MealTarget(**values, from_defaults=from_defaults)


def spec_with_target(spec: dict, target: MealTarget) -> dict:
    """A spec dump with its count fields and bounds replaced by the target's."""
    return {**spec, **target.model_dump(include=set(TARGET_FIELDS))}


def request_counts(target: MealTarget) -> dict:
    """The `ParsedRequest` count fields and bounds to plan the target; empty while the target
    came from the defaults, so planning takes the defaults itself."""
    if target.from_defaults:
        return {}
    return target.model_dump(include=set(TARGET_FIELDS))


def planned_request(request: dict, target: MealTarget) -> dict:
    """`request` with its whole count group replaced by the target's (`request_counts`; all
    null while the target came from the defaults), so a new plan from it plans the target.
    Two exact sides below the total are minimums (`ranges_for`) and are written so, as
    `at_least`: a new plan from the request then asks no contradiction question
    (`request_problem`)."""
    counts = request_counts(target)
    sides = [counts.get(side) for side in SPLIT_CATEGORIES]
    exact = all(counts.get(bound) == "exact" for bound in _BOUND_OF.values())
    if None not in sides and exact and sum(sides) < counts["dishes"]:
        counts.update(meat_bound="at_least", vegetable_bound="at_least")
    return {
        **request,
        **{name: None for name in TARGET_FIELDS},
        "range_fields": [],
        **counts,
    }


def count_surplus(spec: PlanSpec, dish_types: list[str]) -> dict[str, int]:
    """How many dishes of each category the plan has over the spec: each exact count, and the
    high end of each meat or vegetable range (a meat or vegetable dish over its side is also
    one over `dishes` when the total is met). A gap is no surplus."""
    present = count_categories(dish_types)
    surplus = {}
    for name in _MEAL_CATEGORIES:
        extra = present[name] - (getattr(spec, name) or 0)
        if extra > 0:
            surplus[name] = extra
    for side, (_, high) in side_ranges(spec).items():
        if present[side] - high > 0:
            surplus[side] = present[side] - high
    return surplus


def count_view(target: MealTarget, spec: dict, dish_types: list[str]) -> dict:
    """What a tool result shows of the counts: the target (non-zero counts, and the sides when
    stated, with their bounds), whether it came from the defaults, the plan's present counts,
    and the gaps and surplus of the plan against the target."""
    shown: dict = {}
    for name in COUNT_FIELDS:
        value = getattr(target, name)
        if name in SPLIT_CATEGORIES:
            if value is not None:
                shown[name] = value
                shown[_BOUND_OF[name]] = getattr(target, _BOUND_OF[name])
        elif value:
            shown[name] = value
    plan_spec = PlanSpec.model_validate(spec_with_target(spec, target))
    return {
        "target": shown,
        "target_from_defaults": target.from_defaults,
        "present": {name: n for name, n in count_categories(dish_types).items() if n},
        "count_gaps": count_gaps(plan_spec, dish_types),
        "count_surplus": count_surplus(plan_spec, dish_types),
    }
