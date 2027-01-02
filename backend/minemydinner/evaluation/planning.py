"""Minimal planning evaluation: fictional scenarios through the planning graph.

Runs only against the test database, which must be empty. It seeds the dictionary, loads a
fictional recipe library, runs each scenario on a fresh thread with the real planning models
(task `planning_eval`, counted and capped), prints the results, and empties the app tables.
`--engine` runs the scenarios on the workflow graph, the main agent (its own model calls on
task `chat_agent_eval`), or both.

Memory and date keys of a scenario (all optional; titles are library titles):
- `ratings`: {title: score 1-5}, the dish ratings the scenario starts with.
- `notes`: {title: [{text, complaint?}]}, newest first. An entry with no `complaint` is a page
  note (stored with no marker); any other is a chat note, with its marker.
- `preferences`: [text], the active taste preferences, in order.
- `today`: a date, the app date of every turn (the real date when absent).
- `saved_plans`: [{days_ago: N, titles: [...]}], the plans the user saved earlier: one
  saved plan per entry, one item per title, confirmed N days before the real current time
  (the clock of the recency and "cooked often" windows, not `today`).
Ratings and saved plans are seeded on both engines, before the first message, and cleared
with the scenario's other rows; notes and preferences on the agent engine only (the
workflow reads no memory Store).

Favourites keys (the main agent's `make_plan` switch; judged on the judged turn's run):
- `expect_favourites`: liked | often | both | none, the `favourites` value of the run's
  request; `none` means absent or null.
- `expect_favourites_left_out`: [{title, reason}], each must be in the `left_out` of the
  run's `favourites` event (reasons: `planning.favourites.LEFT_OUT_REASONS`).
`expect_request_kept` may also name `favourites`, read from the run's request.
The two favourites keys are checked on the agent engine only; the workflow (no switch)
ignores them.

Agent turns (`evaluation/agent_turn.py`) are judged from the tools the main agent called, read
from the thread's messages. `make_plan` makes the turn a plan (route plan); else a change tool
or `apply_button` a revision (revise); else an answer (other). A question is a pausing card, a
`needs_answers` result, or a `？`/`?` in the reply of a turn without those tools. A revision's
stated counts are read from its last plan or change result (not when the target is from the
defaults), a locked dish may go only when `expect_removed` or `expect_removed_any` names it
(also on a turn with a follow-up diner card), and a `search_recipes` call after a seen
`no_plan` result fails every agent turn.

On every agent turn, `expect_any_code` is judged without the codes only the workflow writes
(`WORKFLOW_ONLY_CODES`), at the top level and in every `expect_any_of` entry; a list left
empty is not checked, and `expect_any_code` is recorded as skipped. An entry left with no key
is dropped; with every entry dropped, `expect_any_of` is not checked and is recorded too. An
`agent_expect` that only removes workflow-only codes (the scenario's own codes are all such,
and its replacement names no other) is refused.

Skipped on agent revisions, for lack of a record: the frame's bound counts, "not in the
library" said for a library dish, the recorded unmet wish, the frame and reading parts of the
allowed changes, and the stated counts when no result reports them. `expect_request_kept` is
skipped when the thread holds no request.

On any agent turn that made no planner run (a revision, an answer, or a `make_plan` that
returned `needs_answers`), the favourites keys are not judged and are recorded as skipped.

Keys: `expect_tools_not_called` (tools the judged turn must not call); `agent_expect`
(`expect_*` keys that replace the scenario's own on the agent engine), which needs `agent_why`.
`summary.json` of a run with agent outcomes adds `text_questions`, `skipped_checks` and, per
agent scenario, `agent_tools` and `question_by_text`. A saved run is judged again, without a
model call, by `python -m minemydinner.evaluation.rejudge` (see `docs/local-development.md`).
"""

import argparse
import hashlib
import json
import logging
import math
import subprocess
import sys
import time
import uuid
from collections import Counter
import re
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command
from sqlalchemy import create_engine, delete, func, inspect, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from unittest import mock

from minemydinner.agent.checkpoint import open_checkpointer
from minemydinner.agent.edits import EditError, newest_reply_id
from minemydinner.agent.graph import (
    CLOSEST_NOTE_EN,
    CLOSEST_NOTE_ZH,
    UNCLEAR_REPLY_EN,
    UNCLEAR_REPLY_ZH,
    GraphDeps,
    build_graph,
)
from minemydinner.agent.diners import DinerAnswer, GuestAnswer, RuleChoice, settled_from_plan
from minemydinner.agent.main.engine import build_main_graph, main_context
from minemydinner.agent.main.offered import offered_scope
from minemydinner.agent.main.tools import ALL_TOOLS
from minemydinner.agent.main import turn as main_turn
from minemydinner.agent.main.turn import AGENT_FINISH_NODE
from minemydinner.agent import planner_memory
from minemydinner.memory.store import (
    PREFERENCES,
    SEARCH_LIMIT,
    delete_recipe_notes,
    notes_namespace,
)
from minemydinner.agent.labels import (
    Friend,
    find_friends,
    food_terms,
    replace_nicknames,
    restore_labels,
)
from minemydinner.agent.records import PlanningRecorder
from minemydinner.agent.plan_card import client_card, meal_constraints
from minemydinner.agent.change_text import carried_overrides, open_conflict_ids
from minemydinner.agent.request import (
    ACTION_MESSAGES,
    AGENT_PLANNER_PROMPT_VERSION,
    MAIN_PROMPT_VERSION,
    REQUEST_STYLES,
    ParsedRequest,
    set_request_style,
)
from minemydinner.dictionary.service import resolve_allergens
from minemydinner.extraction.normalize import all_terms, find_term_owner
from minemydinner.llm.client import LLMClient
from minemydinner.llm.config import (
    ConfigError,
    load_llm_config,
    pin_task_model,
    tool_calling_models,
)
from minemydinner.models import (
    Cookware,
    CookwareOwned,
    DietaryRule,
    Diner,
    Ingredient,
    Inventory,
    LlmCall,
    MealPlan,
    MealPlanItem,
    MemoryWrite,
    PlanningRun,
    Rating,
    Recipe,
    RecipeCookware,
    RecipeIngredient,
)
from minemydinner.agent.main.tools_button import BUTTON_CALL_PREFIX
from minemydinner.evaluation.agent_turn import (
    AgentTurn,
    agent_count_failures,
    agent_gap_failures,
    agent_gap_unfillable,
    agent_question,
    agent_refused_all,
    agent_tool_failures,
    agent_turn_kind,
    copied_card,
    read_agent_turn,
    turn_from_json,
    turn_to_json,
)
from minemydinner.evaluation.dictionary import dictionary_row
from minemydinner.evaluation.revise_eval import (
    NOT_IN_ANY_OF,
    FollowUpSetupError,
    TurnFacts,
    apply_edits,
    asked_back,
    asked_empty,
    bring_back,
    change_allowed,
    change_events,
    change_path_counts,
    check_revise_keys,
    fallback_count,
    follow_up_failures,
    hide_dishes,
    locked_of,
    locked_removed,
    must_failures,
    plan_dishes,
    replace_first_plan,
    route_of,
    title_problems,
    turn_saved,
    unnecessary_question,
    wish_unmet_said,
    zero_dish_texts,
)
from minemydinner.recipes.embedding import try_embed_recipe
from minemydinner.planning.composition import count_categories
from minemydinner.planning.context import MealConstraints, load_planning_context
from minemydinner.planning.favourites import LEFT_OUT_REASONS
from minemydinner.planning.shortlist import (
    SHORTLIST_SAME_MAIN,
    build_shortlist_result,
    main_groups,
)
from minemydinner.planning.validate import PlanSpec, validate_plan
from minemydinner.prompt_hash import is_prompt_file, prompt_sha256
from minemydinner.seed import seed_all
from minemydinner.settings import Settings, get_settings

EVAL_TASK = "planning_eval"
# The main agent's model task in the evaluation (the "agent" engine, `--engine`).
AGENT_EVAL_TASK = "chat_agent_eval"
ENGINES = ("workflow", "agent")
# Codes `expect_any_code` may name that only the workflow's change path writes
# (agent/change_step.py; `Missing.reason` in agent/frame.py), never on an agent card.
WORKFLOW_ONLY_CODES: frozenset[str] = frozenset(
    {"not_in_library", "not_done", "breaks_rule", "unfilled", "removed"}
)

logger = logging.getLogger(__name__)
# The tables the cleanup keeps: the migration marker, the cost records, and the planning
# records (all of which the evaluation reads), and the checkpointer's and memory store's tables.
KEPT_TABLES = (
    "alembic_version",
    "llm_calls",
    "planning_runs",
    "checkpoint_migrations",
    "store",
    "store_migrations",
)


class UnsafeDatabase(Exception):
    pass


class InputError(Exception):
    pass


class UnsafeWorkingTree(Exception):
    pass


@dataclass(frozen=True)
class RunOutcome:
    scenario: str
    first_passed: bool
    final_passed: bool
    retries: int
    cost: Decimal
    latency_ms: int
    model_calls: int
    note: str = ""
    detail: str = ""
    expected_plan: bool = True
    # Token use over the scenario's planning_eval calls; uncached_cost prices every input
    # token (cached and written too) at the full input rate, to compare with plan 1.
    input_tokens: int = 0
    cached_input_tokens: int = 0
    max_call_input_tokens: int = 0
    uncached_cost: Decimal = Decimal("0")
    reasons: list[str] = field(default_factory=list)
    next_actions: list[str] = field(default_factory=list)
    as_expected: bool = True
    # What did not match the scenario's expectations; empty when as_expected.
    failures: list[str] = field(default_factory=list)
    # A check with no model run (model_calls is 0 by design): kept out of the summary rates.
    check_only: bool = False
    # For the saved results: the graph thread, the PlanningRun row, and the shown titles.
    thread_id: str = ""
    planning_run_id: int | None = None
    titles: list[str] = field(default_factory=list)
    cache_write_input_tokens: int = 0
    # Embedding calls made during the scenario (the meaning-based search of its queries).
    embedding_calls: int = 0
    # Scenario start to finish (planner, database, and tool time included), in ms.
    wall_ms: int = 0
    # The latency of each planning_eval model call (latency_ms is their sum).
    call_latencies: list[int] = field(default_factory=list)
    # For results.jsonl only (never in summary.json): the PlanningRun row and the llm_calls
    # rows of the scenario.
    record: dict[str, Any] = field(default_factory=dict)
    # The shown plan's own model note (without the fixed closest-attempt text), its automatic
    # flags (note_flags), and whether there was a note to check. The text stays out of
    # summary.json.
    reply_note: str = ""
    note_flags: list[str] = field(default_factory=list)
    note_checked: bool = False
    # Whether a diner card appeared, how many did (over every turn), and the first card's
    # value. The card holds names, so it stays out of summary.json.
    card_shown: bool = False
    cards_shown: int = 0
    card: dict[str, Any] | None = None
    # ---- plan 3b-1: the judged turn (the follow-up, else the first message) ----
    # "plan" (planned from scratch), "revision" (the revise step ran), or "none" (the
    # follow-up made no planning run: an "other" reply).
    # first_passed, final_passed and retries are the judged turn's run's.
    turn: str = "plan"
    # The route model's answer for the judged turn; None when no route call was made.
    route_intent: str | None = None
    # Whether the route matched expect_route; None when the scenario states none.
    route_as_expected: bool | None = None
    # Locked dishes a revision removed without their quote, rule or avoidance, or the
    # scenario expecting it (target 0; a must check since plan 3b-2).
    locked_removed: int = 0
    # Dishes of the plan before the follow-up that are gone after it.
    changed: int = 0
    # The later plan the expected result needs: reported, kept out of every rate.
    deferred_to: str | None = None
    # planning_eval model calls of the judged turn only (route, parse, planner or revise
    # attempts); model_calls counts the whole scenario.
    turn_model_calls: int = 0
    # Whether the judged turn is a follow-up (route accuracy is reported apart for follow-ups
    # and first messages).
    follow_up: bool = False
    # ---- plan 3b-1b ----
    # The scenario file's role (development | regression | held-out); None when unstated.
    role: str | None = None
    # The next-action button the scenario presses (button_after), else None.
    button: str | None = None
    # A reply or unmet text said the plan has 0 dishes (spec 5.6: never shown).
    zero_dishes_shown: bool = False
    # The scenario expects an unmet wish to be said (expect_wish_unmet: true) and it was not.
    wish_unmet_missed: bool = False
    # Attempts whose dishes code picked because the planner gave no answer, over every run
    # of the scenario.
    fallbacks: int = 0
    # Model calls of the scenario that went to the fallback model (`fallback_used`).
    fallback_calls: int = 0
    # The parse's re-asks of the scenario (`parse_reask` events: a `meal_avoid` word matched
    # nothing, plan 3b-3b spec 5.2).
    parse_reasks: int = 0
    # With button_after after a follow-up that ran the revise step: that revise turn's
    # planning_eval model calls (turn_model_calls holds the button turn's). Counted in the
    # calls per revise turn; None otherwise.
    earlier_revise_calls: int | None = None
    # ---- plan 3b-2: the two layers (spec 6) ----
    # What must never be wrong and was (`must_failures`); also in `failures`.
    must_failures: list[str] = field(default_factory=list)
    # A follow-up scenario whose keys accept a change (`change_allowed`), and whether its
    # judged turn ended with a question although a change was reasonable (counted apart,
    # never a failure).
    change_allowed: bool = False
    unnecessary_question: bool = False
    # Over every run of the scenario's thread: reader calls, picker calls (each model call of
    # the picker, searches' rounds included), picker attempts, and the frame's ignored parts.
    reader_calls: int = 0
    picker_calls: int = 0
    picker_attempts: int = 0
    frame_ignored: int = 0
    # ---- plan 3b-2 (two) ----
    # The judged turn is a people turn: its run recorded a `diner_change` event (a change in
    # who eats on the plan). Its calls also count in the calls per people turn.
    people_turn: bool = False
    # ---- the main agent (`--engine`) ----
    # The chat engine the scenario ran on: "workflow" or "agent".
    engine: str = "workflow"
    # The scenario's model calls by kind: the main agent's (chat_agent_eval; 0 on the
    # workflow engine) and the planning task's (planning_eval). model_calls is their sum.
    main_calls: int = 0
    planner_calls: int = 0
    # Per user message sent: {user, assistant: [replies], titles: [the newest card's dishes
    # after the turn], asked: [question kinds]}. Model text: kept out of summary.json.
    transcript: list[dict[str, Any]] = field(default_factory=list)
    # What `judge_turn` read (`judge_inputs_to_json`), to judge the run again without running
    # it. For results.jsonl only (never in summary.json); empty on a check-only scenario.
    judge_inputs: dict = field(default_factory=dict)
    # ---- agent turns judged from the tools called ----
    # The judged agent turn's attempted tool calls, in call order (empty on the workflow).
    agent_tools: list[str] = field(default_factory=list)
    # The judged agent turn asked by text: it planned and changed nothing, and its reply
    # holds a question mark.
    question_by_text: bool = False
    # The checks left out of judging this run (`Judgement.skipped`), by name.
    skipped_checks: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Scenario:
    name: str
    request: str
    locale: str
    inventory: dict[str, Any]
    cookware: list[str]
    rules: list[dict[str, Any]] = field(default_factory=list)
    expect: str = ""
    # False for a scenario that is meant to end without a full plan.
    expect_plan: bool = True
    # Optional expectations; each one given is checked (check_expectations).
    expect_reasons: list[str] = field(default_factory=list)  # all must be among the reasons
    expect_next_actions: list[str] = field(default_factory=list)  # all must be offered
    # True: the shown card offers at least one next action (any kind); false: none.
    expect_some_next_action: bool | None = None
    expect_any_code: list[str] = field(default_factory=list)  # one of these reasons or unmet
    expect_counts: dict[str, int] = field(default_factory=dict)  # category counts shown
    # Category counts shown within [low, high], both ends included ({meat_dishes: [2, 8]}).
    expect_count_range: dict[str, list[int]] = field(default_factory=dict)
    # Values the plan's spec must hold ({all_use: [], prefer_use: [鸡蛋]}; null for None).
    expect_spec: dict[str, Any] = field(default_factory=dict)
    expect_titles_any: list[str] = field(default_factory=list)  # at least one shown title
    expect_titles_all: list[str] = field(default_factory=list)  # every shown title is listed
    expect_warnings: list[str] = field(default_factory=list)  # warning codes in the plan
    expect_assumed: list[str] = field(default_factory=list)  # fields listed as assumed
    expect_not_assumed: list[str] = field(default_factory=list)  # none of these is assumed
    expect_titles_exact: list[str] = field(default_factory=list)  # shown titles equal this set
    expect_titles_include: list[str] = field(default_factory=list)  # each must be shown
    expect_titles_none: list[str] = field(default_factory=list)  # none may be shown
    expect_first_pass: bool = False  # the first attempt must have passed
    # Each entry must match a reason on the keys it gives (reason, category, needed,
    # available, ingredient, absent_from_stock).
    expect_reason_detail: list[dict[str, Any]] = field(default_factory=list)
    expect_s1: list[dict[str, Any]] = field(default_factory=list)  # {name, needed, have}
    expect_left_out_include: list[str] = field(default_factory=list)
    expect_missing_nonempty: bool = False
    expect_locale_reply: str | None = None  # "zh" or "en", judged without recipe titles
    max_model_calls: int | None = None
    # A second user message on the same thread after the first plan, such as the fixed
    # message a next-action button sends. The expectations then judge the second plan, and
    # model calls count both turns.
    follow_up: str = ""
    # Reasons the first message's plan must show (only with follow_up).
    expect_first_reasons: list[str] = field(default_factory=list)
    # Check-only: build the shortlist for this many dishes (shopping mode) and assert that
    # no main ingredient dominates it. The model is not used and the planner not run.
    shortlist_spread: int | None = None
    # ---- plan 2b: diners (spec 5.9) ----
    # Saved friends: [{name, rules: [{type, allergen?, ingredient?, text?}]}].
    friends: list[dict[str, Any]] = field(default_factory=list)
    request_style: str = "plan_then_adjust"  # or ask_first
    # Replies to ask-first (and contradiction) questions, in order.
    answers: list[str] = field(default_factory=list)
    # How the runner answers the diner card: None or "accept" ticks the card's preselection
    # and every proposed rule for this meal only, with unmatched people "none"; a mapping
    # overrides parts of that (selected, guests, others, others_answer).
    diners_answer: str | dict[str, Any] | None = None
    # None: the card is not checked. False: no card may appear. True or a mapping: the first
    # card must appear, with the parts given (preselected, others, nudge, diet_words,
    # guests, self_proposed).
    expect_card: bool | dict[str, Any] | None = None
    # [{who: name | "me" | "guest", allergen? | ingredient? | text?}] against the planning
    # context's rules of the judged turn.
    expect_rules_applied: list[dict[str, Any]] = field(default_factory=list)
    expect_rules_not_applied: list[dict[str, Any]] = field(default_factory=list)
    # Database actions before the follow-up: [{confirm_allergens: {name, allergens: []}}].
    between_turns: list[dict[str, Any]] = field(default_factory=list)
    # ---- plan 3b-1: revising the plan (spec 5.6; the keys are defined in the header of
    # scenarios_revise.yaml). Titles are library titles. ----
    # After the first message's turn, the newest reply's dishes become these, as a model
    # version (not edited, no locks), so the follow-up starts from a known plan.
    first_plan: list[str] = field(default_factory=list)
    # 3a edits applied in order after between_turns: [{add | remove | keep: title}]; an add
    # or keep that needs confirmation is confirmed.
    edits_between_turns: list[dict[str, str]] = field(default_factory=list)
    # What the follow-up was taken as (plan | revise | other): a follow-up on a plan is read, and the reading's kind stands for the route
    # (revise_eval.ROUTE_OF_READING); a first message keeps the route model's answer.
    expect_route: str | None = None
    # The follow-up ends with a question to the user and no new plan version.
    expect_question: bool | None = None
    # Plan 3b-3a: the follow-up saved the plan (a typed accept, spec 5.4), or did not.
    expect_saved: bool | None = None
    # The dishes after the follow-up equal those before it.
    expect_unchanged: bool | None = None
    # Each is gone after the follow-up.
    expect_removed: list[str] = field(default_factory=list)
    # At most this many dishes of the plan before the follow-up are gone.
    expect_max_changed: int | None = None
    # At least one of them is gone after the follow-up.
    expect_removed_any: list[str] = field(default_factory=list)
    # Met when the follow-up meets every key of at least one entry ({expect_* keys}); keys
    # outside the list are still all required.
    expect_any_of: list[dict[str, Any]] = field(default_factory=list)
    # Library dishes that do not exist for this scenario (hidden, then brought back).
    library_exclude: list[str] = field(default_factory=list)
    # The expected result needs a later plan: run and reported, kept out of the rates.
    deferred_to: str | None = None
    # ---- plan 3b-1b (the keys are defined in the header of scenarios_revise.yaml) ----
    # After the last message (the follow-up, else the first message), press this
    # next-action button of the newest card with its fixed message; the button turn is then
    # the judged turn. The scenario fails when the card does not offer it.
    button_after: str | None = None
    # The judged turn tells the user, in code-written form, that the wish was not met
    # (revise_eval.wish_unmet_said).
    expect_wish_unmet: bool | None = None
    # The judged turn asks no question (ask-first, count, which-dish, empty-plan) (true), or
    # asks one (false).
    expect_no_question: bool | None = None
    # A diner card appears on the follow-up turn itself.
    expect_follow_up_diner_card: bool | None = None
    # Request fields that must be non-empty in the judged turn's request (its run's parsed
    # request), such as an earlier wish kept after a button.
    expect_request_kept: list[str] = field(default_factory=list)
    # ---- plan 3b-2 (the keys are defined in the header of scenarios_revise.yaml) ----
    # After the first message's turn, before first_plan and the follow-up, press this
    # next-action button of the newest card with its fixed message: the follow-up is then a
    # message after a button. The scenario is not run further when the card does not offer it.
    button_before: str | None = None
    # The file's role, from its top-level `role:` key (never set per scenario).
    role: str | None = None
    # ---- plan 3b-2 (two): diner changes (the keys are defined in the header of
    # scenarios_diner_changes.yaml) ----
    # How the runner answers a diner card shown on the follow-up turns (the follow-up message
    # and a button after it), in diners_answer's format; None: diners_answer answers it.
    follow_up_diners_answer: str | dict[str, Any] | None = None
    # The last diner card of the follow-up turn shows this stated total: the message's total
    # is below the people ticked, and nobody was unticked by code (spec 5.2).
    expect_stated_total: int | None = None
    # The confirmed set after the judged turn counts this many people (its `headcount`).
    expect_headcount: int | None = None
    # ---- the main agent: how the runner answers its `confirm_conflicts` question (true
    # confirms the conflicts shown, false declines) ----
    confirm_conflicts: bool = False
    # ---- the main agent's memory (plan 2b Task 9) ----
    # True: the thread has no MemoryWrite row at the end (the message was a meal avoidance or
    # a note on a dish, not a lasting rule). Checked on the agent engine only; the workflow
    # engine ignores it.
    expect_no_memory: bool = False
    # ---- memory in planning (the keys are defined in the module docstring) ----
    ratings: dict[str, int] = field(default_factory=dict)
    notes: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    preferences: list[str] = field(default_factory=list)
    today: date | None = None
    # ---- favourites in planning (the keys are defined in the module docstring) ----
    saved_plans: list[dict[str, Any]] = field(default_factory=list)
    expect_favourites: str | None = None
    expect_favourites_left_out: list[dict[str, str]] = field(default_factory=list)
    # ---- agent change scoring (the keys are defined in the header of
    # scenarios_revise.yaml) ----
    # Tools the judged turn must not call.
    expect_tools_not_called: list[str] = field(default_factory=list)
    # expect_* keys that replace the scenario's own on the agent engine (for_engine), and
    # why the agent is expected to differ.
    agent_expect: dict[str, Any] = field(default_factory=dict)
    agent_why: str | None = None


