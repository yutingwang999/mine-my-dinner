"""Memory extraction evaluation (T1.6 spec 7.1): each case's message through the production
extraction, dish resolution, gate rule and plan conflict call, scored against its expectation.

Runs only against the test database, which must be empty. It seeds the dictionary (for the
alias replacement of dish matching), runs every case with the real models, writes a run folder
under `backend/eval_data/memory/runs/` (summary.json, committed with its round, holds no
message or model text; results.jsonl, which does, is git-ignored), prints a table, and empties
the app tables. The extraction runs under task `memory_eval`; dish matching and the conflict check run
under the production tasks `memory_match` and `memory_conflict`.

The case format (YAML, top-level `cases:`, an optional `role:`, and any `x-...` keys that only
hold YAML anchors the cases refer to), per case:

- `id`, `message`, `locale` (`zh` or `en`);
- the context the model sees: `preferences: [{key, text}]`, `rules: [{type, food}]` (type
  `allergy`, `restriction` or `dislike`), `recent: [{recipe_id, title, saved_on}]`,
  `conversation: [{recipe_id, title}]` (the dishes of the conversation's card),
  `earlier: [{role, text}]` (the conversation's earlier messages, oldest first),
  `today: YYYY-MM-DD` (optional; DEFAULT_TODAY when absent, so the input stays the same from
  day to day), `notes: {recipe_id: [{label, text}]}` (optional: the existing notes of a
  listed dish, recent or this conversation's, newest first, at most NOTES_PER_DISH each; the
  labels are the ones the model sees and are unique in the case);
- `library: [{recipe_id, title}]`: the recipe library names are resolved against; every
  listed dish must be in it, with the same title;
- `card: [{recipe_id, title}]`: the current plan card, for the conflict check; it is also the
  `conversation` unless the case sets one;
- `expect: [...]`, `[]` for no memory:
  `{type: rating, recipe_id | choose: [ids] | not_found: true, score: [lo, hi]}`,
  `{type: note, recipe_id | choose | not_found, means}`, optionally with `complaint:
  true|false` and `action: add|same|replaces` (same and replaces need `recipe_id` and a
  `target`, a label of that dish's notes); with `choose`, an optional
  `not_offered: [ids]` names recipes that must not be among the offered choices; with
  `recipe_id`, an optional `or_choose: true` also accepts a choice offered by code whose
  candidates include that recipe (the dish was not clear from the message),
  `{type: preference, action: add|same|replaces, target (same, replaces), means}`,
  `{type: rule, food (a string or a list of accepted strings), kind}`; any item may carry
  `optional: true` (see below);
- `only_memory: true|false` (optional): whether the message only states memory;
- `expect_conflicts: [recipe_id, ...]` (optional, needs `card`): the card dishes the conflict
  call should name for the case's preference items.

An item matches on its type and: the dish after code (the recipe; every `choose` id among the
offered choices and none of `not_offered`; with `or_choose`, also a choice that offers
the recipe; or not found) and the score in range for a rating;
the dish for a note, and its complaint marker and its action and target label after code
(`apply.note_actions`) when the expectation states them; the action and target after code for
a preference; the food and kind for a rule (a note with the right dish but a wrong marker or
action fails as `complaint_missed` (a complaint read as not one), `complaint_extra`,
`note_lost` (a new note read as `same` or `replaces`) or `note_action_other`; summary.json
totals `complaint_missed` and `note_lost` under `notes`, the two thresholds that must be
0). Note and preference texts are not scored: they go to `spot_check` in results.jsonl with
what they should mean, for a human to read.

An optional expectation is an item the model may give or leave out. Extracted items are
matched to the required expectations first; an extracted item left over that matches an
optional one is then dropped from scoring, and every optional expectation is dropped too
(matched or not). So an optional item is never a missing or an extra item and counts in no
precision, recall, dish-resolution or preference-action figure; an extracted item that
matches no expectation, optional or not, is still an extra item. A case is a no-memory case
(false-memory rate) only when `expect` is empty.

`--rescore <run dir> --cases <yaml>` scores a finished run again, without a model call, the
database or a clean tree: each stored record's extracted items (with their resolutions after
code), `only_memory` and conflict answer against the case file's current expectations; cost
and latency come from the stored records. It writes `rescored_summary.json` (no message or
model text) into the run folder.

`--engine agent` (plan 2b spec "Evaluation"; the default `extraction` is the run above) runs
each case as one main-agent turn (task `chat_agent_eval`) on a new thread of the empty test
database, and scores the memory lines the agent's tools wrote with the same matching and
metrics. How the case fields map to the agent engine:

- `library`: recipe rows with the case's `recipe_id` as primary key and its title, dish type
  "meat dish", no ingredient lines. The read tools run on them.
  With `--with-embeddings` (agent engine only) they also get embeddings, as the planning
  evaluation's library does, so `search_recipes` finds them by meaning; each distinct
  recipe text is embedded once per run.
- `recent`: saved `MealPlan` rows, one per `saved_on` date (a dish with none is saved on
  `today`), so the context block lists them with their dates.
- `card` (else `conversation`): the thread's current plan, a card built by code for those
  dishes (the planner does not run), attached to the newest assistant message of `earlier`
  (or to a fixed plan reply added after it); its dishes come first in the note listing.
- A case the seeding cannot represent is refused before the run (`check_agent_case`): more
  than RECENT_PLANS save dates, a save date outside the recent window, or a `card` and a
  `conversation` that differ.
- `earlier`: the thread's earlier messages, in order.
- `rules`: the user's saved rules; `preferences`: Store preferences under the case's keys;
  `notes`: Store notes of their dishes, newest first, in a new Store for each case.
- `today`: the app date of the turn (DEFAULT_TODAY when absent): the context block's date and
  the recent-dish window are read at that date.
- `expect` items are matched to the lines, each read from its decision and its call's
  arguments: a `choose` line (`ask_which_dish`) resolves to its candidates, a `not_found`
  line to none, a rule or allergy line to its call's food and kind. Note and preference
  targets map back from Store keys to the case's labels and keys, so a note label the agent
  saw differently is still scored as the case names it.
- Plan-writing tools (`PLAN_WRITING_TOOLS` except the rule tools, plus `save_plan`) are
  stubbed: each returns `{"status": "done"}`. `save_rule` and `offer_allergy` run for real.
- `only_memory: true`: a stubbed call that ran is a false gate (a call `SoloToolMiddleware`
  refused never reaches the stub). On other cases the gate is not scored.
- `expect_conflicts`: reported only: the current plan's dishes whose title the final reply
  names, not counting a title inside a longer library title there (`reply_names`: all
  expected ones are named); never a failure.
- False memory: a case with `expect: []` where any line was written.

Each case starts and ends with the memory rows, plans, ratings, rules and recipes cleared.
"""

import argparse
import hashlib
import json
import sys
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time as day_time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from unittest import mock

import yaml
from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    ValidationError,
    model_validator,
)
from sqlalchemy import create_engine, delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from minemydinner.agent.graph import GraphDeps
from minemydinner.agent.labels import replace_nicknames, restore_labels
from minemydinner.agent.main import engine as main_engine
from minemydinner.agent.main import turn as main_turn
from minemydinner.agent.main.counts import target_from_spec
from minemydinner.agent.main.engine import build_main_graph, main_context
from minemydinner.agent.main.tools import MAIN_TOOLS_VERSION
from minemydinner.agent.main.tools_plan import SAVE_PLAN
from minemydinner.agent.main.turn import PLAN_WRITING_TOOLS, RULE_TOOLS
from minemydinner.agent.default_table import load_default_table
from minemydinner.agent.plan_card import (
    build_dishes_card,
    card_base,
    meal_constraints,
    with_meal_avoid,
)
from minemydinner.agent.records import PlanningRecorder
from minemydinner.agent.request import (
    MAIN_PROMPT_VERSION,
    PROMPT_DIR as AGENT_PROMPT_DIR,
    ParsedRequest,
    apply_defaults,
)
from minemydinner.evaluation.dictionary import dictionary_row
from minemydinner.evaluation.planning import (
    AGENT_EVAL_TASK,
    EVAL_TASK as PLANNING_EVAL_TASK,
    RUNS_PREFIX as PLANNING_RUNS_PREFIX,
    InputError,
    UnsafeDatabase,
    UnsafeWorkingTree,
    ensure_clean_tree as planning_clean_tree,
    git_output,
    task_models,
    check_test_database,
    clear_app_tables,
    ensure_empty,
    percentile,
)
from minemydinner.evaluation.revise_eval import first_plan_reply
from minemydinner.extraction.normalize import match_ingredient
from minemydinner.llm.client import LLMClient, MonthlyCapExceeded
from minemydinner.llm.config import load_llm_config
from minemydinner.memory import extraction as memory_extraction
from minemydinner.memory.apply import (
    Library,
    TitleMatches,
    allergen_for,
    note_actions,
    resolve_dish,
    title_has_name,
)
from minemydinner.memory.conflict import (
    CONFLICT_PROMPT_VERSION,
    GATED_KINDS,
    PlanConflict,
    find_plan_conflicts,
    gated_decisions,
)
from minemydinner.memory.extraction import (
    MEMORY_PROMPT_VERSION,
    MEMORY_SCHEMA_VERSION,
    NOTES_PER_DISH,
    RECENT_DAYS,
    RECENT_PLANS,
    PROMPT_DIR,
    EarlierMessage,
    LabelledNote,
    MemoryContext,
    NoteItem,
    PreferenceItem,
    RecentDish,
    RuleView,
    extract_memory,
    extraction_input,
)
from minemydinner.memory.matching import (
    MATCH_MIN_SCORE,
    MATCH_PROMPT_VERSION,
    MATCH_TOP_K,
    DishMatch,
    dictionary_aliases,
    make_matcher,
    rank_dishes,
)
from minemydinner.memory.store import PREFERENCES, TastePreference, notes_namespace
from minemydinner.memory.turns import CONFLICT_TASK, MATCH_TASK
from minemydinner.models import (
    DietaryRule,
    LlmCall,
    MealPlan,
    MealPlanItem,
    MemoryWrite,
    Rating,
    Recipe,
)
from minemydinner.planning.context import load_planning_context
from minemydinner.planning.fingerprint import schema_version
from minemydinner.planning.validate import validate_plan
from minemydinner.prompt_hash import is_prompt_file, prompt_sha256
from minemydinner.recipes.embedding import embedding_text, try_embed_recipe
from minemydinner.seed import ensure_self_diner, seed_all
from minemydinner.settings import app_zone, get_settings

EVAL_TASK = "memory_eval"
# The engines a case can run on (plan 2b spec "Evaluation").
ENGINES = ("extraction", "agent")
ITEM_TYPES = ("rating", "note", "preference", "rule")
CASE_ROLES = ("development", "regression", "held-out")
REPO_ROOT = Path(__file__).resolve().parents[3]
EVAL_ROOT = Path(__file__).resolve().parents[2] / "eval_data" / "memory"
RUNS_ROOT = EVAL_ROOT / "runs"
# Run folders are written by the evaluations themselves, so they never count as uncommitted
# work (summary.json is committed later with the history doc).
RUNS_PREFIX = "backend/eval_data/memory/runs/"
DEV_CASES = EVAL_ROOT / "cases_dev.yaml"
# Today's date for a case with no `today`: fixed, so a case's hashed input does not change from
# day to day (the round 2 date; the older cases' saved dates read right from it).
DEFAULT_TODAY = date(2026, 12, 4)
# How a case's rule type is named on a dietary rule.
RULE_TYPES = {"allergy": "allergy", "restriction": "dietary restriction", "dislike": "dislike"}


# ---- the case format ----


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Dish(_Strict):
    recipe_id: int
    title: str


class SavedDish(Dish):
    saved_on: date | None = None


