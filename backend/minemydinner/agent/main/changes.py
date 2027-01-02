"""A change of the current plan by dish ids, as the main agent's change tools make it.

Code checks every change: added dishes must be library recipes, a locked dish leaves only
with the user's own words, and a dish with a conflict enters only with the user's
confirmation (design guarantee 1), recorded as the same `H2Override` a hand-added dish gets.
The change stays within the meal target (dish counts design, decisions 6, 10, 11 and 12): an
added dish past the target, or a swap across a meat/vegetable split the user stated, is
refused; a removal the user asked for counts as one dish fewer (`HandRemove`).
A dish the agent brings in keeps the meal's stated conditions (decoupling design, Scope 1):
missing stock on a fridge-only meal, stated or default, or a firm time over the limit refuses
it, unless the user's own words name it. Every refused entry names the dish and its facts.
A change that applies is a new model version of the plan (not `edited`), with the request the
plan was built from, `plan_kept` (a button on it revises this plan) and its next actions.
Each entry of its edit log says `by` whom: `user` for a removal the user asked for (in
`user_removes`, or a locked dish removed with the user's words), else `agent`. Hand edits
(`agent/edits.py`) log no `by`: theirs are the user's (`refill_marks`)."""

from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.agent.card_text import unmet_for_user
from minemydinner.agent.change_rules import stated_mode
from minemydinner.agent.default_table import load_default_table
from minemydinner.agent.change_text import carried_overrides, kept_locked
from minemydinner.agent.edits import (
    Conflict,
    check_edit,
    find_conflicts,
    locked_ids,
    log_override,
    now_iso,
    revised_card,
)
from minemydinner.agent.graph import reply_card
from minemydinner.agent.main.candidates import (
    CategoryCandidates,
    refill_candidates,
    refill_marks,
    surplus_dishes,
)
from minemydinner.agent.main.conditions import button_actions
from minemydinner.agent.main.counts import (
    CountProblem,
    HandRemove,
    MealTarget,
    apply_count_change,
    count_view,
    current_target,
    planned_request,
    spec_with_target,
    target_ranges,
)
from minemydinner.llm.client import LLMClient
from minemydinner.models import Recipe
from minemydinner.planning.composition import (
    CATEGORY_OF_DISH_TYPE,
    SPLIT_CATEGORIES,
    count_categories,
)
from minemydinner.planning.context import PlanningContext
from minemydinner.planning.search import over_time_limit
from minemydinner.planning.stock import compute_missing
from minemydinner.planning.validate import PlanSpec, validate_plan


class ReplacePair(BaseModel):
    """One dish replaced by another, in its place."""

    model_config = ConfigDict(populate_by_name=True)

    out: int
    in_: int = Field(alias="in")


class AgentChange(BaseModel):
    remove: list[int] = Field(default_factory=list)
    add: list[int] = Field(default_factory=list)
    replace: list[ReplacePair] = Field(default_factory=list)
    # The user's own words from this turn that ask to remove a locked dish, or that name a
    # dish to bring in although it misses stock or runs over the time limit.
    quote: str = ""
    # Ids the user asked to drop ("去掉 X"): each counts as one dish fewer (decision 10). An id
    # here is removed even when `remove` leaves it out.
    user_removes: list[int] = Field(default_factory=list)


@dataclass
class ChangeOutcome:
    # The new card; None when nothing changed or the change needs confirmation first.
    plan: dict | None
    needs_confirmation: list[Conflict] = field(default_factory=list)
    # {"id", "title", "reason", **facts} per dish left as it is; title is None for an id that
    # is not in the library.
    refused: list[dict] = field(default_factory=list)
    # The validation findings the card shows (H2 and H5 aside).
    problems: list[str] = field(default_factory=list)
    # The counts the result shows (`count_view`): of the new card, or of the plan as it is.
    view: dict = field(default_factory=dict)
    # A removal the user asked for changed the target: the card's spec and request follow it.
    target_changed: bool = False
    # For the view's gaps and surplus (candidates.py).
    candidates: dict[str, CategoryCandidates] = field(default_factory=dict)
    surplus_dishes: list[dict] = field(default_factory=list)