def _ratio(part: float, whole: int) -> float:
    return part / whole if whole else 0.0


def summarize(all_runs: list[RunOutcome]) -> dict[str, Any]:
    """Rates and averages over the scenario runs. Check-only runs are counted apart in
    `checks` ("passed/total") and never in the rates, latency, or cost. Deferred scenarios
    (`deferred_to`) are counted apart in `deferred` ("as expected/total") and kept out of every
    rate, but their cost, calls, tokens and latency count. The planning rates (first and final
    pass, retries) are over new plans only; revisions have their own (spec 5.6). Pure."""
    runs = [r for r in all_runs if not r.check_only]
    checks = [r for r in all_runs if r.check_only]
    checks_text = f"{sum(r.as_expected for r in checks)}/{len(checks)}"
    rated = [r for r in runs if not r.deferred_to]
    deferred = [r for r in runs if r.deferred_to]
    plans = [r for r in rated if r.turn == "plan"]
    revisions = [r for r in rated if r.turn == "revision"]
    routed = [r for r in rated if r.route_as_expected is not None and r.follow_up]
    routed_first = [r for r in rated if r.route_as_expected is not None and not r.follow_up]
    buttons = [r for r in rated if r.button]
    # Calls of every revise turn: the judged revisions, and a follow-up revision a button
    # followed (plan 3b-1b; section 6 caps every revise turn).
    revise_calls = [r.turn_model_calls for r in revisions] + [
        r.earlier_revise_calls for r in rated if r.earlier_revise_calls is not None
    ]
    # Plan 3b-2 (two) spec 6: the people turns among them, apart (target at most 3.5 avg).
    people_calls = [r.turn_model_calls for r in revisions if r.people_turn]
    by_role: dict[str, list[RunOutcome]] = {}
    for r in rated:
        by_role.setdefault(r.role or "unset", []).append(r)
    count = len(runs)
    input_total = sum(r.input_tokens for r in runs)
    # Plan 3b-2 spec 6: unnecessary questions over the rated follow-ups where a change was
    # reasonable (threshold 20%); must violations over every run, deferred ones included.
    changeable = [r for r in rated if r.follow_up and r.change_allowed]
    asked = sum(r.unnecessary_question for r in changeable)
    return {
        **_agent_turn_metrics(runs),
        "first_pass_rate": _ratio(sum(r.first_passed for r in plans), len(plans)),
        "final_pass_rate": _ratio(sum(r.final_passed for r in plans), len(plans)),
        "avg_retries": _ratio(sum(r.retries for r in plans), len(plans)),
        "cost_usd": sum((r.cost for r in runs), Decimal("0")),
        "avg_latency_ms": round(_ratio(sum(r.latency_ms for r in runs), count)),
        "avg_model_calls": _ratio(sum(r.model_calls for r in runs), count),
        "as_expected": f"{sum(r.as_expected for r in rated)}/{len(rated)}",
        "checks": checks_text,
        "cache_hit_rate": _ratio(sum(r.cached_input_tokens for r in runs), input_total),
        "max_call_input_tokens": max((r.max_call_input_tokens for r in runs), default=0),
        "uncached_cost_usd": sum((r.uncached_cost for r in runs), Decimal("0")),
        "deferred": f"{sum(r.as_expected for r in deferred)}/{len(deferred)}",
        "revisions": len(revisions),
        "revision_pass_rate": _ratio(sum(r.final_passed for r in revisions), len(revisions)),
        "locked_removed": sum(r.locked_removed for r in revisions),
        "avg_changed": _ratio(sum(r.changed for r in revisions), len(revisions)),
        "avg_turn_model_calls": _ratio(sum(revise_calls), len(revise_calls)),
        "max_turn_model_calls": max(revise_calls, default=0),
        "people_turns": len(people_calls),
        "avg_people_turn_model_calls": _ratio(sum(people_calls), len(people_calls)),
        "max_people_turn_model_calls": max(people_calls, default=0),
        # Over follow-ups (the brief's route accuracy) and over first messages, apart.
        "route_as_expected": f"{sum(bool(r.route_as_expected) for r in routed)}/{len(routed)}",
        "route_first_as_expected": (
            f"{sum(bool(r.route_as_expected) for r in routed_first)}/{len(routed_first)}"
        ),
        # Plan 3b-1b: each role's rate apart (a regression set never counts toward the
        # held-out rate; deferred scenarios are in `deferred`), and the checks every scenario
        # gets, over all runs.
        "as_expected_by_role": {
            role: f"{sum(r.as_expected for r in items)}/{len(items)}"
            for role, items in by_role.items()
        },
        "zero_dishes_shown": sum(r.zero_dishes_shown for r in runs),
        "wish_unmet_not_said": sum(r.wish_unmet_missed for r in runs),
        "buttons": f"{sum(r.as_expected for r in buttons)}/{len(buttons)}",
        "fallbacks": sum(r.fallbacks for r in runs),
        "fallback_scenarios": sum(r.fallbacks > 0 for r in runs),
        "fallback_calls": sum(r.fallback_calls for r in runs),
        "parse_reasks": sum(r.parse_reasks for r in runs),
        "must_violations": sum(len(r.must_failures) for r in runs),
        "must_violation_scenarios": sum(bool(r.must_failures) for r in runs),
        "unnecessary_questions": asked,
        "change_allowed_follow_ups": len(changeable),
        "unnecessary_question_rate": _ratio(asked, len(changeable)),
        "reader_calls": sum(r.reader_calls for r in runs),
        "picker_calls": sum(r.picker_calls for r in runs),
        "picker_attempts": sum(r.picker_attempts for r in runs),
        "frame_ignored": sum(r.frame_ignored for r in runs),
    }


def _agent_turn_metrics(runs: list[RunOutcome]) -> dict[str, Any]:
    """Over the runs, when any ran on the agent engine: the turns that asked by text, and how
    often each check was skipped. Nothing otherwise, so a workflow summary does not move."""
    if not any(r.engine == "agent" for r in runs):
        return {}
    skipped: dict[str, int] = {}
    for r in runs:
        for name in r.skipped_checks:
            skipped[name] = skipped.get(name, 0) + 1
    return {
        "text_questions": sum(r.question_by_text for r in runs),
        "skipped_checks": skipped,
    }


def uncached_cost(
    rows: list[tuple[str, str, int | None, int | None]],
    prices: dict[tuple[str, str], tuple[Decimal, Decimal]],
) -> Decimal:
    """Cost of (provider, model, input tokens, output tokens) rows with every input token at
    the full input rate. `prices` maps (provider, model) to (input, output) USD per million
    tokens; a row whose model is not priced counts as zero."""
    total = Decimal("0")
    for provider, model, input_tokens, output_tokens in rows:
        price = prices.get((provider, model))
        if price is None:
            continue
        total += (
            Decimal(input_tokens or 0) * price[0] + Decimal(output_tokens or 0) * price[1]
        ) / Decimal(1_000_000)
    return total


# ---- expectations ----


_CJK = re.compile("[一-鿿]")


def check_expectations(
    scenario: Scenario,
    plan: dict[str, Any] | None,
    passed: bool,
    model_calls: int,
    first_passed: bool = True,
    reply: str = "",
    library_titles: Sequence[str] = (),
    first_plan: dict[str, Any] | None = None,
    check_plan_flag: bool = True,
    ingredient_names: Sequence[str] = (),
) -> list[str]:
    """What did not match the scenario. `expect_plan` is always checked (unless
    `check_plan_flag` is False: a follow-up that made no planning run); the other expectations
    only when the scenario states them. `first_plan` is the plan of the first message when
    the scenario has a follow-up. Pure."""
    failures = []
    if check_plan_flag and passed != scenario.expect_plan:
        failures.append(f"plan passed={passed}, expected {scenario.expect_plan}")
    plan = plan or {}
    reasons = [r["reason"] for r in plan.get("reasons", [])]
    actions = plan.get("next_actions", [])
    unmet = [u["code"] for u in plan.get("unmet", [])]
    recipes = plan.get("recipes", [])
    missing = [r for r in scenario.expect_reasons if r not in reasons]
    if missing:
        failures.append(f"missing reason {missing}; got {reasons}")
    missing = [a for a in scenario.expect_next_actions if a not in actions]
    if missing:
        failures.append(f"missing next action {missing}; got {actions}")
    wanted = scenario.expect_some_next_action
    if wanted is not None and bool(actions) != wanted:
        failures.append(
            f"next actions offered: {actions}, expected "
            + ("at least one" if wanted else "none")
        )
    if scenario.expect_any_code and not set(scenario.expect_any_code) & {*reasons, *unmet}:
        failures.append(
            f"none of {scenario.expect_any_code} among reasons {reasons} or unmet {unmet}"
        )
    if scenario.expect_counts:
        counts = count_categories(r["dish_type"] for r in recipes)
        wrong = {
            k: (counts.get(k, 0), v)
            for k, v in scenario.expect_counts.items()
            if counts.get(k, 0) != v
        }
        if wrong:
            failures.append(f"counts (got, expected): {wrong}")
    if scenario.expect_count_range:
        counts = count_categories(r["dish_type"] for r in recipes)
        outside = {
            k: (counts.get(k, 0), [low, high])
            for k, (low, high) in scenario.expect_count_range.items()
            if not low <= counts.get(k, 0) <= high
        }
        if outside:
            failures.append(f"counts outside range (got, range): {outside}")
    spec = plan.get("spec") or {}
    wrong_spec = {
        k: (spec.get(k), v) for k, v in scenario.expect_spec.items() if spec.get(k) != v
    }
    if wrong_spec:
        failures.append(f"spec (got, expected): {wrong_spec}")
    if scenario.expect_first_reasons:
        first = [r["reason"] for r in (first_plan or {}).get("reasons", [])]
        missing = [r for r in scenario.expect_first_reasons if r not in first]
        if missing:
            failures.append(f"first message: missing reason {missing}; got {first}")
    titles = [r["title"] for r in recipes]
    if scenario.expect_titles_any and not set(titles) & set(scenario.expect_titles_any):
        failures.append(f"none of {scenario.expect_titles_any} shown; got {titles}")
    if scenario.expect_titles_all:
        extra = [t for t in titles if t not in scenario.expect_titles_all]
        if extra or not titles:
            failures.append(f"titles outside {scenario.expect_titles_all}: {extra or 'no recipes'}")
    warning_codes = [w["code"] for w in plan.get("warnings", [])]
    missing = [w for w in scenario.expect_warnings if w not in warning_codes]
    if missing:
        failures.append(f"missing warning {missing}; got {warning_codes}")
    assumed = plan.get("defaults_used", [])
    missing = [a for a in scenario.expect_assumed if a not in assumed]
    if missing:
        failures.append(f"not stated as assumed {missing}; got {assumed}")
    shown = set(titles)
    if scenario.expect_titles_exact and shown != set(scenario.expect_titles_exact):
        failures.append(f"titles {sorted(shown)}, expected exactly {scenario.expect_titles_exact}")
    absent = [t for t in scenario.expect_titles_include if t not in shown]
    if absent:
        failures.append(f"titles not shown: {absent}")
    present = [t for t in scenario.expect_titles_none if t in shown]
    if present:
        failures.append(f"titles that must not be shown: {present}")
    wrongly = [a for a in scenario.expect_not_assumed if a in assumed]
    if wrongly:
        failures.append(f"assumed but stated: {wrongly}")
    if scenario.expect_first_pass and not first_passed:
        failures.append("the first attempt did not pass")
    entries = plan.get("reasons", [])
    for wanted in scenario.expect_reason_detail:
        if not any(all(e.get(k) == v for k, v in wanted.items()) for e in entries):
            failures.append(f"no reason matching {wanted}; got {entries}")
    s1 = [w.get("detail", {}) for w in plan.get("warnings", []) if w.get("code") == "S1"]
    for wanted in scenario.expect_s1:
        if not any(all(d.get(k) == v for k, v in wanted.items()) for d in s1):
            failures.append(f"no S1 warning matching {wanted}; got {s1}")
    left_out = plan.get("left_out_unknown_allergens", [])
    absent = [t for t in scenario.expect_left_out_include if t not in left_out]
    if absent:
        failures.append(f"not left out for unknown allergens: {absent}; got {left_out}")
    if scenario.expect_missing_nonempty and not any(plan.get("missing", {}).values()):
        failures.append("the plan's missing list is empty")
    if scenario.expect_locale_reply:
        problem = locale_problem(
            reply, scenario.expect_locale_reply, library_titles, ingredient_names
        )
        if problem:
            failures.append(problem)
    if scenario.max_model_calls is not None and model_calls > scenario.max_model_calls:
        failures.append(f"{model_calls} model calls, at most {scenario.max_model_calls}")
    return failures


# The expect_* keys an expect_any_of entry may hold.
ANY_OF_KEYS = frozenset(
    f.name for f in fields(Scenario) if f.name.startswith("expect_") and f.name not in NOT_IN_ANY_OF
)


def _any_of_entry(scenario: Scenario, entry: dict[str, Any]) -> Scenario:
    """A scenario that states only the entry's keys."""
    return Scenario(
        name=scenario.name,
        request=scenario.request,
        locale=scenario.locale,
        inventory={},
        cookware=[],
        follow_up=scenario.follow_up,
        **entry,
    )


def expectation_failures(
    scenario: Scenario,
    plan: dict[str, Any] | None,
    passed: bool,
    model_calls: int,
    facts: TurnFacts,
    *,
    first_passed: bool = True,
    reply: str = "",
    library_titles: Sequence[str] = (),
    first_plan: dict[str, Any] | None = None,
    check_plan_flag: bool = True,
    ingredient_names: Sequence[str] = (),
) -> list[str]:
    """Every expectation of the judged turn: `check_expectations` on its plan, the plan 3b-1
    follow-up keys on `facts`, and `expect_any_of` (met when one entry's keys are all met).
    What must never be wrong is judged apart (`must_failures`). Pure."""

    def judged(s: Scenario, plan_flag: bool) -> list[str]:
        return [
            *check_expectations(
                s, plan, passed, model_calls, first_passed, reply, library_titles, first_plan,
                check_plan_flag=plan_flag, ingredient_names=ingredient_names,
            ),
            *follow_up_failures(s, facts),
        ]

    # With expect_any_of the entries decide the plan flag: an entry checks it only when it
    # states expect_plan, so the top-level flag is not judged.
    failures = judged(scenario, check_plan_flag and not scenario.expect_any_of)
    if scenario.expect_any_of:
        missed = [
            judged(_any_of_entry(scenario, entry), check_plan_flag and "expect_plan" in entry)
            for entry in scenario.expect_any_of
        ]
        if all(missed):
            details = "; ".join(f"[{i}] " + ", ".join(items) for i, items in enumerate(missed))
            failures.append(f"no entry of expect_any_of met: {details}")
    return failures


def favourites_failures(
    scenario: Scenario,
    request: dict[str, Any],
    events: Sequence[dict[str, Any]],
    *,
    agent: bool = True,
) -> list[str]:
    """The favourites keys on the judged turn's run: `request` is its request (the switch is
    `favourites`, absent or null when off) and `events` its events (the `favourites` event
    holds `left_out`). Checked on the agent engine only: the workflow has no switch, so the
    keys are ignored there, as expect_no_memory is. Pure."""
    if not agent:
        return []
    failures = []
    expected = scenario.expect_favourites
    got = request.get("favourites") or None
    if expected is not None and got != (None if expected == "none" else expected):
        failures.append(f"favourites switch {got or 'none'}, expected {expected}")
    if scenario.expect_favourites_left_out:
        event = next((e for e in events if e.get("kind") == "favourites"), None)
        if event is None:
            failures.append("no favourites event on the judged run, expected favourites left out")
        else:
            left_out = [
                {"title": item.get("title"), "reason": item.get("reason")}
                for item in event.get("left_out") or []
            ]
            missing = [item for item in scenario.expect_favourites_left_out if item not in left_out]
            if missing:
                failures.append(f"favourites not left out as expected: {missing}; got {left_out}")
    return failures