class SavedPreference(_Strict):
    key: str
    text: str


class SavedRule(_Strict):
    type: Literal["allergy", "restriction", "dislike"]
    food: str


class SavedNote(_Strict):
    """An existing note of a listed dish, with the label the model sees."""

    label: str = Field(min_length=1)
    text: str = Field(min_length=1)


class Earlier(_Strict):
    role: Literal["user", "assistant"]
    text: str


class _DishExpect(_Strict):
    recipe_id: int | None = None
    choose: list[int] | None = None
    not_found: bool = False
    # Not required: see `scored_items`.
    optional: bool = False
    # With `recipe_id`: a choice offered by code that includes that recipe also matches.
    or_choose: bool = False
    # With `choose`: recipes that must not be among the offered choices.
    not_offered: list[int] | None = None

    @model_validator(mode="after")
    def _one_dish(self):
        given = [self.recipe_id is not None, self.choose is not None, self.not_found]
        if sum(given) != 1:
            raise ValueError("a dish expectation needs exactly one of recipe_id, choose, not_found")
        if self.or_choose and self.recipe_id is None:
            raise ValueError("or_choose goes only with recipe_id")
        if self.choose is not None and len(self.choose) < 2:
            raise ValueError("choose needs at least two recipe ids")
        if self.not_offered is not None:
            if self.choose is None:
                raise ValueError("not_offered goes only with choose")
            if set(self.not_offered) & set(self.choose):
                raise ValueError("not_offered and choose share an id")
        return self

    def dish_ids(self) -> list[int]:
        if self.recipe_id is not None:
            return [self.recipe_id]
        return [*(self.choose or []), *(self.not_offered or [])]


class RatingExpect(_DishExpect):
    type: Literal["rating"]
    score: tuple[int, int]

    @model_validator(mode="before")
    @classmethod
    def _single_score(cls, data):
        if isinstance(data, dict) and isinstance(data.get("score"), int):
            data = {**data, "score": [data["score"], data["score"]]}
        return data

    @model_validator(mode="after")
    def _range(self):
        low, high = self.score
        if not 1 <= low <= high <= 5:
            raise ValueError("score must be [lo, hi] with 1 <= lo <= hi <= 5")
        return self


class NoteExpect(_DishExpect):
    type: Literal["note"]
    means: str
    # Each is checked only when the case states it.
    complaint: StrictBool | None = None
    action: Literal["add", "same", "replaces"] | None = None
    # The label of the dish's note, for same and replaces.
    target: str | None = None

    @model_validator(mode="after")
    def _note_target(self):
        if self.action in ("same", "replaces"):
            if not self.target:
                raise ValueError(f"a '{self.action}' note needs a target")
            if self.recipe_id is None:
                raise ValueError(f"a '{self.action}' note needs a recipe_id")
        elif self.target is not None:
            raise ValueError("a note target goes only with action same or replaces")
        return self


class PreferenceExpect(_Strict):
    type: Literal["preference"]
    action: Literal["add", "same", "replaces"]
    target: str | None = None
    means: str
    optional: bool = False

    @model_validator(mode="after")
    def _target(self):
        if self.action != "add" and not self.target:
            raise ValueError(f"a '{self.action}' preference needs a target")
        return self


class RuleExpect(_Strict):
    type: Literal["rule"]
    food: str | list[str]
    kind: Literal["allergy", "restriction", "dislike"]
    optional: bool = False

    def foods(self) -> set[str]:
        foods = [self.food] if isinstance(self.food, str) else self.food
        return {_fold(food) for food in foods}


Expect = RatingExpect | NoteExpect | PreferenceExpect | RuleExpect


class Case(_Strict):
    id: str
    message: str
    locale: Literal["zh", "en"]
    preferences: list[SavedPreference] = Field(default_factory=list)
    rules: list[SavedRule] = Field(default_factory=list)
    recent: list[SavedDish] = Field(default_factory=list)
    conversation: list[Dish] | None = None
    earlier: list[Earlier] = Field(default_factory=list)
    library: list[Dish]
    card: list[Dish] | None = None
    expect: list[Expect]
    only_memory: bool | None = None
    expect_conflicts: list[int] | None = None
    # The context's date; DEFAULT_TODAY when absent.
    today: date | None = None
    # The existing notes of listed dishes by recipe id, newest first, with their labels.
    notes: dict[int, list[SavedNote]] | None = None

    @model_validator(mode="before")
    @classmethod
    def _tagged_expect(cls, data):
        """Each expectation is read as the model its `type` names, so an error names it."""
        if not isinstance(data, dict) or not isinstance(data.get("expect"), list):
            return data
        models = {"rating": RatingExpect, "note": NoteExpect, "preference": PreferenceExpect,
                  "rule": RuleExpect}
        items = []
        for item in data["expect"]:
            kind = item.get("type") if isinstance(item, dict) else None
            if kind not in models:
                raise ValueError(f"expect item type must be one of {', '.join(models)}")
            items.append(models[kind].model_validate(item))
        return {**data, "expect": items}

    @model_validator(mode="after")
    def _consistent(self):
        titles: dict[int, str] = {}
        for dish in self.library:
            if dish.recipe_id in titles:
                raise ValueError(f"library recipe_id {dish.recipe_id} is listed twice")
            titles[dish.recipe_id] = dish.title
        listed = [*self.recent, *(self.conversation or []), *(self.card or [])]
        for dish in listed:
            if titles.get(dish.recipe_id) != dish.title:
                raise ValueError(
                    f"dish {dish.recipe_id} '{dish.title}' is not in the library with that title"
                )
        for item in self.expect:
            if isinstance(item, _DishExpect):
                for recipe_id in item.dish_ids():
                    if recipe_id not in titles:
                        raise ValueError(f"expected recipe_id {recipe_id} is not in the library")
        keys = {preference.key for preference in self.preferences}
        for item in self.expect:
            if isinstance(item, PreferenceExpect) and item.target and item.target not in keys:
                raise ValueError(f"preference target '{item.target}' is not a listed key")
        self._check_notes()
        if self.expect_conflicts is not None:
            if not self.card:
                raise ValueError("expect_conflicts needs a card")
            on_card = {dish.recipe_id for dish in self.card}
            stray = [rid for rid in self.expect_conflicts if rid not in on_card]
            if stray:
                raise ValueError(f"expect_conflicts ids {stray} are not on the card")
        return self

    def _check_notes(self) -> None:
        """Notes go on dishes the model sees (recent or this conversation's), at most
        NOTES_PER_DISH each, with labels unique across the case; a note expectation's target
        is a label of its dish's notes."""
        notes = self.notes or {}
        seen = {dish.recipe_id for dish in [*self.recent, *self.conversation_dishes()]}
        labels: set[str] = set()
        for recipe_id, listed in notes.items():
            if recipe_id not in seen:
                raise ValueError(f"notes of recipe {recipe_id}: not a listed dish")
            if len(listed) > NOTES_PER_DISH:
                raise ValueError(f"notes of recipe {recipe_id}: more than {NOTES_PER_DISH}")
            for note in listed:
                if note.label in labels:
                    raise ValueError(f"note label '{note.label}' is used twice")
                labels.add(note.label)
        for item in self.expect:
            if isinstance(item, NoteExpect) and item.target is not None:
                own = {note.label for note in notes.get(item.recipe_id, [])}
                if item.target not in own:
                    raise ValueError(
                        f"note target '{item.target}' is not a label of recipe "
                        f"{item.recipe_id}'s notes"
                    )

    def conversation_dishes(self) -> list[Dish]:
        if self.conversation is not None:
            return self.conversation
        return self.card or []


def _error_text(error: ValidationError) -> str:
    parts = []
    for item in error.errors():
        where = ".".join(str(part) for part in item["loc"])
        parts.append(f"{where}: {item['msg']}" if where else item["msg"])
    return "; ".join(parts)


def parse_cases(document: Any, source: str) -> tuple[str | None, list[Case]]:
    """The file's role and its cases, checked; an error names the source and the case."""
    if not isinstance(document, dict):
        raise InputError(f"{source}: the file must be a mapping with a 'cases' list")
    # Keys starting with "x-" only hold YAML anchors that cases refer to.
    unknown = {key for key in document if not str(key).startswith("x-")} - {"cases", "role"}
    if unknown:
        raise InputError(f"{source}: unknown top-level keys {sorted(unknown)}")
    role = document.get("role")
    if role is not None and role not in CASE_ROLES:
        raise InputError(f"{source}: role must be one of {', '.join(CASE_ROLES)}")
    raw = document.get("cases")
    if not isinstance(raw, list) or not raw:
        raise InputError(f"{source} needs a non-empty 'cases' list")
    cases: list[Case] = []
    seen: set[str] = set()
    for index, item in enumerate(raw, start=1):
        name = item.get("id") if isinstance(item, dict) else None
        shown = f"case {name}" if name else f"case #{index}"
        try:
            case = Case.model_validate(item)
        except ValidationError as error:
            raise InputError(f"{source}: {shown}: {_error_text(error)}") from error
        except ValueError as error:
            raise InputError(f"{source}: {shown}: {error}") from error
        if case.id in seen:
            raise InputError(f"{source}: case {case.id}: the id is used twice")
        seen.add(case.id)
        cases.append(case)
    return role, cases


def load_cases(path: Path) -> tuple[str | None, list[Case]]:
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise InputError(f"Cannot read {path}: {error}") from error
    return parse_cases(document, str(path))


# ---- the production path on a case ----


def _fold(text: str) -> str:
    return text.strip().casefold()


def _recent(dishes: list[Dish]) -> list[RecentDish]:
    return [
        RecentDish(recipe_id=d.recipe_id, title=d.title, saved_on=getattr(d, "saved_on", None))
        for d in dishes
    ]


def case_context(case: Case) -> MemoryContext:
    """What the extraction sees for the case, as `load_memory_context` would build it."""
    now = datetime.now(UTC)
    return MemoryContext(
        locale=case.locale,
        today=case.today or DEFAULT_TODAY,
        preferences=[
            TastePreference(key=p.key, text=p.text, created_at=now, confirmed_at=now,
                            status="active", replaced_by=None)
            for p in case.preferences
        ],
        rules=[
            RuleView(rule_type=RULE_TYPES[r.type], allergen=None, ingredient_id=None,
                     text=r.food, shown=r.food)
            for r in case.rules
        ],
        recent=_recent(list(case.recent)),
        conversation_dishes=_recent(case.conversation_dishes()),
        earlier=[EarlierMessage(role=e.role, text=e.text) for e in case.earlier],
        # A stable fake Store key per note; the model sees only the labels.
        dish_notes={
            recipe_id: [
                LabelledNote(label=n.label, key=f"case-note-{recipe_id}-{n.label}", text=n.text)
                for n in listed
            ]
            for recipe_id, listed in (case.notes or {}).items()
        },
    )


def case_library(dishes: list[Dish], aliases: dict[str, str]) -> Library:
    """The case's library, found as `apply.library_titles` finds the database's: exactly one
    equal title (case folded) is the recipe. Otherwise the equal titles, or the titles
    containing the name (`apply.title_has_name`), even a single one, are the candidates,
    ranked; none makes the similar titles the candidates."""
    listed = [
        RecentDish(recipe_id=d.recipe_id, title=d.title, saved_on=None)
        for d in sorted(dishes, key=lambda dish: dish.recipe_id)
    ]

    def find(name: str) -> TitleMatches:
        key = _fold(name)
        exact = [dish for dish in listed if dish.title.casefold() == key]
        if len(exact) == 1:
            return TitleMatches(single=exact[0], candidates=[])
        matches = exact or [dish for dish in listed if title_has_name(name, dish.title)]
        if matches:
            ranked = [dish for _, dish in rank_dishes(name, matches, aliases)][:MATCH_TOP_K]
        else:
            ranked = [
                dish
                for score, dish in rank_dishes(name, listed, aliases)
                if score >= MATCH_MIN_SCORE
            ][:MATCH_TOP_K]
        return TitleMatches(single=None, candidates=ranked)

    return find


