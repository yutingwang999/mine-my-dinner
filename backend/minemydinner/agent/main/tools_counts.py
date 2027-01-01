"""The main agent's count tool: `change_counts` is the only way the agent changes the meal's
target counts, when the user says so (dish counts design, decisions 2 and 3). The changes apply
in order to the current target through `apply_count_change`, all or nothing; then the same
rule check and card build as a change of conditions run with the new target
(`condition_change`, with the plan's request and no reading). The agent fills gaps and removes
surplus with `change_plan`."""

from typing import Annotated, Any, Literal, Union

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, tool
from langgraph.types import Command
from pydantic import BaseModel, Field, model_validator

from minemydinner.agent.default_table import load_default_table
from minemydinner.agent.graph import live_plan
from minemydinner.agent.main.candidates import NO_OTHER_DISH_NOTE, REMOVED_MARK_NOTE
from minemydinner.agent.main.conditions import condition_change
from minemydinner.agent.main.counts import (
    AddCounts,
    Category,
    CountOp,
    CountProblem,
    RelaxSplit,
    RemoveCounts,
    SetCounts,
    Side,
    SwapSide,
    apply_count_change,
    check_bounds,
    current_target,
)
from minemydinner.agent.main.plan_counts import present_counts
from minemydinner.agent.main.state import MainDeps
from minemydinner.agent.main.tool_message import has_dishes, no_plan_command, tool_message
from minemydinner.agent.main.tools_conditions import condition_payload, condition_update
from minemydinner.planning.composition import Bound

CHANGE_COUNTS = "change_counts"
_COUNT = "Exact number of {}; leave out to keep it."
_SIDE = "Number of {}, exact unless {} says otherwise; leave out to keep it."
_SIDE_BOUND = (
    "How {} binds: at_least or at_most when the user says so; leave out for an exact number."
)


class SetArg(BaseModel):
    """Counts the user states. A total frees the meat/vegetable split unless sides are given
    with it. A side with a bound and no total leaves the total as it is."""

    op: Literal["set"]
    dishes: int | None = Field(default=None, ge=0, description=_COUNT.format("main dishes"))
    meat_dishes: int | None = Field(
        default=None, ge=0, description=_SIDE.format("meat dishes", "meat_bound")
    )
    vegetable_dishes: int | None = Field(
        default=None, ge=0, description=_SIDE.format("vegetable dishes", "vegetable_bound")
    )
    meat_bound: Bound | None = Field(default=None, description=_SIDE_BOUND.format("meat_dishes"))
    vegetable_bound: Bound | None = Field(
        default=None, description=_SIDE_BOUND.format("vegetable_dishes")
    )
    soups: int | None = Field(default=None, ge=0, description=_COUNT.format("soups"))
    staples: int | None = Field(default=None, ge=0, description=_COUNT.format("staples"))
    desserts: int | None = Field(default=None, ge=0, description=_COUNT.format("desserts"))
    snacks: int | None = Field(default=None, ge=0, description=_COUNT.format("snacks"))

    @model_validator(mode="after")
    def _bounds_have_counts(self) -> "SetArg":
        check_bounds(self)
        return self


class AddArg(BaseModel):
    """More dishes of a category; a meat or vegetable dish raises the total with it."""

    op: Literal["add"]
    category: Category
    n: int = Field(default=1, ge=1)


class RemoveArg(BaseModel):
    """Fewer dishes of a category; a meat or vegetable dish lowers the total with it."""

    op: Literal["remove"]
    category: Category
    n: int = Field(default=1, ge=1)


class SwapArg(BaseModel):
    """One dish moves to side `to` from the other side; the total stays."""

    op: Literal["swap"]
    to: Side


class RelaxSplitArg(BaseModel):
    """Meat and vegetable dishes mix freely within the total."""

    op: Literal["relax_split"]


CountChangeArg = Annotated[
    Union[SetArg, AddArg, RemoveArg, SwapArg, RelaxSplitArg], Field(discriminator="op")
]


class CountChangeArgs(BaseModel):
    """The count changes the user asks for, in the order they are applied."""

    changes: list[CountChangeArg] = Field(
        description="The changes in the order the user asked for them."
    )


def count_op(arg: SetArg | AddArg | RemoveArg | SwapArg | RelaxSplitArg) -> CountOp:
    """The `apply_count_change` operation of a model-facing change."""
    fields = arg.model_dump(exclude={"op"})
    if isinstance(arg, SetArg):
        return SetCounts(**fields)
    if isinstance(arg, AddArg):
        return AddCounts(**fields)
    if isinstance(arg, RemoveArg):
        return RemoveCounts(**fields)
    if isinstance(arg, SwapArg):
        return SwapSide(**fields)
    return RelaxSplit()


@tool(
    CHANGE_COUNTS,
    args_schema=CountChangeArgs,
    description=(
        "Change how many dishes the meal asks for, only when the user says so. add/remove move "
        'the total with the side ("再加一道荤菜" = add meat_dishes 1); swap keeps the total '
        '("把一道素菜换成荤菜"); set gives stated numbers ("一共做 4 道"; "至少一道荤菜" is '
        "meat_dishes 1 with meat_bound at_least); relax_split frees meat/vegetable (any mix, "
        '"荤素都行"). When set gives an exact meat or vegetable count, give the total dishes '
        "with it (the current total if the user did not change it): a side alone sets the "
        "total to the sides, which can shrink the meal. Ask the user instead of calling this "
        "for a vague wish. A result with count_gaps carries candidates: fitting dishes per "
        "missing category (" + NO_OTHER_DISH_NOTE + "). " + REMOVED_MARK_NOTE
    ),
)
def change_counts_tool(runtime: ToolRuntime[MainDeps], **fields: Any) -> Command:
    state = runtime.state
    plan = state.get("current_plan")
    if not has_dishes(plan):
        return no_plan_command(runtime)
    args = CountChangeArgs.model_validate(fields)
    with runtime.context.session_factory() as session:
        live, _ = live_plan(session, plan)
        # No dish changes between the ops: each reads the same present counts.
        present = present_counts(live["recipes"])
        table = load_default_table(session)
        target = current_target(state)
        try:
            for arg in args.changes:
                target = apply_count_change(target, count_op(arg), present, table)
        except CountProblem as problem:
            payload = {"status": "problem", "problem": problem.code}
            return Command(update={"messages": [tool_message(runtime, payload)]})
        change = condition_change(
            session,
            dict(state),
            request=dict(state.get("plan_request") or {}),
            target=target,
            locale=state.get("locale") or "en",
            client=runtime.context.client,
        )
    message = tool_message(runtime, condition_payload(change))
    if change.card is None:
        return Command(update={"messages": [message]})
    return Command(update={**condition_update(state, change), "messages": [message]})


COUNT_TOOLS: list[BaseTool] = [change_counts_tool]
