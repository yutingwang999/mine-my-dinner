# Main agent memory (plan 2b) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The main agent writes the user's lasting taste (ratings, notes, rules, offered allergies, preferences) through its own tools, shown as today's memory items, with offered allergies counting at once and new rules fixing the current plan in the same turn; the memory sets run on the agent engine.

**Architecture:**
- A new module `agent/main/tools_memory.py` holds six memory tools. They write into one `MemoryWrite` row per turn, one decision per call, idempotent per tool call id, reusing the writes and decisions of `memory/apply.py`.
- Offered allergies reach every plan path through a context-variable scope (like `labels_scope`) that `load_planning_context` reads. Only agent paths open the scope, so the workflow is unchanged.
- `save_rule` and `offer_allergy` remove the current plan's unlocked rule breakers through `condition_change`, as `change_conditions` does. `check_guarantees` stops exempting conflicts with a rule this turn wrote.
- In one message, a rule or allergy call runs before any other plan-writing call, which is refused and called again in the next message. The tools of one message share one state snapshot, so a plan tool cannot see a rule tool's removal in the same message. Ratings, notes and preferences touch no state key and run beside anything. Memory writes of one thread are serialized.
- The context block gains the user's rules, preferences, recent saved dishes and notes. The prompt is `main_v4`.
- `evaluation/memory.py` gains `--engine agent` with plan-writing tools stubbed.

**Tech Stack:** FastAPI, LangGraph 1.2 / langchain 1.4 (`create_agent`, `AgentMiddleware`, `ToolRuntime`), LangGraph Store, SQLAlchemy, pydantic, pytest.