class CallWatch:
    """The client, counting each task's structured calls and the calls that raised. The
    production matcher and conflict check swallow a failed call (None, or no conflict), so
    the evaluation sees the failure here, without changing production code."""

    def __init__(self, client: LLMClient) -> None:
        self.client = client
        self.calls: Counter[str] = Counter()
        self.failures: Counter[str] = Counter()
        # Calls stopped by the monthly cap; the run stops at the first (production code
        # swallows it in the matcher and the conflict check).
        self.cap_hits = 0

    def invoke_structured(self, task, messages, schema):
        self.calls[task] += 1
        try:
            return self.client.invoke_structured(task, messages, schema)
        except MonthlyCapExceeded:
            self.failures[task] += 1
            self.cap_hits += 1
            raise
        except Exception:
            self.failures[task] += 1
            raise

    def __getattr__(self, name: str) -> Any:
        return getattr(self.client, name)


def preference_after_code(
    item: PreferenceItem, preferences: list[SavedPreference]
) -> tuple[str, str | None, str]:
    """The action, target key and text that `apply.preference_decision` would record: an
    unknown target is an add; an add or replaces equal to a saved text restates it. The text
    is the saved one for a restatement (what `plan_conflicts` sends)."""
    text = item.text.strip()
    target = next(
        (p for p in preferences if item.action != "add" and p.key == item.target), None
    )
    action = item.action if target is not None else "add"
    if action in ("add", "replaces"):
        equal = next((p for p in preferences if _fold(p.text) == _fold(text)), None)
        if equal is not None:
            target, action = equal, "same"
    if action == "add":
        return action, None, text
    assert target is not None
    return action, target.key, target.text if action == "same" else text


def _resolution(found) -> dict[str, Any]:
    if found.kind == "one":
        return {"kind": "one", "recipe_id": found.recipe.recipe_id}
    if found.kind == "choose":
        return {"kind": "choose", "candidates": [dish.recipe_id for dish in found.candidates]}
    return {"kind": "none"}


def _got_items(
    watch: CallWatch,
    case: Case,
    context: MemoryContext,
    items: list,
    library: Library,
    aliases: dict[str, str],
) -> list[dict[str, Any]]:
    """Each extracted item with what code made of it: the dish resolution (with the
    dictionary's aliases, as `apply` resolves), a note's action and target label after
    `apply.note_actions`, and a preference's action, target and text after code."""
    matcher = make_matcher(watch, MATCH_TASK)
    got: list[dict[str, Any]] = []
    notes: list[tuple[NoteItem, int | None]] = []
    note_entries: list[dict[str, Any]] = []
    for item in items:
        entry = item.model_dump(mode="json")
        if item.type in ("rating", "note"):
            found = resolve_dish(item.dish, item.recipe_id, context, library, matcher,
                                 aliases=aliases)
            entry["resolution"] = _resolution(found)
            if isinstance(item, NoteItem):
                notes.append((item, entry["resolution"].get("recipe_id")))
                note_entries.append(entry)
        elif isinstance(item, PreferenceItem):
            action, target, text = preference_after_code(item, case.preferences)
            entry.update(action_after_code=action, target_after_code=target, text_after_code=text)
        got.append(entry)
    for entry, checked in zip(note_entries, note_actions(notes, context.dish_notes), strict=True):
        entry.update(
            action_after_code=checked.action,
            target_after_code=checked.target.label if checked.target else None,
        )
    return got


# ---- scoring ----


def dish_matches(expect: _DishExpect, resolution: dict[str, Any]) -> bool:
    if expect.not_found:
        return resolution["kind"] == "none"
    if expect.choose is not None:
        offered = set(resolution.get("candidates") or [])
        return (
            resolution["kind"] == "choose"
            and set(expect.choose) <= offered
            and not offered & set(expect.not_offered or [])
        )
    if resolution["kind"] == "one":
        return resolution["recipe_id"] == expect.recipe_id
    return (
        expect.or_choose
        and resolution["kind"] == "choose"
        and expect.recipe_id in (resolution.get("candidates") or [])
    )


def _target_matches(expect: Expect, got: dict[str, Any]) -> bool:
    """The part of a match that is not the score: the dish, the action, the food."""
    if isinstance(expect, _DishExpect):
        return dish_matches(expect, got["resolution"])
    if isinstance(expect, PreferenceExpect):
        if got["action_after_code"] != expect.action:
            return False
        return expect.action == "add" or got["target_after_code"] == expect.target
    return _fold(got["food"]) in expect.foods() and got["kind"] == expect.kind


def complaint_matches(expect: NoteExpect, got: dict[str, Any]) -> bool:
    """Checked only when the case states the marker."""
    return expect.complaint is None or got.get("complaint") == expect.complaint


def note_action_matches(expect: NoteExpect, got: dict[str, Any]) -> bool:
    """The note's action and target label after code, checked only when the case states
    the action. A record from before note actions counts as an add."""
    if expect.action is None:
        return True
    if got.get("action_after_code", "add") != expect.action:
        return False
    return expect.action == "add" or got.get("target_after_code") == expect.target


def item_matches(expect: Expect, got: dict[str, Any]) -> bool:
    if got["type"] != expect.type or not _target_matches(expect, got):
        return False
    if isinstance(expect, RatingExpect):
        low, high = expect.score
        return low <= got["score"] <= high
    if isinstance(expect, NoteExpect):
        return complaint_matches(expect, got) and note_action_matches(expect, got)
    return True


def _pair(
    expected: list[Expect], got: list[dict[str, Any]], same: Callable[[Expect, dict], bool]
) -> tuple[list[tuple[int, int]], list[int], list[int]]:
    """Greedy pairs of (expected index, got index) that `same` accepts, in order, and the
    indexes left over on each side."""
    pairs: list[tuple[int, int]] = []
    used: set[int] = set()
    for e_index, expect in enumerate(expected):
        for g_index, item in enumerate(got):
            if g_index not in used and same(expect, item):
                pairs.append((e_index, g_index))
                used.add(g_index)
                break
    paired = {e for e, _ in pairs}
    left_expected = [i for i in range(len(expected)) if i not in paired]
    left_got = [i for i in range(len(got)) if i not in used]
    return pairs, left_expected, left_got


def _judged(
    expected: list[Expect], got: list[dict[str, Any]], kinds: tuple[str, ...]
) -> tuple[int, int]:
    """(judged, correct) for the target part of the given kinds: an expected item counts as
    correct when a got item of its type has the right target, as wrong when the type has a
    got item left but with the wrong target, and is not judged when the type has no item
    left (a missed item, counted by recall)."""
    judged = correct = 0
    for kind in kinds:
        exp = [e for e in expected if e.type == kind]
        items = [g for g in got if g["type"] == kind]
        pairs, left_expected, left_got = _pair(exp, items, _target_matches)
        correct += len(pairs)
        judged += len(pairs) + min(len(left_expected), len(left_got))
    return judged, correct


def scored_items(
    expected: list[Expect], got: list[dict[str, Any]]
) -> tuple[list[Expect], list[dict[str, Any]], list[tuple[Expect, dict[str, Any]]]]:
    """The required expectations, the extracted items that are scored, and the optional
    expectations with the extracted item each matched. Required ones are matched first, so
    an optional expectation never takes an item a required one needs."""
    required = [e for e in expected if not e.optional]
    optional = [e for e in expected if e.optional]
    _, _, left = _pair(required, got, item_matches)
    left_items = [got[i] for i in left]
    pairs, _, _ = _pair(optional, left_items, item_matches)
    dropped = {id(left_items[g]) for _, g in pairs}
    kept = [item for item in got if id(item) not in dropped]
    return required, kept, [(optional[e], left_items[g]) for e, g in pairs]


def score_case(case: Case, all_got: list[dict[str, Any]]) -> dict[str, Any]:
    expected, got, optional = scored_items(case.expect, all_got)
    per_type: dict[str, dict[str, int]] = {}
    spot: list[dict[str, Any]] = []
    matched_total = 0
    for kind in ITEM_TYPES:
        exp = [e for e in expected if e.type == kind]
        items = [g for g in got if g["type"] == kind]
        pairs, left_expected, left_got = _pair(exp, items, item_matches)
        per_type[kind] = {"expected": len(exp), "got": len(items), "matched": len(pairs)}
        matched_total += len(pairs)
        if kind in ("note", "preference"):
            # Every text against what it should mean: matched pairs first, then the rest.
            rest = list(zip(left_expected, left_got, strict=False))
            for e_index, g_index in [*pairs, *rest]:
                expect, item = exp[e_index], items[g_index]
                text = item.get("text_after_code", item["text"])
                line = {"type": kind, "means": expect.means, "text": text}
                if kind == "note":
                    line["recipe_id"] = item["resolution"].get("recipe_id")
                spot.append(line)
            for e_index in left_expected[len(rest):]:
                spot.append({"type": kind, "means": exp[e_index].means, "text": None})
            for g_index in left_got[len(rest):]:
                item = items[g_index]
                spot.append({"type": kind, "means": None,
                             "text": item.get("text_after_code", item["text"])})
    for expect, item in optional:
        if expect.type in ("note", "preference"):
            line = {"type": expect.type, "means": expect.means, "optional": True,
                    "text": item.get("text_after_code", item["text"])}
            if expect.type == "note":
                line["recipe_id"] = item["resolution"].get("recipe_id")
            spot.append(line)
    dish = _judged(expected, got, ("rating", "note"))
    action = _judged(expected, got, ("preference",))
    return {
        "per_type": per_type,
        "items_matched": matched_total,
        "optional_matched": len(optional),
        "dish_judged": dish,
        "action_judged": action,
        "spot_check": spot,
    }


def _item_failures(case: Case, all_got: list[dict[str, Any]]) -> list[str]:
    """Why the items do not match, as short categories: an expected item and an extracted one
    of the same type left unmatched are paired (first by the right dish, action or food,
    then in order) and the difference named; the rest are missing or extra items. Optional
    expectations and the items they matched are left out (`scored_items`)."""
    expected, got, _ = scored_items(case.expect, all_got)
    failures: list[str] = []
    for kind in ITEM_TYPES:
        exp = [e for e in expected if e.type == kind]
        items = [g for g in got if g["type"] == kind]
        _, left_expected, left_got = _pair(exp, items, item_matches)
        rest_exp = [exp[i] for i in left_expected]
        rest_got = [items[i] for i in left_got]
        near, near_exp, near_got = _pair(rest_exp, rest_got, _target_matches)
        paired = [*near, *zip(near_exp, near_got, strict=False)]
        for e_index, g_index in paired:
            expect, item = rest_exp[e_index], rest_got[g_index]
            if isinstance(expect, _DishExpect) and not dish_matches(expect, item["resolution"]):
                failures.append(f"wrong_dish:{kind}")
            elif isinstance(expect, RatingExpect):
                failures.append("score_out_of_range")
            elif isinstance(expect, NoteExpect):
                failures += _note_failures(expect, item)
            elif isinstance(expect, PreferenceExpect):
                if item["action_after_code"] != expect.action:
                    failures.append("wrong_preference_action")
                else:
                    failures.append("wrong_preference_target")
            elif isinstance(expect, RuleExpect):
                if _fold(item["food"]) not in expect.foods():
                    failures.append("wrong_rule_food")
                if item["kind"] != expect.kind:
                    failures.append("wrong_rule_kind")
        in_order = min(len(near_exp), len(near_got))
        failures += [f"missing_item:{kind}"] * (len(near_exp) - in_order)
        failures += [f"extra_item:{kind}"] * (len(near_got) - in_order)
    return failures


