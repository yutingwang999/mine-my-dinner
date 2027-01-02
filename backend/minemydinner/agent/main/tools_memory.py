"""The main agent's memory tools (plan 2b spec "Tools"): the user's own lasting taste, written
in the turn it is said.

Every call that writes adds one decision (line) to the turn's one `MemoryWrite` row, the row
of `(thread_id, user_index)`, so today's memory item, undo, choose and confirm
(`memory/lines.py`) work on agent threads unchanged. The decisions are those of
`memory/apply.py`. A decision carries the tool call's id, so a call run again (a turn resumed
after an interrupt) returns its earlier line and writes nothing.

Dishes are named by recipe id; a note's `target` is a note label ("n1") of the listing the
context block shows (the current plan's dishes, then the recent saved dishes), and a
preference's `target` is the preference key. The model never sees a Store note key.

A rule or allergy line also fixes the current plan in the same call (`_fix_plan`): code
removes the unlocked dishes that break it, as `change_conditions` does.
"""

import logging
import threading
from collections.abc import Callable, Sequence
from typing import Any, Literal

from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import BaseTool, tool
from langgraph.store.base import BaseStore
from langgraph.types import Command
from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import select
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session

from minemydinner.agent.main.candidates import NO_OTHER_DISH_NOTE, REMOVED_MARK_NOTE
from minemydinner.agent.main.conditions import condition_change
from minemydinner.agent.main.counts import current_target
from minemydinner.agent.main.state import MainDeps
from minemydinner.agent.main.tool_message import tool_message
from minemydinner.agent.main.tools_conditions import condition_payload, condition_update
from minemydinner.agent.request import MAIN_PROMPT_VERSION
from minemydinner.memory.apply import (
    ADD,
    DishResolution,
    NoteAction,
    apply_note,
    apply_rating,
    dish_decision,
    note_actions,
    preference_decision,
    rule_decision,
)
from minemydinner.memory.extraction import (
    LabelledNote,
    NoteItem,
    PreferenceItem,
    RatingItem,
    RecentDish,
    RuleItem,
    labelled_dish_notes,
    recent_dishes,
)
from minemydinner.models import DietaryRule, MemoryWrite, Recipe
from minemydinner.seed import ensure_self_diner
from minemydinner.settings import get_settings

logger = logging.getLogger(__name__)

SAVE_RATING = "save_rating"
SAVE_NOTE = "save_note"
SAVE_RULE = "save_rule"
OFFER_ALLERGY = "offer_allergy"
SAVE_PREFERENCE = "save_preference"
ASK_WHICH_DISH = "ask_which_dish"
MEMORY_TOOL_NAMES = frozenset(
    {SAVE_RATING, SAVE_NOTE, SAVE_RULE, OFFER_ALLERGY, SAVE_PREFERENCE, ASK_WHICH_DISH}
)
# Decision keys the model is never sent: the call id (server bookkeeping) and a note's Store
# key. A preference key is sent: it is what the context block shows the model.
_HIDDEN_KEYS = ("call_id", "note_key")
# The model name of a row whose turn recorded no model call (never the case in a real turn).
UNKNOWN_MODEL = "unknown"
# The states of a rule or allergy line that hold a rule the current plan must follow. A hint
# (a diet word) holds none.
PLAN_RULE_STATES = ("applied", "offered", "known")


# ---- the turn's row ----

_locks_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}


def _thread_lock(thread_id: str) -> threading.Lock:
    """The lock that serializes one thread's memory writes: the calls of one model message
    run in parallel, and each reads and rewrites the turn's row."""
    with _locks_guard:
        return _locks.setdefault(thread_id, threading.Lock())


def _turn_row(session: Session, thread_id: str, user_index: int) -> MemoryWrite | None:
    return session.scalars(
        select(MemoryWrite)
        .where(MemoryWrite.thread_id == thread_id, MemoryWrite.user_index == user_index)
        .order_by(MemoryWrite.id)
        .with_for_update()
    ).first()


