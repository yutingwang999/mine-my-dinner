import dataclasses
import inspect
import json
import logging
import uuid
from collections.abc import Callable, Collection, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.config import get_stream_writer
from langgraph.store.base import BaseStore
from langgraph.types import Command, interrupt
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from minemydinner.agent.actions import action_of, apply_action, on_plan_counts, spec_changes
from minemydinner.agent.card_text import (
    NEXT_ACTION_ORDER,
    counts_text,
    is_zh,
    next_actions,
    no_plan_reason,
    reason_text,
    side_phrases,
)
from minemydinner.agent.change_rules import carry_unstated, revision_spec
from minemydinner.agent.change_step import (
    UNFINISHED,
    any_mix_request,
    button_reading,
    change_actions,
    change_unmet,
    conditions_changed,
    fallback_pick,
    needs_picker,
    needs_wish_met,
    reader_problem,
    reading_changes_nothing,
    result_spec,
    relax_split_spec,
    slot_results,
    unfinished_items,
    unfinished_reading,
    unused_must,
    withhold_count_drops,
    without_picks,
    without_unmet_wish_picks,
)
from minemydinner.agent.change_text import (
    also_accepts_sentence,
    card_search_notes,
    carried_overrides,
    change_sentences,
    change_wish_unmet,
    conditions_only_note,
    current_plan_text,
    deleted_note,
    diners_unchanged_sentence,
    dish_facts,
    empty_plan_question,
    failed_note,
    from_version,
    kept_locked,
    locked_changed_text,
    locked_count_kept,
    must_unmet_names,
    open_conflict_ids,
    parse_problem,
    partial_text,
    reading_sentence,
    remade_sentence,
    revision_defaults,
    rule_reason,
    unchanged_card,
    unchanged_note,
    unfinished_sentence,
    unmatched_sentence,
    which_dish_question,
    who_eats_sentence,
    wish_matched_nothing,
    wish_targets_capped,
    wish_targets_locked,
    wish_unmet_actions,
    typed_save_text,
    wish_unmet_entries,
    without_deleted,
)
from minemydinner.agent.diners import (
    DinerAnswer,
    SettledDiners,
    answer_summary,
    apply_answer,
    build_card,
    build_follow_up_card,
    card_needed,
    constraints_from,
    guest_key,
    mark_memory_rules,
    match_unnamed,
    not_yet_known,
    profile_rules,
    settled_friend_deleted,
    settled_from_plan,
    settled_rules,
    stated_friend_rules,
    stated_to_rules,
)
from minemydinner.agent.labels import (
    Friend,
    LabelTable,
    current_labels,
    current_table,
    find_friends,
    labels_scope,
    load_label_context,
)
from minemydinner.agent.default_table import load_default_table
from minemydinner.agent.edits import locked_ids, revised_card
from minemydinner.agent.saving_flow import save_newest
from minemydinner.agent.diner_change import (
    message_sets_counts,
    moved_counts,
    must_change,
    people_constraints,
    remakes,
)
from minemydinner.agent.follow_up import (
    FollowUpReading,
    ReadAdd,
    ReadConditions,
    ReadCounts,
    confirmed_set_lines,
    hand_edit_line,
    reader_messages,
    request_after,
    stated_avoid_categories,
)
from minemydinner.agent.frame import (
    RULE_BREAKS,
    Frame,
    breaking_from,
    build_frame,
    fold,
    hidden_by,
    lookup_named,
)
from minemydinner.agent.middleware import dump_message
from minemydinner.agent.plan_card import (
    build_dishes_card,
    card_base,
    meal_constraints,
    parsed_categories,
    text_rule_words,
    unmatched_avoid_words,
    with_meal_avoid,
)
from minemydinner.agent.picker import (
    PICK_MAX_ATTEMPTS,
    Picks,
    apply_picks,
    choice_slots,
    conditions_line,
    must_use_misses,
    picker_messages,
    salvaged_picks,
)
from minemydinner.agent.planner import (
    PICK_MODEL_CALL_LIMIT,
    PICK_TOOLS_VERSION,
    PICK_TURN_MODEL_CALLS,
    TOOLS_VERSION,
    PlanProposal,
    build_picker,
    build_planner,
)
from minemydinner.agent.questions import parse_messages
from minemydinner.agent.records import PlanningRecorder
from minemydinner.agent.request import (
    AGENT_PLANNER_PROMPT_VERSION,
    COUNT_FIELDS,
    PROMPT_VERSION,
    REPLAN_MESSAGE,
    REQUEST_STYLES,
    ParsedRequest,
    apply_defaults,
    get_request_style,
    load_prompt,
    needs_question,
    request_problem,
    set_request_style,
)
from minemydinner.agent.state import ChatState
from minemydinner.llm.client import map_strings
from minemydinner.agent.planner_memory import memory_lines, planner_today
from minemydinner.memory.apply import memory_rule_targets
from minemydinner.memory.store import list_taste_preferences
from minemydinner.memory.conflict import conflict_question, gated_decisions, with_replacements
from minemydinner.memory.turns import (
    MEMORY_WAIT_SECONDS,
    MemoryTurns,
    memory_turn_reply,
)
from minemydinner.models import Diner, Recipe
from minemydinner.planning.composition import composition_gap, count_categories, side_ranges
from minemydinner.planning.context import MEAL_KEY, diner_codes, load_planning_context
from minemydinner.planning.feasibility import Shortfall, check_feasibility, needed_dish_types
from minemydinner.planning.fingerprint import schema_version
from minemydinner.planning.inventory import meal_preferences
from minemydinner.planning.search import ExcludedRecipe, unknown_allergen_exclusions
from minemydinner.planning.dish_memory import dish_memory, read_memory
from minemydinner.planning.favourites import find_favourites, left_out_reasons
from minemydinner.planning.shortlist import (
    ShortlistEntry,
    build_shortlist_result,
    fallback_ids,
)
from minemydinner.planning.stock import compute_missing
from minemydinner.planning.tools import FAVOURITE_MARK, PlannerDeps
from minemydinner.planning.validate import PlanSpec, ValidationResult, validate_plan

# Retries after the first proposal fails validation (design 7.3: at most N times).
MAX_RETRIES = 2
# The record's reason for a picked dish left out because it misses a must-use ingredient.
MUST_USE_MISS = "does not use the must-use ingredient"
# A plan with one of these violations is never shown (design 6.3).
NEVER_SHOWN = ("H2", "H5")

OTHER_REPLY_EN = (
    "I can help you plan dinners from your recipes and what you have at home. "
    "Tell me what you would like to cook, for how many people, and I will suggest a plan."
)
OTHER_REPLY_ZH = "我可以根据你的菜谱和家里现有的食材帮你安排晚餐。告诉我你想做什么、几个人吃，我来给你出方案。"
NO_PLAN_NOTE_EN = (
    "I could not find a plan that meets every hard rule, so none is shown. "
    "Below is what stopped it and what you can change."
)
NO_PLAN_NOTE_ZH = "没有找到满足所有硬性规则的方案，所以这次不展示方案。下面是原因和可以调整的地方。"
EARLY_STOP_NOTE_EN = (
    "This request cannot be met as it stands, so I have not planned anything. "
    "Below is why and what you can change."
)
EARLY_STOP_NOTE_ZH = "按现在的条件这个需求做不到，所以没有出方案。下面是原因和可以调整的地方。"
NO_PLAN_NOTE_BARE_EN = (
    "I could not find a plan that meets every hard rule, so none is shown. "
    "Below is what stopped it. Send the request again to try once more."
)
NO_PLAN_NOTE_BARE_ZH = "没有找到满足所有硬性规则的方案，所以这次不展示方案。下面是原因，可以再发一次请求重试。"
CLOSEST_NOTE_EN = "This is the closest plan I could find. Some rules are not met; see below."
UNCLEAR_REPLY_EN = (
    "I could not make sense of the number of dishes in that request, so I have not planned "
    "anything. Tell me again how many of each kind you would like."
)
UNCLEAR_REPLY_ZH = "我没能理解这次要几道菜，所以没有出方案。请再告诉我每一类各要几道。"
CLOSEST_NOTE_ZH = "这是我能找到的最接近的方案，有些规则没有满足，详见下方。"
# A new plan whose taste wish the planner could not meet (plan 3b-1b spec 5.6); {wish} is the
# request's query, the "The user feels like" line of the planner's opening.
WISH_UNMET_NOTE_ZH = "菜谱库里没有符合“{wish}”的菜，先按其他要求给你配了这份。"
WISH_UNMET_NOTE_EN = "Nothing in your library fits “{wish}”, so this plan follows your other requests."
# The note of a plan code picked from the shortlist when the planner gave no answer and the
# request has no wish.
FALLBACK_NOTE_ZH = "这份方案是按你的要求从菜谱库里直接选出的。"
FALLBACK_NOTE_EN = "This plan was picked from your library to fit your request."
# The problem the picker is told when a reply carried no answer (plan 3b-2 Task 11 fix 1).
PICK_NO_ANSWER = "You gave no answer. Answer with the PickerAnswer tool."
# The re-ask after an answer whose arguments were cut short (Task 11 fix 3, fix round 1).
PICK_CUT_ANSWER = (
    "Your answer was cut short before it ended. Answer again in full with the PickerAnswer "
    "tool."
)
# No plan because every attempt came back with no dishes (nothing was blocked by a rule).
EMPTY_PLAN_NOTE_ZH = "这次没能为这个要求配出菜，所以没有出方案。可以再发一次请求重试。"
EMPTY_PLAN_NOTE_EN = (
    "I could not put any dishes together for this request, so no plan is shown. "
    "Send the request again to try once more."
)

logger = logging.getLogger(__name__)


# What a message asks for, as the route prompt (route_v6) answers it (plan 3b-1 spec 5.1). The
# route runs only when the thread has no plan with dishes (plan 3b-2): "revise" stays a
# follow-up of the current plan (no dishes) when there is one, else plans; "unsure" plans.
IntentName = Literal["plan", "revise", "unsure", "other"]


class Intent(BaseModel):
    intent: IntentName


ROUTE_SCHEMA_VERSION = schema_version(Intent)


_PLAN_LINE_CATEGORIES = (
    ("soups", "soup", "soups"),
    ("staples", "staple food", "staple foods"),
    ("desserts", "dessert", "desserts"),
    ("snacks", "snack", "snacks"),
)


# Marks the plan line as the app's, so the parse does not take it for the user's newest words.
APP_NOTE_PREFIX = "[App note, not written by the user] "
PLAN_LINE_PREFIX = f"{APP_NOTE_PREFIX}Current plan: "
# Heads the who-eats lines the parse gets with a confirmed set (plan 3b-3b spec 5.3).
WHO_EATS_HEADER = "Who eats this meal:"


def who_eats_text(lines: list[str]) -> str:
    """The who-eats lines (`confirmed_set_lines`, labels only) under their header."""
    return "\n".join([WHO_EATS_HEADER, *lines])


def current_plan_line(plan: dict) -> str:
    """The current plan as one fixed line for the parse input of a revise turn (spec 5.3), in
    the parse prompt's terms: "dishes" are the meat plus vegetable dishes. Titles only; never
    a diner."""
    if not plan["recipes"]:
        return f"{PLAN_LINE_PREFIX}no dishes"
    counts = count_categories(r["dish_type"] for r in plan["recipes"])
    parts = []
    if counts["dishes"]:
        noun = "dish" if counts["dishes"] == 1 else "dishes"
        parts.append(
            f"{counts['dishes']} {noun} ({counts['meat_dishes']} meat, "
            f"{counts['vegetable_dishes']} vegetable)"
        )
    for name, one, many in _PLAN_LINE_CATEGORIES:
        if counts[name]:
            parts.append(f"{counts[name]} {one if counts[name] == 1 else many}")
    titles = ", ".join(r["title"] for r in plan["recipes"])
    # A dish type outside the categories is listed by title only.
    return f"{PLAN_LINE_PREFIX}{', '.join(parts) or 'other dishes'}: {titles}"


def _model_call_event(client: Any, step: str, messages: list, result: Any) -> dict:
    """A route or parse call as a planning-record event, in the planner's `model_call` shape.
    Every string goes through the pre-hooks, so saved nicknames are recorded as codes."""
    return {
        "kind": "model_call",
        "step": step,
        "model_name": result.model_name,
        "provider": getattr(result, "provider", None),
        "fallback_used": result.fallback_used,
        "served_model": getattr(result, "served_model", None),
        "messages": [dump_message(m) for m in client.prepare_messages(messages)],
        "response": map_strings(result.parsed.model_dump(), client.prepare_text),
    }


@dataclass
class GraphDeps:
    session_factory: Any
    client: Any
    recorder: PlanningRecorder
    # The LLMClient task name for every model call in the graph.
    task: str = "planning"
    # False sends the planner the request summary alone, with no shortlist (evaluation).
    use_shortlist: bool = True
    # Query embeddings per planning run (by run_id), shared by the shortlist and every
    # attempt's searches. Kept here, not in the checkpointed state; dropped when the run ends.
    run_query_vectors: dict[int, dict[str, list[float]]] = field(default_factory=dict)
    # The memory extraction jobs of the chat's typed messages (T1.6 spec 6.5): the `other`
    # node waits for its turn's. None: no extraction (the graph alone, evaluation).
    memory_turns: MemoryTurns | None = None
    # The rule targets the memory line of a thread's user message holds, as
    # `(session, thread_id, user_index)`: the diner card marks them on agent threads, whose
    # memory is written by tools. None on the workflow graph.
    memory_targets: Callable[[Session, str, int], set[tuple]] | None = None
    # Agent engine only: the dishes' ratings and notes reach planning (search hits and the
    # shortlist) from `store`. Off, planning is byte for byte what the workflow sends.
    memory_in_planning: bool = False
    store: BaseStore | None = None


def load_route_prompt() -> str:
    return load_prompt("route")


def _report_progress(step: str) -> None:
    """A progress step the stream shows now, while the node still runs (the nodes' own steps
    are reported when they finish). Nothing happens outside a streamed run."""
    try:
        get_stream_writer()({"progress": step})
    except RuntimeError:
        pass


def other_reply(locale: str) -> str:
    return OTHER_REPLY_ZH if locale == "zh" else OTHER_REPLY_EN


def _matched_friend_ids(
    texts: Sequence[str],
    friends: Sequence[Friend],
    food_terms: Collection[str],
    parsed: ParsedRequest,
    labels: LabelTable,
) -> list[int]:
    """Saved friends named in the current request's own words, then those the parse gave a
    stated rule by label, in that order, once each."""
    found = [
        friend.diner_id
        for text in texts
        for _, _, friend in find_friends(text, friends, food_terms)
    ]
    found += list(stated_friend_rules(parsed, labels))
    existing = {friend.diner_id for friend in friends}
    return [diner_id for diner_id in dict.fromkeys(found) if diner_id in existing]


def _reuses_parse(state: ChatState) -> bool:
    """True when the latest message is the fixed "plan again" message (spec 5.7) and the
    thread holds a parsed request: code reuses that request instead of a route and a parse
    call. The fixed text as a thread's first message takes the normal path."""
    last = state["messages"][-1]
    return (
        state.get("request") is not None
        and isinstance(last, HumanMessage)
        and isinstance(last.content, str)
        and last.content.strip() in REPLAN_MESSAGE.values()
    )


def _is_action_message(state: ChatState) -> bool:
    """True when the latest message is a fixed next-action button message and the thread has a
    request. Such a turn never makes a route call (the button's change is known in code): code
    changes the card's request and nothing is parsed (plan 3b-1b spec 5.5). As a thread's
    first message the text takes the normal path."""
    last = state["messages"][-1]
    return (
        state.get("request") is not None
        and isinstance(last, HumanMessage)
        and isinstance(last.content, str)
        and action_of(last.content) is not None
    )


def _has_dishes(state: ChatState) -> bool:
    """The thread has a current plan with at least one dish. An early stop or a no-plan reply
    is a current plan with no dishes: there is nothing to read a follow-up against."""
    plan = state.get("current_plan")
    return bool(plan and plan.get("recipes"))


def _reads_follow_up(state: ChatState) -> bool:
    """Plan 3b-2 spec 5.1: a message on a thread whose plan has dishes is read once by the
    reader instead of the route. The fixed messages ("plan again" and the next-action
    buttons) keep their own paths and never reach the reader. A thread created with no
    message yet (the API's initial checkpoint) is routed."""
    if not state.get("messages"):
        return False
    last = state["messages"][-1]
    return (
        _has_dishes(state)
        and isinstance(last, HumanMessage)
        and isinstance(last.content, str)
        and not _reuses_parse(state)
        and not _is_action_message(state)
    )


# The intent each reading kind continues with: a change takes the change path (no parse); a
# people message is parsed as a follow-up (the plan line, `carry_unstated`), always shows the
# diner card (`after_parse`) and then adjusts the plan on the change path (`after_diners`); a
# new meal plans anew. An accept reading (plan 3b-3a spec 5.4) saves the newest card in code
# (`save_by_words`): no planning, so its route counts as "other".
READING_INTENTS = {
    "change": "revise",
    "people": "revise",
    "new_meal": "plan",
    "accept": "other",
    "other": "other",
}

# The count fields of a request, as the reader's conditions name them.
_READER_COUNTS = (
    "dishes",
    "meat_dishes",
    "vegetable_dishes",
    "soups",
    "staples",
    "desserts",
    "snacks",
)