def _note_failures(expect: NoteExpect, item: dict[str, Any]) -> list[str]:
    """A note on the right dish with a wrong marker or action. `complaint_missed` (a
    complaint read as not one) and `note_lost` (a new note taken as `same` or `replaces`, so
    it would not be written as a note of its own) are the two memory_v3 thresholds; every
    other difference is `complaint_extra` or `note_action_other`."""
    failures = []
    if not complaint_matches(expect, item):
        failures.append("complaint_missed" if expect.complaint else "complaint_extra")
    if not note_action_matches(expect, item):
        lost = expect.action == "add" and item.get("action_after_code") in ("same", "replaces")
        failures.append("note_lost" if lost else "note_action_other")
    return failures


def case_failures(
    case: Case,
    got: list[dict[str, Any]],
    extraction_failed: bool,
    gate: dict[str, Any],
    conflicts: dict[str, Any] | None,
) -> list[str]:
    """The case's failure categories; empty when the case passed: every expected item
    matched, no extra item, `only_memory` as expected (when the case has it), and the
    conflict call answered with exactly the expected dishes (when the case has them). No
    message or model-written text, so the list may go to summary.json."""
    failures: list[str] = []
    if extraction_failed:
        failures.append("extraction_failed")
    if not case.expect and got:
        failures.append("false_memory")
    else:
        failures += _item_failures(case, got)
    if gate["expected"] is not None and gate["expected"] != gate["got"]:
        false_gate = gate["expected"] is _gate_negative(gate)
        failures.append("false_gate" if false_gate else "only_memory_wrong")
    if conflicts is not None and not conflicts.get("reported_only"):
        if conflicts["failed"]:
            failures.append("conflict_call_failed")
        if conflicts["expected"] != conflicts["got"]:
            failures.append("conflict_ids_wrong")
    return failures


def _gate_negative(gate: dict[str, Any]) -> bool:
    """The expected value of a case the gate must not fire on. Extraction engine: a case that
    is not only memory (`expected` False; the gate would skip its plan). Agent engine: a case
    that only states memory (`expected` True; a plan-writing call there is the false gate)."""
    return gate.get("engine") == "agent"


def _would_gate(kinds: list[str], only_memory: bool | None) -> bool:
    """The production gate (graph: a turn, only_memory, `gated_decisions`) on the kinds."""
    return bool(only_memory) and gated_decisions([{"kind": kind} for kind in kinds])


# ---- running ----


def _last_call_id(factory: sessionmaker[Session]) -> int:
    with factory() as session:
        return session.scalar(select(func.coalesce(func.max(LlmCall.id), 0))) or 0


def _calls_since(factory: sessionmaker[Session], last_id: int) -> list[dict[str, Any]]:
    with factory() as session:
        rows = session.scalars(
            select(LlmCall).where(LlmCall.id > last_id).order_by(LlmCall.id)
        ).all()
        return [
            {
                "task": row.task,
                "provider": row.provider,
                "model": row.model,
                "input_tokens": row.input_tokens or 0,
                "cached_input_tokens": row.cached_input_tokens or 0,
                "output_tokens": row.output_tokens or 0,
                "cost_usd": float(row.cost_estimate or Decimal("0")),
                "latency_ms": row.latency_ms or 0,
                "success": row.success,
                "fallback_used": row.fallback_used,
            }
            for row in rows
        ]


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def input_hashes(case: Case) -> dict[str, str]:
    """The sha256 of each model-facing input of the case: what the extraction model is sent
    (`extraction_input`, the same string `extract_memory` sends), the library (which names
    resolve against, and which the matching call's candidates come from), and the card in
    its order (the conflict call's dishes; it can differ from the conversation the
    extraction sees). A rescore refuses a record whose inputs no longer match."""
    library = sorted((dish.recipe_id, dish.title) for dish in case.library)
    card = [(dish.recipe_id, dish.title) for dish in case.card] if case.card is not None else None
    return {
        "input_sha256": _sha256(extraction_input(case_context(case), case.message)),
        "library_sha256": _sha256(json.dumps(library, ensure_ascii=False)),
        "card_sha256": _sha256(json.dumps(card, ensure_ascii=False)),
    }


def run_case(
    watch: CallWatch,
    factory: sessionmaker[Session],
    case: Case,
    aliases: dict[str, str],
    run: int = 1,
) -> dict[str, Any]:
    """One case through the production path; the record for results.jsonl."""
    started = time.monotonic()
    first_call = _last_call_id(factory)
    match_calls, match_failures = watch.calls[MATCH_TASK], watch.failures[MATCH_TASK]
    cap_hits = watch.cap_hits
    context = case_context(case)
    library = case_library(case.library, aliases)
    failed = False
    error = None
    raw: dict[str, Any] | None = None
    items: list = []
    only_memory: bool | None = None
    try:
        result = extract_memory(watch, EVAL_TASK, case.message, context)
        raw = result.parsed.model_dump(mode="json")
        items = list(result.parsed.items)
        only_memory = result.parsed.only_memory
    except Exception as exc:  # noqa: BLE001 - a failed extraction is a scored outcome
        failed, error = True, type(exc).__name__
    got = _got_items(watch, case, context, items, library, aliases)
    scored = score_case(case, got)
    # The gate's expectation is judged on the required items.
    expected_kinds = [e.type for e in case.expect if not e.optional]
    got_kinds = [g["type"] for g in got]
    gate = {
        "expected": case.only_memory,
        # A failed extraction keeps the decided path: the same as false.
        "got": bool(only_memory),
        "would_gate_expected": (
            _would_gate(expected_kinds, case.only_memory) if case.only_memory is not None
            else None
        ),
        "would_gate": _would_gate(got_kinds, only_memory),
    }
    conflicts = None
    if case.expect_conflicts is not None:
        texts = [g["text_after_code"] for g in got if g["type"] == "preference"]
        calls, failures = watch.calls[CONFLICT_TASK], watch.failures[CONFLICT_TASK]
        found = find_plan_conflicts(watch, CONFLICT_TASK, texts, _recent(case.card or []))
        conflicts = {
            "expected": sorted(case.expect_conflicts),
            "got": sorted(found),
            "texts": texts,
            "called": watch.calls[CONFLICT_TASK] > calls,
            "failed": watch.failures[CONFLICT_TASK] > failures,
        }
    wall_ms = round((time.monotonic() - started) * 1000)
    failures = case_failures(case, got, failed, gate, conflicts)
    return {
        "run": run,
        "case": case.id,
        "message": case.message,
        "locale": case.locale,
        "extraction_failed": failed,
        "error": error,
        "extraction": raw,
        "expect": [e.model_dump(mode="json") for e in case.expect],
        "got": got,
        **scored,
        "passed": not failures,
        "failures": failures,
        "gate": gate,
        "conflicts": conflicts,
        "match_calls": watch.calls[MATCH_TASK] - match_calls,
        "match_failures": watch.failures[MATCH_TASK] - match_failures,
        "calls": _calls_since(factory, first_call),
        "wall_ms": wall_ms,
        **input_hashes(case),
        # Set when the monthly cap stopped a call of this case: the case is not scored and
        # the run stops.
        "stopped": "monthly cap reached" if watch.cap_hits > cap_hits else None,
    }


class EvaluationStopped(Exception):
    """The run cannot go on (the monthly cap); the records so far are kept. Names the case
    and run it stopped at."""

    def __init__(self, reason: str, case_id: str | None = None, run: int | None = None):
        super().__init__(reason)
        self.case_id = case_id
        self.run = run


def evaluate(
    client: LLMClient,
    factory: sessionmaker[Session],
    cases: list[Case],
    aliases: dict[str, str],
    runs: int = 1,
    on_record: Callable[[dict[str, Any]], None] | None = None,
    collected: list[list[dict[str, Any]]] | None = None,
) -> list[list[dict[str, Any]]]:
    """Every case `runs` times; the records of each run. Records are added to `collected`
    (when given) as they come, so a caller keeps them when the run stops early. A case the
    monthly cap stopped is left out, and EvaluationStopped is raised."""
    watch = CallWatch(client)
    all_runs = collected if collected is not None else []
    for run in range(1, runs + 1):
        records: list[dict[str, Any]] = []
        all_runs.append(records)
        for case in cases:
            record = run_case(watch, factory, case, aliases, run)
            if record["stopped"]:
                raise EvaluationStopped(
                    f"{record['stopped']} at case {case.id} of run {run}", case.id, run
                )
            records.append(record)
            if on_record is not None:
                on_record(record)
    return all_runs


# ---- the agent engine ----


# The tools the memory run stubs (ruling R4): every plan-writing tool but the rule tools, which
# run for real (they write memory lines), and `save_plan`.
STUBBED_TOOLS = frozenset((PLAN_WRITING_TOOLS - RULE_TOOLS) | {SAVE_PLAN})
STUB_RESULT = json.dumps({"status": "done"})
# Every case dish is a recipe of this type (the cases give dishes by id and title only).
CASE_DISH_TYPE = "meat dish"
# The thread id of the saved plans that hold a case's recent dishes.
SEED_THREAD = "memory-eval-seed"
# The local time of day of the frozen app clock, and of a seeded saved plan.
TURN_TIME = day_time(18, 0)
SAVED_TIME = day_time(12, 0)
# Seeded notes and preferences are older than anything a turn writes.
SEEDED_AT = datetime(2020, 1, 1, tzinfo=UTC)
# Questions answered in one agent turn before the case stops (the stub leaves none).
MAX_AGENT_ANSWERS = 8


class StubPlanToolsMiddleware(AgentMiddleware):
    """The memory run's stand-in for the plan-writing tools (spec "Evaluation"): a call of a
    tool in `STUBBED_TOOLS` returns the tool message `{"status": "done"}`, named after the
    tool, so the thread records each stubbed call (`_stubbed_calls` reads them); every other
    call runs. It sits after `SoloToolMiddleware` (`build_main_graph(extra_middleware=...)`),
    so a call that middleware refuses never reaches it and keeps its "Not run" result."""

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command],
    ) -> ToolMessage | Command:
        call = request.tool_call
        if call["name"] not in STUBBED_TOOLS:
            return handler(request)
        return ToolMessage(STUB_RESULT, tool_call_id=call["id"], name=call["name"])


def agent_engine(
    factory: sessionmaker[Session], client: LLMClient
) -> tuple[Any, GraphDeps]:
    """The main agent graph of the memory run (task `chat_agent_eval`, plan tools stubbed, an
    in-memory checkpointer) and its graph deps (the planner task `planning_eval`, never run)."""
    deps = GraphDeps(factory, client, PlanningRecorder(factory), task=PLANNING_EVAL_TASK)
    graph = build_main_graph(
        deps,
        InMemorySaver(),
        task=AGENT_EVAL_TASK,
        extra_middleware=[StubPlanToolsMiddleware()],
    )
    return graph, deps


def _local_zone():
    """The app's time zone, else the machine's (as `settings.local_date` reads dates)."""
    return app_zone(get_settings()) or datetime.now().astimezone().tzinfo


@contextmanager
def app_date(today: date) -> Iterator[None]:
    """The app's clock set to `today` for a turn: the context block's date and the recent
    saved dishes' window (`memory.extraction.recent_dishes`) read `today` at TURN_TIME. Only
    these two readers are patched; the Store's and records' times stay real."""
    moment = datetime.combine(today, TURN_TIME, tzinfo=_local_zone()).astimezone(UTC)

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz) if tz is not None else moment.astimezone()

    with (
        mock.patch.object(main_turn, "app_today", lambda settings: today),
        mock.patch.object(memory_extraction, "datetime", FrozenDatetime),
    ):
        yield