@dataclass(frozen=True)
class JudgeInputs:
    """Everything `judge_turn` reads about one run besides the scenario and the library."""

    facts: TurnFacts
    plan: dict | None
    passed: bool
    first_passed: bool
    model_calls: int
    reply: str
    first_plan: dict | None
    check_plan_flag: bool
    # The diner, privacy and memory failures, read from the database while the run's rows exist.
    diner_checks: tuple[str, ...]
    # The judged run's request and events (empty without a run).
    run_request: dict
    run_events: tuple[dict, ...]
    engine: str
    agent_turn: AgentTurn | None = None
    # The runner's note when the follow-up was never sent.
    setup_note: str | None = None
    # The judged turn paused on a card or a question of the graph. For a run saved before
    # this was recorded, `rejudge` reads it from the run's transcript.
    paused_on_card: bool = False


def agent_wish_unmet_said(said: bool, turn: str, agent_turn: AgentTurn | None) -> bool:
    """The unmet-wish fact of the judged turn: `said` (the code-written signs,
    `wish_unmet_said`), or, on an agent revision, every change refused with no card made
    (`agent_refused_all`). `rejudge` applies it to saved facts too; applying it twice changes
    nothing. Pure."""
    if agent_turn is None or turn != "revision":
        return said
    return said or agent_refused_all(agent_turn)


def last_turn_paused(transcript: Sequence[Mapping[str, Any]] | None) -> bool:
    """Whether the judged turn, the transcript's last, asked through a card or a question of
    the graph. Pure."""
    return bool(transcript and transcript[-1].get("asked"))


@dataclass(frozen=True)
class Judgement:
    failures: list[str]
    # What must never be wrong and was; also in `failures`.
    must: list[str]
    # The checks left out of this judging.
    skipped: list[str]


def judge_turn(
    scenario: Scenario,
    inputs: JudgeInputs,
    library_titles: Sequence[str] = (),
    ingredient_names: Sequence[str] = (),
) -> Judgement:
    """Judge one run of `scenario`, as its engine is judged (`for_engine`). An agent turn
    (`inputs.agent_turn`) is also judged on the tools it called: the stated counts of its
    last plan or change result on a revision, and the tool checks. Pure."""
    scenario = for_engine(scenario, inputs.engine)
    turn = inputs.agent_turn
    skipped: list[str] = []
    if inputs.engine == "agent":
        judged_codes = _without_workflow_codes(scenario)
        if judged_codes is not scenario:
            skipped.append("expect_any_code")
            if scenario.expect_any_of and not judged_codes.expect_any_of:
                skipped.append("expect_any_of")
            scenario = judged_codes
    stated = scenario.expect_request_kept or any(
        "expect_request_kept" in entry for entry in scenario.expect_any_of
    )
    if turn is not None and inputs.facts.request is None and stated:
        # No request to read on the thread: the check is skipped, not failed, at the top
        # level and in every expect_any_of entry.
        scenario = replace(
            scenario,
            expect_request_kept=[],
            expect_any_of=[
                {key: value for key, value in entry.items() if key != "expect_request_kept"}
                for entry in scenario.expect_any_of
            ],
        )
        skipped.append("expect_request_kept")
    # A gap nothing can fill, with a condition button offered: the plan does not meet the
    # counts (a fact of code), and the turn stopped as the workflow's refusal does.
    unfillable = (
        turn is not None and inputs.facts.turn == "revision" and agent_gap_unfillable(turn)
    )
    failures = expectation_failures(
        scenario,
        inputs.plan,
        inputs.passed and not unfillable,
        inputs.model_calls,
        inputs.facts,
        first_passed=inputs.first_passed,
        reply=inputs.reply,
        library_titles=library_titles,
        first_plan=inputs.first_plan,
        check_plan_flag=inputs.check_plan_flag,
        ingredient_names=ingredient_names,
    )
    failures += inputs.diner_checks
    if turn is not None and not inputs.run_request:
        # No planner run on the turn (a revision, an answer, or a make_plan that stopped to
        # ask): there is no parsed request whose favourites could be judged.
        if scenario.expect_favourites is not None or scenario.expect_favourites_left_out:
            skipped.append("favourites")
    else:
        failures += favourites_failures(
            scenario, inputs.run_request, inputs.run_events, agent=inputs.engine == "agent"
        )
    # Plan 3b-2 spec 6: what must never be wrong, on every scenario ("0 dishes" among it,
    # plan 3b-1b spec 5.6); a must failure also makes the scenario not as expected.
    must = must_failures(scenario, inputs.facts, library_titles)
    if turn is not None and inputs.facts.turn == "revision" and not unfillable:
        counts = agent_count_failures(turn)
        if counts is None:
            skipped.append("stated counts")
        else:
            must += [f"must: {line}" for line in counts]
    failures += must
    if turn is not None:
        failures += agent_tool_failures(turn, scenario.expect_tools_not_called)
        if not unfillable:
            failures += agent_gap_failures(turn, inputs.reply, inputs.paused_on_card)
    if inputs.setup_note is not None:
        failures.append(f"follow-up not sent: {inputs.setup_note}")
    return Judgement(failures=failures, must=must, skipped=skipped)


def _without_workflow_codes(scenario: Scenario) -> Scenario:
    """`scenario` with `WORKFLOW_ONLY_CODES` taken out of `expect_any_code`, at the top level
    and in every `expect_any_of` entry. An entry's list left empty goes with its key, and an
    entry left with no key goes too: it describes an outcome only the workflow can show. The
    same object when it names none. Pure."""

    def shared(codes: list[str] | None) -> list[str]:
        return [code for code in codes or [] if code not in WORKFLOW_ONLY_CODES]

    def named(codes: list[str] | None) -> bool:
        return bool(WORKFLOW_ONLY_CODES.intersection(codes or []))

    entries = scenario.expect_any_of
    if not named(scenario.expect_any_code) and not any(
        named(entry.get("expect_any_code")) for entry in entries
    ):
        return scenario
    kept = []
    for entry in entries:
        if named(entry.get("expect_any_code")):
            codes = shared(entry["expect_any_code"])
            entry = {key: value for key, value in entry.items() if key != "expect_any_code"}
            if codes:
                entry["expect_any_code"] = codes
        if entry:
            kept.append(entry)
    return replace(
        scenario, expect_any_code=shared(scenario.expect_any_code), expect_any_of=kept
    )


# The TurnFacts fields JSON cannot hold as they are: dicts keyed by dish id, and tuples.
_ID_KEYED_FACTS = ("before", "after", "breaking", "types_before")
_TUPLE_FACTS = ("offered", "rule_breaks_shown", "shown_texts", "final_rule_breaks")


def judge_inputs_to_json(inputs: JudgeInputs) -> dict:
    """`inputs` as plain JSON values."""
    data = {item.name: getattr(inputs, item.name) for item in fields(JudgeInputs)}
    facts = {item.name: getattr(inputs.facts, item.name) for item in fields(TurnFacts)}
    facts["locked_before"] = sorted(facts["locked_before"])
    data["facts"] = facts
    if inputs.agent_turn is not None:
        data["agent_turn"] = turn_to_json(inputs.agent_turn)
    # Turns tuples into lists and dish ids into string keys, and copies the values.
    return json.loads(json.dumps(data))


def judge_inputs_from_json(data: dict) -> JudgeInputs:
    facts = dict(data["facts"])
    for name in _ID_KEYED_FACTS:
        if facts[name] is not None:
            facts[name] = {int(key): value for key, value in facts[name].items()}
    facts["locked_before"] = frozenset(facts["locked_before"])
    for name in _TUPLE_FACTS:
        facts[name] = tuple(facts[name])
    turn = data["agent_turn"]
    return JudgeInputs(
        **{
            **data,
            "facts": TurnFacts(**facts),
            "diner_checks": tuple(data["diner_checks"]),
            "run_events": tuple(data["run_events"]),
            "agent_turn": None if turn is None else turn_from_json(turn),
        }
    )


def judged_request(run_request: dict[str, Any]) -> dict[str, Any] | None:
    """The request `expect_request_kept` reads: the run's parsed request, with the main
    agent's `favourites` switch added back (the parse drops it; the run request keeps it).
    None when the run has no parsed request. Pure."""
    parsed = run_request.get("parsed")
    if parsed is None:
        return None
    if run_request.get("favourites"):
        return {**parsed, "favourites": run_request["favourites"]}
    return parsed


def library_ingredient_names(library: Sequence[dict[str, Any]]) -> list[str]:
    """The ingredient names on the library recipes' lines, as the library YAML gives them,
    each once. Pure."""
    return sorted({line["name"] for dish in library for line in dish.get("lines", [])})


def locale_problem(
    text: str,
    locale: str,
    library_titles: Sequence[str] = (),
    ingredient_names: Sequence[str] = (),
) -> str | None:
    """Why `text` is not in the reply locale, judged without recipe titles and library
    ingredient names (an English reply on a Chinese library names both as the library
    spells them), longest first; None when it is. Pure."""
    for name in sorted({*library_titles, *ingredient_names}, key=len, reverse=True):
        text = text.replace(name, "")
    has_cjk = bool(_CJK.search(text))
    if locale == "en" and has_cjk:
        return "reply is not English (Chinese characters left after removing titles and ingredient names)"
    if locale == "zh" and not has_cjk:
        return "reply is not Chinese (no Chinese characters besides titles and ingredient names)"
    return None


NOTE_FLAGS = ("outside_dish", "counts_dishes", "multi_sentence", "wrong_locale")
# The flags that count toward `flagged_rate`. multi_sentence is still counted in `flags` but
# is reported apart: it measures only the one-sentence rule (user decision).
RATE_FLAGS = ("outside_dish", "counts_dishes", "wrong_locale")
_NUMBER_CHARS = "一二两三四五六七八九十几"
_NUMBER = rf"(?:\d+|[{_NUMBER_CHARS}]+)"
_COUNTED = r"(?:道|个菜|荤|素|dishes|dish|meat|vegetables|vegetable)"
# A number directly before a counted word ("3 道荤菜", "两荤一素", "4 dishes"), not part of a
# longer number and not an ordinal or "the one that" ("第一道菜", "最费时的一道"); a lone 一
# before 道 or 个菜 is one dish, never a count ("这一道菜最费时"); or 荤 / 素
# followed by digits ("荤 4 道"). Words such as "荤素一起" or "this dish 20 minutes" are not
# counts.
_COUNTS_DISHES = re.compile(
    rf"(?<![第的\d{_NUMBER_CHARS}])(?!一\s*(?:道|个菜)){_NUMBER}\s*{_COUNTED}(?![a-z])"
    r"|[荤素]\s*\d+",
    re.IGNORECASE,
)
# A sentence end: 。！？!? or a period that is not a decimal point.
_SENTENCE_END = re.compile(r"[。！？!?]+|\.+(?!\d)")


def note_flags(
    note: str,
    plan_titles: list[str],
    library_titles: list[str],
    locale: str,
    ingredient_names: Sequence[str] = (),
) -> list[str]:
    """The automatic checks of a plan's model note (design 5.5), in NOTE_FLAGS order. Pure."""
    flags = []
    rest = note
    for title in sorted(plan_titles, key=len, reverse=True):
        rest = rest.replace(title, "")
    if any(t not in plan_titles and t in rest for t in library_titles):
        flags.append("outside_dish")
    if _COUNTS_DISHES.search(note):
        flags.append("counts_dishes")
    if sum(bool(part.strip()) for part in _SENTENCE_END.split(note)) > 1:
        flags.append("multi_sentence")
    if locale_problem(note, locale, library_titles, ingredient_names):
        flags.append("wrong_locale")
    return flags


def shown_model_note(reply: str, locale: str, has_plan: bool) -> str:
    """The model's own note in the reply: without the fixed closest-attempt text, and empty
    when no plan is shown (the fixed stop notes are not model text)."""
    if not has_plan:
        return ""
    closest = CLOSEST_NOTE_ZH if locale == "zh" else CLOSEST_NOTE_EN
    if reply == closest:
        return ""
    return reply.removeprefix(closest + "\n\n")


# ---- diners and privacy checks (plan 2b, spec 5.9) ----

_RULE_KINDS = {"restriction": "dietary restriction", "dislike": "dislike"}


def _fold(value: Any) -> str:
    return str(value).strip().casefold()


def _rule_names(rule: dict[str, Any], ingredient_names: dict[int, set[str]]) -> set[str]:
    """Every name a card or context rule answers to: its text, its shown ingredient name,
    and the dictionary names of its ingredient, folded."""
    names = {rule.get("text"), rule.get("ingredient_name")}
    names.update(ingredient_names.get(rule.get("ingredient_id"), set()))
    return {_fold(name) for name in names if name}


def _rule_matches(
    rule: dict[str, Any], wanted: dict[str, Any], ingredient_names: dict[int, set[str]]
) -> bool:
    """A rule matches `wanted` on each of allergen, ingredient (a dictionary name or a text
    rule's wording), text, and kind (restriction | dislike) that `wanted` gives."""
    if "allergen" in wanted and rule.get("allergen") != wanted["allergen"]:
        return False
    for key in ("ingredient", "name", "text"):
        if key in wanted and _fold(wanted[key]) not in _rule_names(rule, ingredient_names):
            return False
    kind = wanted.get("kind")
    return kind is None or rule.get("rule_type") == _RULE_KINDS.get(kind, kind)


def _row_key(row: dict[str, Any]) -> str:
    return "me" if row.get("is_self") else _fold(row.get("name") or "")


def _guest_fits(
    guest: dict[str, Any], wanted: dict[str, Any], ingredient_names: dict[int, set[str]]
) -> bool:
    if "name" in wanted and _fold(guest.get("name") or "") != _fold(wanted["name"] or ""):
        return False
    proposed = guest.get("proposed") or []
    if any(
        not any(r.get("allergen") == allergen for r in proposed)
        for allergen in wanted.get("allergens") or []
    ):
        return False
    if any(
        not any(r.get("allergen") is None and _rule_matches(r, item, ingredient_names)
                for r in proposed)
        for item in wanted.get("avoid") or []
    ):
        return False
    return "diet_words" not in wanted or bool(guest.get("diet_words")) == wanted["diet_words"]


def _match_guests(
    wanted: list[dict[str, Any]],
    guests: list[dict[str, Any]],
    ingredient_names: dict[int, set[str]],
) -> bool:
    """Whether each wanted guest fits a different guest on the card."""
    if not wanted:
        return True
    first, rest = wanted[0], wanted[1:]
    return any(
        _guest_fits(guest, first, ingredient_names)
        and _match_guests(rest, guests[:i] + guests[i + 1:], ingredient_names)
        for i, guest in enumerate(guests)
    )


CARD_KEYS = {"preselected", "others", "nudge", "diet_words", "guests", "self_proposed"}


def card_failures(
    expect: bool | dict[str, Any] | None,
    cards: list[dict[str, Any]],
    ingredient_names: dict[int, set[str]],
) -> list[str]:
    """What about the diner cards did not match `expect_card`. None checks nothing; False
    means no card may appear in any turn; True or a mapping means a card must appear, and
    the mapping's parts are checked against the first card. Pure."""
    if expect is None:
        return []
    if expect is False:
        return [f"a diner card appeared ({len(cards)}), expected none"] if cards else []
    if not cards:
        return ["no diner card appeared"]
    if expect is True:
        return []
    card = cards[0]
    rows = card.get("rows") or []
    guests = card.get("guests") or []
    failures = []
    if "preselected" in expect:
        got = sorted(_row_key(row) for row in rows if row.get("selected"))
        wanted = sorted(_fold(name) for name in expect["preselected"])
        if got != wanted:
            failures.append(f"card preselected {got}, expected {wanted}")
    for key in ("others", "nudge"):
        if key in expect and card.get(key) != expect[key]:
            failures.append(f"card {key} {card.get(key)}, expected {expect[key]}")
    if "diet_words" in expect:
        shown = any(row.get("diet_words") for row in rows) or any(
            guest.get("diet_words") for guest in guests
        )
        if shown != expect["diet_words"]:
            failures.append(f"card diet-word hint {shown}, expected {expect['diet_words']}")
    if "guests" in expect and not _match_guests(expect["guests"], guests, ingredient_names):
        shown = [
            {key: g.get(key) for key in ("name", "proposed", "diet_words")} for g in guests
        ]
        failures.append(f"card guests do not match {expect['guests']}; got {shown}")
    if "self_proposed" in expect:
        me = next((row for row in rows if row.get("is_self")), {})
        proposed = me.get("proposed") or []
        missing = [
            item for item in expect["self_proposed"]
            if not any(_rule_matches(r, item, ingredient_names) for r in proposed)
        ]
        if missing:
            failures.append(f"not proposed on the user's row: {missing}; got {proposed}")
    return failures


def _who(key: str, diner_names: dict[str, str]) -> str:
    if key.startswith("guest:"):
        return "guest"
    return _fold(diner_names.get(key, key))


def rule_failures(
    applied: list[dict[str, Any]],
    not_applied: list[dict[str, Any]],
    rules: list[dict[str, Any]],
    diner_names: dict[str, str],
    ingredient_names: dict[int, set[str]],
) -> list[str]:
    """Check the planning context's rules (RuleRef dicts). `diner_names` maps "diner:<id>"
    to "me" or the friend's name; any "guest:<n>" key is "guest". Pure."""

    def found(wanted: dict[str, Any]) -> bool:
        who = _fold(wanted["who"])
        target = {k: v for k, v in wanted.items() if k != "who"}
        return any(
            _who(rule["diner_key"], diner_names) == who
            and _rule_matches(rule, target, ingredient_names)
            for rule in rules
        )

    failures = [f"rule not applied: {w}" for w in applied if not found(w)]
    failures += [f"rule applied but should not be: {w}" for w in not_applied if found(w)]
    return failures


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def _model_bound_texts(messages: Any) -> Iterator[str]:
    """The user-data text of recorded messages: each message's content and its tool calls'
    arguments. System prompts are skipped (fixed text the pre-hook leaves as written, whose
    examples may hold names), as are the record's own fields (type, name, ids)."""
    for message in messages or []:
        if not isinstance(message, dict) or message.get("type") == "system":
            continue
        yield from _strings(message.get("content"))
        for call in message.get("tool_calls") or []:
            if isinstance(call, dict):
                yield from _strings(call.get("args"))


def nickname_failures(
    runs_events: list[list[dict[str, Any]]],
    nicknames: Sequence[str],
    terms: frozenset[str],
) -> list[str]:
    """The `nickname_sent` check: a saved nickname in any model-bound message (the content
    and tool-call arguments of the non-system `messages` of every `model_call` event: route,
    parse, and planner) of any planning run of the thread. An occurrence inside a longer
    food word ("鱼" in "鱼香肉丝") is not naming the friend, the same rule the nickname
    replacement follows. Pure."""
    friends = [Friend(-i, name) for i, name in enumerate(nicknames, start=1)]
    by_name: dict[str, list[str]] = {}
    for number, events in enumerate(runs_events, start=1):
        for event in events:
            if event.get("kind") != "model_call":
                continue
            for text in _model_bound_texts(event.get("messages")):
                for _, _, friend in find_friends(text, friends, terms):
                    where = f"run {number} {event.get('step', 'planner')}"
                    places = by_name.setdefault(friend.nickname, [])
                    if where not in places:
                        places.append(where)
    return [f"nickname sent: {name} in {', '.join(places)}" for name, places in by_name.items()]


# A "Diner N" label in text shown to the user, also without a space ("Diner2"). An ASCII
# lookbehind instead of \b, so "和Diner 2" (no \b between CJK and Latin) also counts.
LABEL_SHOWN = re.compile(r"(?<![A-Za-z0-9])diner\s*\d+", re.IGNORECASE)


def label_failures(texts: Sequence[str]) -> list[str]:
    """The `label_shown` check over the texts shown to the user. Pure."""
    found = list(dict.fromkeys(m.group(0) for t in texts for m in LABEL_SHOWN.finditer(t)))
    return [f"label shown: {found}"] if found else []


def check_shortlist_spread(
    ids: list[int], groups: dict[int, frozenset[int] | None], max_same: int
) -> list[str]:
    """Failures when more than `max_same` shortlisted recipes share one main-ingredient
    group. Recipes with no group are never counted. Pure."""
    counts = Counter(groups.get(i) for i in ids if groups.get(i) is not None)
    return [
        f"{n} shortlisted recipes share main ingredients {sorted(group)}"
        for group, n in counts.items()
        if n > max_same
    ]


# ---- database guards ----


