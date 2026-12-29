# Main agent and planner tools: read-only review

Date: 2026-12-29. Branch `phase-1-main-agent-tools`, at `main` 6d461ac (after the memory-in-planning plan, PR #27). No code was changed for this review.

Purpose: the first step of the tools review and decoupling plan between plan 3 and plan 4 (`docs/phase-1-carryover.md`, "The order of the next main agent plans"). One entry per tool, the cross-cutting findings, the known carryover items checked against the code, and the candidate changes split into "outward shape kept" and "outward shape changed". The user picks what to decouple from this report.

## 0. Ground rules this review used

- **What `tools_version` covers.** `tools_version` (`planning/tools.py`) hashes each tool's name, description and model-facing argument schema, plus extra schemas (the planner's `PlanProposal`, the picker's `PickerAnswer`). It does **not** cover tool results. So a change to a result's fields, or to what code does, keeps `tools_version` and still changes what the model reads. Section 5 lists such changes apart.
- **Current values** (computed from the code on this branch):

  | Surface | Value | Where it is recorded |
  |---|---|---|
  | Main agent (`MAIN_TOOLS_VERSION`) | `b87a52eb7e13` | `docs/prompt-versions.md`, chat agent round of 2026-12-23 |
  | Planner (`TOOLS_VERSION`) | `879ee251b6eb` in the app and the planning runner; `ec260ff5e2a8` in the memory runner (finding F1) | `docs/prompt-versions.md` (`879ee251b6eb`) |
  | Picker (`PICK_TOOLS_VERSION`) | `8af3a84018f5`; `1d316e693fc3` in the memory runner (F1) | |
  | Parse schema (`PARSE_SCHEMA_VERSION`) | `d6b748c00cfe` | |
  | Reader schema (`READER_SCHEMA_VERSION`) | `cf0dd64dba2a` | |

- No test pins these literal values. `test_tools_version_is_stable` only checks that the value equals a fresh computation, so a refactor that changes a schema byte by accident passes every test today.

## 1. Main agent tools (`agent/main/`, 17 tools)

The registry is `agent/main/tools.py` (`ALL_TOOLS`, `MAIN_TOOLS_VERSION`). Every tool reads `runtime.state` (the thread's `MainState`) and `runtime.context` (`MainDeps`: session factory, LLM client, recorder, graph deps, the nested `plan_flow` and `diner_flow`, the Store).

### 1.1 Read tools (`tools_read.py`)

**`search_recipes(query, dish_type, max_time, must_use)`**
- Does: the hybrid library search (`planning/search.search_recipes`) with `show_blocked=True`, up to 20 hits. Blocked and unknown-allergen dishes are returned, marked.
- Reads: the meal's constraints from state (`meal_constraints`, or the user alone when no plan exists), the planning context, the label table (for `blocked[].diner`), the Store (notes per hit through `dish_memory`), the `ratings` table (through `RecipeHit.rating`).
- Writes: nothing.
- Private helpers: `planning.tools._run` (typed for `PlannerDeps`, given `MainDeps`; duck-typed on `session_factory`).
- Overlaps: the planner's `search_recipes` (same engine, other filters, drops blocked dishes); the card's hand search (`api/plan_edits.py`, also `show_blocked=True`); the shortlist. The memory attachment (`dish_memory`) is written twice, here and in `planning/tools.py`.
- Shape: `dish_type` is a free `str`. The filter is `Recipe.dish_type IN [dish_type]`, so `"meat"` or `"汤"` gives `{"hits": []}` with no error (Section 4, item K1). The description does not list the dish types. Result: `hits` (every `RecipeHit` field incl. `rating`, plus `blocked`, `unknown_allergens`, `notes`), `semantic_paused`, `unresolved_must_use`. No request filters apply (time limit, mode, recency): the agent's own search is unconstrained by design.
- Other: `assert isinstance(hit, BlockedHit)` narrows a type (carryover, main agent plan 1).

**`get_recipe(recipe_id)`**
- Does: one recipe without full method text (`recipe_detail`). Reads the database; writes nothing; uses `_run`.
- Overlaps: the planner's `get_recipe` is the same body and the same description; only the deps type differs.
- Shape: no `rating` or `notes`, although the main agent design says "one recipe, with its ratings and notes". Not a defect of this plan; adding them would change the result (Section 5).

**`get_inventory()`**
- Does: the stock snapshot (`inventory_snapshot`). No arguments, unlike the planner's (`category`, `sort_by_expiry`). Same overlap as above.

### 1.2 Plan tools (`tools_plan.py`)

**`make_plan(brief, request: ParsedRequest)`** (solo, plan-writing)
- Does: runs the nested plan flow (`build_plan_flow` in `agent/graph.py`: style question and diner card interrupts, feasibility, planner, validation, `present_plan`) through `plan_meal`. Holds or derives the meal target. Records the `brief` event.
- Reads: every `PERSISTENT_KEYS` value, the conversation (`conversation()`), `meal_target`, `turn_run_id`, the turn's words (`planner_memory.turn_words`).
- Writes: every persistent key the flow returns (except `reply_plans`), `current_plan`, `plan_versions`, `meal_target`, `asked_question`, `turn_card`; on `needs_answers` only `asked_question`.
- Memory wiring (contract, must stay): the flow's `build_opening` adds `dish_memory` to the shortlist and the memory lines (preferences, words, brief) because `GraphDeps.memory_in_planning` is set by `main_context` (`agent/main/engine.py`); `planner_context` sets `PlannerDeps.memory_store`.
- Private helpers: none directly; the flow is the workflow's graph module.
- Overlaps: `apply_button`'s plan path shares `plan_meal`. `_states_counts` is written twice (here and in `tools_diners.py`).
- Shape: `request` is the workflow parse's `ParsedRequest`, so the main tools version also moves whenever the parse schema's fields or descriptions change (and the other way round). Its descriptions still say "我不吃肉 goes to self_rules" (carryover, request schema item).

**`save_plan()`**
- Does: `save_newest` (`agent/saving_flow.py`), as the card's save button. Refuses with `not_shown_yet` when `turn_card` is set.
- Reads: state; DB. Writes: `meal_plans`, the list draft, and the save keys of state (`saved_plan_id`, `saved_plans`, a rewritten card). Named tool message for the stream.
- Note: keyed off `turn_card` (carryover, main agent plan 1).

### 1.3 Change tools (`tools_change.py`, `changes.py`)

**`change_plan(remove, add, replace, quote, user_removes)`** (plan-writing)
- Does: `apply_agent_change`: library check, locks with quote, target checks (`past_target`, `breaks_split`), `HandRemove` for user removals, `validate_plan`, conflicts of added dishes stop the change (`needs_confirmation`).
- Reads: `current_plan`, `plan_versions`, `plan_request`, `meal_target`, the turn's user words (`tools_change.turn_words(state)`), the planning context, the default table.
- Writes: `current_plan`, `plan_versions`, `turn_card`, `meal_target`; with a target change also `spec`, `plan_request`.
- Private helpers: `edits._check`, `edits._conflicts`, `edits._log_override`, `edits._now`, `graph._reply_card`.
- Overlaps: the card's hand edits (`agent/edits.py` `apply_edit`) do the same checks with their own code path; `rule_text` repeats the ingredient-name lookup of `edits._conflicts` (carryover).
- Other: two functions named `turn_words` with different meanings: `tools_change.turn_words(state)` (all user messages that started the turn, for quotes) and `planner_memory.turn_words(messages)` (the newest user message, `None` for a fixed text, for the planner's opening).

**`confirm_conflicts(...)`** (solo, plan-writing)
- Does: the same change, then an `interrupt` with the conflicts and titles; on resume only the conflicts the user saw are granted (by key).
- Reads/writes, helpers, overlaps: as `change_plan` (shared `_change` and `_result`). Shape: `_ARGS_TEXT` shared with `change_plan`, so the two descriptions move together.

### 1.4 Condition-change family (`conditions.py` + four tools)

`condition_change` (`agent/main/conditions.py`) is the shared core: new request, problem check, spec fix-ups, avoid categories, constraints, rule breakers removed (unlocked) or kept (`kept_conflicts`), card build. `condition_payload` and `condition_update` (`tools_conditions.py`) are the shared result and state write. Private helpers of the core: `edits._conflicts`, `graph._reply_card`.

**`change_conditions(ConditionArgs)`** (plan-writing)
- Does: mode, time limit, must/prefer use, this meal's avoidances (`meal_avoid_after`), and `any_mix` (a second way to relax the split, carryover).
- Reads: `current_plan` (its `meal_avoid`, categories), `meal_target`, state for `condition_change`. Writes (`condition_update`): `current_plan`, `plan_versions`, `turn_card`, `spec`, `constraints`, `request`, `plan_request`, `defaults_used`, `meal_target`.
- Shape: `ConditionArgs` subclasses the workflow reader's `ReadConditions` (`agent/follow_up.py`) and uses `ReadAvoidGroup` (`agent/request.py`), so the reader schema and the main tools version are coupled.

**`change_counts(changes)`** (plan-writing)
- Does: `apply_count_change` per op, all or nothing, then `condition_change` with the plan's request.
- Overlap: repeats the `no_plan` guard, `live_plan` and `count_categories` of `change_conditions` and `apply_button` (carryover, dish counts plan).

**`change_diners(people: ParsedRequest)`** (solo, plan-writing)
- Does: the nested diner card flow, then `condition_change` with the new people set and the moved or rebuilt target; `remake_advised`.
- Reads: persistent keys, conversation, `plan_request`, `constraints`, `meal_target`. Writes: `questions`, `diner_labels`, `settled_diners`, then as `condition_update`, plus `request`/`plan_request` (or only `constraints`/`plan_request` when no card).
- Shape: takes `ParsedRequest` again (parse-schema coupling), though only the people facts and counts are meant.
- Imports `tools_plan.conversation`, workflow modules (`change_rules`, `diner_change`, `request`).

**`apply_button()`** (solo, plan-writing; called by `ButtonMiddleware`, refused with `no_card` when the model calls it)
- Does: "plan again" and the card buttons: count buttons move the target; revises through `condition_change` or plans through `plan_meal`.
- Private helpers: `graph._button_card`; also `graph.button_request`, `REPLAN_BUTTON`, `live_plan`.

### 1.5 Memory tools (`tools_memory.py`)

All six share `_run_memory`: per-thread lock (`_thread_lock`, per process, never shrinks), the turn's `MemoryWrite` row, idempotence by tool call id, `tool_failed` on any exception.

| Tool | Does | Writes | Private helpers |
|---|---|---|---|
| `save_rating(recipe_id, score)` | `apply_rating` | `MemoryWrite` line, `ratings` row | — |
| `save_note(recipe_id, text, complaint, action, target)` | `note_actions` over the message's note calls, then `apply_note` | line, Store note | — |
| `save_rule(food, kind)` (plan-writing, rule-first) | `_rule_decision`, then `_fix_plan` → `condition_change(mark_kept=True)` | line, `dietary_rules`, and the plan keys as `condition_update` | `memory.apply._rule_decision` |
| `offer_allergy(food)` (as `save_rule`) | offered line; counts in the thread through `offered_scope` | line; plan keys | `_rule_decision` |
| `save_preference(text, action, target)` | `_preference_decision` | line, Store preference | `memory.apply._preference_decision` |
| `ask_which_dish(kind, dish, candidates, ...)` | a choose line; nothing written until the user picks | line | `memory.apply._dish_decision` |

Reads: the state's messages (call order, user index, user text), `turn_run_id` (the model name), the plan dishes and recent saved dishes (note labels), the Store. Overlap: the workflow's memory job (`memory/apply.py`) makes the same decisions through the public `apply_extraction`; the tools call its private parts directly.

### 1.6 Turn rules that act like tool contracts (`turn.py`)

Not tools, but they decide what a tool call does: `SOLO_TOOLS`, `PLAN_WRITING_TOOLS`, `RULE_TOOLS` and `MEMORY_FIRST_REPLY` (`SoloToolMiddleware`), `ContextMiddleware` (earlier tool results replaced by a placeholder), `LabelsMiddleware`, `OfferedMiddleware`, `check_guarantees` and `TURN_SNAPSHOT_KEYS` (`FinishTurnMiddleware`). `check_guarantees` uses `edits._conflicts`. Tool names appear here as string literals, apart from the tool definitions.

## 2. Planner tools (`planning/tools.py`, `PlannerDeps`)

Shared by the planner (all six) and the workflow's picker (`search_recipes` only, `PICK_TOOLS`). Every tool opens its own session through `_run`, which turns any exception into `{"error": "tool_failed"}`.

**`search_recipes(query, max_time, tags, must_use, exclude_recent_days, dish_type, exclude_ids)`**
- Does: the search with the request's filters forced (stricter time limit, longer recency window, `all_use` filter, `must_use`/`prefer_use` ranking, fridge-only makeable), the request's query when the model gives none (`keep_unmatched`), `over_time_limit` for dishes named by title, `left_out_unknown_allergens`.
- Reads: `PlannerDeps` (constraints, mode, named ingredients, time limit, recency, query, query-vector cache), the planning context, the label table (`dislikes`), the Store when `memory_store` is set (agent engine only).
- Writes: the query-vector cache in `PlannerDeps`.
- Shape: `dish_type` is an enum (`SearchDishType`), so a wrong type is a schema error the model sees. Hits on the workflow are `RecipeHit` objects (serialised by `_plain`); on the agent engine plain dicts with `notes` added. Both carry `rating`.
- Memory wiring (contract): `memory_store` set by `planner_context` only when `memory_in_planning`.

**`get_inventory(category, sort_by_expiry)`**, **`get_recipe(recipe_id)`**, **`compute_missing(recipe_ids)`**, **`check_cookware(recipe_ids)`**, **`get_preferences()`**: read-only, each on the planning context where needed; `get_preferences` reads the label table (`current_table()`). No private helpers across modules. `compute_missing` and `check_cookware` overlap with the facts every search hit and shortlist entry already carries (`missing`, `missing_cookware`); they stay as checks after a choice.

**`update_inventory(changes)`** (`INVENTORY_TOOLS`): the only writing planner tool; not given to any model (design "Later tools", item 3).

**Opening and shortlist (not tools, the planner's other input).** `build_opening` in `agent/graph.py` builds the shortlist (`build_shortlist_result`), adds `dish_memory` and the memory lines on the agent engine. Its rank is the search's rank: query relevance first, the rating only as the last tie-breaker (`position` in `search_recipes`), then the cut per dish type (`slots_for`). This is why "做两个我爱吃的菜" can miss the dishes rated 5 (item K2).

## 3. Cross-cutting findings

**F1. The planner's and picker's tool schema depends on import order (new).** `follow_up.DishType` is `Literal["meat dish", "vegetable dish", "soup", "staple food", "dessert", "snack"]`; `planning/tools.SearchDishType` is built from `DISH_TYPES`, whose order is `..., "snack", "dessert"`. The two Literals compare equal, and the schema of whichever was built first in the process is reused, so the planner's `search_recipes` enum (model input) and `TOOLS_VERSION` differ by process: the app (`minemydinner.main`) and the planning runner get `879ee251b6eb` / `8af3a84018f5`; a process that imports `agent.main.tools` first, as the memory runner (`evaluation/memory.py`) does, gets `ec260ff5e2a8` / `1d316e693fc3` and sends the planner the other enum order. The main agent's version is the same in every order tried. The carryover already notes the risk for the reader schema ("Schema archive small gaps", plan 3b-3b). For this plan it matters twice: moving imports during the decoupling can change a model's input bytes with no test failing, and the memory runner's planner calls already differ from the app's.

**F2. No test pins the literal tools and schema versions** (Section 0). A decoupling that must keep `tools_version` needs that pin first, run in fresh processes with more than one import order.

**F3. The main agent's tool schemas are borrowed from the workflow's models.** `make_plan.request` and `change_diners.people` are `ParsedRequest` (the parse's answer schema); `change_conditions` is `ReadConditions` (the reader's) plus `ReadAvoidGroup`. A wording fix to the workflow's parse or reader changes `MAIN_TOOLS_VERSION`, and a main-agent schema fix (the self_rules wording) changes the parse's. Copying them into main-agent-owned models with byte-identical JSON schemas would cut the link without changing any version today.

**F4. Private helpers used across modules.** Tools side: `edits._check`, `_conflicts`, `_log_override`, `_now` (changes.py); `edits._conflicts` (conditions.py, turn.py); `graph._reply_card` (changes.py, conditions.py); `graph._button_card` (tools_button.py); `state._latest` (main/state.py); `planning.tools._run` (tools_read.py); `memory.apply._dish_decision`, `_preference_decision`, `_rule_decision` (tools_memory.py). Evaluation side: `memory.store._notes_namespace` (evaluation/planning.py, evaluation/memory.py), `evaluation.planning._one` (evaluation/memory.py). Outside the tools, for the record only: `planning.inventory._fits_stock_mode` (api/inventory.py), `api.chat._snapshot` (api/saved_plans.py), `planning.stock._held` (planning/shopping.py).

**F5. Repeats.** The memory attachment to hits (two places); `get_recipe` and `get_inventory` (two copies each); the `no_plan` guard + `live_plan` + `count_categories` (change_counts, change_conditions, apply_button, change_diners); `_states_counts` (tools_plan, tools_diners); `_one_line` (dish_memory, planner_memory, context); two `turn_words`; tool names as literals in `turn.py`.

**F6. Every Store read is unguarded.** Besides the two places the carryover names (the opening, the planner's search), the main agent's `search_recipes` turns a Store failure into `tool_failed` for the whole search, and the context block (`agent/main/context.py` `_memory_lines`: preferences and notes) has no guard either, so a Store failure fails every main-agent model call of the turn. The last one predates plan 3 (memory plan).

**F7. Three prompt hashers.** `evaluation/planning.py` `agent_conditions` (`prompt_sha256`, `planner_prompt_sha256`) and `prompt_files` hash raw bytes; `evaluation/memory.py` has `main_prompt_sha256` (LF-normalised) but its own `prompt_files` and `_file_info` hash raw bytes (as `_file_info` in `evaluation/planning.py` does); the frozen-prompt test hashes LF. In this working tree `main_v4.md`, `planner_v5.md` and `planner_v6.md` are now CRLF (`core.autocrlf=true`), so the next planning run would record a `planner_prompt_sha256` other than the dev and held-out runs' `ef20…` for the same text.

## 4. The known items, checked against the code

| # | Item (carryover) | Found | Outward shape |
|---|---|---|---|
| K1 | `search_recipes` wrong `dish_type` silently empty (browser check 2026-12-25; also "Chinese `dish_type` finds nothing", dish counts plan) | Confirmed: `dish_type: str`, `IN [x]` filter, no error, types not in the description | Options in 5.B, A1/A2 |
| K2 | Ratings act only on dishes the search already found (`mem_favourites` `deferred_to`) | Confirmed: rating is the last tie-breaker of `search_recipes`, after query relevance; the shortlist cuts per type after ranking | Options in 5.B, B1–B4 |
| K3 | A Store read failure fails the whole plan | Confirmed, and wider (F6) | Kept (5.A, A3) |
| K4 | One Store search per hit | Confirmed: `planning_notes` calls `store.search` per recipe; ratings are one query | Kept (5.A, A4) |
| K5 | Runners import the Store's private namespace and `evaluation.planning._one` | Confirmed (F4) | Kept (5.A, A5) |
| K6 | Run records hash raw bytes, tests pin LF | Confirmed, and three hashers (F7) | Record format only (5.A, A6) |
| K7 | Memory wiring is part of the tool contract; plan 3's final-review tests stay green | The wiring is as described (1.2, 1.1, 2). The tests to keep green are listed in Section 6 | — |
| K8 | Fold-ins named by the order item: `edits._conflicts`, `_notes_namespace`, `planning._one` | F4 | Kept |
| K9 | Fold-in: the request schema still invites the user's own rules | Confirmed in `ParsedRequest` descriptions | Changes the parse schema and the main tools version (5.B, B5) |
| K10 | Fold-in: the guarantee rollback restores removed breakers | Confirmed by reading `TURN_SNAPSHOT_KEYS`; a turn-level rule, not a tool | Kept (behaviour on a rare failure only) |
| K11 | Fold-in: double checkpointer read on hand edits | Confirmed: `api/plan_edits.py` `_offered` calls `thread_engine` after the state was loaded | Kept (API, no model input) |
| K12 | Fold-in: the per-process write lock | Confirmed (`_thread_lock`); matters only with more than one backend process | Kept; the real fix (a unique constraint on `memory_writes(thread_id, user_index)`) is a migration |

## 5. Candidate changes

### 5.A Outward shape kept (no `tools_version` change; tests are enough)

| Id | Change | Model input changes? | Notes |
|---|---|---|---|
| A0 | Pin the current literal versions (`MAIN_TOOLS_VERSION`, `TOOLS_VERSION`, `PICK_TOOLS_VERSION`, the three schema versions) in a test that imports in fresh subprocesses, in two orders | No | Needed before any other item; it will fail today on F1 |
| A0b | Fix F1: one shared dish type Literal, in the order the app records (`879ee251b6eb`) | App and planning runner: no. Memory runner's planner calls: yes, they become the app's order | Recommended with A0 |
| A1 | Decouple the main agent's schemas (F3): main-owned copies of `ParsedRequest` (as make_plan's and change_diners' args) and `ReadConditions`/`ReadAvoidGroup`, with a test that their JSON schemas equal today's bytes | No | Makes B5 and later schema fixes possible without moving the workflow |
| A2 | Public names for the private helpers (F4): `edits.conflicts`, `edits.check_plan_edit`, `graph.reply_card`, `graph.button_card`, `planning.tools.run_tool`, `memory.store.notes_namespace`, `memory.apply` decisions, a shared scenario-seeding helper for `_one` | No | Pure renames |
| A3 | Store reads fail soft (K3, F6): the opening and both searches log and plan or search without memory; the context block shows memory as unavailable | Only when the Store fails | Decide the wording: silent, or one line "memory unavailable" in the opening and the context block (that line is new model input on failure only) |
| A4 | One Store call for all hits (K4): `store.batch` of one `SearchOp` per dish inside `dish_memory`, same selection and order | No | The existing `dish_memory` and shortlist tests pin the result |
| A5 | Evaluation runners use the public namespace and helper (K5) | No | |
| A6 | One LF-normalised prompt hasher for every run record (K6, F7) | No | Records written after it show LF hashes for every prompt; older records keep their raw-byte hashes. `docs/prompt-versions.md` says which runs used which |
| A7 | Shared pieces (F5): one memory attachment helper for both searches, one `require_plan` guard + present counts, one `_states_counts`, `turn_words` renamed apart, tool name constants used by `turn.py` | No | |
| A8 | `apply_agent_change` split into removal and target-check helpers (carryover, dish counts plan) | No | Optional; the function is about 195 lines |

### 5.B Outward shape changed (decided by the user)

| Id | Change | `tools_version` | Paid evaluation? |
|---|---|---|---|
| A1/K1-a | **`dish_type` checked in code, schema unchanged**: a value that is not a type returns `{"error": "unknown_dish_type", "dish_types": [...]}` (or the hits, after mapping known aliases such as `meat` → `meat dish`, `汤` → `soup`) | Unchanged (args and description untouched) | Not needed to keep earlier rounds comparable: only calls that got `{"hits": []}` before behave differently. The result shape for a wrong value is new model input; tests cover it. Recommended now, because the defect is user-visible |
| K1-b | **`dish_type` as an enum in the schema** (as the planner's `SearchDishType`) | Changes `MAIN_TOOLS_VERSION` | Yes, by the rule "a new tools version needs a quoted paid round". Better folded into plan 4's rounds, where `main_v5` is tuned against the tools anyway |
| B1 | Favourites: a `make_plan` request field (for example `favourites: true` or `prefer_recipe_ids`) that code honours only when the main agent sets it: the named or top-rated dishes that pass the hard rules are added to their type's shortlist | Changes `MAIN_TOOLS_VERSION` (and the parse schema, unless A1 is done first) | Yes; the planner's opening changes only on turns that set it, so other planner runs stay comparable. Needs `main_v5` to teach it, so its evaluation belongs to plan 4 |
| B2 | Favourites: a rating or times-cooked parameter on the searches (`min_rating`, `order: "rating"`) | Changes `MAIN_TOOLS_VERSION`; on the planner's search also `TOOLS_VERSION` | Yes; a planner tools change makes planner rounds not comparable, and `planner_v6` (frozen) does not mention it |
| B3 | Favourites: the main agent names the dishes in the brief (it can search with ratings already); the planner searches by title | None | No tool change; a `main_v5` prompt rule plus ratings in the context block (plan 4 item "The main agent's context block shows no ratings") |
| B4 | Favourites: code adds high-rated cut-off dishes to every shortlist | Unchanged | Changes every planner opening with such dishes; the user rejected a global change on 2026-12-24 |
| B5 | Request schema stops inviting the user's own rules (K9) | Changes `MAIN_TOOLS_VERSION`; with A1 done, the parse schema stays | Yes; with plan 4 |
| B6 | `get_recipe` returns the rating and notes, as the design says | Unchanged (result only) | New model input on every call; with plan 4 |

**Decided by the user (2026-12-29), K2:** B1. The main agent judges that the user asks for the dishes they like or cook often, and sets a field of the `make_plan` request; code finds those dishes and puts the ones that pass the hard rules into their type's shortlist, so the planner chooses them without searching (`planner_v6` stays unchanged). "Cooked often" is counted from saved plans (`meal_plans` and `meal_plan_items`, one row per meal), as `exclude_recent_days` already treats a saved plan as cooked. B2 on the planner's search was not chosen: the planner's tools are shared with the workflow's planner and picker, and `planner_v6` says memory is never a reason to search. B3 alone was not chosen: a dish the brief names but the shortlist lacks needs a planner search that `planner_v6` discourages. The field is a switch (the main agent names no dish; code finds them). The planner is told which candidates are liked or cooked often by a field on those candidates, present only when the switch is on (option 乙, user 2026-12-29), for example the number of saved plans in the window; the run record also lists the dishes code added and the liked dishes the hard rules left out. Because `planner_v6` does not describe that field, this needs `planner_v7` and its own planner rounds; `planner_v6` stays frozen. Still open: the thresholds, the field's name and content, whether the main agent's own search also gets a rating / cooked-often order (B2'), and which plan builds it. Points for the design: a "favourites" wish is not a search `query`; a cap per dish type; the liked dishes the hard rules leave out come back in the result with the reason; the field is stored with the request so "plan again" keeps it; "跟上次一样" is the last saved plan, not a search.

The earlier recommendation, kept for the record: B1 or B3. B3 needs no tool change and fits plan 4 (`main_v5` and ratings in the context block); B1 is the code path that works even when the model forgets, and is scoped to the turns that ask for it. B2 and B4 touch every plan or the frozen planner.

### 5.C Decided by the user (2026-12-29)

- **This plan (the tools review and decoupling plan)** does A0, A0b, A1, A2, A3, A4, A5, A6, A7 and K1-a. A8 is left out. A3 adds one line saying memory is unavailable, in the planner's opening and in the context block, only when a Store read fails.
- **Favourites (K2) get their own small plan after this one and before plan 4,** with a new planner prompt, `planner_v7`, and its own planner rounds. Its shape: a `make_plan` request switch the main agent sets; code adds the liked or often-cooked dishes that pass the hard rules to their type's shortlist and puts them first in it; those candidates, in the shortlist and in the planner's own search hits, carry the count of saved plans in the window, only when the switch is on; the run record lists the dishes added and the liked dishes left out with the reason. "Cooked often" is two or more saved plans in the last 90 days; "liked" is a rating of 4 or 5; an unrated dish cooked often counts. The main agent's own search gets no new order (B2' not done). The two carryover items meant for the next planner prompt version (the dish rated 1 chosen beside an unrated equal; the planner's note naming a dish by id) go into `planner_v7`. To settle in that plan's design: when the switch reaches the main agent's `make_plan` schema, since `main_v4` is frozen and `main_v5` belongs to plan 4.
- **Left for plan 4:** K1-b, B5, B6, and teaching the switch in `main_v5`.

Status (2026-12-29): done on `refactor/phase-1-main-agent-tools` (plan `docs/superpowers/plans/2026-12-29-phase-1-main-agent-tools.md`); deferred findings are in `docs/phase-1-carryover.md`, "Deferred from the main agent tools review plan".

## 6. Tests that must stay green (the memory wiring contract and the shapes)

- `tests/test_planner_memory.py`: `test_agent_opening_has_memory_lines`, `test_agent_opening_shortlist_carries_rating_and_notes`, `test_agent_planner_search_hits_carry_notes`, `test_button_plan_has_no_words`, `test_workflow_opening_unchanged`, `test_opening_memory_text_is_prepared`, `test_agent_planner_loads_v6`, `test_agent_plan_run_records_planner_v6`, `test_workflow_plan_run_records_prompt_version`, `test_make_plan_description_names_memory`.
- `tests/test_main_tools_read.py`: `test_main_search_carries_notes`, `test_main_search_hit_has_seeded_note`.
- `tests/test_dish_memory.py`: `test_workflow_search_and_shortlist_unchanged` (checks key order only; carryover suggests comparing whole hits).
- `tests/test_main_engine.py`: `test_used_main_prompts_are_frozen`, `test_main_prompt_names_every_tool`, the record test that checks `run.tools_version == MAIN_TOOLS_VERSION`.
- `tests/test_planning_tools.py`: `test_tools_version_is_stable`, `test_tools_version_changes_with_a_schema`.
- New with A0: the literal version pin.

## 7. Out of scope of this plan (as agreed)

`main_v4` and `planner_v6` stay frozen; any prompt change is `main_v5` or `planner_v7`. Plan 4's items (scoring of change turns, the new held-out set, conversation trimming, limit counters, the default switch) are not touched. B-items that need a prompt to be useful (K1-b, B1, B3, B5, B6) are listed so the user can place them in plan 4.