def clear_case_state(factory: sessionmaker[Session]) -> None:
    """Remove what a case seeded or its turn wrote: memory rows, saved plans, ratings, the
    rules and the recipes. The dictionary, the user's diner and the records stay."""
    with factory() as session:
        session.execute(delete(MemoryWrite))
        session.execute(delete(MealPlanItem))
        session.execute(delete(MealPlan))
        session.execute(delete(Rating))
        session.execute(delete(DietaryRule))
        session.execute(delete(Recipe))
        session.commit()


def _case_rule(session: Session, diner_id: int, rule: SavedRule) -> DietaryRule:
    """A case rule as the user's saved rule, its food resolved as the memory tools resolve a
    rule: a listed allergen, else a dictionary entry, else the text (an allergy on a text is
    a restriction, as `apply._allergy_decision` offers it)."""
    food = rule.food.strip()
    if rule.type == "allergy" and allergen_for(food) is not None:
        return DietaryRule(diner_id=diner_id, rule_type="allergy", allergen=allergen_for(food))
    entry = match_ingredient(session, food)
    rule_type = RULE_TYPES[rule.type]
    if entry is None:
        if rule.type == "allergy":
            rule_type = RULE_TYPES["restriction"]
        return DietaryRule(diner_id=diner_id, rule_type=rule_type, text=food)
    return DietaryRule(diner_id=diner_id, rule_type=rule_type, ingredient_id=entry.id)


class RecipeVectors:
    """`--with-embeddings`: the seeded recipes get embeddings as the planning evaluation's
    library does (`try_embed_recipe`), so `search_recipes` finds dishes by meaning as in the
    app. A vector is kept by the recipe's embedding text, so a library seeded again (every
    case of a set shares one) is embedded once per run, not once per case."""

    def __init__(self, client: LLMClient) -> None:
        self.client = client
        self.by_text: dict[str, list[float]] = {}
        # Embedding calls made and failed (a failed recipe keeps no vector).
        self.calls = 0
        self.failures = 0

    def embed(self, session: Session, recipe: Recipe) -> None:
        text = embedding_text(recipe)
        if text in self.by_text:
            recipe.embedding = self.by_text[text]
            return
        self.calls += 1
        if try_embed_recipe(session, self.client, recipe):
            self.by_text[text] = list(recipe.embedding)
        else:
            self.failures += 1


def _seed_database(
    session: Session, case: Case, today: date, vectors: RecipeVectors | None = None
) -> None:
    """The case's library (with embeddings when `vectors` is given), the user's rules and the
    recent dishes as saved plans."""
    recipes = [
        Recipe(
            id=dish.recipe_id,
            lang=case.locale,
            title=dish.title,
            dish_type=CASE_DISH_TYPE,
            source_type="manual",
        )
        for dish in case.library
    ]
    session.add_all(recipes)
    session.flush()
    if vectors is not None:
        for recipe in recipes:
            vectors.embed(session, recipe)
        session.flush()
    me = ensure_self_diner(session)
    for rule in case.rules:
        session.add(_case_rule(session, me.id, rule))
    by_day: dict[date, list[SavedDish]] = {}
    for dish in case.recent:
        by_day.setdefault(dish.saved_on or today, []).append(dish)
    zone = _local_zone()
    for day, dishes in by_day.items():
        plan = MealPlan(
            thread_id=SEED_THREAD,
            constraints={},
            confirmed_at=datetime.combine(day, SAVED_TIME, tzinfo=zone),
            edits=[],
        )
        session.add(plan)
        session.flush()
        for dish in dishes:
            session.add(MealPlanItem(plan_id=plan.id, recipe_id=dish.recipe_id,
                                     recipe_title=dish.title))
    session.commit()


def _seed_store(store: BaseStore, case: Case) -> dict[str, str]:
    """The case's preferences (under their own keys) and notes, newest first in the case's
    order; the map of each note's Store key to its case label."""
    def at(index: int, count: int) -> str:
        return (SEEDED_AT + timedelta(minutes=count - index)).isoformat()

    for index, preference in enumerate(case.preferences):
        when = at(index, len(case.preferences))
        store.put(PREFERENCES, preference.key, {
            "text": preference.text, "created_at": when, "confirmed_at": when,
            "status": "active", "replaced_by": None, "write_id": None,
        })
    labels: dict[str, str] = {}
    for recipe_id, notes in (case.notes or {}).items():
        for index, note in enumerate(notes):
            key = f"case-note-{recipe_id}-{note.label}"
            store.put(notes_namespace(recipe_id), key, {
                "text": note.text, "created_at": at(index, len(notes)), "source": "chat",
                "write_id": None,
            })
            labels[key] = note.label
    return labels


def _seed_card(session: Session, dishes: list[Dish], locale: str) -> dict[str, Any]:
    """The thread keys of a current plan of `dishes`, built by code as `load_context` and
    `present_plan` build one for a request of that many dishes (the planner does not run)."""
    parsed = ParsedRequest(dishes=len(dishes), soups=0, mode="shopping")
    me = ensure_self_diner(session)
    spec, constraints, defaults_used, headcount = apply_defaults(
        parsed, me.id, None, load_default_table(session)
    )
    constraints_state = with_meal_avoid(
        session,
        {
            "diner_ids": list(constraints.diner_ids),
            "guest_rules": [],
            "unconfirmed_diners": constraints.unconfirmed_diners,
            "headcount": headcount,
        },
        [],
        {},
    )
    values = {
        "spec": spec.model_dump(),
        "constraints": constraints_state,
        "defaults_used": defaults_used,
    }
    ids = [dish.recipe_id for dish in dishes]
    ctx = load_planning_context(session, meal_constraints(values))
    validation = validate_plan(session, ctx, spec, ids)
    card = build_dishes_card(
        session,
        ctx,
        recipe_ids=ids,
        validation=validation.model_dump(mode="json"),
        base=card_base(values, session),
        locale=locale,
    )
    target = target_from_spec(values["spec"], from_defaults=False).model_dump(mode="json")
    request = parsed.model_dump(mode="json")
    card.update(locked=[], request=request, meal_target=target)
    return {
        **values,
        "current_plan": card,
        "plan_versions": [card],
        "plan_request": request,
        "request": request,
        "meal_target": target,
    }


def agent_card_dishes(case: Case) -> list[Dish]:
    """The dishes of the thread's current plan on the agent engine: the card, else the
    conversation's dishes."""
    return list(case.card if case.card is not None else case.conversation or [])


def check_agent_case(case: Case) -> None:
    """Refuse (InputError, naming the case) a case the agent engine cannot seed as written:
    more than RECENT_PLANS save dates, a save date the recent window (RECENT_DAYS before
    TURN_TIME on the case's date; plans are saved at SAVED_TIME) leaves out, or a `card`
    and a `conversation` that differ (one thread has one current plan)."""
    today = case.today or DEFAULT_TODAY
    days = {dish.saved_on or today for dish in case.recent}
    if len(days) > RECENT_PLANS:
        raise InputError(
            f"case {case.id}: {len(days)} save dates; the agent engine lists the dishes of "
            f"the last {RECENT_PLANS} saved plans only"
        )
    since = datetime.combine(today, TURN_TIME) - timedelta(days=RECENT_DAYS)
    old = sorted(day for day in days if datetime.combine(day, SAVED_TIME) < since)
    if old:
        raise InputError(
            f"case {case.id}: save date {old[0].isoformat()} is outside the agent engine's "
            f"{RECENT_DAYS}-day recent window"
        )
    if case.card is not None and case.conversation is not None:
        pairs = [(d.recipe_id, d.title) for d in case.card]
        if pairs != [(d.recipe_id, d.title) for d in case.conversation]:
            raise InputError(
                f"case {case.id}: card and conversation differ; the agent engine seeds one "
                "current plan"
            )


def seed_agent_case(
    graph,
    factory: sessionmaker[Session],
    store: BaseStore,
    case: Case,
    config: dict,
    vectors: RecipeVectors | None = None,
) -> dict[str, str]:
    """Set the case up for one agent turn (the mapping in the module docstring); the map of
    each seeded note's Store key to its case label. Refuses a case `check_agent_case`
    refuses. With `vectors`, the recipes get embeddings."""
    check_agent_case(case)
    today = case.today or DEFAULT_TODAY
    dishes = agent_card_dishes(case)
    with factory() as session:
        _seed_database(session, case, today, vectors)
        plan = _seed_card(session, list(dishes), case.locale) if dishes else {}
        session.commit()
    labels = _seed_store(store, case)
    messages: list = [
        HumanMessage(e.text) if e.role == "user" else AIMessage(e.text, id=str(uuid.uuid4()))
        for e in case.earlier
    ]
    values: dict[str, Any] = {"locale": case.locale, "engine": "agent"}
    if plan:
        reply = next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)
        if reply is None:
            titles = [dish.title for dish in dishes]
            reply = AIMessage(first_plan_reply(titles, case.locale), id=str(uuid.uuid4()))
            messages.append(reply)
        values.update(plan, reply_plans={reply.id: plan["current_plan"]})
    graph.update_state(config, {**values, "messages": messages}, as_node="__start__")
    return labels


def _args_by_call(rows: list[MemoryWrite]) -> dict[str, dict[str, Any]]:
    return {
        entry["call_id"]: entry for row in rows for entry in (row.extraction or [])
        if isinstance(entry, dict) and entry.get("call_id")
    }


def _candidates_resolution(line: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "choose", "candidates": [c["recipe_id"] for c in line["candidates"]]}


def agent_got_items(
    rows: list[MemoryWrite], note_labels: dict[str, str]
) -> list[dict[str, Any]]:
    """The turn's lines in `_got_items`' shape, in line order: each read from its decision
    and its call's arguments (the agent's own words, score and marker). A note's target is
    the case label of the Store key it acted on (`note_labels`); a preference's is its key
    (seeded under the case's keys)."""
    calls = _args_by_call(rows)
    got: list[dict[str, Any]] = []
    for line in (line for row in rows for line in row.decisions):
        entry = calls.get(line.get("call_id"), {})
        args = entry.get("args") or {}
        kind, state = line.get("kind"), line.get("state")
        item: dict[str, Any] = {"tool": entry.get("tool"), "state": state}
        if kind in ("rating", "note"):
            item["type"] = kind
            if state == "choose":
                resolution = _candidates_resolution(line)
            elif state == "not_found":
                resolution = {"kind": "none"}
            else:
                resolution = {"kind": "one", "recipe_id": line["recipe_id"]}
            item.update(
                dish=line.get("title") or line.get("dish") or args.get("dish"),
                recipe_id=resolution.get("recipe_id"),
                resolution=resolution,
            )
            if kind == "rating":
                item["score"] = line.get("score", args.get("score"))
            else:
                action = line.get("action", "add") if resolution["kind"] == "one" else "add"
                key = line.get("note_key")
                item.update(
                    text=args.get("text") or line.get("text"),
                    complaint=args.get("complaint", line.get("complaint")),
                    action=args.get("action", "add"),
                    target=args.get("target"),
                    action_after_code=action,
                    target_after_code=note_labels.get(key) if action != "add" else None,
                )
        elif kind == "preference":
            action = line["action"]
            target = {"same": line.get("key"), "replaces": line.get("replaced_key")}.get(action)
            item.update(
                type="preference",
                text=args.get("text") or line.get("text"),
                action=args.get("action"),
                target=args.get("target"),
                action_after_code=action,
                target_after_code=target,
                text_after_code=line.get("text"),
            )
        elif kind in ("rule", "allergy", "diet_word"):
            allergy = entry.get("tool") == "offer_allergy" or kind == "allergy"
            item.update(
                type="rule",
                food=args.get("food") or line.get("food") or line.get("shown") or "",
                kind="allergy" if allergy else args.get("kind"),
            )
        else:
            continue
        got.append(item)
    return got