def _limit(target: MealTarget, category: str) -> int:
    """The most dishes of a counted category the target allows."""
    if category == "dishes":
        return target.dishes
    if category in SPLIT_CATEGORIES:
        return target_ranges(target)[category][1]
    return getattr(target, category)


def _raised(category: str | None) -> set[str]:
    """The counted categories one dish of `category` adds to (a side also adds to `dishes`)."""
    if category is None:
        return set()
    return {category, "dishes"} if category in SPLIT_CATEGORIES else {category}


def _past_target(
    old: MealTarget, new: MealTarget, before: dict, after: dict, raised: set[str]
) -> str | None:
    """The category the dish raises that ends above what the target allows, by more than the
    plan was above the target before the change (an existing surplus may stay); None when the
    dish fits. A side is named before the `dishes` total."""
    past = [
        c for c in raised if after[c] - _limit(new, c) > max(0, before[c] - _limit(old, c))
    ]
    return min(past, key=lambda c: (c == "dishes", c), default=None)


def _breaks_split(
    target: MealTarget, out_cat: str | None, in_cat: str | None, after: dict
) -> bool:
    """With a stated split, a dish moved from one side to the other leaves the side it left
    below its range or the side it joined above it (decision 12). A free split mixes freely."""
    if not target.split_stated or {out_cat, in_cat} != set(SPLIT_CATEGORIES):
        return False
    ranges = target_ranges(target)
    return after[out_cat] < ranges[out_cat][0] or after[in_cat] > ranges[in_cat][1]


def _quote_ok(quote: str, words: str) -> bool:
    return bool(quote.strip()) and quote in words


