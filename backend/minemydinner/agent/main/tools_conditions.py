"""The main agent's condition tool: `change_conditions` changes the mode, time limit, must and
prefer use and this meal's avoidances of the current plan, in code (`condition_change`). The
meal target's counts stay; unlocked dishes that now break a rule leave the plan, and the agent
fills the gaps with `change_plan`."""

from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, tool
from langgraph.types import Command
from pydantic import Field
from sqlalchemy.orm import Session

from minemydinner.agent.change_rules import fold
from minemydinner.agent.default_table import load_default_table
from minemydinner.agent.follow_up import FollowUpReading, ReadConditions
from minemydinner.agent.graph import live_plan
from minemydinner.agent.main import schemas
from minemydinner.agent.main.candidates import CategoryCandidates
from minemydinner.agent.main.conditions import ConditionChange, condition_change
from minemydinner.agent.main.context import rule_text
from minemydinner.agent.main.counts import RelaxSplit, apply_count_change, current_target
from minemydinner.agent.main.plan_counts import present_counts
from minemydinner.agent.main.state import MainDeps
from minemydinner.agent.main.tool_message import has_dishes, no_plan_command, tool_message
from minemydinner.agent.plan_card import meal_rules

CHANGE_CONDITIONS = "change_conditions"


class ConditionArgs(schemas.ReadConditions):
    """The conditions the user changes on the current plan."""

    avoid_add: list[str] = Field(
        default_factory=list,
        description="Things to leave out of this meal from now on, for no one in particular.",
    )
    avoid_remove: list[str] = Field(
        default_factory=list,
        description=(
            "This meal's avoidances the user takes back, in any language. Naming one food of "
            "a whole kind of food the meal avoids takes back the whole kind."
        ),
    )
    avoid_groups: list[schemas.ReadAvoidGroup] = Field(
        default_factory=list,
        description=(
            "The words of avoid_add that mean a whole kind of food, each with its dictionary "
            "category. A word that means one food is not listed."
        ),
    )


def _avoid_names(session: Session, word: str, categories: dict[str, str]) -> set[str]:
    """The folded names a stored avoidance word answers to: the word itself, and both names
    of every ingredient it resolves to (`meal_rules`), so a group word answers to each of its
    members."""
    names = {fold(word)}
    for rule in meal_rules(session, [word], categories):
        if rule.ingredient_id is not None:
            for locale in ("zh", "en"):
                names.add(fold(rule_text(session, locale, ingredient_id=rule.ingredient_id)))
    return names


def meal_avoid_after(
    session: Session,
    current: list[str],
    categories: dict[str, str],
    add: list[str],
    remove: list[str],
) -> tuple[list[str], list[str]]:
    """This meal's whole avoidance list after a change, and the removal words that match no
    stored word. A removal word takes back a stored word when it equals (folded) the word or
    a name of an ingredient the word resolves to; for a group word that is the whole group.
    The new words follow, without repeats."""
    folded = [fold(word) for word in remove if word.strip()]
    matched: set[str] = set()
    words: list[str] = []
    seen: set[str] = set()
    for word in current:
        hits = _avoid_names(session, word, categories) & set(folded)
        matched |= hits
        if word.strip() and not hits and fold(word) not in seen:
            seen.add(fold(word))
            words.append(word.strip())
    for word in add:
        if word.strip() and fold(word) not in seen:
            seen.add(fold(word))
            words.append(word.strip())
    unmatched = [word.strip() for word in remove if word.strip() and fold(word) not in matched]
    return words, unmatched


def refill_payload(
    candidates: dict[str, CategoryCandidates], surplus: list[dict]
) -> dict[str, Any]:
    """The candidates and surplus dishes of a result, each only when there are any."""
    payload: dict[str, Any] = {}
    if candidates:
        payload["candidates"] = {name: found.model_dump() for name, found in candidates.items()}
    if surplus:
        payload["surplus_dishes"] = surplus
    return payload