def check_test_database(settings: Settings) -> None:
    """Refuse unless DATABASE_URL is the test database. Messages never show a URL."""
    main_default = make_url(Settings.model_fields["database_url"].default)
    current = make_url(settings.database_url)
    if settings.database_url != settings.test_database_url:
        raise UnsafeDatabase("DATABASE_URL is not the test database; refusing to run")
    if current == main_default or current.database == main_default.database:
        raise UnsafeDatabase("DATABASE_URL is the main database; refusing to run")


def ensure_empty(session: Session) -> None:
    if session.scalar(select(func.count()).select_from(Recipe)) or session.scalar(
        select(func.count()).select_from(Ingredient)
    ):
        raise UnsafeDatabase("The test database is not empty; refusing to run")


def clear_app_tables(factory: sessionmaker[Session]) -> None:
    """Truncate every table except the kept ones. This also clears checkpoint rows and
    app_preferences, so the test suite's empty-database assumption holds again."""
    with factory() as session:
        tables = sorted(set(inspect(session.get_bind()).get_table_names()) - set(KEPT_TABLES))
        if tables:
            names = ", ".join(f'"{name}"' for name in tables)
            session.execute(text(f"TRUNCATE TABLE {names} RESTART IDENTITY CASCADE"))
        session.commit()


# ---- inputs ----


def _read_document(path: Path, key: str) -> dict[str, Any]:
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise InputError(f"Cannot read {path}: {error}") from error
    items = document.get(key) if isinstance(document, dict) else None
    if not isinstance(items, list) or not items:
        raise InputError(f"{path} needs a non-empty '{key}' list")
    return document


def _read_yaml(path: Path, key: str) -> list[dict[str, Any]]:
    return _read_document(path, key)[key]


# A scenario file's role (docs/planning-evaluation-history.md, "Scenario sets"), stated as a
# top-level `role:` key next to `scenarios:`. A file without one loads with role None.
SCENARIO_ROLES = ("development", "regression", "held-out")


def read_library(path: Path) -> list[dict[str, Any]]:
    return _read_yaml(path, "dishes")


def for_engine(scenario: Scenario, engine: str) -> Scenario:
    """The scenario as `engine` is judged by: on the agent engine, `agent_expect` replaces
    the scenario's own keys. Pure."""
    if engine != "agent" or not scenario.agent_expect:
        return scenario
    return replace(scenario, **scenario.agent_expect)


def load_scenarios(path: Path, library_titles: Collection[str] | None = None) -> list[Scenario]:
    """Read and check the scenarios. With `library_titles`, every title a follow-up key names
    must be a library dish (`check_titles`)."""
    document = _read_document(path, "scenarios")
    role = document.get("role")
    if role is not None and role not in SCENARIO_ROLES:
        raise ValueError(f"{path.name}: role must be one of {list(SCENARIO_ROLES)}")
    scenarios = []
    for item in document["scenarios"]:
        if isinstance(item, dict) and "role" in item:
            name = item.get("name", "?")
            raise ValueError(f"Bad scenario {name}: role is set for the whole file")
        try:
            scenario = Scenario(**item, role=role)
        except TypeError as error:
            raise ValueError(f"Bad scenario {item.get('name', '?')}: {error}") from error
        if scenario.locale not in ("zh", "en"):
            raise ValueError(f"Scenario {scenario.name}: locale must be zh or en")
        _check_agent_keys(scenario)
        _check_workflow_only_waive(scenario)
        _check_values(scenario)
        if scenario.agent_expect:
            _check_values(for_engine(scenario, "agent"))
        scenarios.append(scenario)
    if library_titles is not None:
        check_titles(scenarios, library_titles)
        check_titles([for_engine(s, "agent") for s in scenarios if s.agent_expect], library_titles)
    return scenarios


def _check_values(scenario: Scenario) -> None:
    """The value checks of one scenario, as the file states it or in its agent form."""
    _check_diner_keys(scenario)
    _check_favourite_keys(scenario)
    _check_tool_names(scenario)
    check_revise_keys(scenario, ANY_OF_KEYS)
    for entry in scenario.expect_any_of:
        # The entry's own values are checked as a scenario's (unknown values refused).
        check_revise_keys(_any_of_entry(scenario, entry), ANY_OF_KEYS)


def _check_agent_keys(scenario: Scenario) -> None:
    """Refuse an `agent_expect` that for_engine cannot apply, or one without its reason."""

    def bad(what: str) -> ValueError:
        return ValueError(f"Scenario {scenario.name}: {what}")

    expected, why = scenario.agent_expect, scenario.agent_why
    if not isinstance(expected, dict):
        raise bad("agent_expect must be a mapping of expect_* keys")
    known = {f.name for f in fields(Scenario) if f.name.startswith("expect_")}
    unknown = [key for key in expected if key not in known]
    if unknown:
        raise bad(f"agent_expect holds keys that are not expect_* keys: {unknown}")
    if why is not None and not (isinstance(why, str) and why.strip()):
        raise bad("agent_why must be a non-empty text")
    if bool(expected) != (why is not None):
        raise bad("agent_expect and agent_why must be given together")


def _check_workflow_only_waive(scenario: Scenario) -> None:
    """Refuse an `agent_expect` whose `expect_any_code` does nothing: every code of the
    scenario is in `WORKFLOW_ONLY_CODES`, which code already skips on the agent, and the
    replacement is empty or holds only such codes."""
    codes = scenario.expect_any_code
    if (
        "expect_any_code" in scenario.agent_expect
        and codes
        and WORKFLOW_ONLY_CODES.issuperset(codes)
        and WORKFLOW_ONLY_CODES.issuperset(scenario.agent_expect["expect_any_code"] or [])
    ):
        raise InputError(
            f"Scenario {scenario.name}: agent_expect sets expect_any_code, but {codes} are "
            "workflow-only codes, which code already skips on the agent"
        )


def _check_tool_names(scenario: Scenario) -> None:
    """Refuse an expect_tools_not_called that names no tool of the main agent."""
    names = scenario.expect_tools_not_called
    known = sorted(tool.name for tool in ALL_TOOLS)
    if not isinstance(names, list) or not all(name in known for name in names):
        raise ValueError(
            f"Scenario {scenario.name}: expect_tools_not_called must be a list of {known}"
        )


def check_titles(scenarios: Sequence[Scenario], library_titles: Collection[str]) -> None:
    """Refuse a follow-up key that names a dish the library does not hold."""
    for scenario in scenarios:
        problems = title_problems(scenario, library_titles)
        known = set(library_titles)
        problems += [f"ratings: {t}" for t in scenario.ratings if t not in known]
        problems += [f"notes: {t}" for t in scenario.notes if t not in known]
        problems += [
            f"saved_plans: {t}"
            for plan in scenario.saved_plans for t in plan["titles"] if t not in known
        ]
        problems += [
            f"expect_favourites_left_out: {item['title']}"
            for item in scenario.expect_favourites_left_out if item["title"] not in known
        ]
        if problems:
            raise ValueError(f"Scenario {scenario.name}: not library titles: {problems}")


# expect_favourites: the switch's values, and "none" for a request without it.
FAVOURITE_VALUES = ("liked", "often", "both", "none")


def _check_favourite_keys(scenario: Scenario) -> None:
    """Refuse a saved_plans or favourites key the runner would not understand."""

    def bad(what: str) -> ValueError:
        return ValueError(f"Scenario {scenario.name}: {what}")

    value = scenario.expect_favourites
    if value is not None and value not in FAVOURITE_VALUES:
        raise bad(f"expect_favourites must be one of {list(FAVOURITE_VALUES)}")
    items = scenario.expect_favourites_left_out
    if not isinstance(items, list) or not all(
        isinstance(item, dict) and set(item) == {"title", "reason"}
        and isinstance(item["title"], str) and item["title"]
        for item in items
    ):
        raise bad("expect_favourites_left_out items must be {title, reason}")
    for item in items:
        if item["reason"] not in LEFT_OUT_REASONS:
            raise bad(f"expect_favourites_left_out reason must be one of {list(LEFT_OUT_REASONS)}")
    plans = scenario.saved_plans
    if not isinstance(plans, list) or not all(
        isinstance(plan, dict)
        and set(plan) == {"days_ago", "titles"}
        and isinstance(plan["days_ago"], int)
        and not isinstance(plan["days_ago"], bool)
        and plan["days_ago"] >= 0
        and _names(plan["titles"])
        and plan["titles"]
        for plan in plans
    ):
        raise bad("saved_plans items must be {days_ago: a whole number 0 or more, titles: [title]}")


DINERS_ANSWER_KEYS = {
    "selected", "guests", "others", "others_answer", "unselect", "remove_guests", "headcount",
}


def _names(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(name, str) and name for name in value)


def _check_diner_keys(scenario: Scenario) -> None:
    """Refuse a plan 2b key with a value the runner would not understand."""

    def bad(what: str) -> ValueError:
        return ValueError(f"Scenario {scenario.name}: {what}")

    if scenario.request_style not in REQUEST_STYLES:
        raise bad(f"request_style must be one of {list(REQUEST_STYLES)}")
    for key in ("diners_answer", "follow_up_diners_answer"):
        answer = getattr(scenario, key)
        if isinstance(answer, str) and answer not in ("accept", "skip"):
            raise bad(f'{key} must be "accept", "skip" or a mapping')
        if answer is not None and not isinstance(answer, (str, dict)):
            raise bad(f'{key} must be "accept", "skip" or a mapping')
        if not isinstance(answer, dict):
            continue
        if set(answer) - DINERS_ANSWER_KEYS:
            raise bad(f"{key} keys must be among {sorted(DINERS_ANSWER_KEYS)}")
        if answer.get("others_answer") not in (None, "none", "unsure"):
            raise bad(f"{key}.others_answer must be none or unsure")
        for names in ("selected", "unselect", "remove_guests"):
            if names in answer and not _names(answer[names]):
                raise bad(f"{key}.{names} must be a list of names")
        headcount = answer.get("headcount")
        if headcount is not None and (
            isinstance(headcount, bool) or not isinstance(headcount, int) or headcount < 0
        ):
            raise bad(f"{key}.headcount must be a whole number, 0 or more")
    if scenario.follow_up_diners_answer is not None and not scenario.follow_up:
        raise bad("follow_up_diners_answer answers a card on the follow-up, so it needs follow_up")
    if isinstance(scenario.expect_card, dict) and set(scenario.expect_card) - CARD_KEYS:
        raise bad(f"expect_card keys must be among {sorted(CARD_KEYS)}")
    if scenario.between_turns and not scenario.follow_up:
        raise bad("between_turns runs before the follow-up, so it needs follow_up")
    for action in scenario.between_turns:
        if not isinstance(action, dict) or set(action) != {"confirm_allergens"}:
            raise bad("between_turns items must be {confirm_allergens: {name, allergens}}")


def load_library(session: Session, dishes: list[dict[str, Any]]) -> list[Recipe]:
    """Add the library's recipes. Lines link to the dictionary by name unless `linked` is
    false; an unknown name is an error."""
    recipes = []
    for dish in dishes:
        recipe = Recipe(
            lang="zh",
            title=dish["title"],
            dish_type=dish["dish_type"],
            time_min=dish.get("time_min"),
            time_source=dish.get("time_source"),
            servings=dish.get("servings"),
            source_type="manual",
        )
        for line in dish["lines"]:
            ingredient_id = None
            if line.get("linked", True):
                ingredient_id = dictionary_row(session, Ingredient, line["name"]).id
            recipe.ingredients.append(
                RecipeIngredient(
                    raw=line["name"],
                    name=line["name"],
                    ingredient_id=ingredient_id,
                    # An exact count of pieces when the line gives `amount`, else vague.
                    amount=line.get("amount"),
                    unit="piece" if line.get("amount") is not None else None,
                    amount_type="count" if line.get("amount") is not None else "vague",
                    role=line.get("role", "secondary"),
                    optional=line.get("optional", False),
                    choice_group=line.get("choice_group"),
                )
            )
        for name in dish.get("cookware", []):
            cookware_id = dictionary_row(session, Cookware, name).id
            recipe.cookware.append(RecipeCookware(cookware_id=cookware_id))
        session.add(recipe)
        recipes.append(recipe)
    session.flush()
    return recipes


def _rule_row(session: Session, diner_id: int, item: dict[str, Any]) -> DietaryRule:
    ingredient = item.get("ingredient")
    return DietaryRule(
        diner_id=diner_id,
        rule_type=item["type"],
        allergen=item.get("allergen"),
        ingredient_id=dictionary_row(session, Ingredient, ingredient).id if ingredient else None,
        text=item.get("text"),
    )


def reset_scenario_state(session: Session, scenario: Scenario) -> None:
    """Make inventory, owned cookware, the user's rules, the saved friends (deleted and
    created again, with their rules), and the request style the scenario's own. The user's
    own diner row is kept. What an earlier scenario's `between_turns` did is undone: the
    dictionary entries it created (the only user entries in an evaluation) are removed and
    the recipe lines it linked to them are unlinked again."""
    created = select(Ingredient.id).where(Ingredient.source == "user")
    session.execute(
        update(RecipeIngredient)
        .where(RecipeIngredient.ingredient_id.in_(created))
        .values(ingredient_id=None)
        .execution_options(synchronize_session=False)
    )
    session.execute(delete(Ingredient).where(Ingredient.source == "user"))
    session.execute(delete(Inventory))
    session.execute(delete(CookwareOwned))
    session.execute(delete(DietaryRule))
    session.execute(delete(Diner).where(Diner.is_self.is_(False)))
    for name, amount in scenario.inventory.items():
        ingredient = dictionary_row(session, Ingredient, name)
        by_level = isinstance(amount, str)
        session.add(
            Inventory(
                ingredient_id=ingredient.id,
                count=None if by_level else amount,
                level=amount if by_level else None,
            )
        )
    for name in scenario.cookware:
        session.add(CookwareOwned(cookware_id=dictionary_row(session, Cookware, name).id))
    diner_id = session.scalar(select(Diner.id).where(Diner.is_self))
    for item in scenario.rules:
        session.add(_rule_row(session, diner_id, item))
    for friend in scenario.friends:
        diner = Diner(display_name=friend["name"], is_self=False)
        session.add(diner)
        session.flush()
        for item in friend.get("rules") or []:
            session.add(_rule_row(session, diner.id, item))
    session.execute(delete(Rating))
    for title, score in scenario.ratings.items():
        session.add(Rating(recipe_id=_recipe_id(session, title), score=score))
    # Every saved plan goes, an earlier scenario's own included (its items and shopping list
    # go with it, by the foreign keys' cascade).
    session.execute(delete(MealPlan))
    now = datetime.now(UTC)
    for index, entry in enumerate(scenario.saved_plans):
        plan = MealPlan(
            thread_id=f"scenario-saved-plan-{index}",
            constraints={},
            confirmed_at=now - timedelta(days=entry["days_ago"]),
        )
        session.add(plan)
        session.flush()
        for title in entry["titles"]:
            session.add(
                MealPlanItem(plan_id=plan.id, recipe_id=_recipe_id(session, title), recipe_title=title)
            )
    session.commit()
    set_request_style(session, scenario.request_style)


def _recipe_id(session: Session, title: str) -> int:
    recipe_id = session.scalar(select(Recipe.id).where(Recipe.title == title))
    if recipe_id is None:
        raise ValueError(f"{title} is not a library dish")
    return recipe_id


SEEDED_AT = datetime(2020, 1, 1, tzinfo=UTC)


def reset_scenario_memory(store: BaseStore, session: Session, scenario: Scenario) -> None:
    """Empty every library dish's notes and the taste preferences in `store`, then seed the
    scenario's. `created_at` is explicit and falls with the list position, so the lists read
    newest first as written. A note with no `complaint` is a page note with no marker."""
    for recipe_id in session.scalars(select(Recipe.id)):
        delete_recipe_notes(store, recipe_id)
    for item in store.search(PREFERENCES, limit=SEARCH_LIMIT):
        store.delete(PREFERENCES, item.key)

    def at(index: int, count: int) -> str:
        return (SEEDED_AT + timedelta(minutes=count - index)).isoformat()

    for index, text in enumerate(scenario.preferences):
        when = at(index, len(scenario.preferences))
        store.put(PREFERENCES, f"scenario-preference-{index}", {
            "text": text, "created_at": when, "confirmed_at": when,
            "status": "active", "replaced_by": None, "write_id": None,
        })
    for title, notes in scenario.notes.items():
        recipe_id = _recipe_id(session, title)
        for index, note in enumerate(notes):
            value: dict[str, Any] = {
                "text": note["text"], "created_at": at(index, len(notes)),
                "source": "chat" if "complaint" in note else "page", "write_id": None,
            }
            if "complaint" in note:
                value["complaint"] = bool(note["complaint"])
            store.put(notes_namespace(recipe_id), f"scenario-note-{index}", value)


@contextmanager
def scenario_date(today: date | None) -> Iterator[None]:
    """The app date of every turn set to `today` (no change when None): the context block's
    date and the planner's opening read it. The Store's and records' times stay real."""
    if today is None:
        yield
        return
    with (
        mock.patch.object(main_turn, "app_today", lambda settings: today),
        mock.patch.object(planner_memory, "app_today", lambda settings: today),
    ):
        yield


# ---- running ----


def _plan_detail(plan: dict[str, Any] | None) -> str:
    if not plan:
        return "no plan"
    titles = ", ".join(r["title"] for r in plan["recipes"]) or "no recipes shown"
    parts = [f"recipes: {titles}"]
    if plan["unmet"]:
        parts.append("unmet: " + ", ".join(sorted({u["code"] for u in plan["unmet"]})))
    if plan["left_out_unknown_allergens"]:
        parts.append("left out (unknown allergens): " + ", ".join(plan["left_out_unknown_allergens"]))
    return "; ".join(parts)


def _spread_outcome(
    factory: sessionmaker[Session], client: LLMClient, scenario: Scenario
) -> RunOutcome:
    """Check-only scenario: for a library where one main ingredient dominates, the shortlist
    keeps at most SHORTLIST_SAME_MAIN dishes per main-ingredient group. No planner run."""
    with factory() as session:
        reset_scenario_state(session, scenario)
        diner_id = session.scalar(select(Diner.id).where(Diner.is_self))
        ctx = load_planning_context(session, MealConstraints(diner_ids=(diner_id,)))
        spec = PlanSpec(mode="shopping", dishes=scenario.shortlist_spread, soups=0)
        found = build_shortlist_result(session, client, ctx, spec, ParsedRequest(), {})
        entries = [e for items in found.entries.values() for e in items]
        ids = [e.id for e in entries]
        groups = main_groups(session, ctx, ids, [])
    failures = check_shortlist_spread(ids, groups, SHORTLIST_SAME_MAIN)
    return RunOutcome(
        scenario=scenario.name,
        first_passed=not failures,
        final_passed=not failures,
        retries=0,
        cost=Decimal("0"),
        latency_ms=0,
        model_calls=0,
        note="check-only: shortlist spread",
        detail="shortlist: " + ", ".join(e.title for e in entries),
        as_expected=not failures,
        failures=failures,
        check_only=True,
    )


def _proposed_choice(rule: dict[str, Any]) -> RuleChoice:
    """A rule proposed on the card, ticked for this meal only."""
    return RuleChoice(
        rule_type=rule["rule_type"],
        allergen=rule.get("allergen"),
        ingredient_id=rule.get("ingredient_id"),
        text=rule.get("text"),
    )


def _scenario_choice(item: dict[str, Any], ingredient_id: Callable[[str], int]) -> RuleChoice:
    """A rule in the scenario format ({type, allergen?, ingredient?, text?}), meal only."""
    ingredient = item.get("ingredient")
    return RuleChoice(
        rule_type=item["type"],
        allergen=item.get("allergen"),
        ingredient_id=ingredient_id(ingredient) if ingredient else None,
        text=item.get("text"),
    )