def apply_agent_change(
    session: Session,
    ctx: PlanningContext,
    values: dict,
    change: AgentChange,
    confirmed: list[Conflict],
    words: str,
    locale: str,
    *,
    client: LLMClient | None = None,
) -> ChangeOutcome:
    """Apply `change` to `values["current_plan"]`. Refused dishes are left as they are; a
    dish brought in that misses stock on a fridge-only meal or runs over the time limit is
    refused unless `change.quote` holds the user's words (the card then breaks that
    condition, and `problems` says so). A conflict of an added dish not in `confirmed` stops
    the whole change (nothing applies).
    Otherwise the card is a new model version, indexed as the next entry of `plan_versions`;
    the caller appends it and writes the state. The outcome of a change, applied or wholly
    refused, lists the refill candidates of its gaps and the dishes of its surplus.

    The meal target: each removal in `user_removes` runs `HandRemove` in order, against the
    plan's counts just before it (a `CountProblem` keeps the target for that removal: the dish
    still goes and the card shows a gap); the agent's own removals leave it. Then, on the plan
    after the removals, each replacement and add in order is refused `breaks_split` or
    `past_target` when it leaves the (new) target. The card carries the target."""
    plan = values["current_plan"]
    ids = [r["id"] for r in plan["recipes"]]
    locked = locked_ids(plan)
    old_target = current_target(values)
    types = {r["id"]: r["dish_type"] for r in plan["recipes"]}
    new_ids = [*change.add, *(p.in_ for p in change.replace)]
    mentioned = [*new_ids, *change.remove, *change.user_removes, *(p.out for p in change.replace)]
    rows = {
        row.id: row
        for row in session.execute(
            select(
                Recipe.id, Recipe.title, Recipe.dish_type, Recipe.time_min, Recipe.time_source
            ).where(Recipe.id.in_(mentioned))
        )
    }
    known = set(rows)
    types = {**{i: row.dish_type for i, row in rows.items()}, **types}
    names = {
        **{i: row.title for i, row in rows.items()},
        **{r["id"]: r["title"] for r in plan["recipes"]},
    }
    limit = plan["spec"].get("time_limit_min")
    removals = [*change.remove, *(i for i in change.user_removes if i not in change.remove)]
    refused: list[dict] = []
    log: list[dict] = []

    # The plan the user saw before this change: only its dishes can leave (never a dish a
    # replacement of this change brings in).
    on_plan = set(ids)

    def refuse(recipe_id: int, reason: str, **facts) -> None:
        entry = {"id": recipe_id, "title": names.get(recipe_id), "reason": reason}
        refused.append({**entry, **facts})

    def removable(recipe_id: int) -> bool:
        if recipe_id not in ids or recipe_id not in on_plan:
            refuse(recipe_id, "not_in_plan")
            return False
        if recipe_id in locked and not _quote_ok(change.quote, words):
            refuse(recipe_id, "locked_without_quote")
            return False
        return True

    def addable(recipe_id: int) -> bool:
        if recipe_id not in known:
            refuse(recipe_id, "not_in_library")
            return False
        if recipe_id in ids:
            refuse(recipe_id, "already_in_plan")
            return False
        return True

    def fits(recipe_id: int) -> bool:
        """The dish keeps the meal's stock mode and time limit, or the user named it."""
        if _quote_ok(change.quote, words):
            return True
        if stated_mode(plan["spec"]) == "fridge_only":
            missing = compute_missing(session, ctx, [recipe_id])[recipe_id]
            if missing:
                refuse(recipe_id, "not_in_stock", missing=[m.name for m in missing])
                return False
        row = rows[recipe_id]
        if over_time_limit(row.time_min, row.time_source, limit):
            refuse(recipe_id, "over_time_limit", time_min=row.time_min, limit_min=limit)
            return False
        return True

    def category(recipe_id: int) -> str | None:
        return CATEGORY_OF_DISH_TYPE.get(types[recipe_id])

    def counted(recipe_ids: list[int]) -> dict[str, int]:
        return count_categories(types[i] for i in recipe_ids)

    added: list[int] = []
    pairs: list[ReplacePair] = []
    for pair in change.replace:
        # A pair applies whole or not at all.
        if removable(pair.out) and addable(pair.in_) and fits(pair.in_):
            ids[ids.index(pair.out)] = pair.in_
            pairs.append(pair)
    target = old_target
    table = None
    # The plan as the user saw it, less each removal in turn.
    shown = [r["id"] for r in plan["recipes"]]
    for recipe_id in removals:
        if removable(recipe_id):
            ids.remove(recipe_id)
            # A locked dish leaves only with the user's words (`removable`).
            by = "user" if recipe_id in change.user_removes or recipe_id in locked else "agent"
            log.append({"action": "remove", "recipe_id": recipe_id, "at": now_iso(), "by": by})
            if recipe_id in change.user_removes:
                table = table or load_default_table(session)
                hand = HandRemove(dish_type=types[recipe_id])
                try:
                    target = apply_count_change(target, hand, counted(shown), table)
                except CountProblem:
                    # The dish still goes; the target stays and the card shows a gap.
                    pass
            shown.remove(recipe_id)

    before = counted([r["id"] for r in plan["recipes"]])
    # The plan after the removals, each replacement still on its old dish.
    outs = {pair.in_: pair.out for pair in pairs}
    running = counted([outs.get(i, i) for i in ids])
    for pair in pairs:
        after = dict(running)
        out_cat, in_cat = category(pair.out), category(pair.in_)
        for name in _raised(out_cat):
            after[name] -= 1
        for name in _raised(in_cat):
            after[name] += 1
        refusal = None
        if _breaks_split(target, out_cat, in_cat, after):
            refusal = ("breaks_split", in_cat)
        else:
            raised = _raised(in_cat) - _raised(out_cat)
            past = _past_target(old_target, target, before, after, raised)
            if past is not None:
                refusal = ("past_target", past)
        if refusal is not None:
            reason, name = refusal
            refuse(pair.in_, reason, category=name)
            ids[ids.index(pair.in_)] = pair.out
            continue
        running = after
        added.append(pair.in_)
        log += [
            {"action": "remove", "recipe_id": pair.out, "at": now_iso(), "by": "agent"},
            {"action": "add", "recipe_id": pair.in_, "at": now_iso(), "by": "agent"},
        ]
    for recipe_id in change.add:
        if not (addable(recipe_id) and fits(recipe_id)):
            continue
        after = dict(running)
        for name in _raised(category(recipe_id)):
            after[name] += 1
        past = _past_target(old_target, target, before, after, _raised(category(recipe_id)))
        if past is not None:
            refuse(recipe_id, "past_target", category=past)
            continue
        running = after
        ids.append(recipe_id)
        added.append(recipe_id)
        log.append({"action": "add", "recipe_id": recipe_id, "at": now_iso(), "by": "agent"})

    plan_view = count_view(old_target, plan["spec"], [r["dish_type"] for r in plan["recipes"]])
    if ids == [r["id"] for r in plan["recipes"]]:
        return ChangeOutcome(
            plan=None,
            refused=refused,
            view=plan_view,
            candidates=refill_candidates(
                session,
                client,
                ctx,
                plan["spec"],
                values.get("plan_request") or {},
                plan_view["count_gaps"],
                ids,
                marks=refill_marks(values),
            ),
            surplus_dishes=surplus_dishes(plan, plan_view["count_surplus"]),
        )

    target_changed = target != old_target
    spec_dump = spec_with_target(plan["spec"], target) if target_changed else plan["spec"]
    checked = {**values, "spec": spec_dump}
    titles = {r["id"]: r["title"] for r in plan["recipes"]}
    overrides = carried_overrides(plan, ids)
    live, overrides, _, result = check_edit(session, ctx, checked, ids, overrides, titles)
    asked = [
        c
        for c in find_conflicts(session, checked, result.violations, locale)
        if c.recipe_id in added
    ]
    confirmed_keys = {c.key() for c in confirmed}
    if any(c.key() not in confirmed_keys for c in asked):
        # Every conflict of the added dishes is listed, so one confirmation covers them all.
        return ChangeOutcome(
            plan=None, needs_confirmation=asked, refused=refused, view=plan_view
        )

    granted = [c.override() for c in asked]
    if granted:
        overrides = [*overrides, *granted]
        spec = PlanSpec.model_validate(spec_dump)
        result = validate_plan(session, ctx, spec, live, overrides)
        for entry in log:
            if entry["action"] == "add":
                entry["overrides"] = [
                    log_override(o) for o in granted if o.recipe_id == entry["recipe_id"]
                ]
    with_override = {c.recipe_id for c in asked}
    card = revised_card(
        session,
        ctx,
        checked,
        recipe_ids=live,
        result=result,
        overrides=overrides,
        locked=[*kept_locked(plan, live), *(i for i in live if i in with_override)],
        index=len(values.get("plan_versions") or []),
        locale=locale,
    )
    # The edit log keeps what the change did and the overrides the user granted.
    card["edit"]["log"] = log
    request = values.get("plan_request")
    if target_changed:
        # The card's request plans the new target, as a count change's card does.
        request = planned_request(dict(request or {}), target)
    card = reply_card(card, request, plan_kept=True)
    card["next_actions"] = button_actions(card, result.violations)
    # The agent's own change never changes the target; a removal the user asked for may.
    card["meal_target"] = target.model_dump(mode="json")
    dish_titles = {r["id"]: r["title"] for r in card["recipes"]}
    problems = [
        unmet_for_user(v.model_dump(), dish_titles, locale)
        for v in result.violations
        if v.code not in ("H2", "H5")
    ]
    view = count_view(target, card["spec"], [r["dish_type"] for r in card["recipes"]])
    return ChangeOutcome(
        plan=card,
        refused=refused,
        problems=problems,
        view=view,
        target_changed=target_changed,
        candidates=refill_candidates(
            session,
            client,
            ctx,
            card["spec"],
            request or {},
            view["count_gaps"],
            # The dishes of the new card and the ones this change removed.
            [*dict.fromkeys([*(r["id"] for r in plan["recipes"]), *live])],
            # The marks before this change: its own removals are excluded above.
            marks=refill_marks(values),
        ),
        surplus_dishes=surplus_dishes(card, view["count_surplus"]),
    )