**Spec:** `docs/superpowers/specs/2026-12-06-phase-1-main-agent-memory-design.md`. Parent: `docs/superpowers/specs/2026-12-05-phase-1-main-agent-design.md` ("Tools", Memory paragraph). Code map facts used below (file:line on this branch's start):
- `ToolNode` runs one message's tool calls in parallel threads.
- `SoloToolMiddleware` (`agent/main/turn.py:301`), `SOLO_TOOLS` / `PLAN_WRITING_TOOLS` (`turn.py:53-64`).
- `MainDeps` (`agent/main/state.py:154`) has no Store.
- `load_planning_context(session, constraints)` (`planning/context.py:71`) is the one function every rule check goes through.
- `MemoryWrite` (`models/memory.py:11`) has no tool-call column.
- `_memory_event` (`api/chat.py:505`) emits memory items only from the workflow job.

## Global Constraints

- **The workflow engine is unchanged.** With `CHAT_ENGINE` unset or `workflow`, behaviour, events, prompts and records are as before. This includes the memory job, `memory_v3`, `match_v1` and `conflict_v1`. Shared helpers keep their workflow behaviour; workflow tests do not change.
- **Every memory write is visible and undoable:**
  - Each tool call that writes adds one decision to the turn's `MemoryWrite` row.
  - Every decision carries the keys `memory/lines.py` needs for undo, choose and confirm.
  - Decisions are those of `memory/apply.py`: `apply_rating`, `apply_note`, `note_actions`, `_preference_decision`, `_allergy_decision`, `_rule_decision` and the `choose` shape.
- **An allergy is never saved without the user's confirmation.** `save_rule` refuses `kind` "allergy"; `offer_allergy` writes an `offered` line only.
- **An offered allergy counts as the user's hard rule in its thread** while its line is `offered` (spec "The offered allergy"). It is read from the thread's `MemoryWrite` rows each time, never copied into the graph state.
- **A rule or allergy written in a turn fixes the current plan in that turn** (spec "A new rule against the current plan", approach A):
  - code removes unlocked breakers;
  - locked dishes stay as `kept_conflicts`;
  - the target is unchanged;
  - undo, refuse and confirm never put dishes back.
- **Memory before the plan:** a plan is never made or changed in a message that also writes a rule or allergy. The rule call runs; the plan call is refused with "Not run: call this after the memory tools have returned" and the agent calls it again in the next message. This is a ruling on the spec's "code runs every memory call of a message first": the tools of one message share one state snapshot, so a plan call in the same message would not see the rule. The cost is one extra model call in that case only.
- **No line written twice:** a memory call that runs again (resume after an interrupt) returns its earlier decision and writes nothing.
- **Frozen prompts are never edited.** `main_v1` to `main_v3` are frozen. The new prompt is `agent/prompts/main_v4.md`: `main_v3` plus a "Memory" section, with one `main_v3` line changed (the `change_diners` line no longer takes the user's own lasting rules).
- **Labels only** in tool payloads and the context block: "Diner N", dish titles, note labels n1…, preference keys. No personal names; no Store note keys shown to the model.
- **The guarantees stay:**
  - no rule-breaking or unknown-allergen dish enters without confirmation;
  - library recipes only;
  - saving is blocked by open conflicts.
- **Python:**
  - Use the interpreter from `.vscode/settings.json` (read it; today `C:/Users/sunyu/.conda/envs/python31318/python.exe`, written `$py` below).
  - Run pytest from `backend/`, one pytest process at a time (never two), on the test database only.
  - No new packages; no database migration (the tool call id lives inside the decision dicts).
- **Secrets and private files:**
  - Never read, print or edit `.env`; never print database URLs.
  - Subagents do not open `docs/private/`, files named `*heldout*`, or `backend/eval_data` (except `eval_data/memory/cases_dev.yaml`, the planning development scenario files and `runs/`).
  - Subagents run no paid evaluation.
- **Repo and process:**
  - Repo files are in English. Chinese is allowed only in test inputs, prompt examples and dictionary names.
  - The user runs every repo-changing git command; commit subjects are one short line.
  - After each task, deferred review findings go to `docs/phase-1-carryover.md`, section "Deferred from the main agent memory plan" (created by Task 1).

## Review Focus

1. **"我对花生过敏，帮我做个晚饭" with `offer_allergy` and `make_plan` in one message:** `make_plan` is refused, the allergy is offered, and the next message's plan has no peanut dish. This includes the planner's own search tool, which runs in pool threads (Task 1 `test_offered_allergy_reaches_the_planner`; Task 4 `test_rule_call_goes_before_make_plan`).
2. **A turn resumed after the diner card or a conflict confirmation:** no second line, no second note or rating (Task 4 `test_resume_writes_no_second_line`).
3. **Refusing an offered allergy:** a later plan may hold the dish again. Confirming it saves one rule, and the rule is counted once, not twice (Task 1 `test_refused_offer_stops_counting`, `test_confirmed_offer_counts_once`).
4. **A hand edit through the API on an agent thread while an offer waits:** adding a peanut dish raises the conflict confirmation (Task 1 `test_hand_add_sees_offered_allergy`).
5. **A note whose `target` is a label of another dish, or an unknown label:** written as `add`, never replacing the wrong note (Task 2 `test_note_target_of_another_dish_adds`).

---

### Task 1: Store on the agent, offered allergies in every rule check

**Files:**
- Create: `backend/minemydinner/agent/main/offered.py`
- Modify:
  - `backend/minemydinner/agent/main/state.py` (`MainDeps`)
  - `backend/minemydinner/agent/main/engine.py` (`main_context`, middleware list)
  - `backend/minemydinner/agent/main/turn.py` (a scope opened around every tool call and model call, `FinishTurnMiddleware`'s guarantee check)
  - `backend/minemydinner/planning/context.py` (`load_planning_context`)
  - `backend/minemydinner/api/chat.py` (`main_engine` passes the store)
  - `backend/minemydinner/api/plan_edits.py` (hand edits on agent threads open the scope)
  - `backend/minemydinner/evaluation/planning.py` (`main_context` call)
- Test: `backend/tests/test_main_offered.py`; `backend/tests/test_main_engine.py` (the `env` fixture gets an `InMemoryStore`)
- Docs: `docs/phase-1-carryover.md`: a new empty section "## Deferred from the main agent memory plan" after "Deferred from the dish counts plan", plus its row in the counts table.

**Interfaces:**
- Produces:
  - `MainDeps.store: BaseStore`, a new required field;
  - `main_context(deps: GraphDeps, store: BaseStore) -> MainDeps`;
  - in `agent/main/offered.py`:
    - `offered_rules(session: Session, thread_id: str) -> tuple[RuleRef, ...]`: the user's (`diner:{self id}`) rules from every decision of the thread's `MemoryWrite` rows with `kind == "allergy"` and `state == "offered"`. The shape is that of `memory/lines.py` `_offered_rule`: allergen → `RuleRef(key, "allergy", allergen, None, None)`; ingredient → `RuleRef(key, "allergy", None, ingredient_id, None)`; text → `RuleRef(key, "dietary restriction", None, None, food)`.
    - `offered_scope(thread_id: str)`: a context manager that sets a `ContextVar` holding the thread id.
    - `current_offered_thread() -> str | None`.
  - `load_planning_context` appends `offered_rules(session, thread_id)` when `current_offered_thread()` is set and the self diner is in `constraints.diner_ids`. It skips any offered rule equal to a saved rule of the user (same type, allergen, ingredient id or folded text).

- [ ] **Step 1: Write the failing tests** in `test_main_offered.py`, all on an agent thread with a self diner and a `MemoryWrite` row holding an `offered` peanut allergy decision for the thread:
  - `test_offered_rules_read_from_lines`: `offered_rules` gives one `RuleRef` with `rule_type == "allergy"` and `allergen == "peanut"`; a `declined` or `confirmed` line gives none.
  - `test_scope_adds_offered_rules`: inside `offered_scope(thread)`, `load_planning_context(session, MealConstraints(diner_ids=(me,)))` has the rule; outside the scope it does not.
  - `test_offered_allergy_reaches_the_planner`: through the `env` fixture of `test_main_engine.py`, a scripted `make_plan` whose planner proposes a peanut dish fails validation and retries; the final plan holds no peanut dish.
  - `test_search_marks_offered_allergy_blocked`: `search_recipes` marks the peanut dish `blocked`.
  - `test_refused_offer_stops_counting`: after `confirm_line(..., accept=False)` the rule is gone from the scope's context.
  - `test_confirmed_offer_counts_once`: after `confirm_line(..., accept=True)` exactly one peanut rule is in the context.
  - `test_hand_add_sees_offered_allergy`: `POST` a hand add of the peanut dish on an agent thread returns the conflict confirmation.
  - `test_workflow_context_ignores_offered_lines`: a workflow thread with the same row; the workflow's planning context has no offered rule.
- [ ] **Step 2: Run them; they fail** (`$py -m pytest tests/test_main_offered.py -q`).
- [ ] **Step 3: Implement.**
  - The thread id comes from `get_config()["configurable"]["thread_id"]` inside graph runs.
  - Open `offered_scope` in a middleware `wrap_tool_call` and `wrap_model_call`, placed with `LabelsMiddleware`. The planner sub-flow's pool threads must see it: check that the context variable propagates, or pass it explicitly.
  - `FinishTurnMiddleware`'s guarantee check runs inside the scope.
  - In `api/plan_edits.py`, open the scope when `thread_engine(...) == "agent"`.
  - Every `main_context(deps)` caller passes the store: the chat API's `runtime.store`; the planning evaluation's `InMemoryStore()`.
- [ ] **Step 4: Run the tests and the full backend suite; they pass.**
- [ ] **Step 5: Commit** (user): `git add` the files above; `git commit -m "feat: offered allergies count on agent threads"`.

### Task 2: The memory tools

**Files:**
- Create: `backend/minemydinner/agent/main/tools_memory.py`
- Modify:
  - `backend/minemydinner/agent/main/tools.py` (`MEMORY_TOOLS` into `ALL_TOOLS`)
  - `backend/minemydinner/agent/main/turn.py` (`MEMORY_TOOLS_NAMES`)
- Test: `backend/tests/test_main_memory_tools.py`

**Interfaces:**
- Consumes: `MainDeps.store` (Task 1); `memory/apply.py` `apply_rating`, `apply_note`, `note_actions`, `NoteAction`, `_preference_decision`, `_allergy_decision`, `_rule_decision`; `memory/extraction.py` `RatingItem`, `NoteItem`, `PreferenceItem`, `RuleItem`, `labelled_dish_notes`, `recent_dishes`; `seed.ensure_self_diner`.
- Produces:
  - **Tool names:** `MEMORY_TOOL_NAMES = frozenset({"save_rating", "save_note", "save_rule", "offer_allergy", "save_preference", "ask_which_dish"})`, exported from `tools_memory.py`.
  - **Arguments:**
    - `save_rating(recipe_id: int, score: int 1..5)`;
    - `save_note(recipe_id: int, text: str 1..200, complaint: bool, action: "add"|"same"|"replaces", target: str | None)`;
    - `save_rule(food: str 1..40, kind: "restriction"|"dislike")`;
    - `offer_allergy(food: str 1..40)`;
    - `save_preference(text: str 1..80, action, target: str | None)`;
    - `ask_which_dish(kind: "rating"|"note", dish: str, candidates: list[int], score: int | None, text: str | None, complaint: bool | None)`.
  - **`ask_which_dish` lines:** with 2 or more candidates it writes today's `choose` line. With an empty list it writes `{"kind": kind, "state": "not_found", "dish": dish}`.
  - **The turn's row:** `turn_write(session, thread_id: str, user_index: int, message: str, locale: str, model: str) -> MemoryWrite` finds or creates the row for `(thread_id, user_index)`, with `prompt_version=MAIN_PROMPT_VERSION`.
  - **Appending:** `append_decision(session, row, call_id: str, call: dict, decision: dict) -> dict` puts `call_id` on the decision. If a decision with that `call_id` exists, it returns that decision and writes nothing. It reassigns `row.decisions` and `row.extraction` (a list of `{"call_id", "tool", "args"}`) as new lists, then commits.
  - **`user_index`** is the count of `HumanMessage`s in `runtime.state["messages"]` minus 1.
  - **Result to the model:** `{"line": decision without Store keys or call_id}`, or `{"error": "not_in_library" | "use_offer_allergy" | "too_few_candidates"}` with nothing written.
  - **Labels:** note labels (`target`) are resolved against `labelled_dish_notes(store, dishes)` over the current plan's dishes plus `recent_dishes`, in that listing order, which is the same listing Task 5 shows the model. Preference `target` is the preference key.

- [ ] **Step 1: Write the failing tests** in `test_main_memory_tools.py` (scripted model through the `env` fixture; the Store is the fixture's `InMemoryStore`):
  - `test_rating_writes_one_line`: `save_rating(recipe_id=veg, score=2)` writes a row whose decisions equal one `apply_rating`-shaped line (`state "applied"`, `score 2`), and a `Rating` row exists.
  - `test_two_calls_append_in_order`: `save_rating` and `save_note` on the same dish in one message give one row with two decisions in call order.
  - `test_note_same_and_replaces_by_label`: with an existing note shown as `n1`, `action "replaces", target "n1"` replaces it, and `action "same"` gives `state "known"`.
  - `test_note_target_of_another_dish_adds`: a label of another dish, or "n9", writes `action "add"`.
  - `test_rule_and_diet_word`: `save_rule("香菜", "dislike")` writes `applied`; a second call writes `known`; a diet word ("素食") writes `hint`.
  - `test_save_rule_refuses_allergy`: `kind "allergy"` is rejected by the schema, or returns `use_offer_allergy`; nothing is written.
  - `test_offer_allergy_offered_and_known`: `offered` with no saved rule; `known` when a covering rule is saved.
  - `test_preference_add_same_replaces`.
  - `test_ask_which_dish_choose_then_pick`: the line is `choose` with candidates; `choose_line(...)` then writes the rating.
  - `test_unknown_recipe_is_refused`: `save_rating(recipe_id=99999)` returns `not_in_library`; no row.
  - `test_lines_undo`: `undo_line` works on each applied line written by the tools.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement** the tools as `@tool` functions with `ToolRuntime[MainDeps]`. Each commits its own session. Rule decisions use `ensure_self_diner` and the user's saved rules, as `apply_extraction` does.
- [ ] **Step 4: Run the tests and the full backend suite; they pass.**
- [ ] **Step 5: Commit** (user): `git commit -m "feat: memory tools for the main agent"`.

### Task 3: A new rule fixes the current plan; the guarantee check follows

**Files:**
- Modify:
  - `backend/minemydinner/agent/main/tools_memory.py` (`save_rule`, `offer_allergy`)
  - `backend/minemydinner/agent/main/turn.py` (`check_guarantees`, `_open_conflicts`)
- Test: `backend/tests/test_main_memory_rules.py`; `backend/tests/test_main_changes.py`

**Interfaces:**
- Consumes:
  - `condition_change(session, values, *, target=current_target(values), locale=...)` and `condition_update(state, change)` from `tools_conditions.py`;
  - `condition_payload(change)`;
  - `memory_rule_targets(decisions)`.
- Produces:
  - **Plan changes:**
    - When the decision is `applied` / `offered` / `known` and the thread has a current plan, `save_rule` and `offer_allergy` run `condition_change` with unchanged conditions and target.
    - If any dish was removed, they return `Command(update={**condition_update(...), "messages": [tool_message(runtime, {"line": ..., **condition_payload(change)})]})`.
    - Otherwise they return the line and any `kept_conflicts`, with no plan version.
    - `hint` and `not_found` touch no plan.
  - **Guarantee check:** `check_guarantees(session, values, before=None, new_rules: set[tuple] = frozenset())`. Conflicts whose rule target is in `new_rules` are not dropped by rule (a); rule (b), for locked kept dishes, is unchanged. `FinishTurnMiddleware` passes `memory_rule_targets` of this turn's `MemoryWrite` decisions in states `applied` and `offered`.

- [ ] **Step 1: Write the failing tests:**
  - `test_rule_removes_unlocked_breaker`: on a plan with a pork dish, `save_rule("猪肉", "restriction")` removes it; the result has `removed` with that dish, `count_gaps` 1, a new `plan_versions` entry; the target is unchanged.
  - `test_offered_allergy_removes_breaker`: the same with `offer_allergy("花生")` and a peanut dish.
  - `test_locked_breaker_is_kept`: a hand-added pork dish stays; it appears in `kept_conflicts`.
  - `test_no_plan_no_change`: without a plan, the line only.
  - `test_known_rule_still_fixes_plan`: a rule already saved before this turn, but a breaker on the plan (kept earlier under the old exemption), is removed.
  - `test_guarantee_counts_conflict_with_new_rule` (in `test_main_changes.py`): `check_guarantees` with `new_rules` holding the rule's target reports `unconfirmed_rule` for an unlocked breaker that was on the plan before; without `new_rules` it does not.
  - `test_undo_does_not_restore_dishes`: undoing the rule line leaves the plan as it is.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.** `save_rule` and `offer_allergy` count as plan-writing tools for the order of Task 4. Two of them in one message: only the first runs; the second is refused and called again, so each sees the plan the other left.
- [ ] **Step 4: Run the tests and the full backend suite; they pass.**
- [ ] **Step 5: Commit** (user): `git commit -m "feat: a new rule fixes the current plan"`.

### Task 4: Order in a message; serialized and idempotent writes

**Files:**
- Modify:
  - `backend/minemydinner/agent/main/turn.py` (`SoloToolMiddleware`, `PLAN_WRITING_TOOLS`)
  - `backend/minemydinner/agent/main/tools_memory.py` (a per-thread write lock)
- Test: `backend/tests/test_main_memory_order.py`

**Interfaces:**
- Consumes: `MEMORY_TOOL_NAMES` (Task 2).
- Produces: `RULE_TOOLS = frozenset({"save_rule", "offer_allergy"})`, added to `PLAN_WRITING_TOOLS`. The rules for one AI message:
  - **Rule calls first.** If the message holds a call in `RULE_TOOLS`, the first such call runs. Every other plan-writing or solo call of the message (other rule calls included) returns `"Not run: call this after the memory tools have returned."`.
  - **Other memory calls** (`save_rating`, `save_note`, `save_preference`, `ask_which_dish`) are never refused as siblings of a solo call or a plan-writing call. The solo refusal applies to non-memory calls only.
  - **Today's rules are unchanged otherwise:** one plan-writing call per message, and solo calls alone among non-memory calls.
  - **Serialized writes:** memory writes of one thread are serialized by a per-thread lock in `tools_memory.py` (`_thread_lock(thread_id) -> threading.Lock`), so parallel calls never create two rows or lose a decision.

- [ ] **Step 1: Write the failing tests:**
  - `test_rule_call_goes_before_make_plan`: one message with `make_plan` first and `offer_allergy("花生")` second. `offer_allergy` runs; `make_plan` returns the "Not run" text. The next scripted message calls `make_plan`; its plan holds no peanut dish.
  - `test_rule_call_beside_change_plan`: `save_rule("猪肉", "restriction")` beside `change_plan` (adding a dish). The rule removes the pork dish; `change_plan` is refused; no pork dish comes back.
  - `test_memory_beside_change_diners_runs`: `save_rating` beside `change_diners` is not refused.
  - `test_parallel_memory_calls_one_row`: `save_rating`, `save_note` and `save_preference` in one message give one row with three decisions.
  - `test_resume_writes_no_second_line`: `save_note` beside `make_plan` that raises the diner card. After resume, the row has one note decision and the Store one note.
  - `test_resume_after_confirm_conflicts`: the same with `confirm_conflicts`.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement** in `SoloToolMiddleware.wrap_tool_call`. Idempotency comes from Task 2's `append_decision`. A Store write that ran before a crash in the same call is covered by `apply_note` returning `known` for an equal text.
- [ ] **Step 4: Run the tests and the full backend suite; they pass.**
- [ ] **Step 5: Commit** (user): `git commit -m "feat: rule calls go first in a message"`.

### Task 5: Memory in the context block

**Files:**
- Modify:
  - `backend/minemydinner/agent/main/context.py` (`context_block`)
  - `backend/minemydinner/agent/main/turn.py` (`ContextMiddleware` passes the store)
- Test: `backend/tests/test_main_context.py`

**Interfaces:**
- Consumes: `memory/extraction.py` `self_rules`, `rule_view`, `recent_dishes`, `labelled_dish_notes`; `memory/store.py` `list_taste_preferences`; `offered_rules` (Task 1).
- Produces:
  - `context_block(session, store: BaseStore, values: dict, locale: str, today: date) -> str`. Today's lines come first, then these sections:
    - `My rules: {type} {shown}; …`, with an offered allergy shown as `allergy {food} (offered, not yet confirmed)`, or `My rules: none`;
    - `Preferences:` with `- {key}: {text}` lines, or `Preferences: none`;
    - `Recent saved dishes:` with `- {id} {title} (saved {YYYY-MM-DD})` lines, or `Recent saved dishes: none`;
    - `Notes:` with one `- {id} {title}: {label} {text}; {label} {text}` line per dish that has notes, or `Notes: none`.
  - The notes listing is the current plan's dishes, then the recent saved dishes, via `labelled_dish_notes`. That gives the labels Task 2 resolves.
  - **Budget:** `MEMORY_BLOCK_MAX_CHARS = 6000`. Past it, whole note lines are dropped from the end, then preference lines, with a line `(… {n} notes left out)` / `(… {n} preferences left out)`.

- [ ] **Step 1: Write the failing tests:**
  - `test_block_shows_my_rules_without_settled_diners`;
  - `test_block_marks_offered_allergy`;
  - `test_block_lists_preferences_with_keys`;
  - `test_block_lists_recent_dishes_with_dates`;
  - `test_block_labels_notes_like_the_tools` (the labels in the block equal those `save_note` resolves for the same state);
  - `test_block_cuts_notes_first` (60 long notes and 5 preferences: notes are cut, preferences kept, the "left out" line present);
  - `test_block_has_no_store_keys`.
  - Update every existing `context_block` test call to the new signature.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.** Reuse the memory builders; do not import `memory.extraction.context_block`, whose name clashes.
- [ ] **Step 4: Run the tests and the full backend suite; they pass.**
- [ ] **Step 5: Commit** (user): `git commit -m "feat: memory in the agent context block"`.

### Task 6: The chat shows agent memory; the diner card marks remembered rules

**Files:**
- Modify:
  - `backend/minemydinner/api/chat.py` (`_memory_event` for agent threads)
  - `backend/minemydinner/agent/graph.py` (`select_diners`'s memory marks)
  - `backend/minemydinner/agent/graph.py` `GraphDeps` (an optional lookup)
  - `backend/minemydinner/agent/main/engine.py` (`main_context` gives the flows the lookup)
- Test: `backend/tests/test_chat_api_engine.py`; `backend/tests/test_main_diners.py`

**Interfaces:**
- Produces:
  - **Stream:** after an agent thread's run, `_memory_event` emits `event("memory", client_memory(row))` for the row of `(thread_id, user_index)` with `user_index` counted before the run, as `_start_memory` counts it, when that row exists.
  - **Lookup:** `GraphDeps.memory_targets: Callable[[Session, str, int], set[tuple]] | None = None`. On agent flows it is `turn_memory_targets(session, thread_id, user_index) -> set[tuple]`, which is `memory_rule_targets` of that row's decisions.
  - **Diner card:** `select_diners` uses it when `memory_turns` gives no turn, and marks the card with `mark_memory_rules`. The workflow graph keeps `memory_targets=None`.

- [ ] **Step 1: Write the failing tests:**
  - `test_agent_turn_streams_memory_item`: an agent thread turn whose scripted model calls `save_rating` streams one `memory` event with the line and the right `user_index`.
  - `test_agent_memory_item_on_reload`: `GET` the thread; the item sits right after its user message.
  - `test_memory_line_actions_on_agent_rows`: undo, choose and confirm endpoints work on a tool-written row.
  - `test_diner_card_marks_offered_allergy` (in `test_main_diners.py`): `offer_allergy("花生")` then `make_plan` with `self_rules` peanut and a friend; the card's self row has the peanut rule with `memory_line: true`.
  - `test_workflow_stream_unchanged`: a workflow thread's memory event is as before.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests and the full backend suite; they pass.** Also run the frontend vitest in PowerShell from `frontend/`, to confirm no frontend change is needed. If a line field is missing in the UI, add it the way today's lines carry theirs, with a test.
- [ ] **Step 5: Commit** (user): `git commit -m "feat: agent memory items in the chat"`.

### Task 7: Prompt `main_v4`

**Files:**
- Create: `backend/minemydinner/agent/prompts/main_v4.md`
- Modify:
  - `backend/minemydinner/agent/request.py` (`MAIN_PROMPT_VERSION = "main_v4"`)
  - `docs/prompt-versions.md`
- Test: `backend/tests/test_main_engine.py`; any test that asserts `main_v3` as the current version (`test_chat_api_engine.py:369`, `test_evaluation_engine.py:107`, `test_main_engine.py:131,165,203`)

**Interfaces:**
- Produces: `main_v4` is `main_v3`'s text with:
  1. The tool list gains the six memory tools, one line each.
  2. The `change_diners` line in "Conditions and diners": "the user states a person's allergy or avoided food for this meal" becomes "the user states another person's allergy or avoided food, or the user's own avoided food for this meal only; the user's own lasting rules and allergies go to the memory tools".
  3. A new section "# Memory" after "# Counts". It covers:
     - what is memory and what is not;
     - write only what the message says, nothing when in doubt;
     - ratings from clear praise or blame;
     - notes as short advice with the complaint marker;
     - `same` / `replaces` against the listed notes (labels) and preferences (keys);
     - "最近不吃X" is a rule;
     - a dish type is a count, never a rule;
     - an allergy only with `offer_allergy`;
     - dish ids from the context block or a search;
     - `ask_which_dish` when the dish is unclear (never guess), an empty `candidates` when no dish fits;
     - write a rule or an allergy before planning: in one message with a plan tool, the plan tool is not run, so call it again after; ratings, notes and preferences may share a message with anything;
     - after `save_rule` / `offer_allergy`, read `removed` / `kept_conflicts` / `count_gaps` and refill or ask, as after `change_conditions`;
     - after a low rating or a complaint about a plan dish, offer a swap in the reply, without changing the plan;
     - the reply says what was written and never claims a write no tool made.
  4. Four Chinese examples in the examples section:
     - a rating with a note;
     - "我对花生过敏，帮我做个晚饭";
     - a vague "这个不错" with no clear dish (`ask_which_dish`);
     - "今晚不要辣" (this meal, no memory).

  No other `main_v3` line changes.

- [ ] **Step 1: Write the failing tests:**
  - `test_main_prompt_names_every_tool` asserts `main_v4` and every tool of `ALL_TOOLS` except `apply_button`.
  - `test_main_v4_keeps_main_v3`: every line of `main_v3.md` appears in `main_v4.md` except the one changed `change_diners` line.
  - `test_main_v3_names_the_count_fields` checks `main_v4`.
  - `test_used_main_prompts_are_frozen` is unchanged (`main_v4` is frozen only after a run records it).
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Write the prompt; set the version; update `docs/prompt-versions.md`.** Close the carryover item "The agent says nothing about memory and writes none" (`Done`, under the main agent plan 1 section's Closed items), pointing to this plan. Add a `main_v4` row to `docs/prompt-versions.md` "(current)", what changed and why, "not yet frozen". Update the tests that pin the version name.
- [ ] **Step 4: Run the tests and the full backend suite; they pass.**
- [ ] **Step 5: Commit** (user): `git commit -m "feat: main_v4 prompt with memory"`.

### Task 8: The memory evaluation on the agent engine

**Files:**
- Modify:
  - `backend/minemydinner/evaluation/memory.py`
  - `backend/minemydinner/agent/main/engine.py` (`build_main_graph(..., extra_middleware: Sequence[AgentMiddleware] = ())`)
  - `docs/local-development.md` (memory evaluation section)
  - `docs/memory-evaluation-history.md` ("How to add a round": the engine column)
- Test: `backend/tests/test_memory_eval.py`

**Interfaces:**
- Consumes: `build_main_graph`, `main_context(deps, store)`, `AGENT_EVAL_TASK` from `evaluation/planning.py`; the scorers `score_case`, `case_failures`, `summarize_run`.
- Produces:
  - **CLI:** `--engine {extraction,agent}`, default `extraction`; today's runs are unchanged.
  - **`StubPlanToolsMiddleware`** (in `evaluation/memory.py`): every call in `PLAN_WRITING_TOOLS` and `save_plan` returns the tool message `{"status": "done"}` and records the call name.
  - **`run_agent_case(graph, deps, factory, store, case, run) -> record`:** a record with the same keys as `run_case`.
    - **Seeding:** recipes inserted with the case's `recipe_id` as primary key and its title (`dish_type` "meat dish"); the user's rules; preferences and notes in a fresh `InMemoryStore` per case; recent dishes as saved `MealPlan` rows dated `saved_on`; the card as `current_plan` and `reply_plans` of the thread; `earlier` as messages; the app date set to the case's `today` (or `DEFAULT_TODAY`).
    - **Got items:** built from the row's decisions in `_got_items`' shape. Store keys map back to the case's note labels and preference keys through the seeding maps.
    - **Gate:** on `only_memory: true` cases, a stubbed plan-writing call counts as a false gate. On other cases the gate is not scored.
    - **`expect_conflicts`:** reported only, as `reply_names`: each expected dish's title appears in the final reply.
  - **Conditions:** `run_conditions` records `engine`, `main_vN` and its LF-normalized sha256 (CRLF replaced by LF before hashing), and the agent tools version.

- [ ] **Step 1: Write the failing tests** (scripted model, no paid call):
  - `test_agent_case_scores_a_rating` (a case expecting a rating on recipe 3; the scripted agent calls `save_rating(3, 5)`; the record passes);
  - `test_agent_case_false_memory` (`expect: []`, the agent writes a line: a failure under false memory);
  - `test_agent_case_false_gate` (`only_memory: true`, the agent calls `make_plan`: a false gate; the stub ran, no planner);
  - `test_agent_case_note_label_maps_back` (a `replaces` on the seeded note labelled `n2` in the case is scored as target `n2`);
  - `test_agent_case_choose`;
  - `test_agent_conditions_record_main_prompt`;
  - `test_extraction_engine_unchanged`.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.** Clear memory rows, recipes, plans and the Store between cases. Write the mapping docs (case fields → agent engine) in the module docstring and in `docs/local-development.md`.
- [ ] **Step 4: Run the tests and the full backend suite; they pass.**
- [ ] **Step 5: Commit** (user): `git commit -m "feat: memory evaluation on the agent engine"`.

### Task 9: Planning scenarios for the user's own rules

**Files:**
- Create: `backend/eval_data/planning/scenarios_own_rules.yaml` (development set, about 8 scenarios)
- Modify: `docs/local-development.md` (the set in the list), `backend/tests/test_planning_eval.py` (or the file that checks scenario files load)

**Interfaces:**
- Produces scenarios that use today's fields only (`request`, `follow_up`, `first_plan`, `edits_between_turns`, `expect_titles_none`, `expect_titles_include`, `expect_removed`), with the library `library_revise.yaml` or `library_extended.yaml`:
  - "我对花生过敏，帮我做个晚饭" (no peanut dish);
  - "我不吃猪肉，今晚两个菜" (no pork dish);
  - a follow-up "对了，我对虾过敏" on a plan with a shrimp dish (removed and refilled);
  - the same with the shrimp dish added by hand between turns (kept; the reply asks);
  - "我最近不吃牛肉了" on a plan with beef (removed);
  - "今晚不要辣" (a meal avoidance; no rule written: checked on the agent with a new optional field `expect_no_memory: true`, ignored by the workflow);
  - an English allergy ("I'm allergic to sesame, plan dinner");
  - "这道宫保鸡丁太咸了" on a plan (a note; no dish removed: `expect_max_changed: 0`).
  - `expect_no_memory` is added to `Scenario` and checked only on the agent engine (no `MemoryWrite` row for the thread).

- [ ] **Step 1: Write the failing test** that the new file loads and that `expect_no_memory` is read (`test_own_rules_scenarios_load`, `test_expect_no_memory_checked_on_agent`, with a scripted agent writing a line → failure).
- [ ] **Step 2: Run it; it fails.**
- [ ] **Step 3: Write the scenarios and the field.**
- [ ] **Step 4: Run the tests and the full backend suite; they pass.**
- [ ] **Step 5: Commit** (user): `git commit -m "test: planning scenarios for the user's own rules"`.

### Task 10: Rounds, browser check, records (controller, with the user)

Not dispatched to a subagent.

- [ ] Before any run, give the user a cost estimate and get approval. Paid runs need `--with-embeddings` for the planning sets.
- [ ] Planning: `scenarios_own_rules.yaml` with `--engine both --with-embeddings`. Record it in `docs/chat-agent-evaluation-history.md`.
- [ ] Memory: `cases_dev.yaml`, then both held-out sets, each with `--engine agent --runs 3`. The main session runs them and reads only scores and failing-case summaries for the held-out sets. Record the round in `docs/memory-evaluation-history.md` and summarise it in `docs/chat-agent-evaluation-history.md`.
- [ ] Freeze `main_v4` in `test_used_main_prompts_are_frozen` with its LF hash, and in `docs/prompt-versions.md`.
- [ ] Browser check on `minemydinner_check`. Back up and clear the agent threads first, confirming each delete with the user. The check covers:
  - a rating, a note, a rule, an offered allergy (confirm and refuse), a preference;
  - the choose line;
  - undo;
  - an allergy on a plan with a breaker;
  - reload.
- [ ] Misses go to the carryover; code faults are fixed on this branch.