def turn_write(
    session: Session, thread_id: str, user_index: int, message: str, locale: str, model: str
) -> MemoryWrite:
    """The turn's row: found by thread and user message index, else created empty (flushed,
    not committed: `append_decision` commits it with its first line)."""
    row = _turn_row(session, thread_id, user_index)
    if row is not None:
        return row
    row = MemoryWrite(
        thread_id=thread_id,
        user_index=user_index,
        message=message,
        locale=locale,
        prompt_version=MAIN_PROMPT_VERSION,
        model=model,
        extraction=[],
        decisions=[],
    )
    session.add(row)
    session.flush()
    return row


def _done(row: MemoryWrite | None, call_id: str) -> dict[str, Any] | None:
    if row is None:
        return None
    return next((d for d in row.decisions if d.get("call_id") == call_id), None)


def append_decision(
    session: Session,
    row: MemoryWrite,
    call_id: str,
    call: dict,
    decision: dict,
    order: Sequence[str] = (),
) -> dict:
    """Add the call's line to the row and commit; the line carries `call_id`. A call already
    on the row returns its line and writes nothing. `order` is the turn's tool call ids in
    call order: a line goes after every line of an earlier or equal call, so the parallel
    calls of one message keep their call order whichever runs first (lines of earlier
    messages always stay where they are)."""
    earlier = _done(row, call_id)
    if earlier is not None:
        return earlier
    line = {**decision, "call_id": call_id}
    entry = {"call_id": call_id, **call}
    rank = {item: index for index, item in enumerate(order)}
    mine = rank.get(call_id, len(rank))

    def position(items: list[dict]) -> int:
        return sum(1 for item in items if rank.get(item.get("call_id"), -1) <= mine)

    decisions = list(row.decisions)
    decisions.insert(position(decisions), line)
    extraction = list(row.extraction or [])
    extraction.insert(position(extraction), entry)
    row.decisions = decisions
    row.extraction = extraction
    session.commit()
    return line


# ---- reading the turn ----


def user_index(messages: list) -> int:
    """The turn's user message index: the key of its `MemoryWrite` row with the thread."""
    return sum(isinstance(m, HumanMessage) for m in messages) - 1


def _user_text(state: dict) -> str:
    user = next((m for m in reversed(state["messages"]) if isinstance(m, HumanMessage)), None)
    return user.text if user is not None else ""


def _call_order(state: dict) -> list[str]:
    """Every tool call id of the thread's model messages, in call order."""
    return [
        call["id"]
        for message in state["messages"]
        if isinstance(message, AIMessage)
        for call in message.tool_calls
    ]


def _message_calls(state: dict, call_id: str) -> list[dict]:
    """The tool calls of the model message that holds `call_id`, in order."""
    for message in reversed(state["messages"]):
        if isinstance(message, AIMessage) and any(c["id"] == call_id for c in message.tool_calls):
            return list(message.tool_calls)
    return []


def _agent_model(session: Session, run_id: int | None) -> str:
    """The model that served the turn's newest model call, as its planning record names it."""
    if run_id is None:
        return UNKNOWN_MODEL
    names = session.execute(
        sql_text(
            "SELECT e->>'model_name' FROM planning_runs, jsonb_array_elements(events) e "
            "WHERE id = :id AND e->>'kind' = 'model_call'"
        ),
        {"id": run_id},
    ).scalars().all()
    return next((name for name in reversed(names) if name), UNKNOWN_MODEL)


def plan_dishes(values: dict) -> list[RecentDish]:
    """The current plan's dishes, in the card's order."""
    plan = values.get("current_plan") or {}
    return [
        RecentDish(recipe_id=recipe["id"], title=recipe["title"], saved_on=None)
        for recipe in plan.get("recipes") or []
    ]


def listed_dishes(session: Session, values: dict) -> list[RecentDish]:
    """The dishes whose notes the agent sees, in listing order: the current plan's, then the
    recent saved ones (`recent_dishes`)."""
    return plan_dishes(values) + recent_dishes(session, get_settings())


def dish_labels(
    store: BaseStore, dishes: list[RecentDish], left_out: frozenset[str] = frozenset()
) -> dict[int, list[LabelledNote]]:
    """`labelled_dish_notes(store, dishes)`, as if the notes `left_out` (Store keys) were not
    there: the labels the model saw before this message's own adds."""
    return labelled_dish_notes(store, dishes, left_out)