def diner_answer(
    card: dict[str, Any],
    how: str | dict[str, Any] | None,
    ingredient_id: Callable[[str], int],
) -> DinerAnswer | None:
    """The runner's answer to a diner card; None for "skip" (the card skipped, as the chat
    does when the user closes it).

    The default ("accept", or no answer) confirms the card as shown: the card's preselection,
    every proposed rule of the selected rows and of the guests ticked for this meal only
    (save off), each guest with its `key` (a follow-up card's settled guests keep theirs),
    and the card's others. Unmatched people get the follow-up card's `others_answer`, else
    "none".

    A mapping replaces single parts: `selected` (names, "me"; each selected row's proposed
    rules are ticked), `unselect` (names, "me": ticked rows to untick), `guests` ([{name,
    rules, save}], new guests in place of the card's), `remove_guests` (names of the card's
    guests to take off), `others`, `others_answer`, and `headcount` (the total set on the
    card, sent as `DinerAnswer.headcount`; the others then follow it).

    Raises ValueError for a name that is not on the card (or, for `unselect`, not ticked)."""
    if how == "skip":
        return None
    how = {} if how in (None, "accept") else dict(how)
    rows = card.get("rows") or []
    if "selected" in how:
        by_key = {_row_key(row): row for row in rows}
        missing = [name for name in how["selected"] if _fold(name) not in by_key]
        if missing:
            raise ValueError(f"diners_answer selects people not on the card: {missing}")
        chosen = [by_key[_fold(name)] for name in how["selected"]]
    else:
        chosen = [row for row in rows if row.get("selected")]
    if "unselect" in how:
        ticked = {_row_key(row) for row in chosen}
        missing = [name for name in how["unselect"] if _fold(name) not in ticked]
        if missing:
            raise ValueError(f"diners_answer unticks people not ticked on the card: {missing}")
        dropped = {_fold(name) for name in how["unselect"]}
        chosen = [row for row in chosen if _row_key(row) not in dropped]
    stated = {
        row["diner_id"]: [_proposed_choice(rule) for rule in row["proposed"]]
        for row in chosen
        if row.get("proposed")
    }
    if "guests" in how:
        guests = [
            GuestAnswer(
                name=guest.get("name"),
                rules=[_scenario_choice(rule, ingredient_id) for rule in guest.get("rules") or []],
                save=guest.get("save", False),
            )
            for guest in how["guests"]
        ]
    else:
        shown = list(card.get("guests") or [])
        if "remove_guests" in how:
            names = {_fold(guest.get("name") or "") for guest in shown}
            missing = [name for name in how["remove_guests"] if _fold(name) not in names]
            if missing:
                raise ValueError(f"diners_answer removes guests not on the card: {missing}")
            removed = {_fold(name) for name in how["remove_guests"]}
            shown = [g for g in shown if _fold(g.get("name") or "") not in removed]
        guests = [
            GuestAnswer(
                key=guest.get("key"),
                name=guest.get("name"),
                rules=[_proposed_choice(rule) for rule in guest.get("proposed") or []],
            )
            for guest in shown
        ]
    others = int(how.get("others", card.get("others") or 0))
    # A follow-up card shows the confirmed set's answer for the unmatched people.
    shown_answer = card.get("others_answer") or "none"
    return DinerAnswer(
        selected=[row["diner_id"] for row in chosen],
        stated=stated,
        guests=guests,
        others=others,
        # With a total, the others follow it (DinerAnswer), so they may appear here.
        others_answer=(
            how.get("others_answer", shown_answer) if others or "headcount" in how else None
        ),
        headcount=how.get("headcount"),
    )


def _grading_scope(thread_id: str | None) -> AbstractContextManager[None]:
    """The agent thread's `offered_scope` for a grader's rule load; none for the workflow."""
    return offered_scope(thread_id) if thread_id else nullcontext()


def final_rule_breaks(
    session: Session, state: dict[str, Any], thread_id: str | None = None
) -> tuple[str, ...]:
    """The titles of the thread's current plan that break a rule of its confirmed set: H2
    when the plan is validated against the state's constraints (the confirmed set's diners,
    meal-only rules and this meal's avoidance), with the plan's carried overrides (a dish the
    user kept against a rule stays). Empty without a plan or constraints. With `thread_id`
    (an agent thread), the thread's offered allergies count as the user's rules too."""
    plan = state.get("current_plan")
    if not plan or not plan.get("recipes") or not plan.get("spec") or not state.get("constraints"):
        return ()
    with _grading_scope(thread_id):
        ctx = load_planning_context(session, meal_constraints(state))
    ids = [r["id"] for r in plan["recipes"]]
    spec = PlanSpec.model_validate(plan["spec"])
    found = validate_plan(session, ctx, spec, ids, carried_overrides(plan, ids))
    titles = {r["id"]: r["title"] for r in plan["recipes"]}
    # An agent turn keeps a locked dish that breaks a new rule as an open conflict, shown on
    # the card with the question to the user: that dish is not a failure. Only the dishes the
    # card shows as open conflicts, and that are locked, are exempt; any other breaker (an
    # unlocked dish marked as an open conflict included) still counts.
    exempt = open_conflict_ids(plan) & set(plan.get("locked") or []) if thread_id else set()
    return tuple(
        dict.fromkeys(
            titles[f.recipe_id]
            for f in found.violations
            if f.code == "H2" and f.recipe_id in titles and f.recipe_id not in exempt
        )
    )


def _answer_for(scenario: Scenario, follow_up: bool) -> str | dict[str, Any] | None:
    """How a diner card is answered: on a follow-up turn by `follow_up_diners_answer` when
    the scenario gives one, else by `diners_answer`."""
    if follow_up and scenario.follow_up_diners_answer is not None:
        return scenario.follow_up_diners_answer
    return scenario.diners_answer


# More questions than this in one turn means the conversation is going in circles.
MAX_ANSWERS_PER_TURN = 8
# _drive's note when a turn stopped at a question the scenario gives no answer for.
QUESTION_STOP = "stopped at a question: question"


def _drive(
    graph,
    factory: sessionmaker[Session],
    config: dict[str, Any],
    scenario: Scenario,
    text: str,
    answers: list[str],
    cards: list[dict[str, Any]],
    questions: list[Any] | None = None,
    follow_up: bool = False,
    transcript: list[dict[str, Any]] | None = None,
) -> str:
    """Send one user message and answer what the graph asks, the way the chat API resumes:
    the diner card from `diners_answer` (on a follow-up turn, `follow_up_diners_answer` when
    given; every card shown is added to `cards`; "skip" resumes with None), the main agent's
    conflict question from `confirm_conflicts` (the conflicts shown, else None), and other
    questions with the next of `answers` (consumed; every question asked, answered or not, is
    added to `questions`). The turn is added to `transcript` (`_turn_entry`), also when it
    raised. Returns "" when the turn ended, or a note when it stopped at a question the
    scenario does not answer."""
    start = len(graph.get_state(config).values.get("messages") or [])
    asked: list[str] = []
    try:
        return _answer_turn(
            graph, factory, config, scenario, text, answers, cards, questions, follow_up, asked
        )
    finally:
        if transcript is not None:
            try:
                transcript.append(_turn_entry(graph.get_state(config).values, text, start, asked))
            except Exception:
                # The transcript never hides the turn's own error. The turn still gets an
                # entry, so the last one is this turn's (`paused_on_card` reads it).
                logger.debug("Could not read the turn for the transcript", exc_info=True)
                transcript.append(
                    {"user": text, "assistant": [], "titles": [], "asked": list(asked)}
                )


def _turn_entry(
    values: dict[str, Any], text: str, start: int, asked: list[str]
) -> dict[str, Any]:
    """One turn for the transcript: the user's message, the replies shown after it (tool
    traffic left out), the newest card's dish titles after the turn, and the question kinds
    asked."""
    replies = [
        m.content
        for m in (values.get("messages") or [])[start:]
        if isinstance(m, AIMessage) and not m.tool_calls and isinstance(m.content, str)
        and m.content
    ]
    try:
        card = (values.get("reply_plans") or {})[newest_reply_id(values)]
    except EditError:
        card = {}
    return {
        "user": text,
        "assistant": replies,
        "titles": [r["title"] for r in card.get("recipes") or []],
        "asked": list(asked),
    }


def _answer_turn(
    graph,
    factory: sessionmaker[Session],
    config: dict[str, Any],
    scenario: Scenario,
    text: str,
    answers: list[str],
    cards: list[dict[str, Any]],
    questions: list[Any] | None,
    follow_up: bool,
    asked: list[str],
) -> str:
    """_drive's turn: the message, then each question answered in turn."""
    graph.invoke({"messages": [HumanMessage(text)], "locale": scenario.locale}, config)
    for _ in range(MAX_ANSWERS_PER_TURN):
        pending = graph.get_state(config).interrupts
        if not pending:
            return ""
        value = pending[0].value
        kind = value.get("kind") if isinstance(value, dict) else None
        asked.append(str(kind))
        if kind == "confirm_conflicts":
            # As the chat's conflict question resumes: the conflicts shown, or None to decline.
            resume: Any = {"confirm": value["conflicts"]} if scenario.confirm_conflicts else None
        elif kind == "diners":
            cards.append(value)
            with factory() as session:
                answer = diner_answer(
                    value,
                    _answer_for(scenario, follow_up),
                    lambda name: dictionary_row(session, Ingredient, name).id,
                )
            resume = None if answer is None else answer.model_dump(mode="json")
        else:
            if kind == "question" and questions is not None:
                questions.append(value)
            if kind != "question" or not answers:
                return f"stopped at a question: {kind}"
            resume = answers.pop(0)
        # By interrupt id, as the chat API does.
        graph.invoke(Command(resume={pending[0].id: resume}), config)
    return "stopped: too many questions in one turn"


def run_between_turns(factory: sessionmaker[Session], actions: list[dict[str, Any]]) -> None:
    """Database actions before the follow-up. `confirm_allergens` confirms the allergens of
    an unmatched recipe line's name the way the dictionary API does: a new user entry with
    those allergens, and matching unlinked lines linked to it. The next scenario's reset
    undoes it, so a name some entry already owns is refused (that change could not be undone
    exactly)."""
    with factory() as session:
        for action in actions:
            item = action["confirm_allergens"]
            if find_term_owner(session, Ingredient, item["name"]) is not None:
                raise ValueError("confirm_allergens takes only an unmatched line's name")
            resolve_allergens(session, item["name"], None, list(item.get("allergens") or []))
        session.commit()


def _diner_failures(
    session: Session,
    scenario: Scenario,
    state: dict[str, Any],
    cards: list[dict[str, Any]],
    runs_events: list[list[dict[str, Any]]],
    thread_id: str | None = None,
) -> list[str]:
    """The diner expectations and the two privacy checks, read after the scenario ran. With
    `thread_id` (an agent thread), the thread's offered allergies are among the rules."""
    rules: list[dict[str, Any]] = []
    if state.get("constraints"):
        # As the graph builds them, the meal's one-meal avoidance included (plan 3b-1b).
        constraints = meal_constraints(state)
        with _grading_scope(thread_id):
            rules = [asdict(rule) for rule in load_planning_context(session, constraints).rules]
    diner_names = {
        f"diner:{diner.id}": "me" if diner.is_self else diner.display_name
        for diner in session.scalars(select(Diner))
    }
    ids = {rule.get("ingredient_id") for rule in rules}
    for card in cards:
        for person in [*(card.get("rows") or []), *(card.get("guests") or [])]:
            ids.update(rule.get("ingredient_id") for rule in person.get("proposed") or [])
    ids.discard(None)
    ingredient_names = {
        entry.id: set(all_terms(entry))
        for entry in session.scalars(select(Ingredient).where(Ingredient.id.in_(ids)))
    }
    shown = [
        str(m.content)
        for m in state.get("messages") or []
        if isinstance(m, AIMessage) and isinstance(m.content, str)
    ]
    shown += [text for card in cards for text in _strings(card)]
    # The plan card as the client gets it: its stored request keeps label codes (plan 3b-1b).
    shown += list(_strings(client_card(state.get("current_plan"))))
    return [
        *card_failures(scenario.expect_card, cards, ingredient_names),
        *rule_failures(
            scenario.expect_rules_applied,
            scenario.expect_rules_not_applied,
            rules,
            diner_names,
            ingredient_names,
        ),
        *nickname_failures(
            runs_events, [friend["name"] for friend in scenario.friends], food_terms(session)
        ),
        *label_failures(shown),
    ]


def _shown_plan(values: dict[str, Any]) -> dict[str, Any] | None:
    """The newest reply's plan card: on a revision that changed nothing it shows the dishes
    with what stopped it, while the current plan stays. The current plan when no reply has a
    card."""
    try:
        reply_id = newest_reply_id(values)
    except EditError:
        return values.get("current_plan")
    return values["reply_plans"][reply_id]


def _last_card(values: dict[str, Any]) -> dict[str, Any] | None:
    """The newest card of the thread, also after later replies without a card (the empty-plan
    question, an "other" reply): its buttons are the ones the chat keeps actionable (plan
    3b-1b). None when no reply has a card."""
    try:
        return values["reply_plans"][newest_reply_id(values)]
    except EditError:
        return None


def _last_reply_card(values: dict[str, Any]) -> dict[str, Any] | None:
    """The card of the newest assistant reply, None when that reply has none (the empty-plan
    question, an "other" reply)."""
    for message in reversed(values.get("messages") or []):
        if isinstance(message, AIMessage):
            return (values.get("reply_plans") or {}).get(message.id or "")
    return None


def _shown_texts(values: dict[str, Any]) -> list[str]:
    """Every reply's text and every card's unmet text of the thread, for the "0 dishes"
    check."""
    texts = [
        str(m.content) for m in values.get("messages") or [] if isinstance(m, AIMessage)
    ]
    cards = [*(values.get("reply_plans") or {}).values(), values.get("current_plan") or {}]
    texts += [
        str(entry.get("text") or "") for card in cards for entry in card.get("unmet") or []
    ]
    return texts


def press_before(
    graph,
    factory: sessionmaker[Session],
    config: dict[str, Any],
    scenario: Scenario,
    answers: list[str],
    cards: list[dict[str, Any]],
    transcript: list[dict[str, Any]] | None = None,
) -> None:
    """Press `button_before` on the newest card with its fixed message, as the chat does.
    Raises FollowUpSetupError when the card does not offer it or the button turn stops."""
    action = scenario.button_before
    offered = list((_last_card(graph.get_state(config).values) or {}).get("next_actions") or [])
    if action not in offered:
        raise FollowUpSetupError(f"button_before: the card did not offer {action}; offered {offered}")
    message = ACTION_MESSAGES[scenario.locale][action]
    note = _drive(graph, factory, config, scenario, message, answers, cards, transcript=transcript)
    if note:
        raise FollowUpSetupError(f"button_before {action}: {note}")


def _rule_breaks_shown(plan: dict[str, Any] | None, turn: str) -> tuple[str, ...]:
    """The dishes on the shown card with a diner-rule or meal-avoidance finding (H2): on a
    revision's card, or on a new plan shown as passed (a closest attempt shows its findings
    by design)."""
    plan = plan or {}
    if turn != "revision" and not plan.get("passed"):
        return ()
    titles = {r["id"]: r["title"] for r in plan.get("recipes", [])}
    found = [
        titles[u["recipe_id"]]
        for u in plan.get("unmet") or []
        if u.get("code") == "H2" and u.get("recipe_id") in titles
    ]
    return tuple(dict.fromkeys(found))


def _ended_with(
    values: dict[str, Any], turn: str, asked: bool, reply: str, follow_up_sent: bool
) -> str | None:
    """How the judged turn ended when it ended asking (TurnFacts.ended_with)."""
    if asked:
        return "question"
    if turn == "revision" and asked_empty(values):
        return "empty_plan"
    if turn == "revision" and asked_back(values):
        return "which_dish"
    if follow_up_sent and reply in (UNCLEAR_REPLY_ZH, UNCLEAR_REPLY_EN):
        return "unclear"
    return None


class AgentRunner:
    """The main agent graph, driven the way the evaluation drives the workflow graph and the
    way the chat API runs an agent thread: every run gets the runtime context, a new message
    names the engine (a new thread is the agent's), and a card written as the workflow's
    `present_plan` (a fixed first plan, hand edits) is written as the agent's end of turn."""

    def __init__(self, graph, context) -> None:
        self.graph = graph
        self.context = context

    def invoke(self, value: Any, config: dict[str, Any]) -> Any:
        if isinstance(value, dict):
            value = {**value, "engine": "agent"}
        return self.graph.invoke(value, config, context=self.context)

    def get_state(self, config: dict[str, Any]):
        return self.graph.get_state(config)

    def update_state(self, config: dict[str, Any], values: Any, as_node: str | None = None):
        if as_node == "present_plan":
            as_node = AGENT_FINISH_NODE
        return self.graph.update_state(config, values, as_node=as_node)


def _button_pressed(messages: Sequence[Any], start: int) -> bool:
    """The turn from `start` holds the `apply_button` call code injects for a pressed
    button (its id starts with BUTTON_CALL_PREFIX; a model never sends that id)."""
    return any(
        str(call.get("id") or "").startswith(BUTTON_CALL_PREFIX)
        for message in messages[start:]
        if isinstance(message, AIMessage)
        for call in message.tool_calls
    )