def reader_conditions(
    request: dict, plan: dict, headcount: int | None, meal_avoid: list[str]
) -> str:
    """The meal's current conditions for the reader (spec 5.3): the counts the user stated,
    the mode, the time limit, the named ingredients, this meal's one-meal avoidance and the
    taste wish. A value the request leaves unstated falls back to the plan's spec."""
    spec = plan.get("spec") or {}
    counts = []
    for name in _READER_COUNTS:
        if request.get(name) is None:
            continue
        bound = request.get(f"{name.split('_')[0]}_bound") if name.endswith("_dishes") else None
        counts.append(f"{name} {request[name]}" + (f" ({bound})" if bound else ""))
    mode = request.get("mode") or spec.get("mode") or "not stated"
    limit = request.get("time_limit_min") or spec.get("time_limit_min")
    lines = [
        f"Headcount: {headcount if headcount is not None else 'not stated'}",
        "Counts the user stated: " + (", ".join(counts) or "none (the plan as shown)"),
        f"Mode: {mode}",
        f"Time limit: {f'{limit} minutes' if limit else 'none'}",
        "Must use: " + (", ".join(request.get("must_use") or []) or "nothing"),
        "Prefer using: " + (", ".join(request.get("prefer_use") or []) or "nothing"),
        "Leave out of this meal: " + (", ".join(meal_avoid) or "nothing"),
        f"Taste wish: {request.get('query') or 'none'}",
    ]
    return "Current conditions:\n" + "\n".join(f"- {line}" for line in lines)


def live_plan(session, current: dict) -> tuple[dict, list[int]]:
    """The current plan without the dishes deleted from the library since it was shown, and
    the ids of those dishes."""
    shown_ids = [r["id"] for r in current["recipes"]]
    existing = set(session.scalars(select(Recipe.id).where(Recipe.id.in_(shown_ids))))
    deleted = [i for i in shown_ids if i not in existing]
    return without_deleted(current, deleted), deleted


def meal_avoid_ids(session, plan: dict, constraints: dict) -> list[int]:
    """The plan's dishes that break this meal's one-meal avoidance held in `constraints`
    (plan 3b-1b spec 5.4), in plan order."""
    shown = [r["id"] for r in plan["recipes"]]
    ctx = load_planning_context(session, meal_constraints({"constraints": constraints}))
    found = validate_plan(
        session, ctx, PlanSpec.model_validate(plan["spec"]), shown, carried_overrides(plan, shown)
    )
    return list(
        dict.fromkeys(
            v.recipe_id
            for v in found.violations
            if v.code == "H2" and v.detail.get("diner_key") == MEAL_KEY
        )
    )


def _newest_card(state: ChatState) -> tuple[int, dict] | None:
    """The newest reply that has a card, as (its index in `messages`, the card): the card the
    chat keeps actionable, also after later replies without a card (an "other" reply, a
    question, the empty-plan question). None when no reply has a card."""
    plans = state.get("reply_plans") or {}
    messages = state["messages"]
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if isinstance(message, AIMessage) and (message.id or "") in plans:
            return index, plans[message.id]
    return None


def button_card(state: ChatState) -> dict | None:
    """The card that offered the button of this turn: the newest card (`_newest_card`), or
    None when no reply has a card. A card keeps the request it was built from."""
    found = _newest_card(state)
    return None if found is None else found[1]


# The plan flow's `button` input on "plan again" (the main agent's `apply_button`): with the
# fixed text as the last message, the flow's gate checks the request as the workflow's
# "plan again" does. A typed message that equals the text, planned by `make_plan`, has no
# `button` and is checked as any new request.
REPLAN_BUTTON = "replan"


def button_request(state: dict, card: dict, action: str) -> tuple[bool, dict]:
    """A button's turn (spec 5.5): whether it revises the current plan, and the card's request
    with the button's change, in code. On a revision card that kept the plan the turn revises
    the current plan again; on any other card it plans from scratch. `card` is the card that
    offered the button (`button_card`)."""
    # A card whose change was done only in part (plan 3b-2 spec 5.5) revises too: the
    # button re-runs the unfinished parts against the version it shows.
    unfinished = (card.get(UNFINISHED) or {}).get("reading")
    revises = bool(card.get("plan_kept") or unfinished) and (
        state.get("current_plan") is not None
    )
    base = card["request"]
    if revises and action == "relax_split":
        # Plan 3b-2 change fixes, fix 5: "any mix" keeps the total that turn asked
        # for, the plan shown and the typed adds it could not make (shared with a
        # typed any_mix, `any_mix_request`).
        base = any_mix_request(base, state["current_plan"], card)
    elif revises and not base.get("counts_stated_now"):
        # The card's turn stated no count: the counts are the plan the user sees
        # (3b-1 spec 5.2), so "one fewer" is one fewer than the dishes shown. A turn
        # that stated counts (a failed "再加一道") keeps them.
        base = on_plan_counts(base, state["current_plan"])
    card_spec = relax_split_spec(card) if action == "relax_split" else card.get("spec")
    return revises, apply_action(base, action, card_spec)


# The card field that keeps a kept revision card's turn words, so a button
# pressed on that card later, after turns without a card, still sees that turn's wish.
WISH_WORDS = "wish_words"


def _offering_words(state: ChatState) -> list[str]:
    """On a button revision, the user's words of the turn whose card offered the button (the
    newest card). A card that kept its plan keeps them (`WISH_WORDS`), and they already hold
    the words before an earlier button in a chain."""
    found = _newest_card(state)
    if found is None:
        return []
    words = found[1].get(WISH_WORDS)
    return [words] if words else []


def _fresh_turn(state: ChatState) -> dict:
    """The state a new message starts from, whether it is routed or read: a new request may be
    asked about once. The reader sets `reading` itself."""
    return {
        "asked_question": False,
        "button": None,
        "reading": None,
        "diners_skipped": False,
        "diners_changed": False,
        # A turn with no parse (a button, "plan again") states no number.
        "parsed_headcount": None,
    }


def _people_turn(state: ChatState) -> bool:
    """This turn's reading changes who eats on a plan with dishes (plan 3b-2 (two) spec 5.1):
    after the diner card the plan is adjusted on the change path, never planned anew."""
    return (state.get("reading") or {}).get("kind") == "people" and _has_dishes(state)


def _same_set(before: dict | None, after: dict | None) -> bool:
    """Two confirmed diner sets (`SettledDiners.to_state()`) hold the same people: the same
    diners, guests (by key and name) with the same meal-only rules, the same unmatched people
    and answer, and the same headcount. The headcount the parse stated is not compared."""

    def key(data: dict | None):
        if data is None:
            return None
        return (
            sorted(data.get("diner_ids") or []),
            sorted(json.dumps(rule, sort_keys=True) for rule in data.get("meal_rules") or []),
            sorted((data.get("guest_names") or {}).items()),
            int(data.get("others") or 0),
            data.get("others_answer"),
            int(data["headcount"]),
        )

    return key(before) == key(after)


def _button_turn(state: ChatState) -> bool:
    """This turn is a button whose request code changed (route_intent set `button`)."""
    return bool(state.get("button")) and _is_action_message(state)


def reply_card(
    card: dict, request: dict | None, plan_kept: bool = False, words: str = ""
) -> dict:
    """A reply card as `reply_plans` keeps it: with the request of the turn it was built from,
    so a button on it changes that request (spec 5.5), and `plan_kept` on a revision card that
    left the plan as it was (failed, unclear, nothing fits), so the button revises again, with
    that turn's words (`WISH_WORDS`) as the earlier wish. All three are server-only fields."""
    shown = {**card, "request": request}
    if plan_kept:
        shown["plan_kept"] = True
        if words:
            shown[WISH_WORDS] = words
    return shown


def _revises(state: ChatState) -> bool:
    """This turn changes the current plan (intent "revise" with a plan to change)."""
    return state.get("intent") == "revise" and state.get("current_plan") is not None


def _current_request(messages: list) -> list[str]:
    """The user's messages since the assistant's last reply."""
    texts: list[str] = []
    for message in reversed(messages):
        if isinstance(message, AIMessage):
            break
        if isinstance(message, HumanMessage) and isinstance(message.content, str):
            texts.insert(0, message.content)
    return texts


def _composition_gap_of(spec: PlanSpec, validation: dict) -> int:
    """How far an attempt is from the asked composition. The counts come from the H4
    finding; with no H4 finding every category already matches, so the gap is 0."""
    for finding in validation["violations"]:
        if finding["code"] == "H4":
            return composition_gap(spec, finding["detail"]["present"])
    return 0


def _violation_for_model(finding: dict, codes: dict[str, str]) -> str:
    """One violation, told to the planner so it can fix it."""
    code, recipe_id, detail = finding["code"], finding["recipe_id"], finding["detail"]
    if code == "H1":
        missing = ", ".join(detail["missing"])
        return f"Recipe {recipe_id}: not in stock: {missing}. Fridge-only mode needs them at home."
    if code == "H2" and "unknown" in detail:
        unknown = ", ".join(detail["unknown"])
        return (
            f"Recipe {recipe_id}: ingredients with unknown allergens ({unknown}) while a diner "
            "has an allergy, so it cannot be used."
        )
    if code == "H2" and detail.get("diner_key") == MEAL_KEY:
        # This meal's one-meal avoidance (spec 5.4), never worded as a diner's limit.
        subject = detail.get("line") or detail.get("text") or "an ingredient"
        return (
            f"Recipe {recipe_id}: {subject} is left out of this meal (the user's wish for "
            "this meal only), so the dish cannot be used."
        )
    if code == "H2":
        who = codes.get(detail["diner_key"], "a diner")
        if detail.get("line"):
            return f"Recipe {recipe_id}: {detail['line']} breaks a dietary limit of {who}."
        return f"Recipe {recipe_id} breaks a dietary limit of {who}."
    if code == "H3":
        lacking = ", ".join(detail["missing"])
        return f"Recipe {recipe_id}: needs cookware the household lacks: {lacking}."
    if code == "H4":
        return (
            f"The plan has {counts_text(detail, False)}; "
            f"the user wants {counts_text(detail, False, wanted=True)}."
        )
    if code == "H7":
        ids = ", ".join(str(i) for i in detail["recipes_without"])
        if detail["rule"] == "must":
            return f"No dish in the plan uses {detail['name']}, which the user requires in the meal."
        return (
            f"Every dish must use {detail['name']}, but these recipes do not: {ids}. "
            "Replace them with dishes that use it."
        )
    if code == "H5" and detail.get("reason") == "duplicate":
        return f"Recipe {recipe_id} appears more than once."
    if code == "H5":
        return f"Recipe {recipe_id} is not in the library. Use ids from tool results only."
    if code == "H6":
        return (
            f"Recipe {recipe_id}: takes {detail['time_min']} minutes, "
            f"over the {detail['limit']}-minute limit."
        )
    return f"{code}: {json.dumps(detail, ensure_ascii=False)}"




# ---- the planner's opening ----


SHORTLIST_HEADER = (
    "Shortlist: candidates from the user's library for each dish type this meal needs, "
    "best first, as JSON keyed by dish type."
)


# The opening's request-summary line per value of the request's `favourites` switch.
FAVOURITES_WORDS = {
    "liked": "dishes they like",
    "often": "dishes they cook often",
    "both": "dishes they like or cook often",
}


def _shortlist_candidate(
    entry: ShortlistEntry,
    mains: dict[int, list[str]] | None,
    memory: dict[int, dict] | None = None,
    favourites: dict[int, int] | None = None,
) -> dict:
    fields = {name: value for name, value in asdict(entry).items() if name != "dish_type"}
    if memory is not None:
        dish = memory.get(entry.id, {"rating": None, "notes": []})
        fields["rating"] = dish["rating"]
        fields["notes"] = dish["notes"]
    # A favourite the household lacks the cookware for is never marked: the planner could
    # not choose it.
    if favourites and entry.id in favourites and not entry.missing_cookware:
        fields[FAVOURITE_MARK] = favourites[entry.id]
    if mains is None:
        return fields
    out: dict = {}
    for name, value in fields.items():
        out[name] = value
        if name == "title":
            out["main"] = mains.get(entry.id, [])
    return out


def shortlist_json(
    entries: dict[str, list[ShortlistEntry]],
    complete: Collection[str] = (),
    mains: dict[int, list[str]] | None = None,
    memory: dict[int, dict] | None = None,
    favourites: dict[int, int] | None = None,
) -> str:
    """The shortlist as compact JSON, in a fixed order: dish types as the shortlist orders
    them, each as {"complete": bool, "candidates": [...]} with entries in rank order and
    fields in a fixed order (the dish type is the key). With `mains` (the picker's), each
    candidate also has "main", its main ingredient lines, right after "title"; the planner
    passes none and its text is unchanged. With `memory` (the agent engine's, by recipe id),
    each candidate ends with "rating" and "notes"; without it the text is unchanged. With
    `favourites` (recipe id to saved plans in 90 days), each favourite candidate with no
    missing cookware ends with "saved_plans_90d"."""
    data = {
        dish_type: {
            "complete": dish_type in complete,
            "candidates": [
                _shortlist_candidate(entry, mains, memory, favourites) for entry in items
            ],
        }
        for dish_type, items in entries.items()
    }
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def planner_opening(
    entries: dict[str, list[ShortlistEntry]] | None,
    summary: str,
    complete: Collection[str] = (),
    memory: dict[int, dict] | None = None,
    favourites: dict[int, int] | None = None,
) -> str:
    """The planner's first message, built once per run: the shortlist, then the request
    summary (design 5.7: most stable first). Without a shortlist, the summary alone."""
    if entries is None:
        return summary
    text = shortlist_json(entries, complete, memory=memory, favourites=favourites)
    return f"{SHORTLIST_HEADER}\n{text}\n\n{summary}"


def _split_text(spec: dict) -> str:
    """The meat and vegetable sides for the request summary, from their tightened ranges
    (design 5.11)."""
    parsed = PlanSpec.model_validate(spec)
    sides = side_phrases(side_ranges(parsed), parsed.dishes, False).values()
    return ", ".join(sides) if sides else "none (any mix of meat and vegetable dishes)"


def _merge_notes(
    notes: dict | None,
    titles: list[str],
    paused: bool,
    excluded: Sequence[ExcludedRecipe] = (),
) -> dict:
    """Search notes with `titles` and `excluded` added (once each) and `paused` or-ed in.
    `left_out_details` holds the ingredient lines per recipe."""
    notes = notes or _empty_search_notes()
    left_out = list(notes["left_out_unknown_allergens"])
    details = list(notes["left_out_details"])
    known = {d["id"] for d in details}
    for item in excluded:
        if item.id not in known:
            known.add(item.id)
            details.append({"id": item.id, "title": item.title, "lines": list(item.lines)})
    titles = [*titles, *(item.title for item in excluded)]
    left_out += [t for t in dict.fromkeys(titles) if t not in left_out]
    return {
        "left_out_unknown_allergens": left_out,
        "left_out_details": details,
        "semantic_paused": bool(notes["semantic_paused"]) or paused,
    }


# ---- the graph ----


def _notes_from_searches(notes: dict | None, messages: list) -> dict | None:
    """Search notes with what each search_recipes result in `messages` left out added."""
    for message in messages:
        if not (isinstance(message, ToolMessage) and message.name == "search_recipes"):
            continue
        try:
            result = json.loads(message.content)
        except (TypeError, ValueError):
            continue
        if not isinstance(result, dict):
            continue
        notes = _merge_notes(
            notes,
            list(result.get("left_out_unknown_allergens", [])),
            bool(result.get("semantic_paused")),
        )
    return notes


def _empty_search_notes() -> dict:
    return {"left_out_unknown_allergens": [], "left_out_details": [], "semantic_paused": False}


# The keys a thread keeps across turns: the plan flow takes them as input with the turn's
# messages, locale and parsed request.
PERSISTENT_KEYS: tuple[str, ...] = (
    "current_plan",
    "plan_versions",
    "plan_request",
    "reply_plans",
    "settled_diners",
    "diner_labels",
    "questions",
    "saved_plan_id",
    "saved_plans",
    "spec",
    "constraints",
    "request",
    "defaults_used",
    "asked_question",
    "meal_target",
)


@dataclass
class WorkflowNodes:
    """Every node and router `build_graph` registers, under their own names, plus the checks
    the plan flow's gate reuses (`diner_card_needed`, `friend_deleted_since`) and the label
    wrapper (`with_labels`)."""

    route_intent: Callable
    read_follow_up: Callable
    other: Callable
    save_by_words: Callable
    parse_request: Callable
    ask_style: Callable
    ask_question: Callable
    select_diners: Callable
    unclear: Callable
    load_context: Callable
    planner: Callable
    feasibility_step: Callable
    check_plan: Callable
    present_plan: Callable
    build_change: Callable
    pick_dishes: Callable
    present_change: Callable
    after_reading: Callable
    choose: Callable
    after_parse: Callable
    after_diners: Callable
    diner_card_needed: Callable
    friend_deleted_since: Callable
    with_labels: Callable