# ---- running a memory call ----


class Refused(Exception):
    """A call refused with an error code; nothing is written."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _line_for_model(line: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in line.items() if key not in _HIDDEN_KEYS}


def _library_dish(session: Session, recipe_id: int) -> RecentDish:
    recipe = session.get(Recipe, recipe_id)
    if recipe is None:
        raise Refused("not_in_library")
    return RecentDish(recipe_id=recipe.id, title=recipe.title, saved_on=None)


def _run_memory(
    runtime: ToolRuntime[MainDeps],
    name: str,
    args: dict[str, Any],
    check: Callable[[Session], Any],
    decide: Callable[[Session, MemoryWrite, Any], dict[str, Any]],
) -> dict[str, Any]:
    """One memory call: its earlier line when it already ran; else `check` (which raises
    `Refused` before anything is written), the turn's row, `decide`'s line, appended and
    committed. A failure rolls back and becomes `tool_failed`, so one bad call never ends
    the turn."""
    deps = runtime.context
    state = runtime.state
    call_id = runtime.tool_call_id
    thread_id = runtime.config["configurable"]["thread_id"]
    index = user_index(state["messages"])
    try:
        with _thread_lock(thread_id), deps.session_factory() as session:
            try:
                row = _turn_row(session, thread_id, index)
                earlier = _done(row, call_id)
                if earlier is not None:
                    session.rollback()
                    return {"line": _line_for_model(earlier)}
                checked = check(session)
                if row is None:
                    # The turn's first memory call creates the row; only then is the model
                    # read from the planning record.
                    row = turn_write(
                        session,
                        thread_id,
                        index,
                        _user_text(state),
                        state.get("locale") or "en",
                        _agent_model(session, state.get("turn_run_id")),
                    )
                decision = decide(session, row, checked)
                line = append_decision(
                    session,
                    row,
                    call_id,
                    {"tool": name, "args": args},
                    decision,
                    _call_order(state),
                )
                return {"line": _line_for_model(line)}
            except Refused as refused:
                session.rollback()
                return {"error": refused.code}
            except Exception:
                session.rollback()
                raise
    except Exception:
        logger.exception("memory tool failed")
        return {"error": "tool_failed"}


def _saved_rules(session: Session) -> tuple[int, list[DietaryRule]]:
    """The user's own diner id and saved rules, as `apply_extraction` reads them."""
    me = ensure_self_diner(session)
    saved = list(session.scalars(select(DietaryRule).where(DietaryRule.diner_id == me.id)))
    return me.id, saved


# ---- the tools ----


class SaveRatingArgs(BaseModel):
    recipe_id: int = Field(description="The rated dish's recipe id.")
    score: int = Field(ge=1, le=5, description="very bad 1, bad 2, so-so 3, good 4, very good 5.")


@tool(
    SAVE_RATING,
    args_schema=SaveRatingArgs,
    description=(
        "Save the user's rating of a dish they ate, from clear praise or blame. The id comes "
        "from the context block or a search. Returns the line written, or "
        '{"error": "not_in_library"}. The line\'s state is applied (saved) or known '
        "(already saved, nothing new). An error means nothing was written: fix the call or tell the user."
    ),
)
def save_rating(runtime: ToolRuntime[MainDeps], recipe_id: int, score: int) -> dict:
    return _run_memory(
        runtime,
        SAVE_RATING,
        {"recipe_id": recipe_id, "score": score},
        lambda session: _library_dish(session, recipe_id),
        lambda session, row, dish: apply_rating(session, dish, score),
    )


class SaveNoteArgs(BaseModel):
    recipe_id: int = Field(description="The dish's recipe id.")
    text: str = Field(
        min_length=1,
        max_length=200,
        description="Short advice for next time, in the user's language (\"咸了，减盐\").",
    )
    complaint: bool = Field(
        description="true when the note says something was wrong with the dish."
    )
    action: Literal["add", "same", "replaces"] = Field(
        description=(
            "add for a new note; same when it repeats one of the dish's listed notes; "
            "replaces when it contradicts or updates one of them."
        )
    )
    target: str | None = Field(
        default=None, description="The dish's listed note label (\"n2\") for same or replaces."
    )