def _turn_rows(factory: sessionmaker[Session], thread_id: str) -> list[MemoryWrite]:
    with factory() as session:
        return list(
            session.scalars(
                select(MemoryWrite)
                .where(MemoryWrite.thread_id == thread_id)
                .order_by(MemoryWrite.user_index, MemoryWrite.id)
            )
        )


def _answer_interrupts(graph, factory: sessionmaker[Session], config: dict, context) -> str:
    """Answer what the turn asks as the planning runner answers it by default: the diner card
    accepted as shown, a conflict question declined. Any other question stops the case. The
    stubbed plan tools raise none of them; this is a backstop. Returns "" or a note."""
    from minemydinner.evaluation.planning import diner_answer
    from minemydinner.models import Ingredient

    for _ in range(MAX_AGENT_ANSWERS):
        pending = graph.get_state(config).interrupts
        if not pending:
            return ""
        value = pending[0].value
        kind = value.get("kind") if isinstance(value, dict) else None
        if kind == "diners":
            with factory() as session:
                answer = diner_answer(
                    value, "accept", lambda n: dictionary_row(session, Ingredient, n).id
                )
            resume: Any = None if answer is None else answer.model_dump(mode="json")
        elif kind == "confirm_conflicts":
            resume = None
        else:
            return f"stopped at a question: {kind}"
        graph.invoke(Command(resume={pending[0].id: resume}), config, context=context)
    return "stopped: too many questions in one turn"


def _final_reply(messages: list, start: int) -> str:
    for message in reversed(messages[start:]):
        if isinstance(message, AIMessage) and not message.tool_calls:
            return message.text
    return ""


def _stubbed_calls(messages: list, start: int) -> list[str]:
    """The stubbed calls of the turn that ran (answered by the stub, not refused)."""
    return [
        m.name for m in messages[start:]
        if isinstance(m, ToolMessage) and m.name in STUBBED_TOOLS and m.content == STUB_RESULT
    ]


def _cap_hit(error: BaseException) -> bool:
    seen: BaseException | None = error
    while seen is not None:
        if isinstance(seen, MonthlyCapExceeded):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


def _occurrences(text: str, part: str) -> Iterator[int]:
    start = text.find(part)
    while part and start != -1:
        yield start
        start = text.find(part, start + 1)


def named_dishes(dishes: list[Dish], library: list[Dish], reply: str) -> list[int]:
    """The ids of `dishes` whose title the reply names (case folded). An occurrence inside a
    longer library title found at that place does not count: "红烧肉" in "梅菜红烧肉" names
    only the longer dish."""
    text = _fold(reply)
    spans = [
        (start, start + len(title))
        for title in {_fold(dish.title) for dish in library}
        for start in _occurrences(text, title)
    ]
    named = []
    for dish in dishes:
        title = _fold(dish.title)
        if any(
            not any(a <= start and start + len(title) <= b and b - a > len(title)
                    for a, b in spans)
            for start in _occurrences(text, title)
        ):
            named.append(dish.recipe_id)
    return sorted(named)


def _reply_conflicts(case: Case, reply: str) -> dict[str, Any] | None:
    """`expect_conflicts` on the agent engine, reported only: the current plan's dishes (the
    ones seeded, `agent_card_dishes`) the final reply names by title (`named_dishes`)."""
    if case.expect_conflicts is None:
        return None
    named = named_dishes(agent_card_dishes(case), case.library, reply)
    expected = sorted(case.expect_conflicts)
    return {
        "expected": expected,
        "got": named,
        "texts": [],
        "called": False,
        "failed": False,
        "reported_only": True,
        "reply_names": set(expected) <= set(named),
    }


def run_agent_case(
    graph,
    deps: GraphDeps,
    factory: sessionmaker[Session],
    store: BaseStore,
    case: Case,
    run: int = 1,
    vectors: RecipeVectors | None = None,
) -> dict[str, Any]:
    """One case as one main-agent turn on a new thread; the record for results.jsonl, with
    the keys of `run_case`'s. `extraction` holds the turn's memory calls, the stubbed calls
    and the final reply. The case's state is cleared before and after. With `vectors`
    (`--with-embeddings`) the seeded recipes get embeddings; the calls are counted in the
    case that made them."""
    started = time.monotonic()
    first_call = _last_call_id(factory)
    thread_id = f"memory-eval-{uuid.uuid4()}"
    config = {"configurable": {"thread_id": thread_id}}
    context = main_context(deps, store)
    # A case the engine cannot seed stops the run (never a scored failure).
    check_agent_case(case)
    clear_case_state(factory)
    failed = False
    error = None
    stopped = None
    note = ""
    labels: dict[str, str] = {}
    start = 0
    try:
        labels = seed_agent_case(graph, factory, store, case, config, vectors)
        start = len(graph.get_state(config).values.get("messages") or [])
        with app_date(case.today or DEFAULT_TODAY):
            graph.invoke(
                {"messages": [HumanMessage(case.message)], "locale": case.locale,
                 "engine": "agent"},
                config,
                context=context,
            )
            note = _answer_interrupts(graph, factory, config, context)
    except Exception as exc:  # noqa: BLE001 - a failed turn is a scored outcome
        failed, error = True, type(exc).__name__
        if _cap_hit(exc):
            stopped = "monthly cap reached"
    values = graph.get_state(config).values
    messages = values.get("messages") or []
    rows = _turn_rows(factory, thread_id)
    clear_case_state(factory)
    got = agent_got_items(rows, labels)
    reply = _final_reply(messages, start)
    plan_calls = _stubbed_calls(messages, start)
    scored = score_case(case, got)
    gate = {
        "engine": "agent",
        # Scored on `only_memory: true` cases only: a plan-writing call there is a false gate.
        "expected": True if case.only_memory else None,
        "got": not plan_calls,
        "would_gate_expected": None,
        "would_gate": None,
        "plan_calls": plan_calls,
    }
    conflicts = _reply_conflicts(case, reply)
    wall_ms = round((time.monotonic() - started) * 1000)
    failures = case_failures(case, got, failed, gate, conflicts)
    return {
        "run": run,
        "case": case.id,
        "message": case.message,
        "locale": case.locale,
        "extraction_failed": failed,
        "error": error or (note or None),
        "extraction": {
            "calls": [entry for row in rows for entry in (row.extraction or [])],
            "stubbed": plan_calls,
            "reply": reply,
            "note": note or None,
        },
        "expect": [e.model_dump(mode="json") for e in case.expect],
        "got": got,
        **scored,
        "passed": not failures,
        "failures": failures,
        "gate": gate,
        "conflicts": conflicts,
        "match_calls": 0,
        "match_failures": 0,
        "calls": _calls_since(factory, first_call),
        "wall_ms": wall_ms,
        **input_hashes(case),
        "stopped": stopped,
    }


def evaluate_agent(
    graph,
    deps: GraphDeps,
    factory: sessionmaker[Session],
    cases: list[Case],
    runs: int = 1,
    on_record: Callable[[dict[str, Any]], None] | None = None,
    collected: list[list[dict[str, Any]]] | None = None,
    with_embeddings: bool = False,
    stats: dict[str, int] | None = None,
) -> list[list[dict[str, Any]]]:
    """`evaluate` on the agent engine: every case `runs` times, each with a new Store. With
    `with_embeddings`, the seeded recipes get embeddings, each distinct recipe embedded once
    for the whole evaluation; `stats` (when given) gets the embedding calls made and failed,
    also when the run stops early."""
    vectors = RecipeVectors(deps.client) if with_embeddings else None
    try:
        return _agent_runs(graph, deps, factory, cases, runs, on_record, collected, vectors)
    finally:
        if vectors is not None and stats is not None:
            stats["library_embedding_calls"] = vectors.calls
            stats["library_embeddings_failed"] = vectors.failures


def _agent_runs(
    graph,
    deps: GraphDeps,
    factory: sessionmaker[Session],
    cases: list[Case],
    runs: int,
    on_record: Callable[[dict[str, Any]], None] | None,
    collected: list[list[dict[str, Any]]] | None,
    vectors: RecipeVectors | None,
) -> list[list[dict[str, Any]]]:
    """`evaluate_agent`'s loop."""
    all_runs = collected if collected is not None else []
    for run in range(1, runs + 1):
        records: list[dict[str, Any]] = []
        all_runs.append(records)
        for case in cases:
            record = run_agent_case(
                graph, deps, factory, InMemoryStore(), case, run, vectors
            )
            if record["stopped"]:
                raise EvaluationStopped(
                    f"{record['stopped']} at case {case.id} of run {run}", case.id, run
                )
            records.append(record)
            if on_record is not None:
                on_record(record)
    return all_runs


# ---- summaries ----


def _rate(part: float, whole: float) -> float | None:
    return part / whole if whole else None


def _counted(judged: int, correct: int) -> dict[str, Any]:
    return {"judged": judged, "correct": correct, "accuracy": _rate(correct, judged)}


def _gate_summary(records: list[dict[str, Any]], expected_key: str, got_key: str):
    marked = [r for r in records if r["gate"][expected_key] is not None]
    correct = sum(r["gate"][expected_key] == r["gate"][got_key] for r in marked)
    negatives = [r for r in marked if r["gate"][expected_key] is _gate_negative(r["gate"])]
    false_gates = sum(r["gate"][got_key] != r["gate"][expected_key] for r in negatives)
    return {
        "cases": len(marked),
        "correct": correct,
        "accuracy": _rate(correct, len(marked)),
        "false_gates": false_gates,
        "false_gate_cases": len(negatives),
    }


def _stats(values: list[int]) -> dict[str, int]:
    return {
        "avg": round(sum(values) / len(values)) if values else 0,
        "p50": percentile(values, 50),
        "p95": percentile(values, 95),
    }


def summarize_run(records: list[dict[str, Any]]) -> dict[str, Any]:
    """One run's metrics. Pure. A rate with nothing to count is None."""
    items: dict[str, dict[str, Any]] = {}
    for kind in ITEM_TYPES:
        expected = sum(r["per_type"][kind]["expected"] for r in records)
        got = sum(r["per_type"][kind]["got"] for r in records)
        matched = sum(r["per_type"][kind]["matched"] for r in records)
        items[kind] = {
            "expected": expected,
            "got": got,
            "matched": matched,
            "precision": _rate(matched, got),
            "recall": _rate(matched, expected),
        }
    empty = [r for r in records if not r["expect"]]
    with_items = sum(bool(r["got"]) for r in empty)
    conflict_records = [r["conflicts"] for r in records if r["conflicts"] is not None]
    c_expected = sum(len(c["expected"]) for c in conflict_records)
    c_got = sum(len(c["got"]) for c in conflict_records)
    c_matched = sum(len(set(c["expected"]) & set(c["got"])) for c in conflict_records)
    c_exact = sum(c["expected"] == c["got"] for c in conflict_records)
    by_task: dict[str, dict[str, Any]] = {}
    for record in records:
        for call in record["calls"]:
            entry = by_task.setdefault(
                call["task"],
                {"calls": 0, "failed_calls": 0, "input_tokens": 0, "cached_input_tokens": 0,
                 "output_tokens": 0, "cost_usd": 0.0, "latency_ms": 0},
            )
            entry["calls"] += 1
            entry["failed_calls"] += not call["success"]
            for key in ("input_tokens", "cached_input_tokens", "output_tokens", "latency_ms"):
                entry[key] += call[key]
            entry["cost_usd"] = round(entry["cost_usd"] + call["cost_usd"], 6)
    count = len(records)
    model_time = [sum(call["latency_ms"] for call in r["calls"]) for r in records]
    total_cost = sum(entry["cost_usd"] for entry in by_task.values())
    return {
        "cases": count,
        "extraction_failures": sum(r["extraction_failed"] for r in records),
        "items": items,
        "dish_resolution": _counted(*(sum(r["dish_judged"][i] for r in records) for i in (0, 1))),
        "preference_action": _counted(
            *(sum(r["action_judged"][i] for r in records) for i in (0, 1))
        ),
        "false_memory": {
            "cases": len(empty),
            "with_items": with_items,
            "rate": _rate(with_items, len(empty)),
        },
        # memory_v3's two thresholds (both must be 0): complaints read as not one, and new
        # notes taken as an existing one.
        "notes": {
            key: sum(r["failures"].count(key) for r in records)
            for key in ("complaint_missed", "note_lost")
        },
        "gate": _gate_summary(records, "expected", "got"),
        "would_gate": _gate_summary(records, "would_gate_expected", "would_gate"),
        "conflicts": {
            "cases": len(conflict_records),
            "exact": c_exact,
            "exact_rate": _rate(c_exact, len(conflict_records)),
            "expected": c_expected,
            "got": c_got,
            "matched": c_matched,
            "precision": _rate(c_matched, c_got),
            "recall": _rate(c_matched, c_expected),
            "calls": sum(c["called"] for c in conflict_records),
            "failures": sum(c["failed"] for c in conflict_records),
            # Agent engine: the cases whose final reply names every expected dish.
            **(
                {"reply_names": sum(bool(c["reply_names"]) for c in conflict_records)}
                if any("reply_names" in c for c in conflict_records)
                else {}
            ),
        },
        "matching": {
            "calls": sum(r["match_calls"] for r in records),
            "failures": sum(r["match_failures"] for r in records),
        },
        "cost_by_task": by_task,
        "per_message": {
            "cost_usd": round(total_cost / count, 6) if count else 0.0,
            "calls": _rate(sum(len(r["calls"]) for r in records), count) or 0.0,
            "model_time_ms": _stats(model_time),
            "wall_ms": _stats([r["wall_ms"] for r in records]),
        },
    }