def workflow_nodes(deps: GraphDeps) -> WorkflowNodes:
    """The workflow's nodes and routers, built over `deps`; `build_graph` registers them,
    and `build_plan_flow` reuses the planning ones."""
    planner_agent: CompiledStateGraph | None = None

    def get_planner() -> CompiledStateGraph:
        # Built on first use, so conversations that never plan never build a model.
        nonlocal planner_agent
        if planner_agent is None:
            planner_agent = build_planner(deps)
        return planner_agent

    picker_agent: CompiledStateGraph | None = None

    def get_picker() -> CompiledStateGraph:
        nonlocal picker_agent
        if picker_agent is None:
            picker_agent = build_picker(deps)
        return picker_agent

    def _favourites_value(state: ChatState) -> str | None:
        """The request's favourites switch on the agent engine; None on the workflow. Read
        from the request dict: the workflow's ParsedRequest drops the key."""
        if not deps.memory_in_planning:
            return None
        return (state.get("request") or {}).get("favourites") or None

    def memory_gate(intent: str, config: RunnableConfig) -> str:
        """T1.6 spec 6.3 (added 2026-12-03): a typed message whose memory extraction says it
        only states memory (a dish judgement, a note, a lasting taste) asks nothing of the
        meal, so a turn decided to build or change a plan goes to `other` instead. The wait
        is the rest of the job's one deadline; a failed or late job leaves the decided
        intent. A rule or an allergy changes this meal, so it keeps the decided path."""
        if intent not in ("plan", "revise") or deps.memory_turns is None:
            return intent
        turn = deps.memory_turns.wait(config["configurable"]["thread_id"], MEMORY_WAIT_SECONDS)
        if turn is not None and turn.only_memory and gated_decisions(turn.decisions):
            return "other"
        return intent

    def route_intent(state: ChatState, config: RunnableConfig) -> dict:
        fresh = _fresh_turn(state)
        if _reuses_parse(state):
            # "Plan again": the previous parsed request stands as this turn's parse, with
            # no model call; choose sends the turn on as after a parse.
            return {**fresh, "intent": "plan", "model_calls": [{"kind": "parse_reused"}]}
        if _is_action_message(state):
            card = button_card(state)
            if card is None:
                # No card to change: no route call; `choose` answers "unclear".
                return {**fresh, "intent": "plan", "model_calls": []}
            action = action_of(state["messages"][-1].content)
            revises, request = button_request(state, card, action)
            return {
                **fresh,
                "intent": "revise" if revises else "plan",
                "request": request,
                "button": action,
                "model_calls": [],
            }
        messages = [SystemMessage(load_route_prompt()), *state["messages"]]
        result = deps.client.invoke_structured(deps.task, messages, Intent)
        intent = result.parsed.intent
        if intent == "revise" and state.get("current_plan") is None:
            # Nothing to revise yet (spec 5.1).
            intent = "plan"
        elif intent == "unsure":
            # The choice card was removed (plan 3b-2 spec 5.1, Task 8). A follow-up on a plan
            # with dishes is read, not routed, so here there is no dish to change: plan.
            intent = "plan"
        intent = memory_gate(intent, config)
        # A "revise" after an early stop or a no-plan reply (no dishes) is parsed as a
        # follow-up: the plan line, the plan's conditions carried (`carry_unstated`), no
        # ask-first question; `after_parse` then plans from that parse.
        # A new meal is not the saved one (plan 3c spec 6.1).
        cleared = {"saved_plan_id": None} if intent == "plan" else {}
        return {
            **fresh,
            **cleared,
            "intent": intent,
            # A new turn starts the buffer fresh, so events left by a turn that failed
            # before load_context are never recorded under this run.
            "model_calls": [_model_call_event(deps.client, "route", messages, result)],
        }

    def read_follow_up(state: ChatState, config: RunnableConfig) -> dict:
        """Plan 3b-2 spec 5.1, 5.3: a follow-up on a plan with dishes is read once, with no
        route call. The reader sees the plan's lines with their marks, the diners' rules as
        anonymous labels (Diner 1 is the user), the meal's current conditions (this meal's
        one-meal avoidance included) and the whole conversation. Its kind picks the path
        (`READING_INTENTS`); the reading is kept in the state and recorded with the run.

        Plan 3b-2 (two) spec 5.7 (6): the diner lines start with who eats, the confirmed set
        by label (`confirmed_set_lines`); a thread with no confirmed set gives the plan's own
        facts (`settled_from_plan`), so the reader always sees who eats."""
        # The request the plan was built from: the conditions the plan meets.
        base = state.get("plan_request") or state.get("request") or {}
        constraints = state.get("constraints") or {
            "diner_ids": [],
            "guest_rules": [],
            "unconfirmed_diners": 0,
            "headcount": None,
        }
        with deps.session_factory() as session:
            plan, _ = live_plan(session, state["current_plan"])
            meal_avoid = list(plan["meal_avoid"])
            avoid_ids = meal_avoid_ids(
                session,
                plan,
                with_meal_avoid(
                    session, constraints, meal_avoid, plan.get("meal_avoid_categories")
                ),
            )
            _, mains = dish_facts(session, [r["id"] for r in plan["recipes"]])
            # The people's rules only: this meal's avoidance is a condition, not a diner, so
            # it is taken out of the constraints and gives no rule line.
            people = with_meal_avoid(session, constraints, [])
            ctx = load_planning_context(
                session,
                meal_constraints(
                    {"constraints": people, "saved_plan_id": state.get("saved_plan_id")}
                ),
            )
            table = current_labels.get().table
            settled = state.get("settled_diners")
            headcount = constraints.get("headcount")
            if settled is None and headcount is not None:
                self_id = session.scalar(select(Diner.id).where(Diner.is_self))
                settled = settled_from_plan(self_id, constraints)
            who = [] if headcount is None else confirmed_set_lines(settled, table, headcount)
            diner_lines = [*who, *meal_preferences(session, ctx, table)]
            # The hand edits on this plan after it was proposed (Task 11 fix 2): they add
            # no message.
            log = (state["current_plan"].get("edit") or {}).get("log") or []
            edited = {e["recipe_id"] for e in log if e.get("recipe_id") is not None}
            titles: dict[int, str] = {}
            if edited:
                rows = session.execute(select(Recipe.id, Recipe.title).where(Recipe.id.in_(edited)))
                titles = dict(rows.all())
        messages = [
            SystemMessage(load_prompt("follow_up")),
            *reader_messages(
                state["messages"],
                current_plan_text(plan, mains, avoid_ids),
                diner_lines,
                reader_conditions(base, plan, constraints.get("headcount"), meal_avoid),
                state.get("locale", "en"),
                hand_edits=hand_edit_line(log, titles),
            ),
        ]
        result = deps.client.invoke_structured(deps.task, messages, FollowUpReading)
        reading = result.parsed
        # A new turn starts the buffer fresh; the run records it when it starts.
        events = [_model_call_event(deps.client, "read_follow_up", messages, result)]
        if reading_changes_nothing(reading, meal_avoid):
            # Task 11 fix 3: a change reading with a wish that changes nothing contradicts
            # itself (a structural check, not a reading of the words). It is asked again
            # once, from fresh messages and the problem; the picker's turn budget gives up
            # the call (`build_change`). A second answer that still changes nothing is used
            # as it is.
            problem = reader_problem(reading)
            events.append(
                {
                    "kind": "reader_reask",
                    "problem": deps.client.prepare_text(problem),
                    "reading": map_strings(reading.model_dump(), deps.client.prepare_text),
                }
            )
            messages = [*messages, HumanMessage(problem)]
            result = deps.client.invoke_structured(deps.task, messages, FollowUpReading)
            reading = result.parsed
            events.append(_model_call_event(deps.client, "read_follow_up", messages, result))
        intent = memory_gate(READING_INTENTS[reading.kind], config)
        # A new meal is not the saved one (plan 3c spec 6.1); a turn the gate sent to `other`
        # plans nothing.
        cleared = {"saved_plan_id": None} if reading.kind == "new_meal" and intent == "plan" else {}
        return {
            **_fresh_turn(state),
            **cleared,
            "intent": intent,
            "reading": reading.model_dump(),
            "model_calls": events,
        }

    def after_reading(state: ChatState) -> str:
        """A change goes straight to the change path, with no parse call (spec 5.1); a people
        message (which then shows the diner card) and a new meal take the parse; an accept
        saves the newest card (plan 3b-3a spec 5.4); "other" gets the fixed reply with the
        plan left as it is."""
        kind = (state.get("reading") or {}).get("kind")
        if kind == "accept":
            return "save_by_words"
        if state["intent"] == "other":
            # Also a change the memory gate turned into no planning at all.
            return "other"
        return "build_change" if kind == "change" else "parse_request"

    def replaceable(state: ChatState, conflicts: list[dict]) -> list[dict]:
        """The conflicts the change path could act on: a dish with no replacement under the
        meal's current conditions is not offered for a swap. A failed check asks as before."""
        if not conflicts or not state.get("spec") or not state.get("current_plan"):
            return conflicts
        try:
            with deps.session_factory() as session:
                plan, _ = live_plan(session, state["current_plan"])
                # A general taste change does not offer to swap a dish the user put on the
                # card by hand (and after "yes" the change path's lock protection may or may
                # not let it go, depending on how the reader quotes the answer). A low
                # rating judges that dish directly, so it is asked, locked or not.
                held = locked_ids(plan) - open_conflict_ids(plan)
                conflicts = [
                    c for c in conflicts
                    if not (c["reason"] == "preference" and c["recipe_id"] in held)
                ]
                if not conflicts:
                    return conflicts
                constraints = with_meal_avoid(
                    session,
                    state["constraints"],
                    list(plan["meal_avoid"]),
                    plan.get("meal_avoid_categories"),
                )
                ctx = load_planning_context(
                    session,
                    meal_constraints(
                        {"constraints": constraints, "saved_plan_id": state.get("saved_plan_id")}
                    ),
                )
                return with_replacements(
                    session, ctx, state["spec"], [r["id"] for r in plan["recipes"]], conflicts
                )
        except Exception:
            logger.exception("Replacement check for the memory question failed")
            return conflicts

    def other(state: ChatState, config: RunnableConfig) -> dict:
        """The fixed reply. A message that is only feedback, whose memory extraction wrote or
        offered something, gets the reply `memory_turn_reply` chooses from the line states, or
        the conflict question (T1.6 spec 6.5); the memory
        item itself reaches the client apart from the messages, so no model reads it."""
        locale = state.get("locale", "en")
        turn = None
        if deps.memory_turns is not None:
            _report_progress("reply")
            thread_id = config["configurable"]["thread_id"]
            turn = deps.memory_turns.wait(thread_id, MEMORY_WAIT_SECONDS)
        if turn is not None and turn.decisions:
            # A memory-only turn that touches the plan card asks whether to adjust it; a
            # "yes" then goes through the reader as a normal follow-up.
            conflicts = replaceable(state, turn.conflicts)
            text = conflict_question(conflicts, locale) or memory_turn_reply(
                turn.decisions, locale
            )
        else:
            text = other_reply(locale)
        # The turn ends without planning, so its route or reader call is not recorded anywhere.
        return {"messages": [AIMessage(text)], "model_calls": []}

    def save_by_words(state: ChatState, config: RunnableConfig) -> dict:
        """Plan 3b-3a spec 5.4: a message read as accepting the plan saves the newest card
        with the save button's steps (`save_newest`), and no model call. The run already
        holds the thread's lock, so the save takes none. The rows are committed here, before
        the state update is returned; the checkpoint is written after the node (a failed
        checkpoint write leaves a saved row the thread does not know, accepted as rare). A
        conflict the check finds marks the newest card in place, as after the button, and
        nothing is saved."""
        locale = state.get("locale", "en")
        thread_id = config["configurable"]["thread_id"]
        with deps.session_factory() as session:
            outcome = save_newest(session, thread_id, dict(state), locale, skip_saved=True)
            if outcome.status == "saved":
                session.commit()
        # The turn ends without planning, like "other": its reader call is not recorded.
        return {
            **outcome.update,
            "messages": [AIMessage(typed_save_text(outcome.status, locale))],
            "model_calls": [],
        }

    def choose(state: ChatState) -> str:
        if state["intent"] not in ("plan", "revise"):
            return "other"
        if _is_action_message(state) and not _button_turn(state) and not _reuses_parse(state):
            # A button pressed with no card to change (the API refuses it as a stale
            # interrupt; this is the graph's own answer).
            return "unclear"
        if _button_turn(state):
            # The request is complete: no parse and no question (spec 5.5). Who eats is the
            # card's, so the diner card shows only when a settled friend was deleted since.
            if _revises(state):
                # Plan 3b-2: a button that revises builds its frame from its request.
                return "build_change"
            return "select_diners" if friend_deleted_since(state) else "load_context"
        return after_parse(state) if _reuses_parse(state) else "parse_request"

    def parse_request(state: ChatState) -> dict:
        # The parse also reads the assistant's questions, so a short answer such as "两个"
        # sits next to the question it answers (spec 5.6). The route input is unchanged.
        conversation = parse_messages(
            state["messages"], state.get("questions") or [], state.get("locale", "en")
        )
        # Plan 3b-3b spec 5.3: with a confirmed set the parse sees who eats, by label only
        # (the reader's lines), so it can state whether an unnamed person already eats.
        settled = state.get("settled_diners")
        who = None
        if settled:
            table = current_labels.get().table
            who = who_eats_text(confirmed_set_lines(settled, table, settled["headcount"]))
        if _revises(state):
            # A relative count ("再加一道") needs the plan's size (spec 5.3). The line is
            # marked as the app's, not the user's; parse_v6 counts from it. The who-eats
            # lines join this note.
            note = current_plan_line(state["current_plan"])
            conversation.append(HumanMessage(f"{note}\n{who}" if who else note))
        elif who:
            conversation.append(HumanMessage(f"{APP_NOTE_PREFIX}{who}"))
        messages = [SystemMessage(load_prompt("parse")), *conversation]
        result = deps.client.invoke_structured(deps.task, messages, ParsedRequest)
        parsed = _restore_parsed(result.parsed.model_dump())
        events = [_model_call_event(deps.client, "parse", messages, result)]
        if not (_revises(state) and _has_dishes(state)):
            # Plan 3b-3b spec 5.2: on a turn whose parse `meal_avoid` becomes the meal's rules,
            # a word that gets no category and matches no dictionary entry makes the parse be
            # asked again once, with the fixed problem text. The second answer is used as it
            # is (as the reader's re-ask); a word still unmatched is said in the reply.
            with deps.session_factory() as session:
                unmatched = unmatched_avoid_words(session, ParsedRequest.model_validate(parsed))
            if unmatched:
                problem = parse_problem(unmatched)
                first_avoid = list(parsed.get("meal_avoid") or [])
                messages = [*messages, HumanMessage(problem)]
                result = deps.client.invoke_structured(deps.task, messages, ParsedRequest)
                parsed = _restore_parsed(result.parsed.model_dump())
                with deps.session_factory() as session:
                    still = unmatched_avoid_words(session, ParsedRequest.model_validate(parsed))
                events.append(
                    {
                        "kind": "parse_reask",
                        "problem": deps.client.prepare_text(problem),
                        "unmatched_before": map_strings(unmatched, deps.client.prepare_text),
                        "unmatched_after": map_strings(still, deps.client.prepare_text),
                        "meal_avoid_before": map_strings(first_avoid, deps.client.prepare_text),
                        "meal_avoid_after": map_strings(
                            list(parsed.get("meal_avoid") or []), deps.client.prepare_text
                        ),
                    }
                )
                events.append(_model_call_event(deps.client, "parse", messages, result))
        # The number the message itself states, before the plan's request fills a null.
        parsed_headcount = parsed.get("headcount")
        if _revises(state):
            # A null is no statement on a revise turn either: the request behind the plan fills
            # it before the diner-card check reads it, so a parse that left out the headcount
            # is not "only me", and a fallback new plan keeps the plan's conditions (dev run 3).
            parsed = carry_unstated(parsed, state.get("plan_request"))
        return {
            "request": parsed,
            "parsed_headcount": parsed_headcount,
            "model_calls": [*(state.get("model_calls") or []), *events],
        }

    def _restore_parsed(parsed: dict) -> dict:
        """The parse runs without the post-hook so friend_rules codes stay labels for code to
        resolve; every other field gets its labels restored here, so no label reaches a
        text shown to the user (a named ingredient, the query, a guest's name)."""
        ctx = current_labels.get()
        if ctx is None:
            return parsed
        codes = [item["code"] for item in parsed.get("friend_rules") or []]
        with labels_scope(dataclasses.replace(ctx, restore=True)):
            restored = map_strings(parsed, deps.client.restore_text)
        for item, code in zip(restored.get("friend_rules") or [], codes, strict=True):
            item["code"] = code
        return restored

    def unclear(state: ChatState) -> dict:
        reply = UNCLEAR_REPLY_ZH if is_zh(state.get("locale", "en")) else UNCLEAR_REPLY_EN
        return {"messages": [AIMessage(reply)], "model_calls": []}

    def after_parse(state: ChatState) -> str:
        parsed = ParsedRequest.model_validate(state["request"])
        if _count_problem(state, parsed):
            # A contradiction is asked about whatever the style, once per new user message.
            if len(state["messages"]) > state.get("problem_asked_at", -1):
                return "ask_question"
            return "unclear"
        if _revises(state):
            # A follow-up never asks the ask-first question: unstated fields come from the
            # current plan. A reading of kind "people" always shows the diner card, then
            # adjusts the plan (plan 3b-2 (two) spec 5.1, `after_diners`).
            if (state.get("reading") or {}).get("kind") == "people":
                return "select_diners"
            # With no dish to change (after an early stop) it plans from this parse.
            return "select_diners" if diner_card_needed(state, parsed) else "load_context"
        with deps.session_factory() as session:
            style = get_request_style(session)
        if style is None:
            return "ask_style"
        if not state.get("asked_question") and needs_question(parsed, style):
            return "ask_question"
        # "Plan again" reuses the request the diners were settled for: the card shows only
        # when a friend in the settled set was deleted since (never drop a person silently).
        if _reuses_parse(state):
            if friend_deleted_since(state):
                return "select_diners"
        elif diner_card_needed(state, parsed):
            return "select_diners"
        return "load_context"

    def _count_problem(state: ChatState, parsed: ParsedRequest) -> str | None:
        """`request_problem` for this turn's parse. On a revise turn the counts may be the plan
        request's, carried by `carry_unstated`: two exact sides below the total are not a new
        statement there (nor on "plan again", which reuses the stored request), and `ranges_for`
        still reads them as minimums (plan 3b-3b spec 5.1)."""
        with deps.session_factory() as session:
            table = load_default_table(session)
        return request_problem(
            parsed,
            exact_sides_below_total=not (_revises(state) or _reuses_parse(state)),
            table=table,
        )

    def friend_deleted_since(state: ChatState) -> bool:
        """A friend in the settled set no longer exists; read from the database."""
        settled = state.get("settled_diners")
        if not settled:
            return False
        with deps.session_factory() as session:
            self_id = session.scalar(select(Diner.id).where(Diner.is_self))
            existing = set(session.scalars(select(Diner.id).where(Diner.is_self.is_(False))))
        return settled_friend_deleted(settled, existing, self_id)

    def diner_card_needed(state: ChatState, parsed: ParsedRequest) -> bool:
        """Spec 5.1, read from the database; no model call."""
        settled = state.get("settled_diners")
        with deps.session_factory() as session:
            self_id = session.scalar(select(Diner.id).where(Diner.is_self))
            table = LabelTable.from_state(state.get("diner_labels"), self_id)
            ctx = load_label_context(session, table, state.get("locale", "en"), restore=False)
            matched = _matched_friend_ids(
                _current_request(state["messages"]), ctx.friends, ctx.food_terms, parsed, table
            )
            by_friend = stated_friend_rules(parsed, table)
            saved = profile_rules(session, [i for i in (self_id, *by_friend) if i is not None])
            new_self_rules = []
            if self_id is not None:
                new_self_rules = not_yet_known(
                    stated_to_rules(session, parsed.self_rules),
                    [*saved[self_id], *settled_rules(settled, f"diner:{self_id}")],
                )
            # Stated rules of the others that neither a profile nor the settled set holds.
            uncovered = []
            for diner_id, items in by_friend.items():
                known = [*saved[diner_id], *settled_rules(settled, f"diner:{diner_id}")]
                for item in items:
                    uncovered += not_yet_known(stated_to_rules(session, item), known)
            # An unnamed guest whose rules go on a settled unnamed row is checked against that
            # row's rules, as the card proposes them (`match_unnamed`, plan 3b-3b spec 5.3).
            on_row = {
                index: key
                for key, indexes in match_unnamed(parsed, settled).rules_on_rows.items()
                for index in indexes
            }
            for index, guest in enumerate(parsed.guests):
                key = on_row.get(index) or guest_key(settled, guest.name)
                known = settled_rules(settled, key) if key else []
                uncovered += not_yet_known(stated_to_rules(session, guest), known)
        return card_needed(
            parsed,
            matched,
            new_self_rules,
            settled,
            {friend.diner_id for friend in ctx.friends},
            self_id=self_id,
            uncovered_rules=uncovered,
            self_diet_words=parsed.self_rules.diet_words if parsed.self_rules else (),
        )

    def select_diners(state: ChatState, config: RunnableConfig) -> dict:
        """The diner card (spec 5.2, 5.3). A confirmed answer (a dict) is applied by code and
        becomes the conversation's settled diner set; guests get labels in the table. A
        skipped card (None or text) plans as before the card existed: the user alone with
        the parse's headcount, the rest unconfirmed, and no settled set.

        Plan 3b-2 (two) spec 5.1, 5.2: with a confirmed set, or on a people turn on a plan
        with dishes, the card takes its follow-up shape and starts from that set; a people
        turn on a thread with no confirmed set starts from the plan's own facts
        (`settled_from_plan`). Its total starts from the headcount the parse states
        (`parsed_headcount`), never the one carried from the plan; a turn with no parse (a
        button, "plan again") states none, so it starts from the set's. A skipped card on a
        people turn keeps the set as it was (`diners_skipped`)."""
        parsed = ParsedRequest.model_validate(state["request"])
        ctx = current_labels.get()
        texts = _current_request(state["messages"])
        people = _people_turn(state)
        stated = state.get("parsed_headcount")
        with deps.session_factory() as session:
            before = state.get("settled_diners")
            if before is None and people:
                self_id = session.scalar(select(Diner.id).where(Diner.is_self))
                before = settled_from_plan(self_id, state["constraints"])
            matched = _matched_friend_ids(texts, ctx.friends, ctx.food_terms, parsed, ctx.table)
            if before is not None:
                card = build_follow_up_card(
                    session, parsed, ctx.table, matched, "\n".join(texts), before, stated
                )
            else:
                card = build_card(session, parsed, ctx.table, matched, "\n".join(texts))
        thread_id = config["configurable"]["thread_id"]
        turn = None
        if deps.memory_turns is not None:
            # No extra wait: a running or failed job leaves the card as it is.
            turn = deps.memory_turns.wait(thread_id, 0)
        if turn is not None:
            card = mark_memory_rules(card, memory_rule_targets(turn.decisions))
        elif deps.memory_targets is not None:
            # An agent thread starts no job; its tools wrote the turn's row. The index matches
            # `tools_memory.user_index`: the flow's state carries the thread's full messages.
            index = sum(isinstance(m, HumanMessage) for m in state["messages"]) - 1
            with deps.session_factory() as session:
                card = mark_memory_rules(card, deps.memory_targets(session, thread_id, index))
        answer = interrupt(card)
        update: dict[str, Any] = {}
        if not isinstance(answer, dict):
            asked = {"kind": "diners", "summary": None}
            update["questions"] = [*(state.get("questions") or []), _question(state, asked)]
            if people:
                # Who eats did not change: the set stays, and the reading's other changes
                # still run on the change path.
                update["diners_skipped"] = True
            else:
                update["settled_diners"] = None
            return update
        chosen = DinerAnswer.model_validate(answer)
        with deps.session_factory() as session:
            # Everything that can fail runs before apply_answer commits: a node re-run after
            # the commit would create a saved guest twice.
            asked = {"kind": "diners", "summary": answer_summary(session, chosen)}
            update["questions"] = [*(state.get("questions") or []), _question(state, asked)]
            if (
                stated is None
                and before is not None
                and (_reuses_parse(state) or _is_action_message(state))
            ):
                # A turn with no parse (a plan-again or a button) keeps the set's own stated
                # headcount, so a later message that repeats it asks nothing new. A typed
                # turn whose parse states none stores None, as the set's size may have moved.
                stated = before.get("stated_headcount")
            settled = apply_answer(
                session, chosen, ctx.table, stated_headcount=stated, settled=before
            )
            update["settled_diners"] = settled.to_state()
        update["diners_changed"] = not _same_set(before, update["settled_diners"])
        return update

    def after_diners(state: ChatState) -> str:
        """Plan 3b-2 (two) spec 5.1: after the card a people turn adjusts the current plan on
        the change path; every other turn plans from the confirmed set."""
        return "build_change" if _people_turn(state) else "load_context"

    def _question(state: ChatState, value: dict) -> dict:
        # Shown in the chat and rendered into the parse input (parse_messages): `at` is the
        # message count when the question was asked.
        return {"at": len(state["messages"]), "value": value}

    def ask_style(state: ChatState) -> dict:
        asked = {"kind": "request_style"}
        value = interrupt(asked)
        record = {"questions": [*(state.get("questions") or []), _question(state, asked)]}
        if value in REQUEST_STYLES:
            with deps.session_factory() as session:
                set_request_style(session, value)
            return record
        # Skipped: the question is asked once, and skipping means plan then adjust (design 6.2).
        with deps.session_factory() as session:
            set_request_style(session, "plan_then_adjust")
        return record

    def ask_question(state: ChatState) -> dict:
        parsed = ParsedRequest.model_validate(state["request"])
        problem = _count_problem(state, parsed)
        update: dict[str, Any] = {}
        if problem:
            asked = {"kind": "question", "fields": ["composition"], "problem": problem}
            answer = interrupt(asked)
            update["problem_asked_at"] = len(state["messages"])
        else:
            # Only the ask-first question is limited to once per request.
            update["asked_question"] = True
            fields = needs_question(parsed, "ask_first")
            asked = {"kind": "question", "fields": fields}
            answer = interrupt(asked)
        update["questions"] = [*(state.get("questions") or []), _question(state, asked)]
        if isinstance(answer, str) and answer.strip():
            update["messages"] = [HumanMessage(answer)]
        return update

    def load_context(state: ChatState, config: RunnableConfig) -> dict:
        parsed = ParsedRequest.model_validate(state["request"])
        with deps.session_factory() as session:
            self_id = session.scalar(select(Diner.id).where(Diner.is_self))
            table = load_default_table(session)
        # The settled set stands until a confirmed card replaces it or a skipped card clears
        # it; a change in who eats always shows the card (spec 5.1).
        data = state.get("settled_diners")
        settled = SettledDiners.from_state(data) if data else None
        spec, constraints, defaults_used, headcount = apply_defaults(
            parsed, self_id, settled.headcount if settled else None, table
        )
        if settled is not None:
            constraints = constraints_from(settled)
        constraints_state = {
            "diner_ids": list(constraints.diner_ids),
            "guest_rules": [asdict(rule) for rule in constraints.guest_rules],
            "unconfirmed_diners": constraints.unconfirmed_diners,
            "headcount": headcount,
        }
        with deps.session_factory() as session:
            # A one-meal avoidance is this meal's own rule, never a person's (spec 5.4).
            # Its group words keep the category the parse states for them, so a later
            # reading that states none carries it (plan 3b-3a spec 5.3, plan 3b-3b spec 5.2).
            categories = parsed_categories(parsed)
            if _button_turn(state) or _reuses_parse(state):
                # A button that plans anew, or "plan again" over a change turn's request,
                # keeps the categories the stored request carries.
                categories.update(state["request"].get("meal_avoid_categories") or {})
            constraints_state = with_meal_avoid(
                session, constraints_state, parsed.meal_avoid, categories
            )
        request = {
            "messages": [deps.client.prepare_text(t) for t in _current_request(state["messages"])],
            "parsed": map_strings(parsed.model_dump(), deps.client.prepare_text),
            # The spec carries the named ingredients, which may hold a replaced name.
            "spec": map_strings(spec.model_dump(), deps.client.prepare_text),
            "headcount": headcount,
            "locale": state.get("locale", "en"),
        }
        if _button_turn(state):
            # The request came from code, not from a parse (spec 5.5).
            request["button"] = state["button"]
        favourites = _favourites_value(state)
        if favourites:
            # The workflow parse drops the switch, so evaluation reads it here.
            request["favourites"] = favourites
        run_id = deps.recorder.start(
            thread_id=config["configurable"]["thread_id"],
            request=request,
            defaults_used=defaults_used,
            # The agent engine's planner uses its own prompt and records it alone.
            prompt_version=(
                AGENT_PLANNER_PROMPT_VERSION if deps.memory_in_planning else PROMPT_VERSION
            ),
            tools_version=TOOLS_VERSION,
            # Guests' names cannot be anonymized (design 6, 7.6): true when this run's parse
            # listed a guest (their names reached the provider) or an unsaved guest eats.
            has_temporary_guests=bool(parsed.guests or (settled and settled.guest_names)),
        )
        # Bound the cache: a run that failed after its planner started (for example in a
        # validation or feasibility re-check) never reached present_plan, so drop every
        # other run's vectors when a new run starts.
        for stale in [r for r in deps.run_query_vectors if r != run_id]:
            del deps.run_query_vectors[stale]
        # The route and parse calls made before the run existed, in call order.
        for event in state.get("model_calls") or []:
            deps.recorder.add_event(run_id, event)
        return {
            # Planning from scratch, also for a revise turn that changed who eats.
            "intent": "plan",
            "model_calls": [],
            "spec": spec.model_dump(),
            "constraints": constraints_state,
            "defaults_used": defaults_used,
            "run_id": run_id,
            "retries": 0,
            "proposal": None,
            "validation": None,
            "first_passed": None,
            "best": None,
            "blocked_codes": [],
            "blocked_h2_keys": [],
            "shortfalls": [],
            "search_notes": {
                "left_out_unknown_allergens": [],
                "left_out_details": [],
                "semantic_paused": False,
            },
            "planner_opening": None,
            "shortlist_ids": [],
            "change": None,
        }

    def feasibility_step(state: ChatState) -> Command:
        """No model call: when the request cannot be met, skip the planner and say why."""
        spec = PlanSpec.model_validate(state["spec"])
        with deps.session_factory() as session:
            ctx = load_planning_context(session, meal_constraints(state))
            found: list[Shortfall] = check_feasibility(
                session, ctx, spec, state["request"].get("exclude_recent_days")
            )
            # The planner never searches on a stop, so the reply names the dishes left out
            # for unknown allergens among the types the request needs.
            notes = (
                _merge_notes(
                    state.get("search_notes"),
                    [],
                    False,
                    unknown_allergen_exclusions(
                        session, ctx, dish_types=needed_dish_types(spec)
                    ),
                )
                if found
                else None
            )
        if not found:
            return Command(update={"shortfalls": []}, goto="planner")
        dumped = [asdict(shortfall) for shortfall in found]
        deps.recorder.add_event(
            state["run_id"],
            {
                "kind": "feasibility",
                "shortfalls": map_strings(dumped, deps.client.prepare_text),
            },
        )
        return Command(update={"shortfalls": dumped, "search_notes": notes}, goto="present_plan")

    def request_summary(state: ChatState, preferences: list[str]) -> str:
        spec, parsed = state["spec"], state["request"]
        lines = [
            f"Reply locale: {state.get('locale', 'en')}",
            f"Mode: {spec['mode']}",
            f"Headcount: {state['constraints']['headcount']}",
            f"Dishes (meat plus vegetable): {spec['dishes']}",
            f"Split: {_split_text(spec)}",
            f"Soups: {spec['soups']}",
            f"Staple foods: {spec.get('staples', 0)}, desserts: {spec.get('desserts', 0)}, "
            f"snacks: {spec.get('snacks', 0)}",
            "Every count is exact unless it says at least, at most, or a range.",
            f"Time limit: {spec['time_limit_min'] or 'none'}"
            + (" minutes" if spec["time_limit_min"] else ""),
            f"Filled by default: {', '.join(state['defaults_used']) or 'nothing'}",
        ]
        if parsed.get("query"):
            lines.append(f"The user feels like: {parsed['query']}")
        favourites = _favourites_value(state)
        if favourites:
            lines.append(f"The user asks for: {FAVOURITES_WORDS[favourites]}")
        # The spec carries the named ingredients as the request settled them.
        if spec.get("must_use"):
            lines.append(f"Must use in at least one dish: {', '.join(spec['must_use'])}")
        if spec.get("all_use"):
            lines.append(f"Every dish must use: {', '.join(spec['all_use'])}")
        if spec.get("prefer_use"):
            lines.append(f"Prefer using: {', '.join(spec['prefer_use'])}")
        if parsed.get("exclude_recent_days"):
            lines.append(f"Exclude dishes from the last {parsed['exclude_recent_days']} days")
        lines.append("Diners' dietary limits:")
        lines.extend(f"- {line}" for line in preferences or ["none recorded"])
        return "Plan this meal.\n" + "\n".join(lines)

    def retry_message(state: ChatState, session, ctx) -> str:
        """The violations of the previous attempt, then a short summary of it."""
        ids = state["proposal"]["recipe_ids"]
        if state["proposal"].get("fallback"):
            # The planner gave no answer; code picked these dishes (spec 5.6).
            header = (
                f"You gave no final answer, so code picked {ids} from the shortlist, and that "
                "failed these checks. Answer with a plan that fixes each one:"
            )
        else:
            header = (
                f"Your proposal {ids} failed these checks. Propose a new plan that fixes each one:"
            )
        return retry_text(state, session, ctx, header, ids)

    def retry_text(state: ChatState, session, ctx, header: str, ids: list[int]) -> str:
        """`header`, then the previous attempt's violations, then a short summary of that
        attempt (`ids` are the dishes it proposed)."""
        codes = diner_codes(meal_constraints(state), current_table())
        problems = [_violation_for_model(v, codes) for v in state["validation"]["violations"]]
        known = set(session.scalars(select(Recipe.id).where(Recipe.id.in_(ids)))) if ids else set()
        missing = compute_missing(session, ctx, sorted(known)) if known else {}
        per_recipe = [
            f"{i}: " + (", ".join(line.name for line in missing.get(i, [])) or "nothing")
            for i in dict.fromkeys(ids)
            if i in known
        ]
        offered = state.get("shortlist_ids") or []
        summary = [
            "Shortlist ids offered: " + (", ".join(str(i) for i in offered) or "none"),
            "Ids proposed: " + (", ".join(str(i) for i in ids) or "none"),
            "Missing items per proposed recipe: " + ("; ".join(per_recipe) or "none"),
        ]
        return (
            f"{header}\n"
            + "\n".join(f"- {p}" for p in problems)
            + "\n\nThe previous attempt:\n"
            + "\n".join(f"- {line}" for line in summary)
        )

    def planner(state: ChatState) -> dict:
        try:
            return plan_attempt(state)
        except BaseException:
            # The run will not reach present_plan: drop its query embeddings here.
            deps.run_query_vectors.pop(state["run_id"], None)
            raise

    def build_opening(
        state: ChatState, session, ctx, spec: PlanSpec, vectors: dict
    ) -> tuple[str, dict | None, list[int], bool, dict | None]:
        """The shortlist (when used), then the request summary. Returns the text, the search
        notes with the shortlist's left-out dishes, the shortlist ids, whether a memory read
        failed (the opening then says so), and the favourites outcome (`favourites_outcome`;
        None when the request's favourites switch is off or on the workflow)."""
        notes = state.get("search_notes")
        summary = request_summary(state, meal_preferences(session, ctx, current_table()))
        value = _favourites_value(state)
        # The SQL reads of favourites fail the step like any other SQL read (not Store memory).
        favourites = (
            find_favourites(session, value, ctx.constraints.own_plan_id) if value else None
        )
        entries = None
        complete: frozenset[str] = frozenset()
        # Without a shortlist nothing is put first or left out: None, not empty lists, so the
        # result never claims that no favourite was found.
        added: list[dict] | None = None
        left_out: list[dict] | None = None
        if deps.use_shortlist:
            parsed = ParsedRequest.model_validate(state["request"])
            found = build_shortlist_result(
                session, deps.client, ctx, spec, parsed, vectors, favourites=favourites
            )
            entries = found.entries
            complete = found.complete
            notes = _merge_notes(
                notes, [], found.semantic_paused, found.left_out_unknown_allergens
            )
            if favourites is not None:
                added = [
                    {"id": f.id, "title": f.title}
                    for f in favourites
                    if f.id in found.favourite_ids
                ]
                left_out = [
                    asdict(item)
                    for item in left_out_reasons(session, ctx, spec, parsed, found)
                ]
        ids = [entry.id for items in (entries or {}).values() for entry in items]
        memory = None
        if deps.memory_in_planning and deps.store is not None and entries is not None:
            memory = dish_memory(session, deps.store, ids)
        outcome = None
        counts = None
        if favourites is not None:
            counts = {f.id: f.saved_plans_90d for f in favourites}
            outcome = {
                "value": value,
                "added": added,
                "left_out": left_out,
                # Every favourite found, for the planner's search on every attempt.
                "saved_plans_90d": [[f.id, f.saved_plans_90d] for f in favourites],
            }
        opening = planner_opening(entries, summary, complete, memory, counts)
        unavailable = False
        if deps.memory_in_planning and deps.store is not None:
            store = deps.store
            # Only the Store call is guarded; the formatting stays outside it.
            read = read_memory(lambda: list_taste_preferences(store))
            preferences = None if read is None else [p.text for p in read]
            notes_unavailable = memory is not None and memory.unavailable
            lines = memory_lines(
                planner_today(),
                preferences,
                state.get("planner_words"),
                state.get("planner_brief"),
                notes_unavailable=notes_unavailable,
            )
            opening = f"{opening}\n\n{lines}"
            unavailable = preferences is None or notes_unavailable
        return opening, notes, ids, unavailable, outcome

    def favourites_event(outcome: dict) -> dict:
        """The run record's favourites event: titles and reason codes only, never a diner;
        the over-cap dishes are included."""
        prepare = deps.client.prepare_text
        return {
            "kind": "favourites",
            "value": outcome["value"],
            # None when no shortlist was built (nothing was put first or left out).
            "added": [prepare(item["title"]) for item in outcome["added"] or []],
            "left_out": [
                {"title": prepare(item["title"]), "reason": item["reason"]}
                for item in outcome["left_out"] or []
            ],
        }

    def record_memory_unavailable(run_id: int | None, where: str) -> None:
        """The run record's event for a memory read that failed (A3); none without a run."""
        if run_id is not None:
            deps.recorder.add_event(run_id, {"kind": "memory_unavailable", "where": where})

    def planner_context(
        state: ChatState, spec: PlanSpec, vectors: dict, favourites: dict | None = None
    ) -> PlannerDeps:
        """The tools' runtime context for one attempt of the planner or the picker.
        `favourites` is the run's favourites outcome (the planner's only): its search then
        marks every favourite found."""
        counts = None
        if favourites is not None:
            counts = {recipe_id: count for recipe_id, count in favourites["saved_plans_90d"]}
        return PlannerDeps(
            deps.session_factory,
            deps.client,
            meal_constraints(state),
            spec.mode,
            query_vectors=vectors,
            must_use=list(spec.must_use),
            all_use=list(spec.all_use),
            prefer_use=list(spec.prefer_use),
            time_limit_min=spec.time_limit_min,
            exclude_recent_days=state["request"].get("exclude_recent_days"),
            query=state["request"].get("query"),
            memory_store=deps.store if deps.memory_in_planning else None,
            on_memory_unavailable=(
                (lambda where: record_memory_unavailable(state.get("run_id"), where))
                if deps.memory_in_planning
                else None
            ),
            favourites=counts,
        )

    def plan_attempt(state: ChatState) -> dict:
        constraints = meal_constraints(state)
        spec = PlanSpec.model_validate(state["spec"])
        # One cache per run, so the shortlist and every attempt embed a query once.
        vectors = deps.run_query_vectors.setdefault(state["run_id"], {})
        update: dict[str, Any] = {}
        notes = state.get("search_notes")
        opening = state.get("planner_opening")
        memory_unavailable = False
        favourites = state.get("favourites_outcome")
        new_outcome = None
        with deps.session_factory() as session:
            ctx = load_planning_context(session, constraints)
            if opening is None:
                # Built once per run and stored, so every attempt sends the same bytes.
                opening, notes, shortlist_ids, memory_unavailable, new_outcome = build_opening(
                    state, session, ctx, spec, vectors
                )
                update["planner_opening"] = opening
                update["shortlist_ids"] = shortlist_ids
                if new_outcome is not None:
                    update["favourites_outcome"] = favourites = new_outcome
            messages = [HumanMessage(opening)]
            validation = state.get("validation")
            if validation is not None and not validation["passed"]:
                messages.append(HumanMessage(retry_message(state, session, ctx)))
        if memory_unavailable:
            # Once per run: the opening is built once and stored.
            record_memory_unavailable(state.get("run_id"), "opening")
        if new_outcome is not None:
            # Once per run, with the opening; after the session closes, as the recorder opens
            # its own.
            deps.recorder.add_event(state["run_id"], favourites_event(new_outcome))
        out = get_planner().invoke(
            {"messages": messages, "run_id": state["run_id"]},
            context=planner_context(state, spec, vectors, favourites),
        )
        notes = _notes_from_searches(notes, out["messages"])
        proposal = out.get("structured_response")
        if proposal is not None:
            dumped = proposal.model_dump()
        else:
            # A run cut off by the call limits or the token budget has no answer: code picks
            # a plan from the shortlist instead, checked like any attempt (spec 5.6).
            dumped = fallback_proposal(state, spec, vectors)
        return {
            **update,
            "proposal": dumped,
            "search_notes": _merge_notes(notes, [], False),
        }

    def fallback_proposal(state: ChatState, spec: PlanSpec, vectors: dict) -> dict:
        """The proposal of an attempt with no answer: the shortlist's usable dishes that fill
        the counts (`fallback_ids`). With a wish in the request, the planner never confirmed
        it, so it counts as not met; otherwise the note is fixed text. `fallback` marks it,
        so the retry and the record tell it from the planner's own answer."""
        parsed = ParsedRequest.model_validate(state["request"])
        with deps.session_factory() as session:
            ctx = load_planning_context(session, meal_constraints(state))
            found = build_shortlist_result(session, deps.client, ctx, spec, parsed, vectors)
        wish = bool(parsed.query)
        zh = is_zh(state.get("locale", "en"))
        proposal = PlanProposal(
            recipe_ids=fallback_ids(found.entries, spec),
            note="" if wish else (FALLBACK_NOTE_ZH if zh else FALLBACK_NOTE_EN),
            wish_met=False if wish else None,
        )
        return {**proposal.model_dump(), "fallback": True}

    def check_plan(state: ChatState) -> Command:
        spec = PlanSpec.model_validate(state["spec"])
        ids = state["proposal"]["recipe_ids"]
        with deps.session_factory() as session:
            ctx = load_planning_context(session, meal_constraints(state))
            result: ValidationResult = validate_plan(session, ctx, spec, ids)
        dumped = result.model_dump(mode="json")
        event = {
            "kind": "validation",
            "attempt": state["retries"],
            "recipe_ids": ids,
            "result": map_strings(dumped, deps.client.prepare_text),
        }
        if state["proposal"].get("fallback"):
            # Code picked these dishes; the planner gave no answer (spec 5.6).
            event["fallback"] = True
        deps.recorder.add_event(state["run_id"], event)
        update: dict[str, Any] = {"validation": dumped}
        if state.get("first_passed") is None:
            # A passing code fallback is not the planner's pass (spec 5.6), so evaluation never
            # counts an attempt with no answer as a first-pass success.
            update["first_passed"] = result.passed and not state["proposal"].get("fallback")
        blocked = [code for code in NEVER_SHOWN if any(v.code == code for v in result.violations)]
        if blocked:
            seen = state.get("blocked_codes") or []
            update["blocked_codes"] = [c for c in NEVER_SHOWN if c in seen or c in blocked]
            # Whose rules the H2 findings broke, so a meal-wish-only block is worded as the
            # meal's wish (spec 5.4), never as a diner's rule.
            keys = {
                v.detail.get("diner_key", "*") for v in result.violations if v.code == "H2"
            }
            update["blocked_h2_keys"] = sorted(set(state.get("blocked_h2_keys") or []) | keys)
        elif ids:
            # An empty proposal (no answer and nothing to fall back on) is never the closest
            # plan: an empty card would give "0 dishes" as its reason (spec 5.6).
            best = state.get("best")
            gap = _composition_gap_of(spec, dumped)
            attempt = (len(result.violations), gap)
            previous = (
                (len(best["validation"]["violations"]), best.get("gap", 0)) if best else None
            )
            # Fewest violations, then the smallest composition gap; a later attempt wins a
            # tie, since it saw the errors.
            if previous is None or attempt <= previous:
                update["best"] = {"proposal": state["proposal"], "validation": dumped, "gap": gap}
        if not result.passed and state["retries"] < MAX_RETRIES:
            update["retries"] = state["retries"] + 1
            return Command(update=update, goto="check_feasibility")
        return Command(update=update, goto="present_plan")

    def present_plan(state: ChatState) -> dict:
        locale = state.get("locale", "en")
        spec = state["spec"]
        final = state["validation"] or {"passed": False}
        shortfalls = state.get("shortfalls") or []
        constraints = meal_constraints(state)
        with deps.session_factory() as session:
            base = card_base(state, session)
        if shortfalls:
            shown = None
        elif final["passed"]:
            shown = {"proposal": state["proposal"], "validation": final}
        else:
            # Design 6.3: the closest attempt without an H2 or H5 finding, if any.
            shown = state.get("best")

        plan: dict[str, Any] = {
            "recipes": [],
            "missing": {},
            "missing_cookware": {},
            "warnings": [],
            "unmet": [],
            "next_actions": [],
            "servings_notes": [],
            **base,
            "locked": [],
            "passed": final["passed"],
        }
        if shortfalls:
            # Design 5.2: the planner did not run (or a retry was stopped): fixed text, no recipes.
            plan["passed"] = False
            plan["reasons"] = [
                {
                    "reason": s["reason"],
                    "category": s["category"],
                    "needed": s["needed"],
                    "available": s["available"],
                    "ingredient": s.get("ingredient"),
                    "absent_from_stock": bool(s.get("absent_from_stock")),
                    "text": reason_text(s, spec["mode"], locale),
                }
                for s in shortfalls
            ]
            plan["next_actions"] = next_actions(
                spec,
                [s["reason"] for s in shortfalls],
                [],
                [s["category"] for s in shortfalls if s["category"]],
            )
            note = EARLY_STOP_NOTE_ZH if is_zh(locale) else EARLY_STOP_NOTE_EN
        elif shown is None:
            # Design 6.3: a plan breaking H2 or H5 is never shown; the note is fixed text.
            keys = state.get("blocked_h2_keys") or []
            meal = (
                state["constraints"].get("meal_avoid") or []
                if keys and all(key == MEAL_KEY for key in keys)
                else []
            )
            plan["unmet"] = [
                {"code": code, "recipe_id": None, "text": no_plan_reason(code, locale, meal)}
                for code in state.get("blocked_codes") or []
            ]
            plan["next_actions"] = next_actions(spec, [], list(state.get("blocked_codes") or []))
            if not plan["unmet"]:
                # No attempt was blocked: every attempt was empty (no dish was put together),
                # so there is no reason to list (spec 5.6: never "0 dishes").
                note = EMPTY_PLAN_NOTE_ZH if is_zh(locale) else EMPTY_PLAN_NOTE_EN
            elif plan["next_actions"]:
                note = NO_PLAN_NOTE_ZH if is_zh(locale) else NO_PLAN_NOTE_EN
            else:
                note = NO_PLAN_NOTE_BARE_ZH if is_zh(locale) else NO_PLAN_NOTE_BARE_EN
        else:
            with deps.session_factory() as session:
                ctx = load_planning_context(session, constraints)
                plan = build_dishes_card(
                    session,
                    ctx,
                    recipe_ids=shown["proposal"]["recipe_ids"],
                    validation=shown["validation"],
                    base=base,
                    locale=locale,
                )
                plan["locked"] = []
            parts = [shown["proposal"]["note"]]
            if not shown["validation"]["passed"]:
                # The fixed closest note always leads; the model's own note may follow it.
                parts.insert(0, CLOSEST_NOTE_ZH if is_zh(locale) else CLOSEST_NOTE_EN)
            wish = state["request"].get("query")
            if wish and shown["proposal"].get("wish_met") is False:
                # The plan follows the other conditions; the unmet wish is always said
                # first (spec 5.6), with the next actions that fit it.
                template = WISH_UNMET_NOTE_ZH if is_zh(locale) else WISH_UNMET_NOTE_EN
                parts.insert(0, template.format(wish=wish))
                plan["unmet"] = [*plan["unmet"], *wish_unmet_entries(locale)]
                chosen = {*plan["next_actions"], *wish_unmet_actions(spec)}
                plan["next_actions"] = [a for a in NEXT_ACTION_ORDER if a in chosen]
            note = "\n\n".join(part for part in parts if part)
        # A `meal_avoid` word that stayed a text rule (matched no dictionary entry, even after
        # the parse was asked again): the reply says how little was left out (plan 3b-3b 5.2).
        said = [unmatched_sentence(word, locale) for word in text_rule_words(state["constraints"])]
        if said:
            note = "\n\n".join(part for part in (note, " ".join(said)) if part)
        # The card keeps the request it was built from, for a button on it (spec 5.5).
        plan = reply_card(plan, state["request"])
        # The run is over: its query embeddings are no longer needed.
        deps.run_query_vectors.pop(state["run_id"], None)
        deps.recorder.finish(
            state["run_id"],
            retries=state["retries"],
            first_passed=bool(state.get("first_passed")),
            final_passed=plan["passed"],
            # The record keeps the replaced form; the state keeps the restored one.
            final_plan=map_strings(plan, deps.client.prepare_text),
        )
        reply_id = str(uuid.uuid4())
        return {
            "current_plan": plan,
            "plan_request": state["request"],
            "plan_versions": [*(state.get("plan_versions") or []), plan],
            "reply_plans": {**(state.get("reply_plans") or {}), reply_id: plan},
            "messages": [AIMessage(note, id=reply_id)],
        }

    # ---- the change path (plan 3b-2 spec 5.4-5.6) ----

    def build_change(state: ChatState, config: RunnableConfig) -> Command:
        """The frame of a change, in code (spec 5.4). On a reader turn the new request is the
        plan's request after the reading (`request_after`); on a button turn it is the
        button's request, and the reading is the offering card's unfinished parts
        (`button_reading`). The dishes that break the new request come from `validate_plan`
        on the kept plan (overrides carried, so a dish kept against a rule by the user's
        confirmation is not breaking). Starts the planning run, recording the frame.

        A people turn (plan 3b-2 (two) spec 5.3-5.5) runs here after the diner card: the
        constraints come from the confirmed set (the old ones after a skipped card), the
        request takes the new headcount, and the counts the headcount moves bind as this
        message's stated counts unless the message states its own. When more than half of
        the plan must change, the plan is made again (`remake`)."""
        button = state["button"] if _button_turn(state) else None
        base = state["plan_request"]
        index = from_version(state["current_plan"], state.get("plan_versions") or [])
        with deps.session_factory() as session:
            plan, deleted = live_plan(session, state["current_plan"])
            table = load_default_table(session)
        people: dict | None = None
        people_set = state["constraints"]
        if button is None:
            reading = FollowUpReading.model_validate(state["reading"])
            if reading.kind == "people":
                skipped = bool(state.get("diners_skipped"))
                old = int(state["constraints"]["headcount"])
                people_set = people_constraints(
                    None if skipped else state.get("settled_diners"), state["constraints"]
                )
                new = int(people_set["headcount"])
                present = count_categories(r["dish_type"] for r in plan["recipes"])
                moved = {} if message_sets_counts(reading) else moved_counts(old, new, present, table)
                if moved:
                    # The moved counts bind like counts the message states (spec 5.3).
                    changes: dict[str, Any] = {"counts": ReadCounts(**moved)}
                    more = moved.get("dishes", present["dishes"]) - present["dishes"]
                    if more > 0:
                        # An added dish is a meat or a vegetable dish of the picker's choice
                        # (spec 5.3, 5.5): untyped adds, which the frame takes out of the
                        # side total, so no typed side add is made; the total still binds.
                        changes["add"] = [*reading.add, ReadAdd(dish_type=None, count=more)]
                    reading = reading.model_copy(update=changes)
                people = {
                    "old_headcount": old,
                    "new_headcount": new,
                    "present": present,
                    "moved": moved,
                    "skipped": skipped,
                }
            present_dishes = count_categories(r["dish_type"] for r in plan["recipes"])["dishes"]
            # "Any mix" by message changes the plan as the relax_split button does (spec 5.7
            # (4)): the same starting request (`any_mix_request`, on the newest card), and the
            # frame meets its total with the split cleared. A message with an add or a stated
            # count decides by its own counts.
            mix_only = reading.conditions.any_mix and not message_sets_counts(reading)
            start = any_mix_request(base, plan, button_card(state)) if mix_only else base
            request = request_after(start, reading, present_dishes)
            if mix_only and request.get("dishes") is not None:
                total = ReadCounts(dishes=request["dishes"])
                reading = reading.model_copy(update={"counts": total})
            if people is not None:
                request["headcount"] = people["new_headcount"]
            words = "\n".join(_current_request(state["messages"]))
            unfinished = None
        else:
            reading = None
            request = state["request"]
            unfinished = button_card(state).get(UNFINISHED)
            words = (unfinished or {}).get("words") or "\n".join(_offering_words(state))
        parsed = ParsedRequest.model_validate(request)

        def unclear_exit() -> Command:
            """Nothing changes and the reply says the message was not understood. On a people
            turn the card already confirmed the set: the constraints and the plan's request
            follow it, so they never split from `settled_diners`."""
            stop: dict[str, Any] = {"model_calls": []}
            if people is not None:
                with deps.session_factory() as session:
                    stop["constraints"] = with_meal_avoid(
                        session,
                        people_set,
                        list(plan["meal_avoid"]),
                        plan.get("meal_avoid_categories"),
                    )
                stop["plan_request"] = {**base, "headcount": people["new_headcount"]}
            return Command(update=stop, goto="unclear")

        if request_problem(parsed, exact_sides_below_total=False, table=table):
            # Stated counts that contradict each other: nothing changes (no question, spec
            # 5.6); the reply asks for the counts again.
            return unclear_exit()
        # A reading's counts are this message's own (request_after clears the count group),
        # so a side it states counts even when it equals the plan's request ("还是要两个荤菜"
        # after a turn that could not add one); the other fields still compare with it.
        previous = base if button is not None else {
            k: v for k, v in base.items() if k not in COUNT_FIELDS
        }
        try:
            spec = revision_spec(plan, previous, request)
        except ValidationError:
            return unclear_exit()
        if button is not None:
            spec = spec.model_copy(update=spec_changes(request, button))
            # A kept turn's card request may hold a newer avoidance than the plan; an empty
            # list never clears it, so the plan's own stands then.
            meal_avoid = list(request.get("meal_avoid") or plan["meal_avoid"])
            # The categories travel with the request too (a kept turn's card request may hold
            # a newer category than the plan's).
            avoid_categories = {
                **(plan.get("meal_avoid_categories") or {}),
                **(request.get("meal_avoid_categories") or {}),
            }
            used = button_reading(
                unfinished, request, spec, any_side=button == "relax_split"
            )
        else:
            if reading.conditions.clear_time_limit:
                spec = spec.model_copy(update={"time_limit_min": None})
            if reading.conditions.no_longer_must_use:
                # An emptied list states nothing to `revision_spec`, so a must-use taken back
                # is set here, as the relax_named button sets it (`spec_changes`).
                spec = spec.model_copy(
                    update={name: list(request.get(name) or []) for name in ("must_use", "all_use")}
                )
            # The reading's whole list: a withdrawn avoidance is simply missing. A category the
            # reading states replaces the plan's for that word; a word it states none for keeps
            # the plan's (`with_meal_avoid`, plan 3b-3a spec 5.3).
            meal_avoid = list(request.get("meal_avoid") or [])
            avoid_categories = {
                **(plan.get("meal_avoid_categories") or {}),
                **stated_avoid_categories(reading),
            }
            # Carried with the request, so a button on a card that kept its plan (the card
            # keeps the plan's categories) still knows this turn's.
            request["meal_avoid_categories"] = {
                word: category
                for word, category in avoid_categories.items()
                if word in {name.strip() for name in meal_avoid}
            }
            used = reading
        ids = [r["id"] for r in plan["recipes"]]
        named: dict[str, int] = {}
        with deps.session_factory() as session:
            constraints = with_meal_avoid(session, people_set, meal_avoid, avoid_categories)
            ctx = load_planning_context(
                session,
                meal_constraints(
                    {"constraints": constraints, "saved_plan_id": state.get("saved_plan_id")}
                ),
            )
            found = validate_plan(session, ctx, spec, ids, carried_overrides(plan, ids))
            breaking = breaking_from(found)
            locked = locked_ids(plan) - open_conflict_ids(plan)
            remade = False
            if people is not None:
                # Spec 5.4: the dishes that break the new set's rules plus those the moved
                # counts drop. More than half: make it again, but only when some dish is
                # unlocked (with every dish locked a remake would change nothing).
                must = must_change(
                    breaking,
                    people["present"],
                    people["moved"],
                    {r["id"]: r["dish_type"] for r in plan["recipes"]},
                )
                remade = remakes(len(ids), must) and any(i not in locked for i in ids)
                people.update(must_change=must, remade=remade)
            before = {fold(n) for n in PlanSpec.model_validate(plan["spec"]).must_use}
            uncovered = sorted(
                n for n in must_unmet_names(found.violations) if fold(n) not in before
            )
            facts, _ = dish_facts(session, ids)

            def lookup(name: str):
                # The new request's mode, time limit and rules decide what hides a dish.
                result = lookup_named(session, name, spec.model_dump(), ctx=ctx)
                if result.status == "found" and result.blocked is None:
                    named[name] = result.recipe_id
                return result

            frame = build_frame(
                ids,
                locked,
                facts,
                plan["spec"],
                spec,
                used,
                breaking,
                lookup,
                words,
                uncovered_must=uncovered,
                remake=remade,
            )
        prepare = deps.client.prepare_text
        record = {
            "messages": [prepare(t) for t in _current_request(state["messages"])],
            "parsed": map_strings(request, prepare),
            "spec": map_strings(spec.model_dump(), prepare),
            "headcount": constraints["headcount"],
            "locale": state.get("locale", "en"),
            "revision": {"from_version": index},
            "reading": map_strings(state["reading"], prepare) if button is None else None,
        }
        if button is not None:
            record["button"] = button
        settled_data = state.get("settled_diners")
        settled = SettledDiners.from_state(settled_data) if settled_data else None
        defaults_used = revision_defaults(plan.get("defaults_used") or [], plan["spec"], spec)
        run_id = deps.recorder.start(
            thread_id=config["configurable"]["thread_id"],
            request=record,
            defaults_used=defaults_used,
            prompt_version=PROMPT_VERSION,
            tools_version=PICK_TOOLS_VERSION,
            has_temporary_guests=bool(parsed.guests or (settled and settled.guest_names)),
        )
        for stale in [r for r in deps.run_query_vectors if r != run_id]:
            del deps.run_query_vectors[stale]
        for event in state.get("model_calls") or []:
            deps.recorder.add_event(run_id, event)
        diner_change = None
        if people is not None:
            # Spec 5.8: after the reader and parse calls, before the frame.
            diner_change = {
                key: people[key]
                for key in (
                    "old_headcount",
                    "new_headcount",
                    "present",
                    "moved",
                    "must_change",
                    "remade",
                    "skipped",
                )
            }
            deps.recorder.add_event(run_id, {"kind": "diner_change", **diner_change})
        pairs = [[i, reason] for i, reason in breaking.items()]
        deps.recorder.add_event(
            run_id,
            {
                "kind": "frame",
                "reading": map_strings(used.model_dump(), prepare),
                "breaking": pairs,
                "uncovered_must": map_strings(uncovered, prepare),
                "frame": map_strings(frame.model_dump(), prepare),
            },
        )
        change = {
            "from_version": index,
            "deleted": deleted,
            "plan_ids": ids,
            "frame": frame.model_dump(),
            "reading": used.model_dump(),
            "words": words,
            "breaking": pairs,
            "named": named,
            "outcome": None,
            # The reader's calls past its first this turn, each taken from the picker's
            # budget (spec 5.7).
            "reader_reasks": sum(
                1 for e in state.get("model_calls") or [] if e.get("kind") == "reader_reask"
            ),
            # The model calls of this turn that are not the reader's (on a people turn, the
            # parse), also taken from the picker's budget.
            "earlier_calls": sum(
                1
                for e in state.get("model_calls") or []
                if e.get("kind") == "model_call" and e.get("step") != "read_follow_up"
            ),
            # A people turn's change in who eats (spec 5.3, 5.4), for the reply; None on any
            # other turn.
            "diner_change": diner_change,
        }
        update = {
            "request": request,
            "model_calls": [],
            "spec": spec.model_dump(),
            "constraints": constraints,
            "defaults_used": defaults_used,
            "run_id": run_id,
            "retries": 0,
            "proposal": None,
            "validation": None,
            "first_passed": None,
            "best": None,
            "blocked_codes": [],
            "blocked_h2_keys": [],
            "shortfalls": [],
            "search_notes": _empty_search_notes(),
            "planner_opening": None,
            "shortlist_ids": [],
            "change": change,
        }
        goto = "pick_dishes" if needs_picker(frame) and not frame.empty_plan else "present_change"
        return Command(update=update, goto=goto)

    def picker_shortlist(
        session,
        ctx,
        spec: PlanSpec,
        frame: Frame,
        facts: dict,
        request: dict,
        vectors: dict,
        plan_ids: list[int],
    ) -> tuple[str, Any]:
        """The shortlist for the dish types the picker may fill: an add's own type; for a
        replace slot, a replace choice or an add of any type, which take a dish of any type,
        the replaced dishes' types and the meat and vegetable dishes. A named add has no type:
        the picker searches for it. The plan's dishes (`plan_ids`) and the dishes placed by
        name are left out, since the picker may not choose them. Returns the text and the
        shortlist result."""
        sides = ["meat dish", "vegetable dish"]
        types: list[str] = []
        for slot in frame.slots:
            if slot.dish_type:
                types.append(slot.dish_type)
            elif slot.replaces is not None:
                types += [facts[slot.replaces].dish_type] if slot.replaces in facts else []
                types += sides
            elif not slot.named:
                types += sides
        for choice in frame.choices:
            if choice.mode == "replace":
                types += [facts[i].dish_type for i in choice.candidates if i in facts] + sides
        types = [t for t in dict.fromkeys(types) if t]
        none = "Shortlist: none given; search the library when a slot needs a dish."
        if not deps.use_shortlist or not types:
            return none, None
        counts = count_categories(dict.fromkeys(types))
        try:
            wanted = PlanSpec.model_validate(
                {**spec.model_dump(), **counts, "meat_bound": "exact", "vegetable_bound": "exact"}
            )
        except ValidationError:
            return none, None
        found = build_shortlist_result(
            session, deps.client, ctx, wanted, ParsedRequest.model_validate(request), vectors,
            exclude_ids=[*plan_ids, *frame.placed],
        )
        shown = [e.id for items in found.entries.values() for e in items]
        _, mains = dish_facts(session, shown)
        text = shortlist_json(found.entries, found.complete, mains)
        return f"{SHORTLIST_HEADER}\n{text}", found

    def picker_wish(state: ChatState, change: dict) -> str:
        """The wish the picker reads, in the user's words: the reading's, else the request's
        taste wish. A button turn's reading is the offering turn's structured reading (its
        card's unfinished parts), so the wish reaches the picker through it and the offering
        turn's words are not shown: they could contradict the button ("荤菜再来一个" on
        relax_split, Task 11 fix 2)."""
        return (change["reading"].get("wish") or "").strip() or state["request"].get("query") or ""

    def check_pick(state: ChatState, plan: dict, frame: Frame, answer, spec: PlanSpec, codes):
        """The picker's answer against the frame (`apply_picks`), then the hard checks of its
        new dishes (rules, stock, cookware, time) and of a must-use choice or add (its
        ingredient, `must_use_misses`). Returns the outcome (None without an answer), the
        problems for a retry, the new dishes that broke a check (each with why, for the
        records), the facts, and the named slots whose dish a hard condition hides (slot
        number to the dish and the condition).

        A named slot's dish is the one the user named, as the picker read the words: when a
        hard condition hides it, that is no retry problem but the slot's real reason (spec
        5.4: "in the library, but ..." and the matching next action, never "not in the
        library")."""
        ids = state["change"]["plan_ids"]
        if answer is None:
            return None, [PICK_NO_ANSWER], {}, {}, {}
        chosen = [s.recipe_id for s in answer.slots if s.recipe_id is not None]
        hidden: dict[int, dict] = {}
        with deps.session_factory() as session:
            facts, _ = dish_facts(session, [*ids, *frame.placed, *chosen])
            outcome = apply_picks(ids, frame, answer, facts)
            if outcome.problems:
                return outcome, list(outcome.problems), {}, facts, {}
            new = set(outcome.recipe_ids) - set(ids) - set(frame.placed)
            ctx = load_planning_context(session, meal_constraints(state))
            fills = {s.index: s.recipe_id for s in reversed(answer.slots)}
            for index, slot in enumerate(choice_slots(frame, answer)):
                recipe_id = fills.get(index)
                if not slot.named or recipe_id not in new:
                    continue
                recipe = session.get(Recipe, recipe_id)
                why = hidden_by(session, recipe, spec.model_dump(), ctx) if recipe else None
                if why is not None:
                    hidden[index] = {
                        "recipe_id": recipe_id,
                        "title": recipe.title,
                        "blocked": why,
                        "time_min": recipe.time_min,
                    }
            result = validate_plan(
                session, ctx, spec, outcome.recipe_ids,
                carried_overrides(plan, outcome.recipe_ids),
            )
        named_hidden = {d["recipe_id"] for d in hidden.values()}
        bad = [
            v for v in result.violations
            if v.recipe_id in new
            and v.recipe_id not in named_hidden
            and v.code in ("H1", "H2", "H3", "H6")
        ]
        problems = [_violation_for_model(v.model_dump(mode="json"), codes) for v in bad]
        # Only a must-use name this turn made a choice for is checked; a name the plan
        # missed before is not the picker's to meet.
        missed, unused = must_use_misses(frame, answer, must_unmet_names(result.violations))
        left_out = {i: MUST_USE_MISS for i in unused}
        left_out.update({v.recipe_id: "breaks a rule" for v in bad})
        return outcome, problems + missed, left_out, facts, hidden

    def pick_dishes(state: ChatState) -> dict:
        try:
            return pick_attempts(state)
        except BaseException:
            deps.run_query_vectors.pop(state["run_id"], None)
            raise

    def pick_attempts(state: ChatState) -> dict:
        """The picker fills the frame's slots and makes its choices (spec 5.5, 5.7): at most
        PICK_MAX_ATTEMPTS attempts, each a separate call built from fresh messages; a retry
        adds the previous attempt's problems as text. When the last attempt still has
        problems, its dishes that broke a hard check are left out, or (no usable answer) code
        makes only the drop choices (`fallback_pick`)."""
        change = state["change"]
        frame = Frame.model_validate(change["frame"])
        spec = PlanSpec.model_validate(state["spec"])
        plan = without_deleted(state["current_plan"], change["deleted"])
        ids = change["plan_ids"]
        locale = state.get("locale", "en")
        run_id = state["run_id"]
        vectors = deps.run_query_vectors.setdefault(run_id, {})
        avoid = [i for i, reason in change["breaking"] if reason == "meal_avoid"]
        with deps.session_factory() as session:
            ctx = load_planning_context(session, meal_constraints(state))
            facts, mains = dish_facts(session, ids)
            plan_lines = current_plan_text(plan, mains, avoid)
            # The plan's counts after what code already decided (its drops leave, the dishes
            # placed by name come in), shown next to the stated ones.
            placed, _ = dish_facts(session, frame.placed)
            kept = [facts[i] for i in ids if i in facts and i not in frame.drops]
            plan_counts = count_categories(
                f.dish_type for f in [*kept, *(placed[i] for i in frame.placed if i in placed)]
            )
            rules = meal_preferences(session, ctx, current_table())
            shortlist, found = picker_shortlist(
                session, ctx, spec, frame, facts, state["request"], vectors, ids
            )
        notes = state.get("search_notes")
        if found is not None:
            notes = _merge_notes(notes, [], found.semantic_paused, found.left_out_unknown_allergens)
        rules_text = "Diner and meal rules:\n" + "\n".join(
            f"- {line}" for line in rules or ["none recorded"]
        )
        wish = picker_wish(state, change)
        codes = diner_codes(meal_constraints(state), current_table())
        context = planner_context(state, spec, vectors)
        problems: list[str] = []
        attempts = 0
        answer = outcome = None
        bad: dict[int, str] = {}
        hidden: dict[int, dict] = {}
        first_passed = None
        # The picker's model calls so far this turn (`PICK_TURN_MODEL_CALLS`). A reader asked
        # again this turn used one of them (spec 5.7: seven calls in all).
        calls_used = 0
        budget = (
            PICK_TURN_MODEL_CALLS
            - change.get("reader_reasks", 0)
            - change["earlier_calls"]
        )

        def fits() -> bool:
            return calls_used + PICK_MODEL_CALL_LIMIT <= budget

        def read_answer(out: dict) -> tuple[Picks | None, bool, bool, bool]:
            """The picker's answer in code's form, whether it was salvaged from a cut tool
            call (Task 11 fix 3), whether a salvaged one was set aside because the wish-only
            guard would need its unknown wish_met (`needs_wish_met`), and whether the reply
            held a cut answer at all (its re-ask then says so)."""
            answer = out.get("structured_response")
            if answer is not None:
                return answer.picks(), False, False, False
            reply = next(
                (m for m in reversed(out["messages"]) if isinstance(m, AIMessage)), None
            )
            cut = False
            for call in (reply.invalid_tool_calls if reply is not None else []):
                args = call.get("args")
                if call.get("name") != "PickerAnswer" or not isinstance(args, str):
                    continue
                cut = True
                found = salvaged_picks(args)
                if found is None:
                    continue
                salvaged, wish_known = found
                # The record keeps the arguments as sent; code works with restored text.
                salvaged = Picks.model_validate(
                    map_strings(salvaged.model_dump(), deps.client.restore_text)
                )
                if not wish_known and needs_wish_met(frame, salvaged):
                    return None, False, True, True
                return salvaged, True, False, True
            return None, False, False, cut

        def model_calls(out: dict) -> int:
            # A model's reply carries usage or response metadata; the message the call-limit
            # middleware adds when it ends a run carries neither.
            return sum(
                1
                for m in out["messages"]
                if isinstance(m, AIMessage) and (m.usage_metadata or m.response_metadata)
            )

        for attempt in range(PICK_MAX_ATTEMPTS):
            if attempt and not fits():
                # The turn's budget is spent: the last answer's problems stand, and code's
                # fallback below takes over.
                break
            attempts = attempt + 1
            # Fresh messages every attempt: never the previous attempt's tool results.
            messages = picker_messages(
                frame, plan_lines, rules_text, wish, shortlist, locale, conditions_line(spec),
                plan_counts=plan_counts,
            )
            if problems:
                messages.append(
                    HumanMessage(
                        "Your previous answer had these problems. Answer again with each "
                        "one fixed:\n" + "\n".join(f"- {p}" for p in problems)
                    )
                )
            out = get_picker().invoke({"messages": messages, "run_id": run_id}, context=context)
            calls_used += model_calls(out)
            notes = _notes_from_searches(notes, out["messages"])
            answer, salvaged, set_aside, cut = read_answer(out)
            empty_replies = 0
            if answer is None and fits():
                # A reply with no answer (no answer tool call, or one whose arguments could not
                # be read; the tool choice is already forced) is asked again at once, once,
                # without using up an attempt, while the turn's budget allows a whole attempt.
                empty_replies = 1
                again = [*messages, HumanMessage(PICK_CUT_ANSWER if cut else PICK_NO_ANSWER)]
                out = get_picker().invoke({"messages": again, "run_id": run_id}, context=context)
                calls_used += model_calls(out)
                notes = _notes_from_searches(notes, out["messages"])
                answer, salvaged, again_set_aside, _ = read_answer(out)
                set_aside = set_aside or again_set_aside
            outcome, problems, bad, facts, hidden = check_pick(
                state, plan, frame, answer, spec, codes
            )
            if first_passed is None:
                first_passed = not problems
            deps.recorder.add_event(
                run_id,
                {
                    "kind": "pick_attempt",
                    "attempt": attempt,
                    "answer": (
                        map_strings(answer.model_dump(), deps.client.prepare_text)
                        if answer is not None
                        else None
                    ),
                    "problems": map_strings(problems, deps.client.prepare_text),
                    "recipe_ids": outcome.recipe_ids if outcome and not problems else None,
                    # Replies with no answer asked again within this attempt.
                    "empty_replies": empty_replies,
                    # The answer was salvaged from a cut tool call (Task 11 fix 3).
                    "salvaged": salvaged,
                    # A salvaged answer was set aside: a wish-only slot needed its wish_met.
                    "salvage_set_aside": set_aside,
                },
            )
            if not problems:
                break
        own = not problems
        used_frame = frame
        # The slots the picker itself answered null ("nothing fits"); none when code's fallback
        # replaced its answer. Only such a named slot is said to be not in the library.
        picker_nulls: set[int] = set()
        # Code's fallback replaced the picker's answer: no slot was really tried.
        fell_back = False
        if answer is not None:
            fills: dict[int, int | None] = {}
            for item in answer.slots:
                fills.setdefault(item.index, item.recipe_id)
            picker_nulls = {i for i, recipe_id in fills.items() if recipe_id is None}
        if problems:
            if answer is not None and outcome is not None and not outcome.problems:
                for reason in set(bad.values()):
                    picks = [i for i, why in bad.items() if why == reason]
                    answer = without_picks(answer, picks, reason)
            else:
                used_frame, answer = fallback_pick(frame)
                hidden = {}
                picker_nulls = set()
                fell_back = True
        if hidden:
            # A named dish a hard condition hides is not placed; its slot says why.
            answer = without_picks(
                answer, [d["recipe_id"] for d in hidden.values()], "hidden by a hard condition"
            )
        # A stated count whose added dish was not found keeps the dishes it would have
        # dropped (spec 5.5: the plan never shrinks unasked).
        withheld, answer = withhold_count_drops(used_frame, answer)
        if withheld is not used_frame:
            # The picker's note may describe a drop code withheld.
            own = False
        # A dish chosen only for the wish that does not meet it is not placed: the dish it
        # was to replace stays (user decision, 2026-11-23).
        answer, wish_unmet_slots = without_unmet_wish_picks(withheld, answer)
        if wish_unmet_slots:
            # The note may describe the dish that is not placed.
            own = False
        if problems or hidden or withheld is not used_frame or wish_unmet_slots:
            used_frame = withheld
            with deps.session_factory() as session:
                chosen = [s.recipe_id for s in answer.slots if s.recipe_id is not None]
                facts, _ = dish_facts(session, [*ids, *frame.placed, *chosen])
            outcome = apply_picks(ids, used_frame, answer, facts)
            if outcome.problems:
                # Code's changes to the answer broke a stated count (final review I1: two
                # crossed-type picks, one of them left out): code's fallback instead, so a
                # dish that breaks a rule still leaves and no slot claims a dish not placed.
                used_frame, answer = fallback_pick(frame)
                hidden = {}
                picker_nulls = set()
                wish_unmet_slots = set()
                fell_back = True
                own = False
                outcome = apply_picks(ids, used_frame, answer, facts)
        # Only this turn's wish (on a button, the offering turn's) is ever reported unmet.
        has_wish = bool((change["reading"].get("wish") or "").strip())
        slots = slot_results(used_frame, answer)
        for index, slot in enumerate(slots):
            slot["picker_null"] = index in picker_nulls
        for index, detail in hidden.items():
            if index < len(slots):
                slots[index]["hidden"] = detail
        for index in wish_unmet_slots:
            slots[index]["wish_unmet"] = True
        for slot in slots:
            slot["not_done"] = fell_back
        result = {
            "recipe_ids": outcome.recipe_ids,
            "slots": slots,
            # A changed answer is no longer the picker's: its note and wish_met may name a
            # dish that is not placed. A hidden named dish changes only the note.
            # After code's fallback nothing was tried, so nothing is said about the wish
            # (Task 11 fix 3, fix round 1): the slots say "this time" instead.
            "wish_met": (
                answer.wish_met
                if own
                else (False if has_wish and not fell_back else None)
            ),
            "note": answer.note.strip() if own and not hidden else "",
            "choices": [c.model_dump() for c in used_frame.choices],
            "withheld_drops": [i for i in frame.count_drops if i not in used_frame.drops],
            # Code's fallback replaced the picker's answer (Task 11 fix 3: the reply says
            # what could not be done this time).
            "not_done": fell_back,
        }
        return {
            "change": {**change, "outcome": result},
            "retries": attempts - 1,
            "first_passed": first_passed,
            "search_notes": _merge_notes(notes, [], False),
        }

    def change_done_text(
        live: dict,
        result_ids: list[int],
        change: dict,
        slots: list[dict],
        titles: dict[int, str],
        breaking: dict[int, str],
        meal_avoid: list[str],
        locale: str,
        removed: Collection[int] = (),
    ) -> str:
        """What the change did, written by code (spec 5.6): replacements, drops and adds of
        unlocked dishes, then one sentence per locked dish that changed, with its reason (this
        meal's avoidance, a diner's rule, or the user's words). A dish removed for a rule with
        no replacement is said with what could not be done."""
        before = [r["id"] for r in live["recipes"]]
        kept = set(result_ids)
        gone = [i for i in before if i not in kept]
        pairs: dict[int, int] = {}
        for slot in slots:
            if slot["replaces"] is not None and slot["recipe_id"] in kept:
                pairs[slot["replaces"]] = slot["recipe_id"]
        for item in change["reading"].get("remove") or []:
            new = change["named"].get(item.get("with_name") or "")
            if item["id"] in gone and new in kept:
                pairs[item["id"]] = new
        ruled_out = {
            s["replaces"] for s in slots
            if s["recipe_id"] is None and s["replaces"] is not None and s["reason"] == "breaks_rule"
        } | set(removed)
        locked = locked_ids(live) - open_conflict_ids(live)
        hand = set(live.get("locked") or [])
        taken = set(pairs.values())
        swaps = [(titles[i], titles[pairs[i]]) for i in gone if i in pairs and i not in locked]
        dropped = [
            titles[i] for i in gone if i not in pairs and i not in locked and i not in ruled_out
        ]
        added = [titles[i] for i in result_ids if i not in before and i not in taken]
        reasons: dict[str, str] = {}
        if change.get("diner_change") is not None:
            # Spec 5.6: on a people turn a dish replaced for a diner's rule says so.
            for i in gone:
                if i in pairs and i not in locked and breaking.get(i) == "diner_rule":
                    reasons[titles[i]] = rule_reason("diner_rule", meal_avoid, locale)
        parts = [change_sentences(swaps, dropped, added, locale, reasons)]
        for i in gone:
            if i in locked and i not in ruled_out:
                replacement = titles.get(pairs[i]) if i in pairs else None
                reason = rule_reason(breaking.get(i, ""), meal_avoid, locale)
                parts.append(locked_changed_text([(titles[i], replacement, i in hand)], locale, reason))
        return ("" if is_zh(locale) else " ").join(p for p in parts if p)

    def present_change(state: ChatState) -> dict:
        """The change's result (spec 5.5, 5.6): a new version when the dishes or the meal's
        conditions changed, else the kept plan; partial results apply what could be done. The
        reply: code's change sentences, the reading sentence on an ambiguous message, the
        picker's note, what could not be done, and the unmet wish. The card offers next
        actions for the unfinished parts only and keeps them (`UNFINISHED`) for a button. A
        change that leaves no dish asks the empty-plan question; an ambiguous reference that
        matches no dish asks which dish was meant; neither has a card."""
        locale = state.get("locale", "en")
        change = state["change"]
        frame = Frame.model_validate(change["frame"])
        current = state["current_plan"]
        versions = list(state.get("plan_versions") or [])
        deleted = change["deleted"]
        live = without_deleted(current, deleted)
        ids = change["plan_ids"]
        used = FollowUpReading.model_validate(change["reading"])
        button = _button_turn(state)
        shown = None if button else FollowUpReading.model_validate(state["reading"])
        breaking = {i: reason for i, reason in change["breaking"]}
        outcome = change.get("outcome")
        if outcome is None:
            # Nothing to choose: the frame's drops and named dishes alone.
            done = apply_picks(ids, frame, Picks(), {})
            outcome = {"recipe_ids": done.recipe_ids, "slots": [], "wish_met": None, "note": ""}
        result_ids = outcome["recipe_ids"]
        if not frame.empty_plan:
            # Backstop (final review I1): a dish that breaks a diner rule or this meal's
            # avoidance never stays (spec 5.5); the reply says it was removed (below).
            ruled = {i for i in result_ids if breaking.get(i) in RULE_BREAKS}
            if ruled:
                result_ids = [i for i in result_ids if i not in ruled]
                outcome = {**outcome, "recipe_ids": result_ids}
        spec = state["spec"]
        meal_avoid = list(state["constraints"].get("meal_avoid") or [])
        with deps.session_factory() as session:
            titles = dict(
                session.execute(
                    select(Recipe.id, Recipe.title).where(Recipe.id.in_({*ids, *result_ids}))
                ).all()
            )
            must_missed = None
            if any(c.must_use for c in frame.choices) or any(s.must_use for s in frame.slots):
                # Only a must-use name the result still misses is said unused: another new
                # dish may use it even when its own slot found nothing.
                ctx = load_planning_context(session, meal_constraints(state))
                found = validate_plan(
                    session, ctx, PlanSpec.model_validate(spec), result_ids,
                    carried_overrides(live, result_ids),
                )
                must_missed = must_unmet_names(found.violations)
        titles.update({r["id"]: r["title"] for r in live["recipes"]})
        items = unfinished_items(
            frame, outcome["slots"], titles, breaking, must_missed,
            not_done=bool(outcome.get("not_done")),
        )
        said = {i["recipe_id"] for i in items if i["kind"] == "removed"}
        paired = {
            s["replaces"] for s in outcome["slots"]
            if s["recipe_id"] is not None and s["recipe_id"] in result_ids
        }
        named_gone = {
            r["id"] for r in change["reading"].get("remove") or []
            if change["named"].get(r.get("with_name") or "") in result_ids
        }
        # Task 11 fix 4: a dish the reading drops (mode drop) leaves as the user asked, with
        # no replacement searched, even when it breaks a rule: the reply says it was removed
        # (`change_done_text`), never that nothing could replace it.
        reader_drops = {
            r["id"] for r in change["reading"].get("remove") or [] if r.get("mode") == "drop"
        }
        for dish_id in ids:
            if (
                dish_id not in result_ids
                and breaking.get(dish_id) in RULE_BREAKS
                and dish_id not in said | paired | named_gone | reader_drops
            ):
                items.append(
                    {
                        "kind": "removed",
                        "recipe_id": dish_id,
                        "title": titles.get(dish_id, ""),
                        "why": breaking[dish_id],
                    }
                )
        # The wish that guided this turn's picks: the reading's, or on a button the offering
        # turn's unfinished wish; an older turn's wish is never reported unmet here.
        wish = used.wish.strip()
        wish_unmet = bool(wish) and outcome["wish_met"] is False
        limit = spec.get("time_limit_min")
        sentences = [unfinished_sentence(i, limit, meal_avoid, locale) for i in items]
        actions = change_actions(items, spec, wish_unmet)
        unmet = change_unmet(items, sentences, limit, locale, wish_unmet)
        unmet_wish_text = change_wish_unmet(wish, locale) if wish_unmet else ""
        # Spec 5.4: a wish that touches no dish of the plan and guides no new dish changes
        # nothing, and the reply says so.
        guided = frame.slots or any(c.mode == "replace" for c in frame.choices)
        targets = list(used.wish_targets)
        nothing_text = ""
        if wish and targets and set(targets) <= set(frame.locked_wish_targets):
            # Every dish the wish touches was added or kept by hand: they stay.
            nothing_text = wish_targets_locked(wish, locale)
        elif wish and not targets and not guided and not frame.placed:
            nothing_text = wish_matched_nothing(wish, locale)
        # Spec 5.6 (change fixes): wish targets over the cap stay, and the reply says so.
        capped_text = wish_targets_capped(locale) if frame.capped_wish_targets else ""
        read_text = (
            reading_sentence(shown.reading, locale)
            if shown is not None and shown.ambiguous and shown.reading.strip()
            else ""
        )
        dishes_changed = result_ids != [r["id"] for r in live["recipes"]]
        # A must-use ingredient no dish could use is said once, by the reply: it is not a
        # change of conditions on its own (with no other change the plan stays, spec 5.5), and
        # a new version neither carries it nor shows it again as unmet. The request keeps it,
        # so a button on the card tries it again.
        unused = unused_must(items)
        compared = spec
        if unused:
            compared = {
                **spec,
                "must_use": [n for n in spec.get("must_use") or [] if fold(n) not in unused],
            }
        plan_request = state["request"]
        if unused:
            plan_request = {
                **plan_request,
                "must_use": [
                    n for n in plan_request.get("must_use") or [] if fold(n) not in unused
                ],
            }
        split_keys = ("meat_dishes", "vegetable_dishes", "meat_bound", "vegetable_bound")
        lifted_split = (
            used.conditions.any_mix
            and all(plan_request.get(k) is None for k in split_keys)
            and any((live.get("spec") or {}).get(k) is not None for k in split_keys)
        )
        if lifted_split:
            # A typed "any mix" lifts the split even when no dish changes: it is a change of
            # conditions, so the same dishes make a new version whose spec has no split.
            compared = {**compared, **{k: None for k in split_keys}}
        new_conditions = lifted_split or conditions_changed(live, compared, meal_avoid)
        diner_change = change.get("diner_change")
        if diner_change is not None and state.get("diners_changed"):
            # Plan 3b-2 (two): a new confirmed set is a change of conditions, so the same
            # dishes make a new version whose diners line shows the set.
            new_conditions = True
        who_text = who_eats_text = locked_text = ""
        if diner_change is not None:
            moved = diner_change["moved"]
            # The result's counts for the counts the headcount moved: the who-eats sentence
            # states what the result did, not what the moved counts asked for (locked dishes
            # kept, an add that found no dish).
            reached: dict[str, int] = {}
            if moved and result_ids:
                with deps.session_factory() as session:
                    types = dict(
                        session.execute(
                            select(Recipe.id, Recipe.dish_type).where(Recipe.id.in_(result_ids))
                        ).all()
                    )
                have = count_categories(types[i] for i in result_ids if i in types)
                reached = {k: have[k] for k in moved}
                over = [k for k, v in moved.items() if have[k] > v]
                if over:
                    # Plan 3b-3b spec 5.5: say the dishes were kept by hand only when that is
                    # the cause: for every count still exceeded, every dish of that type
                    # in the result is locked (a drop never takes a locked dish), so the
                    # sentence is true of every dish that stayed.
                    held = (locked_ids(live) - open_conflict_ids(live)) & set(result_ids)
                    held_types = count_categories(types[i] for i in held if i in types)
                    if all(held_types[k] == have[k] for k in over):
                        locked_text = locked_count_kept(locale)
            skipped_text = diners_unchanged_sentence(locale) if diner_change["skipped"] else ""
            remade_text = ""
            if diner_change["remade"]:
                # "Your hand-added dishes were kept" only when a locked dish stayed.
                stayed = (locked_ids(live) - open_conflict_ids(live)) & set(result_ids)
                remade_text = remade_sentence(locale, kept_locked=bool(stayed))
            who_text = who_eats_sentence(
                diner_change["old_headcount"],
                diner_change["new_headcount"],
                reached,
                diner_change["present"],
                locale,
            )
            who_eats_text = who_text
            who_text = "\n\n".join(p for p in (who_text, remade_text, skipped_text) if p)
        frame_empty = not (
            frame.drops or frame.slots or frame.choices or frame.placed or frame.missing
        )
        asks_which = (
            shown is not None
            and shown.ambiguous
            and frame_empty
            and not shown.add
            and not shown.wish.strip()
            and not any(v is not None for v in shown.counts.model_dump().values())
            and shown.conditions == ReadConditions()
            and not new_conditions
        )
        update: dict[str, Any] = {}
        shows_card = True
        plan_kept = True
        with deps.session_factory() as session:
            if frame.empty_plan or not result_ids:
                card = unchanged_card(current, [], [])
                note = empty_plan_question(locale)
                shows_card = False
            elif asks_which:
                card = unchanged_card(live, [], [])
                note = which_dish_question(shown.reading, locale)
                shows_card = False
            elif dishes_changed or new_conditions:
                ctx = load_planning_context(session, meal_constraints(state))
                checked = PlanSpec.model_validate(compared)
                overrides = carried_overrides(live, result_ids)
                found = validate_plan(session, ctx, checked, result_ids, overrides)
                if any(v.code == "H4" for v in found.violations):
                    # The counts follow the change list, so the version's counts match it.
                    types = dict(
                        session.execute(
                            select(Recipe.id, Recipe.dish_type).where(Recipe.id.in_(result_ids))
                        ).all()
                    )
                    checked = result_spec(checked, [types[i] for i in result_ids])
                    found = validate_plan(session, ctx, checked, result_ids, overrides)
                card_spec = checked.model_dump()
                card = revised_card(
                    session,
                    ctx,
                    {**state, "spec": card_spec},
                    recipe_ids=result_ids,
                    result=found,
                    overrides=overrides,
                    locked=kept_locked(live, result_ids),
                    index=len(versions),
                    locale=locale,
                )
                card["revision"] = {"from_version": change["from_version"]}
                card["notes"] = deleted_note(current, deleted)
                card["unmet"] = [*card["unmet"], *unmet]
                card["next_actions"] = actions
                done = change_done_text(
                    live, result_ids, change, outcome["slots"], titles, breaking, meal_avoid,
                    locale, removed=[i["recipe_id"] for i in items if i["kind"] == "removed"],
                )
                if not done and not dishes_changed and not locked_text:
                    done = conditions_only_note(locale)
                parts = [
                    who_text,
                    done,
                    locked_text,
                    read_text,
                    nothing_text,
                    capped_text,
                    outcome["note"],
                    partial_text(sentences, locale, lead=bool(done)),
                    unmet_wish_text,
                ]
                if shown is not None and shown.also_accepts:
                    # Plan 3b-3a spec 5.4: the message also accepted the plan; the change is
                    # not saved, and the reply says to press the save button once it fits.
                    parts.append(also_accepts_sentence(locale))
                note = "\n\n".join(p for p in parts if p)
                plan_kept = False
                update.update(plan_request=plan_request, spec=card_spec)
            else:
                card = unchanged_card(live, unmet, actions)
                card["notes"] = deleted_note(current, deleted)
                lead = failed_note(locale, bool(actions)) if items or wish_unmet else (
                    unchanged_note(locale)
                )
                if lead == unchanged_note(locale) and nothing_text:
                    # The wish matched nothing: that sentence says why the plan stays.
                    lead, nothing_text = nothing_text, ""
                if lead == unchanged_note(locale) and who_eats_text:
                    # The who-eats sentence says why the plan stays.
                    lead = ""
                parts = [
                    who_text,
                    lead,
                    locked_text,
                    read_text,
                    nothing_text,
                    outcome["note"],
                    partial_text(sentences, locale, lead=False),
                    unmet_wish_text,
                ]
                note = "\n\n".join(p for p in parts if p)
        if plan_kept:
            # The plan stays; `request` keeps this turn's (a button on its card starts from
            # it), and the spec and the meal's avoidance go back to the plan's own.
            with deps.session_factory() as session:
                constraints = with_meal_avoid(
                    session,
                    state["constraints"],
                    current.get("meal_avoid") or [],
                    current.get("meal_avoid_categories"),
                )
            update.update(
                spec=current["spec"],
                constraints=constraints,
                defaults_used=current.get("defaults_used") or [],
                search_notes=card_search_notes(current),
            )
            if diner_change is not None:
                # The confirmed set stands whatever happened to the dishes: the constraints
                # above are its own, and the plan's request takes its headcount.
                update["plan_request"] = {
                    **(state.get("plan_request") or {}),
                    "headcount": diner_change["new_headcount"],
                }
        words = change.get("words") or ""
        card = reply_card(card, state["request"], plan_kept=plan_kept, words=words)
        left = (
            unfinished_reading(used, frame, outcome["slots"], outcome["wish_met"], result_ids)
            if shows_card
            else None
        )
        if shows_card:
            card[UNFINISHED] = {"reading": left, "words": words}
        if not plan_kept:
            update.update(current_plan=card, plan_versions=[*versions, card])
        prepare = deps.client.prepare_text
        # The record matches the final check: a slot whose dish it removed names no dish.
        recorded_slots = [
            s
            if s["recipe_id"] is None or s["recipe_id"] in result_ids
            else {**s, "recipe_id": None, "why": "removed by the final rule check"}
            for s in outcome["slots"]
        ]
        deps.recorder.add_event(
            state["run_id"],
            {
                "kind": "change_outcome",
                "recipe_ids": result_ids,
                "plan_kept": plan_kept,
                "empty_plan": bool(frame.empty_plan or not result_ids),
                "asks_which_dish": bool(asks_which),
                "slots": map_strings(recorded_slots, prepare),
                "wish_met": outcome["wish_met"],
                "unfinished": map_strings(items, prepare),
            },
        )
        deps.run_query_vectors.pop(state["run_id"], None)
        deps.recorder.finish(
            state["run_id"],
            retries=state.get("retries") or 0,
            first_passed=state.get("first_passed") is not False,
            final_passed=not plan_kept,
            final_plan=map_strings(card, prepare),
        )
        reply_id = str(uuid.uuid4())
        reply_plans = dict(state.get("reply_plans") or {})
        if shows_card:
            reply_plans[reply_id] = card
        # Which question the reply asks, if any, for evaluation and debugging.
        if frame.empty_plan or not result_ids:
            asked = "empty_plan"
        else:
            asked = "which_dish" if asks_which else None
        return {
            **update,
            "change": {**change, "outcome": outcome, "asked": asked},
            "reply_plans": reply_plans,
            "messages": [AIMessage(note, id=reply_id)],
        }

    def with_labels(node: Callable, restore: bool = True) -> Callable:
        """Run `node` with the conversation's label table as the current label context, so
        the client hooks replace saved nicknames in every model call the node makes. The
        scope is set inside the node's own run, in the thread that makes its model calls;
        LangGraph copies the context into any thread it starts from there. The node's update
        gets `diner_labels` when the table changed (it only grows). A conversation starts a
        table with the user as "Diner 1"."""
        takes_config = "config" in inspect.signature(node).parameters

        def run(state: ChatState, config: RunnableConfig):
            with deps.session_factory() as session:
                self_id = session.scalar(select(Diner.id).where(Diner.is_self))
                table = LabelTable.from_state(state.get("diner_labels"), self_id)
                ctx = load_label_context(session, table, state.get("locale", "en"), restore)
            with labels_scope(ctx):
                result = node(state, config) if takes_config else node(state)
            labels = table.to_state()
            if labels == state.get("diner_labels"):
                return result
            if isinstance(result, Command):
                update = {**(result.update or {}), "diner_labels": labels}
                return dataclasses.replace(result, update=update)
            return {**(result or {}), "diner_labels": labels}

        return run

    return WorkflowNodes(
        route_intent=route_intent,
        read_follow_up=read_follow_up,
        other=other,
        save_by_words=save_by_words,
        parse_request=parse_request,
        ask_style=ask_style,
        ask_question=ask_question,
        select_diners=select_diners,
        unclear=unclear,
        load_context=load_context,
        planner=planner,
        feasibility_step=feasibility_step,
        check_plan=check_plan,
        present_plan=present_plan,
        build_change=build_change,
        pick_dishes=pick_dishes,
        present_change=present_change,
        after_reading=after_reading,
        choose=choose,
        after_parse=after_parse,
        after_diners=after_diners,
        diner_card_needed=diner_card_needed,
        friend_deleted_since=friend_deleted_since,
        with_labels=with_labels,
    )