def _note_action(
    store: BaseStore, session: Session, state: dict, row: MemoryWrite, call_id: str
) -> NoteAction:
    """The call's checked action (`note_actions`), over every note call of its model message
    in call order, against the labels the model saw: those of the listing without the notes
    this message's calls already added."""
    calls = _message_calls(state, call_id)
    ids = {call["id"] for call in calls}
    added = frozenset(
        line["note_key"]
        for line in row.decisions
        if line.get("call_id") in ids
        and line.get("kind") == "note"
        and line.get("action") == "add"
        and line.get("note_key")
    )
    labels = dish_labels(store, listed_dishes(session, state), added)
    items: list[tuple[NoteItem, int | None]] = []
    mine: int | None = None
    for call in calls:
        if call["name"] != SAVE_NOTE:
            continue
        try:
            args = SaveNoteArgs.model_validate(call["args"])
        except ValueError:
            continue  # A call its schema refused never runs.
        if call["id"] == call_id:
            mine = len(items)
        item = NoteItem(type="note", dish="", **args.model_dump())
        items.append((item, args.recipe_id))
    if mine is None:
        return ADD
    return note_actions(items, labels)[mine]


@tool(
    SAVE_NOTE,
    args_schema=SaveNoteArgs,
    description=(
        "Save the user's advice about a dish for next time. same and replaces name one of "
        "that dish's listed note labels; any other label is saved as a new note. Returns the "
        'line written, or {"error": "not_in_library"}. The line\'s state is applied (saved) '
        "or known (already saved, nothing new). An error means nothing was written: fix the call or tell the user."
    ),
)
def save_note(
    runtime: ToolRuntime[MainDeps],
    recipe_id: int,
    text: str,
    complaint: bool,
    action: str,
    target: str | None = None,
) -> dict:
    store = runtime.context.store

    def decide(session: Session, row: MemoryWrite, dish: RecentDish) -> dict[str, Any]:
        checked = _note_action(store, session, runtime.state, row, runtime.tool_call_id)
        return apply_note(store, dish, text, row.id, complaint, checked)

    args = {
        "recipe_id": recipe_id,
        "text": text,
        "complaint": complaint,
        "action": action,
        "target": target,
    }
    return _run_memory(
        runtime, SAVE_NOTE, args, lambda session: _library_dish(session, recipe_id), decide
    )


class SaveRuleArgs(BaseModel):
    food: str = Field(min_length=1, max_length=40, description="The one food, as the user said it.")
    kind: Literal["restriction", "dislike"] = Field(
        description="restriction for doesn't eat (不吃); dislike for doesn't like (不爱吃)."
    )

    @field_validator("kind", mode="before")
    @classmethod
    def _not_allergy(cls, value: Any) -> Any:
        if value == "allergy":
            raise PydanticCustomError(
                "use_offer_allergy",
                "use_offer_allergy: an allergy is offered with offer_allergy, never saved here",
            )
        return value


def _fix_plan(runtime: ToolRuntime[MainDeps], result: dict) -> dict | Command:
    """A rule line against the current plan (spec "A new rule against the current plan"):
    when the line holds a rule (applied, offered or known) and the thread has a plan, the
    plan's conditions and target are run again unchanged (`condition_change`), so the
    unlocked dishes that break the rule leave the plan in a new version and locked ones stay
    as `kept_conflicts`, marked as open conflicts on that version (`mark_kept`). The line is
    committed first, so the rule set holds it (an offered allergy through the tool call's
    `offered_scope`).

    A call run again (a resumed turn) runs this again on its own state: on the state it first
    ran on it makes the same one version, and on a state that already holds that version no
    dish breaks the rule and the kept ones are already marked, so no second version is
    made."""
    line = result.get("line")
    state = runtime.state
    plan = state.get("current_plan")
    if line is None or line.get("state") not in PLAN_RULE_STATES:
        return result
    if not plan or not plan.get("recipes"):
        return result
    with runtime.context.session_factory() as session:
        change = condition_change(
            session,
            dict(state),
            request=dict(state.get("plan_request") or {}),
            target=current_target(state),
            locale=state.get("locale") or "en",
            mark_kept=True,
            client=runtime.context.client,
        )
    if change.problem is not None:
        # The plan's request cannot be run again as it stands (a `request_problem` code):
        # the plan is not fixed, and the agent acts on the problem or asks the user.
        return {**result, "problem": change.problem}
    # A card with nothing removed or kept (a dish left the library) is not written: the
    # guarantee check catches not_in_library.
    if change.card is None or not (change.removed or change.kept_conflicts):
        kept = [d.model_dump() for d in change.kept_conflicts]
        return {**result, "kept_conflicts": kept} if kept else result
    message = tool_message(runtime, {**result, **condition_payload(change)})
    return Command(update={**condition_update(state, change), "messages": [message]})