def condition_payload(
    change: ConditionChange, not_avoided: list[str] | None = None
) -> dict[str, Any]:
    """What the model reads of a change of conditions. Built only from label-only fields:
    the request, constraints and card can carry diners' and guests' names. `not_avoided`:
    the words to take back that this meal did not avoid."""
    extra = {"not_avoided": list(not_avoided)} if not_avoided else {}
    if change.problem is not None:
        return {"status": "unclear", "problem": change.problem, **extra}
    if change.card is None:
        return {"status": "unchanged", **extra}
    return {
        **extra,
        "status": "changed",
        "removed": [d.model_dump() for d in change.removed],
        "kept_conflicts": [d.model_dump() for d in change.kept_conflicts],
        **change.view,
        **refill_payload(change.candidates, change.surplus_dishes),
        "must_unmet": change.must_unmet,
        "warnings": change.warnings,
    }


def condition_update(state: dict, change: ConditionChange) -> dict[str, Any]:
    """The state a change with a card writes: a new plan version, the turn's card, and the
    spec, constraints, request and meal target it was built from."""
    card = change.card
    return {
        "current_plan": card,
        "plan_versions": [*(state.get("plan_versions") or []), card],
        "turn_card": card,
        "spec": change.spec,
        "constraints": change.constraints,
        "request": change.request,
        "plan_request": change.request,
        "defaults_used": change.defaults_used,
        "meal_target": change.target.model_dump(mode="json"),
    }


@tool(
    CHANGE_CONDITIONS,
    args_schema=ConditionArgs,
    description=(
        "Change the conditions of the current plan: mode, time limit, ingredients to use, "
        "and this meal's avoidances. Give only what the user changes. Counts change with "
        "change_counts. Code applies it: dishes that now break a rule or this meal's "
        "avoidance are removed, unless the user added or kept them (then they stay as "
        "kept_conflicts). Returns status changed with removed and kept_conflicts (each with "
        "the rule it breaks), target (the counts the meal asks for), present (the plan's "
        "counts), count_gaps (category: how many dishes the plan now lacks; fill them with "
        "change_plan), count_surplus (category: how many dishes the plan has over the "
        "target; remove them with change_plan, or ask which), must_unmet (named ingredients "
        "no dish uses) and warnings (stock, cookware, time). With gaps it carries candidates "
        "(per missing category, fitting dishes with their facts, or left_out: why none fit), "
        "with a surplus surplus_dishes (dishes that could go). Or unchanged; unclear with the "
        "problem (ask the user); or no_plan. not_avoided lists the avoid_remove words this "
        "meal did not avoid."
    ),
)
def change_conditions_tool(runtime: ToolRuntime[MainDeps], **fields: Any) -> Command:
    state = runtime.state
    plan = state.get("current_plan")
    if not has_dishes(plan):
        return no_plan_command(runtime)
    args = ConditionArgs.model_validate(fields)
    with runtime.context.session_factory() as session:
        meal_avoid, not_avoided = meal_avoid_after(
            session,
            list(plan.get("meal_avoid") or []),
            plan.get("meal_avoid_categories") or {},
            args.avoid_add,
            args.avoid_remove,
        )
        target = current_target(state)
        if args.any_mix:
            # "荤素都行": the target's split is freed, as the relax_split button does.
            live, _ = live_plan(session, plan)
            present = present_counts(live["recipes"])
            target = apply_count_change(
                target, RelaxSplit(), present, load_default_table(session)
            )
        reading = FollowUpReading(
            kind="change",
            conditions=ReadConditions.model_validate(
                args.model_dump(include=set(ReadConditions.model_fields))
            ),
            meal_avoid=meal_avoid,
            # The main agent's own ReadAvoidGroup (agent/main/schemas.py): passed on as dicts.
            avoid_groups=[group.model_dump() for group in args.avoid_groups],
        )
        change = condition_change(
            session,
            dict(state),
            reading=reading,
            target=target,
            locale=state.get("locale") or "en",
            client=runtime.context.client,
        )
    message = tool_message(runtime, condition_payload(change, not_avoided))
    if change.card is None:
        return Command(update={"messages": [message]})
    return Command(update={**condition_update(state, change), "messages": [message]})


CONDITION_TOOLS: list[BaseTool] = [change_conditions_tool]