def build_graph(deps: GraphDeps, checkpointer) -> CompiledStateGraph:
    nodes = workflow_nodes(deps)
    builder = StateGraph(ChatState)
    builder.add_node("route_intent", nodes.with_labels(nodes.route_intent))
    builder.add_node("read_follow_up", nodes.with_labels(nodes.read_follow_up))
    builder.add_node("other", nodes.with_labels(nodes.other))
    builder.add_node("save_by_words", nodes.with_labels(nodes.save_by_words))
    # The parse output keeps labels as labels (friend_rules codes are resolved by code), so
    # no nickname reaches the state's request through the post-hook.
    builder.add_node("parse_request", nodes.with_labels(nodes.parse_request, restore=False))
    builder.add_node("ask_style", nodes.with_labels(nodes.ask_style))
    builder.add_node("ask_question", nodes.with_labels(nodes.ask_question))
    builder.add_node("select_diners", nodes.with_labels(nodes.select_diners))
    builder.add_node("unclear", nodes.with_labels(nodes.unclear))
    builder.add_node("load_context", nodes.with_labels(nodes.load_context))
    builder.add_node("planner", nodes.with_labels(nodes.planner))
    builder.add_node(
        "check_feasibility",
        nodes.with_labels(nodes.feasibility_step),
        destinations=("planner", "present_plan"),
    )
    builder.add_node(
        "validate_plan",
        nodes.with_labels(nodes.check_plan),
        destinations=("check_feasibility", "present_plan"),
    )
    builder.add_node("present_plan", nodes.with_labels(nodes.present_plan))
    builder.add_node(
        "build_change",
        nodes.with_labels(nodes.build_change),
        destinations=("pick_dishes", "present_change", "unclear"),
    )
    builder.add_node("pick_dishes", nodes.with_labels(nodes.pick_dishes))
    builder.add_node("present_change", nodes.with_labels(nodes.present_change))
    builder.add_conditional_edges(
        START,
        lambda state: "read_follow_up" if _reads_follow_up(state) else "route_intent",
        ["read_follow_up", "route_intent"],
    )
    builder.add_conditional_edges(
        "read_follow_up",
        nodes.after_reading,
        ["build_change", "parse_request", "other", "save_by_words"],
    )
    gates = [
        "ask_style",
        "ask_question",
        "select_diners",
        "load_context",
        "unclear",
    ]
    builder.add_conditional_edges(
        "route_intent",
        nodes.choose,
        ["parse_request", "other", "build_change", *gates],
    )
    builder.add_edge("pick_dishes", "present_change")
    builder.add_edge("present_change", END)
    builder.add_conditional_edges("parse_request", nodes.after_parse, gates)
    builder.add_conditional_edges("ask_style", nodes.after_parse, gates)
    builder.add_edge("ask_question", "parse_request")
    builder.add_conditional_edges(
        "select_diners", nodes.after_diners, ["build_change", "load_context"]
    )
    builder.add_edge("load_context", "check_feasibility")
    builder.add_edge("planner", "validate_plan")
    builder.add_edge("present_plan", END)
    builder.add_edge("other", END)
    builder.add_edge("save_by_words", END)
    builder.add_edge("unclear", END)
    return builder.compile(checkpointer=checkpointer)