def _rule_line(
    runtime: ToolRuntime[MainDeps], name: str, food: str, kind: str
) -> dict | Command:
    """A rule or allergy line, decided as `apply_extraction` decides it, for the user's own
    diner; the line then fixes the current plan (`_fix_plan`)."""

    def decide(session: Session, row: MemoryWrite, _: Any) -> dict[str, Any]:
        me, saved = _saved_rules(session)
        item = RuleItem(type="rule", food=food, kind=kind)
        return rule_decision(session, item, saved, me)

    args = {"food": food} if name == OFFER_ALLERGY else {"food": food, "kind": kind}
    return _fix_plan(runtime, _run_memory(runtime, name, args, lambda session: None, decide))


@tool(
    SAVE_RULE,
    args_schema=SaveRuleArgs,
    description=(
        "Save the user's own lasting rule about one food: restriction (doesn't eat) or "
        "dislike (doesn't like). Never for an allergy (use offer_allergy), another person's "
        "rule, or this meal only. Returns the line written; the line's state is applied "
        "(saved), known (already saved, nothing new) or hint (a diet word such as "
        "vegetarian: nothing saved). When the current plan has "
        "dishes that break a restriction, code removes them (removed, with count_gaps and "
        "count_surplus as change_conditions returns them; fill the gaps with change_plan from "
        "candidates, the fitting dishes per missing category; " + NO_OTHER_DISH_NOTE + ") "
        "and keeps dishes the user added or kept (kept_conflicts, each with the rule it "
        "breaks; say so and ask whether to swap them). A dislike removes nothing: the "
        "dishes that break it stay, with a warning. With problem (a code as "
        "change_conditions names it), the plan was not fixed: fix the request or ask the user. "
        "An error means nothing was written: fix the call or tell the user. " + REMOVED_MARK_NOTE
    ),
)
def save_rule(runtime: ToolRuntime[MainDeps], food: str, kind: str) -> dict | Command:
    return _rule_line(runtime, SAVE_RULE, food, kind)


class OfferAllergyArgs(BaseModel):
    food: str = Field(min_length=1, max_length=40, description="The one food, as the user said it.")


@tool(
    OFFER_ALLERGY,
    args_schema=OfferAllergyArgs,
    description=(
        "Offer to save the user's own allergy. Nothing is saved until the user confirms the "
        "line; until then it counts as the user's rule in this conversation. Returns the line "
        "written; the line's state is offered (waiting for the user) or known (already "
        "saved). The current plan's dishes that break it are removed or kept as save_rule "
        "says, with candidates for each gap (" + NO_OTHER_DISH_NOTE + "). " + REMOVED_MARK_NOTE
    ),
)
def offer_allergy(runtime: ToolRuntime[MainDeps], food: str) -> dict | Command:
    return _rule_line(runtime, OFFER_ALLERGY, food, "allergy")


class SavePreferenceArgs(BaseModel):
    text: str = Field(
        min_length=1,
        max_length=80,
        description="The taste or tendency, short, in the user's words.",
    )
    action: Literal["add", "same", "replaces"] = Field(
        description=(
            "add for a new preference; same when it restates a listed one; replaces when it "
            "contradicts a listed one."
        )
    )
    target: str | None = Field(
        default=None, description="The listed preference's key for same or replaces."
    )