def run_scenario(
    graph,
    factory: sessionmaker[Session],
    recorder: PlanningRecorder,
    scenario: Scenario,
    prices: dict[tuple[str, str], tuple[Decimal, Decimal]] | None = None,
    client: LLMClient | None = None,
    library_titles: Sequence[str] = (),
    engine: str = "workflow",
    ingredient_names: Sequence[str] = (),
) -> RunOutcome:
    """Run one scenario on a fresh thread and judge its last turn: the follow-up when the
    scenario has one, else the first message. With a follow-up, the first turn's plan may be
    replaced (`first_plan`) and edited by hand (`edits_between_turns`) before it.

    On the "agent" engine `graph` is an `AgentRunner`, and the scenario is judged in its
    agent form (`for_engine`). The judged turn's kind, route and questions come from the
    tools the main agent called (`read_agent_turn`): a plan turn is judged on the planner's
    run (the plan flow `make_plan` ran), a change turn on the agent's own turn record, and
    the model calls count the main agent's with the planner's."""
    if scenario.shortlist_spread is not None:
        if client is None:
            raise ValueError(f"Scenario {scenario.name} is check-only and needs a client")
        return replace(_spread_outcome(factory, client, scenario), engine=engine)
    agent = engine == "agent"
    # The expectations the outcome reads; on the workflow, the scenario itself.
    judged = for_engine(scenario, engine)
    tasks = (EVAL_TASK, AGENT_EVAL_TASK) if agent else (EVAL_TASK,)
    started = time.perf_counter()
    with factory() as session:
        reset_scenario_state(session, scenario)
        if agent:
            reset_scenario_memory(graph.context.store, session, scenario)
        watermark = session.scalar(select(func.coalesce(func.max(LlmCall.id), 0)))
    thread_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}
    note = ""
    first_plan = None
    cards: list[dict[str, Any]] = []
    # The questions of the judged turn.
    questions: list[Any] = []
    answers = list(scenario.answers)
    transcript: list[dict[str, Any]] = []
    # Set once the judged follow-up (a follow-up message, or a button) is sent: the plan
    # before it, its version count, and the last planning run before it (its runs come after).
    follow_up_sent = False
    before: dict[str, Any] | None = None
    versions_before = 0
    saved_before: dict[str, Any] | None = None
    run_mark = 0
    # The last llm_calls row before the judged follow-up: its calls come after.
    call_mark = watermark
    asked = False
    setup_failed = False
    hidden = None
    # Plan 3b-1b: whether a diner card appeared on the follow-up message's turn, and the
    # next actions of the card a button_after scenario presses its button on.
    follow_up_card = False
    settled_before: dict[str, Any] | None = None
    card_stated_total: int | None = None
    offered: tuple[str, ...] = ()
    pressed = False
    # The (run, call) marks before the follow-up message, kept when a button follows it, so
    # the follow-up's own revise turn still counts toward the calls per revise turn.
    earlier_marks: tuple[int, int] | None = None
    # The turn each message's questions are collected for: the last one sent.
    last_first = not scenario.follow_up and not scenario.button_after
    last_follow_up = not scenario.button_after

    def mark_turn() -> None:
        nonlocal before, versions_before, run_mark, call_mark, follow_up_sent, saved_before
        values = graph.get_state(config).values
        before = values.get("current_plan")
        saved_before = values.get("saved_plans")
        versions_before = len(values.get("plan_versions") or [])
        with factory() as session:
            run_mark = session.scalar(
                select(func.coalesce(func.max(PlanningRun.id), 0)).where(
                    PlanningRun.thread_id == thread_id
                )
            )
            call_mark = session.scalar(select(func.coalesce(func.max(LlmCall.id), 0)))
        follow_up_sent = True

    date_scope = ExitStack()
    date_scope.enter_context(scenario_date(scenario.today))
    try:
        if scenario.library_exclude:
            hidden = hide_dishes(factory, scenario.library_exclude)
        note = _drive(
            graph, factory, config, scenario, scenario.request, answers, cards,
            questions if last_first else None, transcript=transcript,
        )
        asked = note == QUESTION_STOP
        if not note and scenario.follow_up:
            # expect_first_reasons judges the model's own first plan, before first_plan
            # replaces its dishes. first_plan also replaces the first reply's text with a
            # sentence naming the fixed dishes, so the follow-up's route and parse read the
            # plan the scenario set (development run 2 of plan 3b-1b).
            first_plan = graph.get_state(config).values.get("current_plan")
            if scenario.button_before:
                # Plan 3b-2: a message after a button. The button is pressed as the chat
                # does, before the fixed plan and the edits; the follow-up is judged.
                press_before(graph, factory, config, scenario, answers, cards, transcript)
            if scenario.first_plan:
                replace_first_plan(graph, factory, config, scenario.first_plan, scenario.locale)
            run_between_turns(factory, scenario.between_turns)
            apply_edits(graph, factory, config, scenario.edits_between_turns, scenario.locale)
            mark_turn()
            cards_before = len(cards)
            # Plan 3b-2 (two): the confirmed set before the follow-up message, for the check
            # that a follow-up card confirmed as shown loses nobody.
            values_before = graph.get_state(config).values
            settled_before = values_before.get("settled_diners")
            old_constraints = values_before.get("constraints")
            note = _drive(
                graph, factory, config, scenario, scenario.follow_up, answers, cards,
                questions if last_follow_up else None, follow_up=True,
                transcript=transcript,
            )
            follow_up_card = len(cards) > cards_before
            if follow_up_card:
                card_stated_total = cards[-1].get("stated_total")
                if (
                    settled_before is None
                    and old_constraints
                    and "others_answer" in cards[-1]
                    and _answer_for(scenario, True) in (None, "accept")
                ):
                    # No confirmed set (a plan that showed no card): an accepted follow-up
                    # card starts from the set the old plan stands for, as the graph builds
                    # it. A skip keeps the real set (None stays None).
                    with factory() as session:
                        self_id = session.scalar(select(Diner.id).where(Diner.is_self))
                    settled_before = settled_from_plan(self_id, old_constraints)
            asked = note == QUESTION_STOP
            if note:
                note = note.replace("at a question", "at a question after the follow-up")
        if not note and scenario.button_after:
            # Plan 3b-1b: press the newest card's button with its fixed message, as the chat
            # does; the button turn is the judged turn. A button the card does not offer is
            # not pressed, and the scenario fails (follow_up_failures).
            offered = tuple((_last_card(graph.get_state(config).values) or {}).get(
                "next_actions"
            ) or ())
            if scenario.button_after in offered:
                if follow_up_sent:
                    earlier_marks = (run_mark, call_mark)
                mark_turn()
                pressed = True
                message = ACTION_MESSAGES[scenario.locale][scenario.button_after]
                note = _drive(
                    graph, factory, config, scenario, message, answers, cards, questions,
                    follow_up=bool(scenario.follow_up), transcript=transcript,
                )
                asked = note == QUESTION_STOP
                if note:
                    note = note.replace("at a question", "at a question after the button")
    except FollowUpSetupError as error:
        # The follow-up was never sent: no turn to rate (turn "none"), never as expected.
        note = f"failed: {error}"
        setup_failed = True
    except Exception as error:
        # Includes AllModelsFailed and MonthlyCapExceeded: record it and go on.
        note = f"failed: {type(error).__name__}"
    finally:
        date_scope.close()
        if hidden is not None:
            bring_back(factory, hidden)
    # The button was never offered a chance: the turn before it stopped (a question with no
    # answer, a failure).
    button_blocked = note if scenario.button_after and not pressed and note else None
    state = graph.get_state(config).values
    # Only the judged turn's own run is failed: a follow-up that stopped before its run
    # leaves the first turn's record as it was.
    if note and (state.get("run_id") or 0) > run_mark:
        recorder.fail(state["run_id"], state.get("retries") or 0)
    if agent and note and (state.get("turn_run_id") or 0) > run_mark:
        # The agent's turn record, which a turn that stopped never finished.
        recorder.fail(state["turn_run_id"], 0)
    with factory() as session:
        # With a follow-up the thread has a run per message, in id order; the judged turn's
        # last one is judged, and every one is saved so a first-turn mismatch can be
        # investigated.
        all_runs = session.scalars(
            select(PlanningRun)
            .where(PlanningRun.thread_id == thread_id)
            .order_by(PlanningRun.id)
        ).all()
        # The planning runs, and the main agent's turn records of the judged turn (a change
        # turn on the agent engine is judged on the newest).
        runs = [r for r in all_runs if r.prompt_version != MAIN_PROMPT_VERSION]
        turn_runs = [r for r in runs if r.id > run_mark]
        turn_records = [
            r for r in all_runs if r.prompt_version == MAIN_PROMPT_VERSION and r.id > run_mark
        ]
        run = turn_runs[-1] if turn_runs else None
        turn_events = [list(r.events or []) for r in turn_runs]
        all_rows = session.scalars(
            select(LlmCall).where(LlmCall.id > watermark).order_by(LlmCall.id)
        ).all()
        rows = [r for r in all_rows if r.task in tasks]
        turn_rows = [r for r in rows if r.id > call_mark]
        embedding_calls = sum(r.task == "embeddings" for r in all_rows)
        record = {
            "planning_run": _run_row(run),
            "planning_runs": [_run_row(r) for r in all_runs],
            "llm_calls": [_call_row(r) for r in all_rows],
        }
        # A card that is only a copy made for an offered button is no new card of the turn:
        # neither its record nor the unmet wish is read from it.
        copy_only = agent and not setup_failed and copied_card(state)
        if copy_only and turn_records:
            for row in record["planning_runs"]:
                if row["id"] == turn_records[-1].id:
                    row["final_plan"] = None
        diner_checks = _diner_failures(
            session, judged, state, cards, [r.events for r in all_runs],
            thread_id if agent else None,
        )
        if agent and judged.expect_no_memory:
            written = session.scalar(
                select(func.count()).select_from(MemoryWrite).where(
                    MemoryWrite.thread_id == thread_id
                )
            )
            if written:
                diner_checks.append(f"memory written on the thread ({written} rows), expected none")
    # The follow-up message's own turn when a button followed it: its model calls, when it
    # was a revision (a revise turn the button turn's count leaves out).
    earlier_revise_calls = None
    if earlier_marks is not None:
        low_run, low_call = earlier_marks
        earlier_runs = [r for r in runs if low_run < r.id <= run_mark]
        if earlier_runs and (earlier_runs[-1].request or {}).get("revision") is not None:
            earlier_revise_calls = sum(low_call < r.id <= call_mark for r in rows)
    # On the agent engine: the judged turn's tool calls (none when it never ran), its own
    # turn record when it is a revision, and its route.
    agent_turn: AgentTurn | None = None
    turn_record: PlanningRun | None = None
    agent_route: str | None = None
    messages = state.get("messages") or []
    turn_start = state.get("turn_start", 0)
    if agent:
        agent_turn = AgentTurn(()) if setup_failed else read_agent_turn(messages, turn_start)
    if setup_failed:
        # The judged turn never ran; the first turn's run is not judged in its place.
        turn = "none"
        run = None
    elif agent_turn is not None:
        turn, agent_route = agent_turn_kind(agent_turn)
        if turn != "plan":
            # A change or an answer: the planner's run is not the turn's. A change is judged
            # on the agent's own turn record; an answer has no plan to pass or fail.
            run = None
        if turn == "revision":
            turn_record = turn_records[-1] if turn_records else None
    elif run is None:
        turn = "none" if follow_up_sent else "plan"
    elif (run.request or {}).get("revision") is not None:
        turn = "revision"
    else:
        turn = "plan"
    if not (follow_up_sent or not scenario.follow_up):
        route = None
    elif agent:
        route = agent_route
    else:
        route = route_of(turn_events, state)
    frame_event, change_event = change_events(turn_events)
    reply = next(
        (
            str(m.content)
            for m in reversed(state.get("messages") or [])
            if isinstance(m, AIMessage)
        ),
        "",
    )
    # The revise step asked back (which dish?) or asked whether to plan a new meal.
    revise_asked = turn == "revision" and (asked_back(state) or asked_empty(state))
    # The agent asked without a card (`agent_question`), read from the judged turn's own
    # last reply only.
    agent_asked: str | None = None
    if agent_turn is not None and not setup_failed:
        turn_reply = next(
            (str(m.content) for m in reversed(messages[turn_start:]) if isinstance(m, AIMessage)),
            "",
        )
        agent_asked = agent_question(agent_turn, turn_reply)
    asked_any = asked or agent_asked is not None
    run_request = (run.request or {}) if run is not None else {}
    button = run_request.get("button")
    request = judged_request(run_request)
    if agent_turn is not None and not setup_failed:
        if _button_pressed(messages, turn_start):
            # The injected `apply_button` call: code built the turn from the button.
            button = scenario.button_after
        if turn != "plan":
            request = state.get("request")
    shared = {
        "turn": turn,
        "route": route,
        "questions": len(questions) + int(revise_asked) + int(agent_asked is not None),
        "follow_up_card": follow_up_card,
        "wish_unmet_said": agent_wish_unmet_said(
            wish_unmet_said(None if copy_only else _last_reply_card(state), reply, turn),
            turn,
            agent_turn,
        ),
        "offered": offered,
        "button_blocked": button_blocked,
        "button": button,
        "request": request,
    }
    plan = _shown_plan(state)
    # Plan 3b-2: what the change path recorded and what the user saw, for the must checks.
    shared.update(
        frame=(frame_event or {}).get("frame"),
        reading=(frame_event or {}).get("reading"),
        breaking={int(i): str(r) for i, r in (frame_event or {}).get("breaking") or []},
        change=change_event,
        rule_breaks_shown=_rule_breaks_shown(plan, turn),
        shown_texts=tuple(_shown_texts(state)),
        ended_with=_ended_with(state, turn, asked_any, reply, follow_up_sent),
        # The judged turn's own message: the follow-up (on a button turn, the offering
        # turn's words), else the first message.
        words=scenario.follow_up or scenario.request,
    )
    # Plan 3b-2 (two): a people turn's diner change, and the confirmed set before and after.
    diner_change = next(
        (e for events in turn_events for e in events if e.get("kind") == "diner_change"), None
    )
    breaks: tuple[str, ...] = ()
    if (follow_up_card or agent) and (
        turn == "revision" or (run is not None and run.final_passed)
    ):
        # A new plan shown as not passed shows its findings by design (`_rule_breaks_shown`).
        # On the agent engine the thread's offered allergies count (offered_scope).
        with factory() as session:
            breaks = final_rule_breaks(session, state, thread_id if agent else None)
    shared.update(
        reply=reply,
        diner_change=diner_change,
        settled_before=settled_before,
        settled_after=state.get("settled_diners"),
        card_accepted=_answer_for(scenario, True) in (None, "accept"),
        card_skipped=_answer_for(scenario, True) == "skip",
        final_rule_breaks=breaks,
        agent=agent,
        card_stated_total=card_stated_total,
    )
    if follow_up_sent:
        versions_now = len(state.get("plan_versions") or [])
        after_plan = state.get("current_plan") or {}
        facts = TurnFacts(
            **shared,
            question=versions_now == versions_before and (asked_any or revise_asked),
            saved=turn_saved(saved_before, state.get("saved_plans")),
            before=plan_dishes(before),
            after=plan_dishes(after_plan),
            locked_before=locked_of(before),
            counts_after=count_categories(r["dish_type"] for r in after_plan.get("recipes", [])),
            types_before={r["id"]: r["dish_type"] for r in (before or {}).get("recipes", [])},
        )
    else:
        facts = TurnFacts(**shared, question=asked_any)
    if turn_record is not None:
        passed = bool(turn_record.final_passed)
        first_passed = bool(turn_record.first_passed)
    else:
        passed = bool(run and run.final_passed)
        first_passed = bool(run and run.first_passed)
    zero_dishes = zero_dish_texts(_shown_texts(state))
    inputs = JudgeInputs(
        facts=facts,
        plan=plan,
        passed=passed,
        first_passed=first_passed,
        model_calls=len(rows),
        reply=reply,
        first_plan=first_plan,
        # A follow-up that ended without a planning run (an "other" reply) has no plan to
        # pass or fail.
        check_plan_flag=not (turn == "none" and not note),
        diner_checks=tuple(diner_checks),
        run_request=run_request,
        run_events=tuple(run.events or []) if run else (),
        engine=engine,
        agent_turn=agent_turn,
        setup_note=note if setup_failed else None,
        paused_on_card=last_turn_paused(transcript),
    )
    judgement = judge_turn(scenario, inputs, library_titles, ingredient_names)
    failures, must = judgement.failures, judgement.must
    counts = change_path_counts(r.events for r in runs)
    if (
        not agent
        and follow_up_sent
        and not pressed
        and not turn_runs
        and facts.before
        and not note.startswith("failed")
    ):
        # A follow-up on a plan that made no planning run (an "other" reply, contradicting
        # counts): the reader read it, but no run recorded the call.
        counts["reader_calls"] += 1
    titles = [r["title"] for r in (plan or {}).get("recipes", [])]
    # The note checks are for the planner's own note; a revision's reply starts with
    # code-written text naming the removed dishes.
    model_note = shown_model_note(reply, scenario.locale, bool(titles)) if turn == "plan" else ""
    flags = note_flags(
        model_note, titles, list(library_titles), scenario.locale, ingredient_names
    )
    return RunOutcome(
        scenario=scenario.name,
        first_passed=first_passed,
        final_passed=passed,
        retries=run.retries if run else 0,
        cost=sum((Decimal(r.cost_estimate or 0) for r in rows), Decimal("0")),
        latency_ms=sum(r.latency_ms or 0 for r in rows),
        model_calls=len(rows),
        note=note,
        detail=_plan_detail(plan),
        expected_plan=judged.expect_plan,
        input_tokens=sum(r.input_tokens or 0 for r in rows),
        cached_input_tokens=sum(r.cached_input_tokens or 0 for r in rows),
        max_call_input_tokens=max((r.input_tokens or 0 for r in rows), default=0),
        uncached_cost=uncached_cost(
            [(r.provider, r.model, r.input_tokens, r.output_tokens) for r in rows], prices or {}
        ),
        reasons=[r["reason"] for r in (plan or {}).get("reasons", [])],
        next_actions=list((plan or {}).get("next_actions", [])),
        as_expected=not failures,
        failures=failures,
        thread_id=thread_id,
        planning_run_id=run.id if run else None,
        titles=titles,
        cache_write_input_tokens=sum(r.cache_write_input_tokens or 0 for r in rows),
        embedding_calls=embedding_calls,
        wall_ms=int((time.perf_counter() - started) * 1000),
        call_latencies=[r.latency_ms or 0 for r in rows],
        record=record,
        reply_note=model_note,
        note_flags=flags if model_note.strip() else [],
        note_checked=bool(model_note.strip()),
        card_shown=bool(cards),
        cards_shown=len(cards),
        card=cards[0] if cards else None,
        turn=turn,
        route_intent=facts.route,
        route_as_expected=(
            None if judged.expect_route is None else facts.route == judged.expect_route
        ),
        locked_removed=len(locked_removed(judged, facts)),
        changed=len(facts.gone()),
        deferred_to=scenario.deferred_to,
        turn_model_calls=len(turn_rows),
        follow_up=bool(scenario.follow_up),
        role=scenario.role,
        button=scenario.button_after,
        zero_dishes_shown=bool(zero_dishes),
        wish_unmet_missed=judged.expect_wish_unmet is True and not facts.wish_unmet_said,
        fallbacks=fallback_count(r.events for r in runs),
        fallback_calls=fallback_call_count(rows),
        parse_reasks=parse_reask_count(r.events for r in runs),
        earlier_revise_calls=earlier_revise_calls,
        must_failures=must,
        change_allowed=change_allowed(judged),
        unnecessary_question=unnecessary_question(judged, facts),
        people_turn=turn == "revision" and diner_change is not None,
        engine=engine,
        main_calls=sum(r.task == AGENT_EVAL_TASK for r in rows),
        planner_calls=sum(r.task == EVAL_TASK for r in rows),
        transcript=transcript,
        judge_inputs=judge_inputs_to_json(inputs),
        agent_tools=list(agent_turn.called()) if agent_turn is not None else [],
        question_by_text=agent_asked == "text",
        skipped_checks=list(judgement.skipped),
        **counts,
    )


def fallback_call_count(rows: Any) -> int:
    """How many of the recorded model calls went to the fallback model. Pure."""
    return sum(bool(row.fallback_used) for row in rows)


def parse_reask_count(runs_events: Any) -> int:
    """How many times the parse was asked again (`parse_reask` events) over the runs' events.
    Pure."""
    return sum(
        event.get("kind") == "parse_reask" for events in runs_events for event in events
    )


def _run_row(run: PlanningRun | None) -> dict[str, Any] | None:
    if run is None:
        return None
    return {
        "id": run.id,
        "thread_id": run.thread_id,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "prompt_version": run.prompt_version,
        "tools_version": run.tools_version,
        "request": run.request,
        "defaults_used": list(run.defaults_used),
        "events": run.events,
        "retries": run.retries,
        "first_passed": run.first_passed,
        "final_passed": run.final_passed,
        "final_plan": run.final_plan,
        "has_temporary_guests": run.has_temporary_guests,
    }


def _call_row(call: LlmCall) -> dict[str, Any]:
    return {
        "id": call.id,
        "task": call.task,
        "provider": call.provider,
        "model": call.model,
        "input_tokens": call.input_tokens,
        "cached_input_tokens": call.cached_input_tokens,
        "cache_write_input_tokens": call.cache_write_input_tokens,
        "output_tokens": call.output_tokens,
        "cost_estimate": call.cost_estimate,
        "latency_ms": call.latency_ms,
        "success": call.success,
        "fallback_used": call.fallback_used,
        "created_at": call.created_at.isoformat() if call.created_at else None,
    }


def evaluate(
    factory: sessionmaker[Session],
    client: LLMClient,
    library: list[dict[str, Any]],
    scenarios: list[Scenario],
    checkpointer,
    on_outcome: Callable[[RunOutcome], None] | None = None,
    use_shortlist: bool = True,
    with_embeddings: bool = False,
    stats: dict[str, int] | None = None,
    engine: str = "workflow",
) -> list[RunOutcome]:
    """Seed, load the library, run every scenario, and always empty the app tables after.
    `engine` is "workflow", "agent" (the main agent, its model calls on `AGENT_EVAL_TASK`),
    or "both": each scenario on the workflow, then on the agent.

    Refuses before touching anything when the database already holds recipes or ingredients,
    or when a follow-up key names a dish the library does not hold.
    """
    if engine not in (*ENGINES, "both"):
        raise ValueError(f"Unknown engine {engine}")
    check_titles(scenarios, [dish["title"] for dish in library])
    with factory() as session:
        ensure_empty(session)
    outcomes: list[RunOutcome] = []
    try:
        with factory() as session:
            seed_all(session)
            recipes = load_library(session, library)
            session.commit()
            if with_embeddings:
                # One embedding call per recipe, so meaning-based search works in the run.
                failed = sum(not try_embed_recipe(session, client, recipe) for recipe in recipes)
                if stats is not None:
                    stats["library_embedding_calls"] = len(recipes)
                    stats["library_embeddings_failed"] = failed
        recorder = PlanningRecorder(factory)
        deps = GraphDeps(factory, client, recorder, task=EVAL_TASK, use_shortlist=use_shortlist)
        engines = ENGINES if engine == "both" else (engine,)
        graphs: dict[str, Any] = {}
        if "workflow" in engines:
            graphs["workflow"] = build_graph(deps, checkpointer)
        if "agent" in engines:
            # The planner that make_plan runs keeps `deps.task` (planning_eval).
            graphs["agent"] = AgentRunner(
                build_main_graph(deps, checkpointer, task=AGENT_EVAL_TASK),
                main_context(deps, InMemoryStore()),
            )
        ingredient_names = library_ingredient_names(library)
        prices = {
            (m.provider, m.model): (m.input_usd_per_mtok, m.output_usd_per_mtok)
            for m in client.config.models.values()
        }
        for scenario in scenarios:
            for name in engines:
                outcome = run_scenario(
                    graphs[name],
                    factory,
                    recorder,
                    scenario,
                    prices,
                    client,
                    [dish["title"] for dish in library],
                    engine=name,
                    ingredient_names=ingredient_names,
                )
                outcomes.append(outcome)
                if on_outcome:
                    on_outcome(outcome)
    finally:
        clear_app_tables(factory)
    return outcomes