def build_plan_flow(deps: GraphDeps) -> CompiledStateGraph:
    """The workflow's planning nodes as their own graph, for one new meal from a parsed
    request. Input: the conversation's messages, `locale`, `request` (a ParsedRequest dump) and
    the thread's `PERSISTENT_KEYS`. A plan sets `current_plan` and the plan keys, and its last
    message is `present_plan`'s note; a gate sets `plan_gate` and changes nothing else.

    Compiled with no checkpointer: invoked inside a parent graph's node or tool it inherits
    the parent's, so its interrupts (the request-style question, the diner card) pause and
    resume through the parent."""
    nodes = workflow_nodes(deps)

    def plan_gate(state: ChatState) -> Command:
        """What the request still needs before planning: an answer to a count problem or to
        the ask-first fields ends the flow with a gate; the style question and the diner
        card run as nodes. The flow plans a new meal, so two exact sides below the total are
        a problem. A button's request (`_button_turn`) and "plan again" (`_reuses_parse` with
        `REPLAN_BUTTON`) are checked as the workflow checks them (`choose`, `after_parse`):
        a button's request is complete (no count check, no question); "plan again" reuses
        a stored request, whose exact sides may be below the total; on both the diner card
        shows only when a settled friend was deleted since."""
        parsed = ParsedRequest.model_validate(state["request"])
        button = _button_turn(state)
        replan = state.get("button") == REPLAN_BUTTON and _reuses_parse(state)
        with deps.session_factory() as session:
            table = load_default_table(session)
        problem = None if button else request_problem(
            parsed, exact_sides_below_total=not replan, table=table
        )
        if problem:
            gate = {"kind": "needs_answers", "fields": ["composition"], "problem": problem}
            return Command(update={"plan_gate": gate}, goto=END)
        with deps.session_factory() as session:
            style = get_request_style(session)
        if style is None:
            return Command(update={"plan_gate": None}, goto="ask_style")
        fields = [] if button else needs_question(parsed, style)
        if fields and not state.get("asked_question"):
            gate = {"kind": "needs_answers", "fields": fields}
            return Command(update={"plan_gate": gate, "asked_question": True}, goto=END)
        if button or replan:
            card = nodes.friend_deleted_since(state)
        else:
            card = nodes.diner_card_needed(state, parsed)
        if card:
            return Command(update={"plan_gate": None}, goto="select_diners")
        return Command(update={"plan_gate": None}, goto="load_context")

    builder = StateGraph(ChatState)
    builder.add_node(
        "plan_gate",
        nodes.with_labels(plan_gate),
        destinations=("ask_style", "select_diners", "load_context", END),
    )
    builder.add_node("ask_style", nodes.with_labels(nodes.ask_style))
    builder.add_node("select_diners", nodes.with_labels(nodes.select_diners))
    builder.add_node("load_context", nodes.with_labels(nodes.load_context))
    builder.add_node(
        "check_feasibility",
        nodes.with_labels(nodes.feasibility_step),
        destinations=("planner", "present_plan"),
    )
    builder.add_node("planner", nodes.with_labels(nodes.planner))
    builder.add_node(
        "validate_plan",
        nodes.with_labels(nodes.check_plan),
        destinations=("check_feasibility", "present_plan"),
    )
    builder.add_node("present_plan", nodes.with_labels(nodes.present_plan))
    builder.add_edge(START, "plan_gate")
    builder.add_edge("ask_style", "plan_gate")
    builder.add_edge("select_diners", "load_context")
    builder.add_edge("load_context", "check_feasibility")
    builder.add_edge("planner", "validate_plan")
    builder.add_edge("present_plan", END)
    return builder.compile()


def build_diner_card_flow(deps: GraphDeps) -> CompiledStateGraph:
    """The workflow's diner card as its own graph, for a change of who eats on the current
    plan. Input: the conversation's messages, `locale`, `request` (a ParsedRequest dump with
    the people facts), `parsed_headcount`, `reading` ({"kind": "people"}, so the card takes
    its follow-up shape) and the thread's `PERSISTENT_KEYS`. A confirmed card sets
    `settled_diners`; a skipped one sets `diners_skipped` and keeps the set.

    Compiled with no checkpointer, as `build_plan_flow`: inside a parent's tool its interrupt
    pauses and resumes through the parent."""
    nodes = workflow_nodes(deps)
    builder = StateGraph(ChatState)
    builder.add_node("select_diners", nodes.with_labels(nodes.select_diners))
    builder.add_edge(START, "select_diners")
    builder.add_edge("select_diners", END)
    return builder.compile()