@tool(
    SAVE_PREFERENCE,
    args_schema=SavePreferenceArgs,
    description=(
        "Save one of the user's lasting tastes or tendencies. Returns the line written; the "
        "line's state is applied (saved) or known (already saved, nothing new)."
    ),
)
def save_preference(
    runtime: ToolRuntime[MainDeps], text: str, action: str, target: str | None = None
) -> dict:
    store = runtime.context.store
    item = PreferenceItem(type="preference", text=text, action=action, target=target)
    return _run_memory(
        runtime,
        SAVE_PREFERENCE,
        {"text": text, "action": action, "target": target},
        lambda session: None,
        lambda session, row, _: preference_decision(store, item, row.id),
    )


class AskWhichDishArgs(BaseModel):
    kind: Literal["rating", "note"] = Field(description="What waits for the dish.")
    dish: str = Field(description="The dish in the user's words.")
    candidates: list[int] = Field(
        description=(
            "The recipe ids it may be, at least two; empty when no library dish fits the "
            "name at all."
        )
    )
    score: int | None = Field(default=None, ge=1, le=5, description="The rating, for kind rating.")
    text: str | None = Field(
        default=None, min_length=1, max_length=200, description="The note, for kind note."
    )
    complaint: bool | None = Field(
        default=None, description="The note's complaint marker, for kind note."
    )

    @model_validator(mode="after")
    def _pending(self) -> "AskWhichDishArgs":
        if self.kind == "rating" and self.score is None:
            raise ValueError("a rating needs its score")
        if self.kind == "note" and (self.text is None or self.complaint is None):
            raise ValueError("a note needs its text and complaint")
        return self


def _candidates(session: Session, ids: list[int]) -> list[RecentDish]:
    """The candidates as the user is offered them, in the given order: each a library dish
    (else the call is refused), with its saved date when it is a recent saved dish."""
    ids = list(dict.fromkeys(ids))
    recipes = {r.id: r for r in session.scalars(select(Recipe).where(Recipe.id.in_(ids)))}
    if len(recipes) != len(ids):
        raise Refused("not_in_library")
    if len(ids) == 1:
        raise Refused("too_few_candidates")
    saved = {dish.recipe_id: dish.saved_on for dish in recent_dishes(session, get_settings())}
    return [
        RecentDish(recipe_id=i, title=recipes[i].title, saved_on=saved.get(i)) for i in ids
    ]


@tool(
    ASK_WHICH_DISH,
    args_schema=AskWhichDishArgs,
    description=(
        "For a rating or note whose dish is not clear: the user picks the dish from the "
        "candidates (at least two library recipe ids), and only then is it written. With no "
        "candidates, the line says the dish was not found. Never guess a dish instead. "
        "Returns the line written, or "
        '{"error": "not_in_library" | "too_few_candidates"}. The line\'s state is choose '
        "(the user picks the dish) or not_found. An error means nothing was written: fix the call or tell the user."
    ),
)
def ask_which_dish(
    runtime: ToolRuntime[MainDeps],
    kind: str,
    dish: str,
    candidates: list[int],
    score: int | None = None,
    text: str | None = None,
    complaint: bool | None = None,
) -> dict:
    state = runtime.state
    store = runtime.context.store
    if kind == "rating":
        item: RatingItem | NoteItem = RatingItem(type="rating", dish=dish, score=score)
    else:
        item = NoteItem(type="note", dish=dish, text=text, complaint=complaint, action="add")

    def decide(session: Session, row: MemoryWrite, found: list[RecentDish]) -> dict[str, Any]:
        if not found:
            return dish_decision(session, store, item, DishResolution(kind="none"), row.id, ADD)
        on_plan = {d.recipe_id for d in plan_dishes(state)}
        resolution = DishResolution(
            kind="choose",
            candidates=found,
            card_ids=[d.recipe_id for d in found if d.recipe_id in on_plan],
        )
        return dish_decision(session, store, item, resolution, row.id, ADD)

    args = {
        "kind": kind,
        "dish": dish,
        "candidates": candidates,
        "score": score,
        "text": text,
        "complaint": complaint,
    }
    return _run_memory(
        runtime,
        ASK_WHICH_DISH,
        args,
        lambda session: _candidates(session, candidates) if candidates else [],
        decide,
    )


MEMORY_TOOLS: list[BaseTool] = [
    save_rating,
    save_note,
    save_rule,
    offer_allergy,
    save_preference,
    ask_which_dish,
]