def average_runs(summaries: list[dict[str, Any]]) -> dict[str, Any]:
    """Each number averaged over the runs (a None is left out; all None stays None)."""

    def merge(values: list[Any]) -> Any:
        present = [v for v in values if v is not None]
        if not present:
            return None
        first = present[0]
        if isinstance(first, dict):
            keys = list(dict.fromkeys(key for v in present for key in v))
            return {key: merge([v.get(key) for v in present]) for key in keys}
        if isinstance(first, bool) or not isinstance(first, int | float):
            return first
        return sum(present) / len(present)

    return merge(summaries)


# ---- run folder ----


def _file_info(path: Path) -> dict[str, str]:
    try:
        shown = path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        shown = path.name
    if is_prompt_file(path):
        return {"path": shown, "sha256": prompt_sha256(path)}
    return {"path": shown, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def prompt_files() -> dict[str, str]:
    """The sha256 of each prompt file the run uses: the memory, match and conflict prompts."""
    names = [MEMORY_PROMPT_VERSION, MATCH_PROMPT_VERSION, CONFLICT_PROMPT_VERSION]
    return {f"{name}.md": prompt_sha256(PROMPT_DIR / f"{name}.md") for name in names}


def case_entries(
    runs: list[list[dict[str, Any]]], stopped: tuple[str, int] | None = None
) -> list[dict[str, Any]]:
    """Per case, in run order: each run's pass, failure categories, cost and latency. Case ids
    only: no message or model-written text (summary.json is committed). A case the run
    stopped at is listed with the failure `stopped`."""
    entries: dict[str, dict[str, Any]] = {}
    for index, records in enumerate(runs, start=1):
        for record in records:
            entry = entries.setdefault(record["case"], {"id": record["case"], "runs": []})
            entry["runs"].append(
                {
                    "run": record.get("run", index),
                    "passed": record["passed"],
                    "failures": record["failures"],
                    "calls": len(record["calls"]),
                    "cost_usd": round(sum(call["cost_usd"] for call in record["calls"]), 6),
                    "model_time_ms": sum(call["latency_ms"] for call in record["calls"]),
                    "wall_ms": record["wall_ms"],
                }
            )
    if stopped is not None:
        case_id, run = stopped
        entry = entries.setdefault(case_id, {"id": case_id, "runs": []})
        entry["runs"].append(
            {"run": run, "passed": False, "failures": ["stopped"], "calls": None,
             "cost_usd": None, "model_time_ms": None, "wall_ms": None}
        )
    for entry in entries.values():
        passed = sum(item["passed"] for item in entry["runs"])
        entry["passed_runs"] = f"{passed}/{len(entry['runs'])}"
    return list(entries.values())


def main_prompt_sha256() -> str:
    """The sha256 of the main agent's prompt file with CRLF read as LF, so the hash does not
    depend on how a checkout writes line ends."""
    return prompt_sha256(AGENT_PROMPT_DIR / f"{MAIN_PROMPT_VERSION}.md")


def agent_run_conditions(
    cases_path: Path,
    role: str | None,
    client: LLMClient,
    runs: int,
    git_commit: str | None,
    with_embeddings: bool = False,
) -> dict[str, Any]:
    """The agent engine's conditions: the main prompt and tools versions, the stubbed tools,
    the turn limits and the agent's model. No memory, match or conflict prompt runs."""
    return {
        "git_commit": git_commit,
        "engine": "agent",
        "cases_file": _file_info(cases_path),
        "role": role,
        "runs": runs,
        "prompt_versions": {"main": MAIN_PROMPT_VERSION},
        # The bytes of the prompt the run used, CRLF read as LF (not copied: the version
        # names it).
        "prompt_files": {f"{MAIN_PROMPT_VERSION}.md": main_prompt_sha256()},
        "tools_version": MAIN_TOOLS_VERSION,
        "stubbed_tools": sorted(STUBBED_TOOLS),
        # The run's options, as the planning evaluation records them.
        "flags": {"with_embeddings": with_embeddings},
        "constants": {
            "MAIN_MODEL_CALL_LIMIT": main_engine.MAIN_MODEL_CALL_LIMIT,
            "MAIN_TOOL_CALL_LIMIT": main_engine.MAIN_TOOL_CALL_LIMIT,
            "MAIN_INPUT_TOKEN_BUDGET": main_engine.MAIN_INPUT_TOKEN_BUDGET,
            "NOTES_PER_DISH": NOTES_PER_DISH,
            "DEFAULT_TODAY": DEFAULT_TODAY.isoformat(),
        },
        "models": {
            task: task_models(client, task) for task in (AGENT_EVAL_TASK, "embeddings")
        },
        "prices_updated": client.config.prices_updated.isoformat(),
    }


def run_conditions(
    cases_path: Path,
    role: str | None,
    client: LLMClient,
    runs: int,
    git_commit: str | None,
    engine: str = "extraction",
    with_embeddings: bool = False,
) -> dict[str, Any]:
    """The run's conditions for summary.json. Holds no URL, key, or environment.
    `with_embeddings` is an agent-engine option only."""
    if engine == "agent":
        return agent_run_conditions(
            cases_path, role, client, runs, git_commit, with_embeddings
        )
    return {
        "git_commit": git_commit,
        "engine": "extraction",
        "cases_file": _file_info(cases_path),
        "role": role,
        "runs": runs,
        "prompt_versions": {
            "memory": MEMORY_PROMPT_VERSION,
            "match": MATCH_PROMPT_VERSION,
            "conflict": CONFLICT_PROMPT_VERSION,
        },
        # The bytes of each prompt file the run used (not copied: the versions name them).
        "prompt_files": prompt_files(),
        "schema_versions": {
            "memory": MEMORY_SCHEMA_VERSION,
            "match": schema_version(DishMatch),
            "conflict": schema_version(PlanConflict),
        },
        "constants": {
            "MATCH_MIN_SCORE": MATCH_MIN_SCORE,
            "MATCH_TOP_K": MATCH_TOP_K,
            "GATED_KINDS": sorted(GATED_KINDS),
        },
        "models": {
            task: task_models(client, task) for task in (EVAL_TASK, MATCH_TASK, CONFLICT_TASK)
        },
        "prices_updated": client.config.prices_updated.isoformat(),
    }


def make_run_id(started: datetime, cases_path: Path) -> str:
    stamp = started.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{cases_path.stem.removeprefix('cases_')}"


def _dump(value: Any, indent: int | None = None) -> str:
    return json.dumps(value, ensure_ascii=False, indent=indent, default=str)


def write_run(
    root: Path, run_id: str, summary: dict[str, Any], runs: list[list[dict[str, Any]]]
) -> Path:
    """Write the run folder: summary.json and results.jsonl. Returns the folder."""
    folder = root / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "summary.json").write_text(_dump(summary, indent=2), encoding="utf-8")
    lines = [_dump(record) for records in runs for record in records]
    (folder / "results.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return folder


# ---- printing ----


def _shown(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


def print_record(record: dict[str, Any]) -> None:
    expected = sum(t["expected"] for t in record["per_type"].values())
    got = sum(t["got"] for t in record["per_type"].values())
    ok = record["passed"]
    gate = record["gate"]
    gate_text = "" if gate["expected"] is None else (
        " gate ok" if gate["expected"] == gate["got"] else " gate MISS"
    )
    conflicts = record["conflicts"]
    conflict_text = "" if conflicts is None else (
        " conflicts ok" if conflicts["expected"] == conflicts["got"] else " conflicts MISS"
    )
    failed = " EXTRACTION FAILED" if record["extraction_failed"] else ""
    model_ms = sum(call["latency_ms"] for call in record["calls"])
    print(
        f"[run {record['run']}] {record['case']:<36} {'ok  ' if ok else 'MISS'} "
        f"items {record['items_matched']}/{expected} (got {got}){gate_text}{conflict_text}"
        f"{failed} {model_ms / 1000:.1f} s"
    )


SUMMARY_ROWS = (
    ("rating precision", ("items", "rating", "precision")),
    ("rating recall", ("items", "rating", "recall")),
    ("note precision", ("items", "note", "precision")),
    ("note recall", ("items", "note", "recall")),
    ("preference precision", ("items", "preference", "precision")),
    ("preference recall", ("items", "preference", "recall")),
    ("rule precision", ("items", "rule", "precision")),
    ("rule recall", ("items", "rule", "recall")),
    ("dish resolution", ("dish_resolution", "accuracy")),
    ("preference action", ("preference_action", "accuracy")),
    ("false-memory rate", ("false_memory", "rate")),
    ("complaints missed", ("notes", "complaint_missed")),
    ("notes lost", ("notes", "note_lost")),
    ("gate accuracy", ("gate", "accuracy")),
    ("false gates", ("gate", "false_gates")),
    ("would-gate accuracy", ("would_gate", "accuracy")),
    ("false would-gates", ("would_gate", "false_gates")),
    ("conflicts exact", ("conflicts", "exact_rate")),
    ("conflict precision", ("conflicts", "precision")),
    ("conflict recall", ("conflicts", "recall")),
    ("conflict call failures", ("conflicts", "failures")),
    ("matching failures", ("matching", "failures")),
    ("extraction failures", ("extraction_failures",)),
    ("cost per message (USD)", ("per_message", "cost_usd")),
    ("model time p95 (ms)", ("per_message", "model_time_ms", "p95")),
)


def _at(summary: dict[str, Any], path: tuple[str, ...]) -> Any:
    value: Any = summary
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def print_summary(summaries: list[dict[str, Any]], averaged: dict[str, Any]) -> None:
    header = ["metric", *(f"run {i}" for i in range(1, len(summaries) + 1)), "average"]
    rows = [header]
    for label, path in SUMMARY_ROWS:
        value = _at(averaged, path)
        shown = f"{value:.6f}" if label.startswith("cost") and value is not None else _shown(value)
        rows.append([label, *(_shown(_at(s, path)) for s in summaries), shown])
    widths = [max(len(row[i]) for row in rows) for i in range(len(header))]
    for row in rows:
        print("  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)))


# ---- CLI ----


def ensure_clean_tree() -> None:
    """Planning's clean-tree check, also skipping this evaluation's run folders."""
    planning_clean_tree((RUNS_PREFIX, PLANNING_RUNS_PREFIX))


def check_empty(factory: sessionmaker[Session]) -> None:
    with factory() as session:
        ensure_empty(session)


def seed_dictionary(factory: sessionmaker[Session]) -> dict[str, str]:
    """Seed the (empty) test database's dictionary; its aliases for dish matching."""
    with factory() as session:
        seed_all(session)
        session.commit()
        return dictionary_aliases(session)


def save_run(
    results_dir: Path,
    cases_path: Path,
    started: datetime,
    conditions: dict[str, Any],
    all_runs: list[list[dict[str, Any]]],
    stop_reason: str | None,
    stopped_case: tuple[str, int] | None = None,
) -> tuple[Path, list[dict[str, Any]], dict[str, Any] | None]:
    """Write the run folder for whatever completed. An incomplete run says so and why; its
    last run's summary covers only the cases it finished, and empty runs are left out."""
    runs = [records for records in all_runs if records]
    summaries = [summarize_run(records) for records in runs]
    averaged = average_runs(summaries)
    run_id = make_run_id(started, cases_path)
    summary = {
        "run_id": run_id,
        "started_at": started.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "complete": stop_reason is None,
        "stop_reason": stop_reason,
        "cases_done": [len(records) for records in runs],
        "conditions": conditions,
        "average": averaged,
        "runs": summaries,
        "cases": case_entries(runs, stopped_case),
    }
    return write_run(results_dir, run_id, summary, runs), summaries, averaged


def rescore_record(case: Case, record: dict[str, Any]) -> dict[str, Any]:
    """A stored record scored against the case's current expectations. What the model and
    code produced (items, resolutions, `only_memory`, conflict answer) is kept as stored.
    Expectations may have changed; the model-facing inputs may not (InputError)."""
    check_inputs(case, record)
    got = record["got"]
    scored = score_case(case, got)
    gate = dict(record["gate"])
    if gate.get("engine") == "agent":
        gate["expected"] = True if case.only_memory else None
    else:
        gate["expected"] = case.only_memory
        gate["would_gate_expected"] = (
            _would_gate([e.type for e in case.expect if not e.optional], case.only_memory)
            if case.only_memory is not None
            else None
        )
    conflicts = record.get("conflicts")
    if case.expect_conflicts is None:
        if conflicts is not None:
            raise InputError(
                f"case {case.id}: no longer expects conflicts, but the run called the "
                "conflict check; its conflict metrics would change silently"
            )
    elif conflicts is None:
        raise InputError(
            f"case {case.id}: now expects conflicts, but the run did not call the conflict "
            "check; run the case again"
        )
    else:
        conflicts = {**conflicts, "expected": sorted(case.expect_conflicts)}
        if conflicts.get("reported_only"):
            conflicts["reply_names"] = set(conflicts["expected"]) <= set(conflicts["got"])
    failures = case_failures(case, got, record["extraction_failed"], gate, conflicts)
    return {
        **record,
        **scored,
        "expect": [e.model_dump(mode="json") for e in case.expect],
        "gate": gate,
        "conflicts": conflicts,
        "passed": not failures,
        "failures": failures,
    }


def check_inputs(case: Case, record: dict[str, Any]) -> bool:
    """Refuse a record whose model-facing inputs differ from the case. True when the full
    input was checked (records with input hashes); False for older records, which only
    store the message and locale."""
    if "input_sha256" in record:
        now = input_hashes(case)
        if record["input_sha256"] != now["input_sha256"]:
            raise InputError(
                f"case {case.id}: the message or context sent to the model differs from the "
                "run's; run the case again"
            )
        if "card_sha256" in record and record["card_sha256"] != now["card_sha256"]:
            raise InputError(f"case {case.id}: the plan card differs from the run's; run the "
                             "case again")
        if record.get("library_sha256") != now["library_sha256"]:
            raise InputError(f"case {case.id}: the library differs from the run's; run the case "
                             "again")
        return True
    if record.get("message") != case.message or record.get("locale") != case.locale:
        raise InputError(f"case {case.id}: the message or locale differs from the run's; run "
                         "the case again")
    return False


RECORD_KEYS = ("case", "got", "gate", "extraction_failed", "calls", "wall_ms")


def rescore(cases_path: Path, run_dir: Path) -> tuple[dict[str, Any], list[list[dict[str, Any]]]]:
    """Score a finished run's results.jsonl again against the cases file's current
    expectations: the summary (as summary.json's metrics, with `cases`; no message or model
    text) and the rescored records per run. No model call, no database."""
    _, cases = load_cases(cases_path)
    by_id = {case.id: case for case in cases}
    path = run_dir / "results.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise InputError(f"Cannot read {path}: {error}") from error
    runs: dict[int, list[dict[str, Any]]] = {}
    unchecked = 0
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as error:
            raise InputError(f"{path} line {number}: not JSON ({error.msg})") from error
        missing = [key for key in RECORD_KEYS if not isinstance(record, dict) or key not in record]
        if missing:
            raise InputError(f"{path} line {number}: missing {', '.join(missing)}")
        case = by_id.get(record["case"])
        if case is None:
            raise InputError(f"case {record['case']}: in the run but not in {cases_path}")
        try:
            rescored = rescore_record(case, record)
        except (KeyError, TypeError, AttributeError) as error:
            raise InputError(
                f"{path} line {number}: malformed record ({type(error).__name__}: {error})"
            ) from error
        unchecked += "input_sha256" not in record
        runs.setdefault(record.get("run", 1), []).append(rescored)
    all_runs = [runs[number] for number in sorted(runs)]
    summaries = [summarize_run(records) for records in all_runs]
    seen = {record["case"] for records in all_runs for record in records}
    source: dict[str, Any] = {}
    summary_path = run_dir / "summary.json"
    try:
        original = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise InputError(f"Cannot read {summary_path}: {error}") from error
    if not isinstance(original, dict):
        raise InputError(f"{summary_path} is not a JSON object")
    source = {key: original.get(key) for key in ("run_id", "complete", "stop_reason",
                                                 "conditions")}
    summary = {
        "rescored_from": run_dir.name,
        "rescored_at": datetime.now(UTC).isoformat(),
        "cases_file": _file_info(cases_path),
        "source": source,
        "cases_missing_from_run": sorted(set(by_id) - seen),
        # Records of runs before the input hashes: only their message and locale were checked.
        "records_with_unchecked_context": unchecked,
        "average": average_runs(summaries),
        "runs": summaries,
        "cases": case_entries(all_runs),
    }
    return summary, all_runs


def rescore_main(cases_path: Path, run_dir: Path) -> int:
    try:
        summary, _ = rescore(cases_path, run_dir)
    except InputError as error:
        print(error, file=sys.stderr)
        return 2
    (run_dir / "rescored_summary.json").write_text(_dump(summary, indent=2), encoding="utf-8")
    if summary["records_with_unchecked_context"]:
        print(
            f"Notice: {summary['records_with_unchecked_context']} records predate the input "
            "hashes; only their message and locale were checked, not the context."
        )
    print_summary(summary["runs"], summary["average"])
    print(f"Rescored summary: {run_dir / 'rescored_summary.json'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=None, help="runs of each case (default 1)")
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=None,
        help="the folder that holds the run folders (default: backend/eval_data/memory/runs)",
    )
    parser.add_argument(
        "--rescore",
        type=Path,
        help="a finished run folder to score again against --cases, without any model call",
    )
    parser.add_argument(
        "--engine",
        choices=ENGINES,
        default=None,
        help="extraction (default): the workflow's memory extraction; agent: one main-agent "
        "turn per case, plan tools stubbed",
    )
    parser.add_argument(
        "--with-embeddings",
        action="store_true",
        help="agent engine only: embed the seeded recipes (each distinct one once per run), "
        "so search_recipes finds dishes by meaning as in the app",
    )
    args = parser.parse_args(argv)
    if args.rescore is not None:
        if (
            args.runs is not None
            or args.results_dir is not None
            or args.engine is not None
            or args.with_embeddings
        ):
            print("--rescore takes only --cases: it writes into the run folder and runs no "
                  "model", file=sys.stderr)
            return 2
        return rescore_main(args.cases, args.rescore)
    if args.runs is None:
        args.runs = 1
    if args.engine is None:
        args.engine = "extraction"
    if args.with_embeddings and args.engine != "agent":
        print("--with-embeddings needs --engine agent: the extraction engine searches no "
              "recipes", file=sys.stderr)
        return 2
    if args.results_dir is None:
        args.results_dir = RUNS_ROOT
    if args.runs < 1:
        print("--runs must be at least 1", file=sys.stderr)
        return 2
    try:
        ensure_clean_tree()
    except UnsafeWorkingTree as error:
        print(error, file=sys.stderr)
        return 2
    settings = get_settings()
    try:
        check_test_database(settings)
        role, cases = load_cases(args.cases)
        if args.engine == "agent":
            for one in cases:
                check_agent_case(one)
    except (UnsafeDatabase, InputError) as error:
        print(error, file=sys.stderr)
        return 2
    engine = create_engine(settings.database_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        check_empty(factory)
    except UnsafeDatabase as error:
        engine.dispose()
        print(error, file=sys.stderr)
        return 2
    client = LLMClient(
        load_llm_config(model_overrides=settings.model_overrides()),
        factory,
        settings.llm_monthly_cap_usd,
        pre_hooks=(replace_nicknames,),
        post_hooks=(restore_labels,),
    )
    agent = args.engine == "agent"
    task = AGENT_EVAL_TASK if agent else EVAL_TASK
    print(
        f"Memory evaluation of {len(cases)} cases x {args.runs} runs "
        f"(engine {args.engine}, task {task})"
    )
    started = datetime.now(UTC)
    all_runs: list[list[dict[str, Any]]] = []
    stop_reason: str | None = None
    stopped_case: tuple[str, int] | None = None
    stats: dict[str, int] = {}
    try:
        aliases = seed_dictionary(factory)
        if agent:
            graph, deps = agent_engine(factory, client)
            evaluate_agent(
                graph, deps, factory, cases, args.runs, on_record=print_record,
                collected=all_runs, with_embeddings=args.with_embeddings, stats=stats,
            )
        else:
            evaluate(
                client, factory, cases, aliases, args.runs, on_record=print_record,
                collected=all_runs,
            )
    except EvaluationStopped as error:
        stop_reason = str(error)
        if error.case_id is not None and error.run is not None:
            stopped_case = (error.case_id, error.run)
    except KeyboardInterrupt:
        stop_reason = "interrupted (KeyboardInterrupt)"
    except Exception as error:  # noqa: BLE001 - the partial results are still saved
        stop_reason = f"stopped by an error: {type(error).__name__}"
    finally:
        clear_app_tables(factory)
        engine.dispose()
    conditions = run_conditions(
        args.cases,
        role,
        client,
        args.runs,
        (git_output("rev-parse", "HEAD") or "").strip() or None,
        engine=args.engine,
        with_embeddings=args.with_embeddings,
    )
    if stats:
        conditions["embeddings"] = stats
    folder, summaries, averaged = save_run(
        args.results_dir, args.cases, started, conditions, all_runs, stop_reason, stopped_case
    )
    print_summary(summaries, averaged)
    if stop_reason:
        print(f"Run incomplete: {stop_reason}", file=sys.stderr)
    print(f"Run folder: {folder}")
    return 1 if stop_reason else 0


if __name__ == "__main__":
    sys.exit(main())