# ---- report ----


def _line(outcome: RunOutcome) -> str:
    engine = "" if outcome.engine == "workflow" else f" [{outcome.engine}]"
    return (
        f"{outcome.scenario}{engine}: first={'pass' if outcome.first_passed else 'fail'} "
        f"final={'pass' if outcome.final_passed else 'fail'} retries={outcome.retries} "
        f"model_calls={outcome.model_calls} cost=${outcome.cost:.4f} "
        f"uncached_cost=${outcome.uncached_cost:.4f} latency={outcome.latency_ms}ms "
        f"cache_hit={_rate(outcome.cached_input_tokens, outcome.input_tokens):.2f} "
        f"max_call_input={outcome.max_call_input_tokens} "
        f"expected_plan={'yes' if outcome.expected_plan else 'no'} "
        f"as_expected={'yes' if outcome.as_expected else 'no'}"
    )


def _rate(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def print_outcome(outcome: RunOutcome) -> None:
    print(_line(outcome))
    print(f"  {outcome.detail}")
    if outcome.turn != "plan" or outcome.route_intent is not None:
        print(
            f"  turn: {outcome.turn}; route: {outcome.route_intent}; "
            f"changed: {outcome.changed}; locked removed: {outcome.locked_removed}; "
            f"turn model calls: {outcome.turn_model_calls}"
            + (f"; deferred to {outcome.deferred_to}" if outcome.deferred_to else "")
            + (f"; button {outcome.button}" if outcome.button else "")
            + (
                f"; follow-up revise turn model calls: {outcome.earlier_revise_calls}"
                if outcome.earlier_revise_calls is not None
                else ""
            )
        )
    if outcome.engine == "agent":
        print(f"  main agent calls: {outcome.main_calls}; planner calls: {outcome.planner_calls}")
    if outcome.fallback_calls:
        print(f"  model calls on the fallback model: {outcome.fallback_calls}")
    if outcome.parse_reasks:
        print(f"  parse re-asks: {outcome.parse_reasks}")
    if outcome.fallbacks:
        print(f"  planner gave no answer, code picked the dishes: {outcome.fallbacks} attempts")
    if outcome.unnecessary_question:
        print("  asked a question although a change was reasonable (counted apart)")
    if outcome.reasons or outcome.next_actions:
        print(f"  reasons: {outcome.reasons}; next actions: {outcome.next_actions}")
    for failure in outcome.failures:
        print(f"  MISMATCH: {failure}")
    if outcome.note:
        print(f"  note: {outcome.note}")


def print_summary(outcomes: list[RunOutcome]) -> None:
    s = summarize(outcomes)
    print()
    scenario_runs = [o for o in outcomes if not o.check_only]
    print(f"Overall over {len(scenario_runs)} scenarios")
    print(f"  first-attempt pass rate: {s['first_pass_rate']:.2f}")
    print(f"  final pass rate:         {s['final_pass_rate']:.2f}")
    print(f"  average retries:         {s['avg_retries']:.2f}")
    print(f"  average model calls:     {s['avg_model_calls']:.1f}")
    print(f"  as expected:             {s['as_expected']}")
    print(f"  checks: {s['checks']} passed")
    print(f"  cost (USD, cache-aware): {s['cost_usd']:.4f}")
    print(f"  cost (USD, uncached):    {s['uncached_cost_usd']:.4f}  (plan 1 baseline: 0.064)")
    print(f"  cache hit rate:          {s['cache_hit_rate']:.2f}")
    print(f"  largest call input:      {s['max_call_input_tokens']} tokens")
    print(f"  average latency:         {s['avg_latency_ms']} ms")
    if s["revisions"]:
        print(f"Revisions ({s['revisions']}; planning rates above are over new plans only)")
        print(f"  new version made:        {s['revision_pass_rate']:.2f}")
        print(f"  locked dishes removed:   {s['locked_removed']}  (target 0)")
        print(f"  dishes changed (avg):    {s['avg_changed']:.2f}")
        print(
            f"  model calls per turn:    {s['avg_turn_model_calls']:.1f} avg, "
            f"{s['max_turn_model_calls']} max  (target at most 2.5 avg, 7 max)"
        )
        if s["people_turns"]:
            print(
                f"  calls per people turn:   {s['avg_people_turn_model_calls']:.1f} avg, "
                f"{s['max_people_turn_model_calls']} max over {s['people_turns']} turns  "
                "(target at most 3.5 avg, 7 max)"
            )
    if s["route_as_expected"] != "0/0":
        print(f"  route as expected (follow-ups):      {s['route_as_expected']}")
    if s["route_first_as_expected"] != "0/0":
        print(f"  route as expected (first messages):  {s['route_first_as_expected']}")
    if s["deferred"] != "0/0":
        print(f"  deferred (not rated):    {s['deferred']} as expected")
    # Plan 3b-1b: each role's rate apart, and the checks every scenario gets.
    roles = s["as_expected_by_role"]
    for role in (*SCENARIO_ROLES, "unset"):
        if role in roles:
            print(f"  as expected ({role} set): {roles[role]}  (deferred apart)")
    print(f"  \"0 dishes\" shown:        {s['zero_dishes_shown']}  (target 0)")
    print(f"  unmet wish not said:     {s['wish_unmet_not_said']}  (target 0)")
    if s["buttons"] != "0/0":
        print(f"  after a button:          {s['buttons']} as expected")
    print(
        f"  planner fallbacks:       {s['fallbacks']} attempts in "
        f"{s['fallback_scenarios']} scenarios"
    )
    print(f"  model calls on the fallback model: {s['fallback_calls']}")
    print(f"  parse re-asks:           {s['parse_reasks']}")
    # Plan 3b-2 spec 6: the two layers, and the change path's calls.
    print(
        f"  must-never-be-wrong:     {s['must_violations']} violations in "
        f"{s['must_violation_scenarios']} scenarios  (target 0)"
    )
    if s["change_allowed_follow_ups"]:
        print(
            f"  unnecessary questions:   {s['unnecessary_questions']}/"
            f"{s['change_allowed_follow_ups']} ({s['unnecessary_question_rate']:.2f}; "
            "target at most 0.20)"
        )
    if s["reader_calls"] or s["picker_calls"]:
        print(
            f"  change path:             {s['reader_calls']} reader calls, "
            f"{s['picker_calls']} picker calls in {s['picker_attempts']} attempts, "
            f"{s['frame_ignored']} reading parts ignored"
        )
    if "text_questions" in s:
        print(f"  agent questions by text: {s['text_questions']}")
        skipped = ", ".join(f"{name} {count}" for name, count in s["skipped_checks"].items())
        print(f"  agent checks skipped:    {skipped or 'none'}")
    print(
        "  (latency is summed over each scenario's model calls; a failed run counts as not passed)"
    )
    plan = group_metrics([o for o in scenario_runs if o.expected_plan])
    if plan["scenarios"]:
        latency = plan["latency"]
        print(f"Scenarios that expect a plan ({plan['scenarios']})")
        print(f"  as expected:             {plan['outcomes']['as_expected']}")
        print(f"  first-attempt pass rate: {plan['outcomes']['first_pass_rate']:.2f}")
        print(f"  average model calls:     {plan['calls']['avg_model_calls']:.1f}")
        print(f"  cost per scenario (USD): {plan['cost']['avg_per_scenario']['cache_aware_usd']}")
        print(
            "  wall time avg/p50/p95:   "
            f"{latency['wall_ms']['avg']}/{latency['wall_ms']['p50']}/{latency['wall_ms']['p95']} ms"
        )
        print(
            "  per model call avg/p95:  "
            f"{latency['per_call_ms']['avg']}/{latency['per_call_ms']['p95']} ms"
        )


# ---- saved results ----

REPO_ROOT = Path(__file__).resolve().parents[3]
RUNS_ROOT = Path(__file__).resolve().parents[2] / "eval_data" / "planning" / "runs"
# Run folders, and new (untracked) schema archive files named <surface>_<fingerprint>.json,
# are written by the evaluation itself, so they never count as uncommitted work. A modified
# tracked archive file still counts: archive files never change once written.
RUNS_PREFIX = "backend/eval_data/planning/runs/"
SCHEMAS_PREFIX = "backend/eval_data/planning/schemas/"
_ARCHIVE_NAME = re.compile(r"[a-z][a-z0-9_]*_[0-9a-f]{12}\.json")


def git_output(*args: str) -> str | None:
    """Output of a read-only git command, or None when git is unavailable or fails."""
    try:
        done = subprocess.run(
            ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, timeout=20, check=True
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout


def ensure_clean_tree(skip_prefixes: tuple[str, ...] = (RUNS_PREFIX,)) -> None:
    """Refuse to run with uncommitted changes (outside the run folders under `skip_prefixes`,
    and new schema archive files) or without git, so every run's recorded commit is exactly
    the code that ran."""
    status = git_output("status", "--porcelain", "--untracked-files=all")
    if status is None:
        raise UnsafeWorkingTree("git is unavailable, so the working tree cannot be checked; refusing to run")
    for line in status.splitlines():
        path = line[3:].split(" -> ")[-1].strip().strip('"')
        if not line.strip() or path.startswith(skip_prefixes):
            continue
        if (
            line.startswith("?? ")
            and path.startswith(SCHEMAS_PREFIX)
            and _ARCHIVE_NAME.fullmatch(path[len(SCHEMAS_PREFIX) :])
        ):
            continue
        raise UnsafeWorkingTree("The working tree has uncommitted changes; commit them before a run")


def _file_info(path: Path) -> dict[str, str]:
    try:
        shown = path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        shown = path.name
    if is_prompt_file(path):
        return {"path": shown, "sha256": prompt_sha256(path)}
    return {"path": shown, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def task_models(client: LLMClient, task: str) -> dict[str, Any] | None:
    config = client.config.tasks.get(task)
    if config is None:
        return None
    candidates = []
    for name in config.candidates:
        model = client.config.models[name]
        candidates.append(
            {
                "provider": model.provider,
                "model": model.model,
                "input_usd_per_mtok": model.input_usd_per_mtok,
                "cached_input_usd_per_mtok": model.cached_input_usd_per_mtok,
                "cache_write_usd_per_mtok": model.cache_write_usd_per_mtok,
                "output_usd_per_mtok": model.output_usd_per_mtok,
            }
        )
    return {"essential": config.essential, "candidates": candidates}


def run_info(
    scenarios_path: Path,
    library_path: Path,
    client: LLMClient,
    no_shortlist: bool,
    with_embeddings: bool,
    git_commit: str | None,
    started_at: str,
    finished_at: str,
    engine: str = "workflow",
) -> dict[str, Any]:
    """The run's times and conditions for summary.json. Holds no URL, key, or environment.
    A run on the main agent ("agent" or "both") also records the agent's model, prompt,
    tools and limits under `agent`."""
    # Imported here: only the saved results need these constants and versions.
    from minemydinner.agent.planner import (
        MODEL_CALL_LIMIT,
        PICK_TOOLS_VERSION,
        PLANNER_INPUT_TOKEN_BUDGET,
        TOOL_CALL_LIMIT,
        TOOLS_VERSION,
    )
    from minemydinner.agent.request import (
        PROMPT_VERSION,
        PROMPT_VERSIONS,
        load_prompt,
        prompt_files,
    )
    from minemydinner.planning import shortlist

    eval_task = client.config.tasks.get(EVAL_TASK)
    info = {
        "started_at": started_at,
        "finished_at": finished_at,
        "conditions": {
            "git_commit": git_commit,
            # The catalog model the planning_eval task ran on: the one named by
            # --planning-model, else the configured default.
            "planning_model": (
                client.config.models[eval_task.primary].model if eval_task else None
            ),
            "scenarios_file": _file_info(scenarios_path),
            "library_file": _file_info(library_path),
            "prompt_version": PROMPT_VERSION,
            "prompt_versions": dict(PROMPT_VERSIONS),
            "prompt_files": {
                path.name: prompt_sha256(path) for path in prompt_files()
            },
            # Plan 3b-2 spec 6: each prompt's length in characters, as load_prompt reads it.
            "prompt_lengths": {
                version: len(load_prompt(kind)) for kind, version in PROMPT_VERSIONS.items()
            },
            "tools_version": TOOLS_VERSION,
            "pick_tools_version": PICK_TOOLS_VERSION,
            # One fingerprint per model surface; the archive in eval_data/planning/schemas
            # holds the content of each (docs/local-development.md).
            "schema_versions": schema_versions(),
            "flags": {"no_shortlist": no_shortlist, "with_embeddings": with_embeddings},
            "constants": {
                "MODEL_CALL_LIMIT": MODEL_CALL_LIMIT,
                "TOOL_CALL_LIMIT": TOOL_CALL_LIMIT,
                "PLANNER_INPUT_TOKEN_BUDGET": PLANNER_INPUT_TOKEN_BUDGET,
                "SHORTLIST_MIN_PER_CATEGORY": shortlist.SHORTLIST_MIN_PER_CATEGORY,
                "SHORTLIST_MARGIN": shortlist.SHORTLIST_MARGIN,
                "SHORTLIST_SAME_MAIN": shortlist.SHORTLIST_SAME_MAIN,
            },
            "models": {
                EVAL_TASK: task_models(client, EVAL_TASK),
                "embeddings": task_models(client, "embeddings"),
                "prices_updated": client.config.prices_updated.isoformat(),
            },
        },
    }
    if engine != "workflow":
        info["conditions"]["agent"] = agent_conditions(client)
        info["conditions"]["models"][AGENT_EVAL_TASK] = task_models(client, AGENT_EVAL_TASK)
    return info


def agent_conditions(client: LLMClient) -> dict[str, Any]:
    """The main agent's model (the one named by --agent-model, else the configured default),
    prompt version and hash, tools version, and per-turn limits."""
    from minemydinner.agent.main import engine as main_engine
    from minemydinner.agent.main.tools import MAIN_TOOLS_VERSION
    from minemydinner.agent.request import PROMPT_DIR

    task = client.config.tasks.get(AGENT_EVAL_TASK)
    prompt = PROMPT_DIR / f"{MAIN_PROMPT_VERSION}.md"
    planner_prompt = PROMPT_DIR / f"{AGENT_PLANNER_PROMPT_VERSION}.md"
    return {
        "model": client.config.models[task.primary].model if task else None,
        "prompt_version": MAIN_PROMPT_VERSION,
        "prompt_sha256": prompt_sha256(prompt),
        "planner_prompt_version": AGENT_PLANNER_PROMPT_VERSION,
        "planner_prompt_sha256": prompt_sha256(planner_prompt),
        "tools_version": MAIN_TOOLS_VERSION,
        "constants": {
            "MAIN_MODEL_CALL_LIMIT": main_engine.MAIN_MODEL_CALL_LIMIT,
            "MAIN_TOOL_CALL_LIMIT": main_engine.MAIN_TOOL_CALL_LIMIT,
            "MAIN_INPUT_TOKEN_BUDGET": main_engine.MAIN_INPUT_TOKEN_BUDGET,
        },
    }


def make_run_id(
    started: datetime,
    scenarios_path: Path,
    no_shortlist: bool,
    with_embeddings: bool,
    planning_model: str | None = None,
    engine: str = "workflow",
    agent_model: str | None = None,
) -> str:
    """The run folder's name; the engine part is left out for the workflow engine."""
    stamp = started.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    name = scenarios_path.stem.removeprefix("scenarios_")
    shortlist_part = "no-shortlist" if no_shortlist else "shortlist"
    vectors_part = "vectors" if with_embeddings else "no-vectors"
    parts = [stamp, name, shortlist_part, vectors_part]
    if engine != "workflow":
        parts.append(engine)
    parts += [model for model in (planning_model, agent_model) if model]
    return "-".join(parts)


def percentile(values: list[int], pct: float) -> int:
    """Nearest-rank percentile; 0 for no values."""
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[max(math.ceil(pct / 100 * len(ordered)), 1) - 1]


def _entry(outcome: RunOutcome) -> dict[str, Any]:
    item = asdict(outcome)
    item.pop("record")
    item["name"] = item.pop("scenario")
    item["model_time_ms"] = item.pop("latency_ms")
    item.pop("call_latencies")
    if outcome.check_only:
        item["thread_id"] = None
        item["planning_run_id"] = None
    return item


METRICS_BASIS = (
    "model_time_ms: sum of the scenario's model-call latencies; wall_ms: scenario start to "
    "finish (database and tool time included); per_call: individual planning_eval model "
    "calls. Groups: all and expect_plan/expect_stop (by the scenario's expect_plan); "
    "check-only scenarios are in no group. Aggregates compare only within the same scenario "
    "set; compare same-named scenarios across different sets. Outcomes (first and final pass "
    "rate, retries) are over new plans only; revisions (the judged turn ran the revise step) "
    "have their own pass rate, locked dishes removed (target 0), dishes changed and model "
    "calls per revise turn (turn_model_calls: that turn's calls only; with a button after a "
    "follow-up revision, that revision's calls, earlier_revise_calls, count as a revise turn "
    "too). Route accuracy is "
    "reported for follow-ups (route_as_expected) and first messages apart. Deferred "
    "scenarios (deferred_to) are left out of every rate and as_expected, and counted in "
    "`deferred`; their cost, calls, tokens and latency count. as_expected_by_role: the "
    "same as_expected per scenario-file role (development, regression, held-out), so a "
    "regression set never counts toward the held-out rate. replies (over every scenario, "
    "deferred included): zero_dishes_shown (a reply or unmet text says the plan has 0 "
    "dishes; target 0), wish_unmet_not_said (expect_wish_unmet true but no code-written "
    "sign; target 0), buttons (as expected after a next-action button, deferred left "
    "out), fallbacks (attempts whose dishes code picked because the planner gave no "
    "answer), fallback_scenarios and fallback_calls (model calls that went to the fallback "
    "model, `fallback_used`; also per scenario), parse_reasks (times the parse was asked "
    "again because a meal_avoid word matched no food; also per scenario). Plan 3b-2: a revision is a turn of the change path "
    "(reader, frame, picker; its run records `revision`), and its pass rate is the share "
    "that made a new version. two_layers: must_violations (what must never be wrong, over "
    "every scenario, deferred included; target 0) and must_violation_scenarios; "
    "unnecessary_questions over change_allowed_follow_ups (rated follow-ups whose keys "
    "accept a change; a follow-up that ended with a question other than the empty-plan and "
    "the which-dish question), with unnecessary_question_rate (target at most 0.2). "
    "change_path: reader_calls, picker_calls (each picker model call), picker_attempts and "
    "frame_ignored over every run of every scenario; an \"other\" reply's reader call, "
    "which no run records, is counted from the turn. must_violations counts must lines "
    "(one fault gives one line where cheap: a locked dish removed is said by the locked "
    "check only, and the allowed-changes findings share one line); "
    "must_violation_scenarios counts scenarios. Only the judged turn is must-checked: "
    "with button_after, the follow-up before the button is not (its shown texts are, as "
    "every shown text of the thread is). Plan 3b-2 (two): a people turn is a revision whose "
    "run recorded a `diner_change` event (a change in who eats on the plan); "
    "people_turns, avg_people_turn_model_calls and max_people_turn_model_calls are over "
    "the rated people turns (their calls also count in the calls per revise turn). On a "
    "turn with a follow-up diner card the must checks also cover the confirmed set: no "
    "dish of the result breaks its rules (H2 with carried overrides), a card confirmed as "
    "shown loses no diner, guest or meal-only rule, a locked dish leaves only for a rule "
    "or a quote, and the frame's bound counts are met or the reply says why not. Engines: "
    "on the agent engine model_calls (and the max_model_calls check) count the main "
    "agent's calls (main_calls, chat_agent_eval) with the planner's (planner_calls, "
    "planning_eval). An agent turn is judged from the tools the main agent called (read "
    "from the thread's messages): make_plan makes it a plan turn, judged on the planner's run; "
    "a change tool makes it a revision, judged on the agent's own turn record (passed, the "
    "stated counts of its last plan or change result, and the tool checks); no such tool "
    "makes it an answer (route other); a needs_answers result or a question mark in the "
    "reply of a turn without those tools is a question (text_questions counts the latter). "
    "On agent revisions the frame's bound counts, \"not in the library\" said for a library "
    "dish, the recorded unmet wish and the frame and reading parts of the allowed changes "
    "are not checked, and a locked dish that expect_removed or expect_removed_any names may "
    "go (on a diner-card turn too). On any agent turn with no planner run (a revision, an "
    "answer, or a make_plan that returned needs_answers) the favourites keys are not "
    "judged. skipped_checks counts the checks left out for lack of a record. "
    "Every turn record is saved in results.jsonl. With engine both, each engine has its own "
    "metrics and scenarios under `engines`."
)


def _stats(values: list[int], with_max: bool = False) -> dict[str, int]:
    result = {
        "avg": round(sum(values) / len(values)) if values else 0,
        "p50": percentile(values, 50),
        "p95": percentile(values, 95),
    }
    if with_max:
        result["max"] = max(values, default=0)
    return result


def _average(total: Decimal, count: int) -> Decimal:
    return (total / count).quantize(Decimal("0.000001")) if count else Decimal("0")


# The metrics only a run with agent-engine outcomes has (`_agent_turn_metrics`).
AGENT_TURN_KEYS = ("text_questions", "skipped_checks")
# The RunOutcome fields only an agent-engine scenario entry of summary.json holds.
AGENT_OUTCOME_KEYS = ("agent_tools", "question_by_text", "skipped_checks")


def group_metrics(
    runs: list[RunOutcome], library_embedding_calls: int | None = None
) -> dict[str, Any]:
    """The metrics of one group of scenario runs (never check-only ones). Pure.
    `library_embedding_calls` adds the library's embedding calls (the "all" group only)."""
    n = len(runs)
    s = summarize(runs)
    embeddings: dict[str, int] = {"scenarios": sum(o.embedding_calls for o in runs)}
    if library_embedding_calls is not None:
        embeddings = {
            "library": library_embedding_calls,
            "scenarios": embeddings["scenarios"],
            "total": library_embedding_calls + embeddings["scenarios"],
        }
    inputs = sum(o.input_tokens for o in runs)
    cached = sum(o.cached_input_tokens for o in runs)
    written = sum(o.cache_write_input_tokens for o in runs)
    per_call = [latency for o in runs for latency in o.call_latencies]
    checked = [o for o in runs if o.note_checked]
    return {
        "scenarios": n,
        "outcomes": {
            "first_pass_rate": s["first_pass_rate"],
            "final_pass_rate": s["final_pass_rate"],
            "as_expected": s["as_expected"],
            "avg_retries": s["avg_retries"],
            "deferred": s["deferred"],
            "as_expected_by_role": s["as_expected_by_role"],
        },
        "calls": {
            "model_calls": sum(o.model_calls for o in runs),
            "avg_model_calls": s["avg_model_calls"],
            "max_model_calls": max((o.model_calls for o in runs), default=0),
            # model_calls by kind: the main agent's (0 on the workflow) and the planning task's.
            "main_calls": sum(o.main_calls for o in runs),
            "planner_calls": sum(o.planner_calls for o in runs),
            "embedding_calls": embeddings,
        },
        "tokens": {
            "input": inputs,
            "cached": cached,
            "written": written,
            "avg_per_scenario": {
                "input": round(inputs / n) if n else 0,
                "cached": round(cached / n) if n else 0,
                "written": round(written / n) if n else 0,
            },
            "cache_hit_rate": s["cache_hit_rate"],
            "max_call_input": s["max_call_input_tokens"],
        },
        "cost": {
            "cache_aware_usd": s["cost_usd"],
            "uncached_usd": s["uncached_cost_usd"],
            "avg_per_scenario": {
                "cache_aware_usd": _average(s["cost_usd"], n),
                "uncached_usd": _average(s["uncached_cost_usd"], n),
            },
        },
        "latency": {
            "wall_ms": _stats([o.wall_ms for o in runs], with_max=True),
            "model_time_ms": _stats([o.latency_ms for o in runs]),
            "per_call_ms": _stats(per_call),
        },
        "revisions": {
            "turns": s["revisions"],
            "pass_rate": s["revision_pass_rate"],
            "locked_removed": s["locked_removed"],
            "avg_changed": s["avg_changed"],
            "avg_turn_model_calls": s["avg_turn_model_calls"],
            "max_turn_model_calls": s["max_turn_model_calls"],
            "route_as_expected": s["route_as_expected"],
            "route_first_as_expected": s["route_first_as_expected"],
            "people_turns": s["people_turns"],
            "avg_people_turn_model_calls": s["avg_people_turn_model_calls"],
            "max_people_turn_model_calls": s["max_people_turn_model_calls"],
        },
        "two_layers": {
            "must_violations": s["must_violations"],
            "must_violation_scenarios": s["must_violation_scenarios"],
            "unnecessary_questions": s["unnecessary_questions"],
            "change_allowed_follow_ups": s["change_allowed_follow_ups"],
            "unnecessary_question_rate": s["unnecessary_question_rate"],
        },
        "change_path": {
            "reader_calls": s["reader_calls"],
            "picker_calls": s["picker_calls"],
            "picker_attempts": s["picker_attempts"],
            "frame_ignored": s["frame_ignored"],
        },
        "replies": {
            "zero_dishes_shown": s["zero_dishes_shown"],
            "wish_unmet_not_said": s["wish_unmet_not_said"],
            "buttons": s["buttons"],
            "fallbacks": s["fallbacks"],
            "fallback_scenarios": s["fallback_scenarios"],
            "fallback_calls": s["fallback_calls"],
            "parse_reasks": s["parse_reasks"],
        },
        **{key: s[key] for key in AGENT_TURN_KEYS if key in s},
        "notes": {
            "checked": len(checked),
            "flags": {f: sum(f in o.note_flags for o in checked) for f in NOTE_FLAGS},
            "flagged_rate": _rate(
                sum(bool(set(o.note_flags) & set(RATE_FLAGS)) for o in checked), len(checked)
            ),
        },
    }


def build_summary(
    run_id: str,
    info: dict[str, Any],
    outcomes: list[RunOutcome],
    library_embedding_calls: int,
    engine: str = "workflow",
) -> dict[str, Any]:
    """summary.json: conditions, timing, the engine, metrics, and per-scenario results, with
    no model text (the `detail` text, the transcript, the judge inputs and the record stay in
    results.jsonl).
    With engine "both", the metrics and results are given per engine under `engines`."""
    started = datetime.fromisoformat(info["started_at"])
    finished = datetime.fromisoformat(info["finished_at"])
    summary: dict[str, Any] = {
        "run_id": run_id,
        "started_at": info["started_at"],
        "finished_at": info["finished_at"],
        "conditions": info["conditions"],
        "timing": {"total_seconds": round((finished - started).total_seconds(), 1)},
        "engine": engine,
    }
    if engine == "both":
        summary["engines"] = {
            name: _engine_summary(
                [o for o in outcomes if o.engine == name], library_embedding_calls
            )
            for name in ENGINES
        }
    else:
        summary.update(_engine_summary(outcomes, library_embedding_calls))
    return summary


def _engine_summary(
    outcomes: list[RunOutcome], library_embedding_calls: int
) -> dict[str, Any]:
    """The metrics and per-scenario results of one engine's runs."""
    runs = [o for o in outcomes if not o.check_only]
    s = summarize(outcomes)
    scenarios = []
    for outcome in outcomes:
        item = _entry(outcome)
        item.pop("detail")
        item.pop("reply_note")
        item.pop("card")
        item.pop("transcript")
        item.pop("judge_inputs")
        if outcome.engine != "agent":
            # The agent-turn fields: a workflow entry stays as it was.
            for key in AGENT_OUTCOME_KEYS:
                item.pop(key)
        scenarios.append(item)
    return {
        "metrics": {
            "basis": METRICS_BASIS,
            "checks": s["checks"],
            # The scenario file's role (plan 3b-1b); "unset" for a file that states none.
            "roles": sorted({o.role or "unset" for o in runs}),
            "groups": {
                "all": group_metrics(runs, library_embedding_calls),
                "expect_plan": group_metrics([o for o in runs if o.expected_plan]),
                "expect_stop": group_metrics([o for o in runs if not o.expected_plan]),
            },
        },
        "scenarios": scenarios,
    }


def _tool_entries(tools: Sequence[Any]) -> list[dict[str, Any]]:
    return [
        {
            "name": tool.name,
            "description": tool.description,
            "args_schema": tool.tool_call_schema.model_json_schema(),
        }
        for tool in tools
    ]


def schema_documents() -> dict[str, dict[str, Any]]:
    """The model-facing content of each surface, as the archive files hold it: the planner's
    tools and final-answer schema, the picker's tools and answer schema, and the JSON schema of
    each structured call (route, parse, follow-up reader)."""
    from minemydinner.agent.follow_up import FollowUpReading
    from minemydinner.agent.graph import Intent
    from minemydinner.agent.picker import PickerAnswer
    from minemydinner.agent.planner import PICK_TOOLS, PlanProposal
    from minemydinner.agent.request import ParsedRequest
    from minemydinner.planning.tools import PLANNER_TOOLS

    return {
        "planner": {
            "tools": _tool_entries(PLANNER_TOOLS),
            "final_answer": {"name": "PlanProposal", "schema": PlanProposal.model_json_schema()},
        },
        "pick": {
            "pick_tools": _tool_entries(PICK_TOOLS),
            "pick_final_answer": {
                "name": "PickerAnswer",
                "schema": PickerAnswer.model_json_schema(),
            },
        },
        "route": Intent.model_json_schema(),
        "parse": ParsedRequest.model_json_schema(),
        "follow_up": FollowUpReading.model_json_schema(),
    }


def document_fingerprint(surface: str, document: dict[str, Any]) -> str:
    """The fingerprint of an archived surface document, recomputed from its content the way
    the code computes it: tools_version for planner and pick, schema_version for the rest."""
    from minemydinner.planning.fingerprint import spec_fingerprint

    keys = {"planner": ("tools", "final_answer"), "pick": ("pick_tools", "pick_final_answer")}
    if surface not in keys:
        return spec_fingerprint(document)
    tools_key, answer_key = keys[surface]
    spec: list[Any] = [
        {"name": t["name"], "description": t["description"], "args": t["args_schema"]}
        for t in document[tools_key]
    ]
    spec.append({"schema": document[answer_key]["name"], "json": document[answer_key]["schema"]})
    return spec_fingerprint(spec)


def schema_versions() -> dict[str, str]:
    """The fingerprint of each model surface, for summary.json conditions.schema_versions."""
    from minemydinner.agent.follow_up import READER_SCHEMA_VERSION
    from minemydinner.agent.graph import ROUTE_SCHEMA_VERSION
    from minemydinner.agent.planner import PICK_TOOLS_VERSION, TOOLS_VERSION
    from minemydinner.agent.request import PARSE_SCHEMA_VERSION

    return {
        "planner": TOOLS_VERSION,
        "pick": PICK_TOOLS_VERSION,
        "route": ROUTE_SCHEMA_VERSION,
        "parse": PARSE_SCHEMA_VERSION,
        "follow_up": READER_SCHEMA_VERSION,
    }


def write_schema_archive(folder: Path) -> list[Path]:
    """Write one file per surface version, <surface>_<fingerprint>.json, into the archive
    folder, only when it does not exist yet. Returns the files written."""
    documents = schema_documents()
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for surface, version in schema_versions().items():
        path = folder / f"{surface}_{version}.json"
        if path.exists():
            continue
        text = json.dumps(documents[surface], ensure_ascii=False, indent=2, sort_keys=True)
        path.write_text(text + "\n", encoding="utf-8")
        written.append(path)
    return written


def _dump(value: Any, indent: int | None = None) -> str:
    return json.dumps(value, ensure_ascii=False, indent=indent, default=str)


def _cell(lines: list[str]) -> str:
    """Lines as one Markdown table cell."""
    text = "\n".join(lines).replace("\\", "\\\\").replace("|", "\\|")
    return text.replace("\r", "").replace("\n", "<br>")


def _turn_lines(turn: dict[str, Any]) -> list[str]:
    lines = [f"User: {turn['user']}"]
    lines += [f"Assistant: {reply}" for reply in turn["assistant"]]
    lines += [f"Asked: {kind}" for kind in turn["asked"]]
    lines.append("Card: " + (", ".join(turn["titles"]) if turn["titles"] else "(none)"))
    return lines


def transcripts(outcomes: list[RunOutcome]) -> str:
    """transcripts.md: per scenario, each engine's turns (`User:` and `Assistant:` lines, the
    questions asked, and the newest card's dishes after the turn), the engines side by side
    in one table with a row per turn, and each engine's note last. Check-only scenarios run
    no turns and are left out."""
    by_scenario: dict[str, dict[str, RunOutcome]] = {}
    for outcome in outcomes:
        if not outcome.check_only:
            by_scenario.setdefault(outcome.scenario, {})[outcome.engine] = outcome
    parts = ["# Transcripts\n"]
    for name, runs in by_scenario.items():
        engines = [engine for engine in ENGINES if engine in runs]
        rows = ["| Turn | " + " | ".join(engines) + " |", "|---" * (len(engines) + 1) + "|"]
        for index in range(max(len(runs[engine].transcript) for engine in engines)):
            cells = [
                _cell(_turn_lines(runs[e].transcript[index]))
                if index < len(runs[e].transcript)
                else ""
                for e in engines
            ]
            rows.append(f"| {index + 1} | " + " | ".join(cells) + " |")
        if any(runs[engine].note for engine in engines):
            rows.append("| Note | " + " | ".join(_cell([runs[e].note]) for e in engines) + " |")
        parts.append(f"## {name}\n\n" + "\n".join(rows) + "\n")
    return "\n".join(parts)


def write_run(
    root: Path,
    run_id: str,
    summary: dict[str, Any],
    outcomes: list[RunOutcome],
    schemas_root: Path | None = None,
) -> Path:
    """Write the run folder: summary.json, results.jsonl and, when a scenario ran turns,
    transcripts.md (results.jsonl and transcripts.md hold user and model text and are
    git-ignored; summary.json holds none). The prompts and schemas the run used are not copied:
    summary.json names their versions, and the schema archive (default: ../schemas beside
    the runs folder) gets any version it lacks. Returns the folder."""
    folder = root / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "summary.json").write_text(_dump(summary, indent=2), encoding="utf-8")
    lines = [_dump({**_entry(o), **o.record}) for o in outcomes]
    (folder / "results.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    if any(o.transcript for o in outcomes):
        (folder / "transcripts.md").write_text(transcripts(outcomes), encoding="utf-8")
    write_schema_archive(schemas_root if schemas_root is not None else root.parent / "schemas")
    return folder


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenarios", type=Path, required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument(
        "--no-shortlist",
        action="store_true",
        help="run the planner without the shortlist (tools only), for comparison",
    )
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=RUNS_ROOT,
        help="the folder that holds the run folders (default: backend/eval_data/planning/runs)",
    )
    parser.add_argument(
        "--with-embeddings",
        action="store_true",
        help="embed the library's recipes first, so meaning-based search works",
    )
    parser.add_argument(
        "--planning-model",
        help="run the whole planning_eval task (route, parse, planner) on this tool-calling "
        "catalog model, with no fallback",
    )
    parser.add_argument(
        "--engine",
        choices=(*ENGINES, "both"),
        default="workflow",
        help="the chat engine the scenarios run on: the workflow graph, the main agent, or "
        "both (each scenario on each, in one run folder)",
    )
    parser.add_argument(
        "--agent-model",
        help=f"run the main agent's {AGENT_EVAL_TASK} task on this tool-calling catalog "
        "model, with no fallback",
    )
    args = parser.parse_args(argv)
    for flag, model in (("planning", args.planning_model), ("agent", args.agent_model)):
        if not model:
            continue
        try:
            models = tool_calling_models()
        except ConfigError as error:
            print(error, file=sys.stderr)
            return 2
        if model not in models:
            print(
                f"Unknown {flag} model {model}; tool-calling catalog models: "
                + ", ".join(models),
                file=sys.stderr,
            )
            return 2
    try:
        ensure_clean_tree()
    except UnsafeWorkingTree as error:
        print(error, file=sys.stderr)
        return 2
    settings = get_settings()
    try:
        check_test_database(settings)
        library = read_library(args.library)
        scenarios = load_scenarios(args.scenarios)
        check_titles(scenarios, [dish["title"] for dish in library])
    except (UnsafeDatabase, InputError, ValueError) as error:
        print(error, file=sys.stderr)
        return 2
    engine = create_engine(settings.database_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    llm_config = load_llm_config(model_overrides=settings.model_overrides())
    if args.planning_model:
        llm_config = pin_task_model(llm_config, EVAL_TASK, args.planning_model)
    if args.agent_model:
        llm_config = pin_task_model(llm_config, AGENT_EVAL_TASK, args.agent_model)
    client = LLMClient(
        llm_config,
        factory,
        settings.llm_monthly_cap_usd,
        pre_hooks=(replace_nicknames,),
        post_hooks=(restore_labels,),
    )
    tasks = EVAL_TASK if args.engine == "workflow" else f"{EVAL_TASK} and {AGENT_EVAL_TASK}"
    print(
        f"Planning evaluation of {len(scenarios)} scenarios on the {args.engine} engine "
        f"(tasks {tasks})"
    )
    started = datetime.now(timezone.utc)
    saved: Path | None = None
    failed = True  # until the run completes
    collected: list[RunOutcome] = []
    stats: dict[str, int] = {}

    def on_outcome(outcome: RunOutcome) -> None:
        collected.append(outcome)
        print_outcome(outcome)

    try:
        with open_checkpointer(settings.database_url) as saver:
            outcomes = evaluate(
                factory,
                client,
                library,
                scenarios,
                saver,
                on_outcome,
                use_shortlist=not args.no_shortlist,
                with_embeddings=args.with_embeddings,
                stats=stats,
                engine=args.engine,
            )
        failed = False
    except (UnsafeDatabase, ValueError) as error:
        print(error, file=sys.stderr)
        return 2
    finally:
        engine.dispose()
        # Best effort, also after a partial run that raised: the outcomes so far are kept.
        if collected:
            finished = datetime.now(timezone.utc)
            try:
                commit = (git_output("rev-parse", "HEAD") or "").strip() or None
                info = run_info(
                    args.scenarios,
                    args.library,
                    client,
                    args.no_shortlist,
                    args.with_embeddings,
                    commit,
                    started.isoformat(),
                    finished.isoformat(),
                    engine=args.engine,
                )
                run_id = make_run_id(
                    started,
                    args.scenarios,
                    args.no_shortlist,
                    args.with_embeddings,
                    args.planning_model,
                    engine=args.engine,
                    agent_model=args.agent_model,
                )
                summary = build_summary(
                    run_id,
                    info,
                    collected,
                    stats.get("library_embedding_calls", 0),
                    engine=args.engine,
                )
                saved = write_run(args.results_dir, run_id, summary, collected)
            except Exception as error:
                # Never let a failed save replace the run's own error.
                print(f"Could not save the results: {type(error).__name__}", file=sys.stderr)
            if saved and failed:
                print(f"Partial results saved to {saved}", file=sys.stderr)
    if args.engine == "both":
        for name in ENGINES:
            print(f"\n== {name} engine ==")
            print_summary([o for o in outcomes if o.engine == name])
    else:
        print_summary(outcomes)
    if saved:
        print(f"Run folder: {saved}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
