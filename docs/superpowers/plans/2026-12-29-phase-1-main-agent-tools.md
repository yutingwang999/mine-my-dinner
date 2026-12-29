# Main agent tools review and decoupling Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Clean up the main agent's and the planner's tools before plan 4 tunes `main_v5` against them. What models see stays byte for byte the same, except for two cases the user accepted: a wrong `dish_type` in the main agent's search, and a failed memory read.

**Architecture:**
- Task 1 builds a safety net: JSON snapshots of every model-facing tool spec, compared in fresh processes in three import orders; literal pins of the five versions; byte snapshots of the key tool results and openings.
- Tasks 2–9 are small refactors. Each one keeps the safety net green. Two tasks change what models see on purpose: Task 8 (A3) only when the Store fails, and Task 9 (K1-a) only for a `dish_type` the library does not have.
- Task 10 updates the docs and the carryover, then runs the suite on a fresh empty database.

**Tech Stack:** LangGraph 1.2 / langchain 1.4 (`create_agent`, `ToolRuntime`), LangGraph Store (`BaseStore.batch`, `SearchOp`), SQLAlchemy, pydantic, pytest.

**Spec:** `docs/superpowers/specs/2026-12-29-phase-1-main-agent-tools-design.md`. The review it builds on is `docs/investigations/2026-12-29-main-agent-tools-review.md` (item ids A0, A0b, A1, …, K1-a, F1, … are its own).

**Code map** (this branch's start, `cfec1a9`):
- Tool lists and versions:
  - `ALL_TOOLS` and `MAIN_TOOLS_VERSION`: `agent/main/tools.py:15`;
  - `PLANNER_TOOLS`: `planning/tools.py:452`; `tools_spec` and `tools_version`: `:463`, `:480`;
  - `PICK_TOOLS`, `PlanProposal`, `TOOLS_VERSION`, `PICK_TOOLS_VERSION`: `agent/planner.py:45-48`;
  - `PickerAnswer`: `agent/picker.py:101`; `Intent`: `agent/graph.py:290`;
  - `ParsedRequest` and the models inside it: `agent/request.py:100-185`; `PARSE_SCHEMA_VERSION`: `:327`;
  - `ReadConditions`: `agent/follow_up.py:86`; `FollowUpReading`: `:122`; `READER_SCHEMA_VERSION`: `:198`.
- Dish types:
  - `follow_up.DishType`: `agent/follow_up.py:21`;
  - `SearchDishType`: `planning/tools.py:148`, built from `DISH_TYPES` in `constants.py`;
  - `DISH_TYPE_WORDS`: `agent/change_text.py:96`.
- Memory reads:
  - `dish_memory`: `planning/dish_memory.py:21`;
  - `planning_notes`: `memory/store.py:88`; `list_taste_preferences`: `:187`;
  - the opening: `build_opening`, `agent/graph.py:1722`; `planner_context`: `:1752`;
  - `memory_lines` and `turn_words`: `agent/planner_memory.py:27`, `:43`;
  - the planner's search attaches notes at `planning/tools.py:320`; the main agent's at `agent/main/tools_read.py:96`;
  - the context block: `_note_lines` and `_memory_lines`, `agent/main/context.py:223`, `:245`; its caller is the middleware at `agent/main/turn.py:366`.
- Prompt hashes:
  - `evaluation/planning.py`: `_file_info` `:2581`, `prompt_files` `:2654`, `agent_conditions` `:2701-2703`;
  - `evaluation/memory.py`: `_file_info` `:1923`, `prompt_files` `:1931`, `main_prompt_sha256` `:1974`;
  - frozen-prompt tests: `tests/test_main_engine.py:503` and `tests/test_agent_request.py`.

## Global Constraints

- **Version values to keep** (the app's import order): main `b87a52eb7e13`, planner `879ee251b6eb`, picker `8af3a84018f5`, parse `d6b748c00cfe`, reader `cf0dd64dba2a`. A change to any of them is a failure.
- **What models see is unchanged.** These stay byte for byte as today:
  - tool names, descriptions and argument schemas;
  - tool results, the planner's openings and the context block;
  - the one exception is A3's and K1-a's cases below.
- **The workflow engine sends the same bytes as today.**
- **Frozen prompts are never edited:** `main_v1`–`main_v4`, `planner_v1`–`planner_v6`, `pick_*`, `route_*`, `revise_*`, `follow_up_*` and every other used version. No new prompt version in this plan.
- **No test is loosened or deleted** to make a refactor pass. A test may only follow a rename.
- **Plan 3's memory wiring tests stay green and as strong as they are:** `tests/test_planner_memory.py`, `tests/test_main_tools_read.py`, `tests/test_dish_memory.py`. A0's whole-hit check (Task 1) is the one change, and it makes a test stronger.
- **Python:** the interpreter from `.vscode/settings.json` (read it; today `C:/Users/sunyu/.conda/envs/python31318/python.exe`, written `$py` below). Run pytest from `backend/`, **one pytest process at a time (never two)**, on the test database only. No new packages, no migration.
- **Secrets and private files:**
  - never read, print or edit `.env`; never print database URLs;
  - subagents do not open `docs/private/`, files whose names contain `heldout`, or `backend/eval_data` content other than the development sets and `runs/`;
  - subagents run no paid evaluation. This plan has none.
- **Repo and process:**
  - repo files in English; Chinese only in test inputs and dictionary names;
  - the user runs every repo-changing git command, with one-line commit subjects;
  - after each task, deferred review findings go to `docs/phase-1-carryover.md`, section "Deferred from the main agent tools review plan" (created by Task 1), each with a status tag.
- **Frontend:** not touched. If a frontend test is ever needed, run it in PowerShell from `frontend/`. If Next.js asks for `next upgrade`, do not run it; run the command again.

## Review Focus

1. **Snapshots on a fresh database and on a reused one.** The result snapshots give the same bytes on CI's fresh empty database and on the shared test database. Recipe ids or timestamps that differ between the two must not get into a snapshot.
   - Task 1 writes the snapshots with stable values.
   - Task 10 runs the suite on a fresh scratch database.
2. **The app's dish type order survives every import order.** The planner's search schema lists `dessert` before `snack` whatever is imported first, also from `evaluation.memory`.
   - Task 2: the subprocess cases are no longer expected to fail.
3. **A Store that fails halfway through a turn.** The notes read fails, but ratings, hits and blocked reasons come back as normal. A database (SQLAlchemy) error still gives `{"error": "tool_failed"}` as today.
   - Task 8: `test_store_failure_keeps_ratings` and `test_database_error_still_fails_the_tool`.
4. **The context block during a long outage.** It is rebuilt for every model call. The run gets one `memory_unavailable` event per turn, not one per call.
   - Task 8: `test_context_block_event_once_per_turn`.
5. **A dish type typed in Chinese, or with odd case and spaces.** `"汤"`, `" Soups "` and `"MEAT"` search the right type. `"甜点"` is not in `DISH_TYPE_WORDS` and returns the error, not empty hits.
   - Task 9: `test_dish_type_words`, `test_dish_type_unknown_word`.

---

### Task 1: The safety net (A0)

**Files:**
- Create:
  - `backend/tests/snapshots.py` (helpers);
  - `backend/tests/snapshots/specs.json` (one file, the output of `dump_specs()`);
  - `backend/tests/snapshots/results/*.txt`;
  - `backend/tests/test_tool_snapshots.py`.
- Modify:
  - `backend/tests/test_dish_memory.py` (`test_workflow_search_and_shortlist_unchanged`);
  - `docs/local-development.md` (the regeneration command);
  - `docs/phase-1-carryover.md` (the new section).

**Interfaces:**
- Produces, in `tests/snapshots.py`:
  - `SPEC_SURFACES: dict[str, Callable[[], Any]]` with these names and contents:
    - `main_tools`: `tools_spec(ALL_TOOLS, [])`;
    - `planner_tools`: `tools_spec(PLANNER_TOOLS, [PlanProposal])`;
    - `pick_tools`: `tools_spec(PICK_TOOLS, [PickerAnswer])`;
    - `parsed_request`, `follow_up_reading`, `intent`: `model_json_schema()` of each model.
  - `VERSIONS: dict[str, str]` holds the five pinned values from the Global Constraints, keyed `main`, `planner`, `picker`, `parse`, `reader`.
  - `current_versions() -> dict[str, str]`.
  - `dump_specs() -> str`: JSON of `{"specs": {...}, "versions": {...}}`, `sort_keys=False`, `ensure_ascii=False`, `indent=2`.
  - `assert_snapshot(name: str, text: str) -> None`:
    - compares `text` with `tests/snapshots/results/<name>.txt` byte for byte;
    - with the environment variable `MMD_WRITE_SNAPSHOTS=1` it writes the file instead and fails the test with "snapshot written";
    - reads and writes with `newline=""`, so a CRLF checkout cannot change the bytes.
  - `python -m tests.snapshots --write-specs` (run from `backend/`) writes `specs.json` in the app's import order: it imports `minemydinner.main` first.
- Later tasks rely on: `assert_snapshot`, `specs.json`, and the subprocess test ids `app_first`, `main_tools_first`, `memory_runner_first`.

- [ ] **Step 1: Write the spec snapshot.** Run `$py -m tests.snapshots --write-specs` once.
  - Snapshot files keep their exact bytes in any checkout: add `backend/tests/snapshots/** -text` to the root `.gitattributes` (create it if there is none).
  - Open `specs.json` and confirm its search `dish_type` enum reads `"meat dish", "vegetable dish", "soup", "staple food", "dessert", "snack"`.
- [ ] **Step 2: Write the tests** in `test_tool_snapshots.py`:
  - `test_versions_are_pinned`: `current_versions() == VERSIONS`, in this process.
  - `test_specs_in_fresh_process[app_first|main_tools_first|memory_runner_first]`:
    - `subprocess.run([sys.executable, "-c", code], cwd=backend, capture_output=True)` imports `minemydinner.main`, `minemydinner.agent.main.tools` or `minemydinner.evaluation.memory` first, then prints `dump_specs()`;
    - the output equals `specs.json` byte for byte; on a mismatch the test parses both and its message names the surface (or version) and the first differing line;
    - `main_tools_first` and `memory_runner_first` are `pytest.mark.xfail(strict=True, reason="F1: dish type Literal order depends on import order; fixed by A0b")`.
  - The result snapshots. Each builds its input on the `seeded` test database with an `InMemoryStore` holding two notes (one with `complaint: true`) and one taste preference. Each calls `assert_snapshot`:
    - `test_main_search_result_snapshot`: the `ToolMessage` content of the main agent's `search_recipes`. Include one blocked dish and one dish with a note.
    - `test_planner_search_result_snapshot[agent|workflow]`: the planner's `search_recipes_tool` content, with `memory_store` set and with `None`.
    - `test_opening_snapshot[agent|workflow]`: the planner opening text. The agent case has the shortlist with ratings and notes, plus the memory lines with a fixed `today`.
    - `test_context_block_snapshot`: `context_block(...)` with a plan, a note and a preference.
  - Stable values: recipe ids, plan ids and timestamps that a reused database can change are replaced in the text before comparing. Use one helper `stable(text: str, ids: dict[int, str]) -> str` that swaps each id for `<id:title>`. Store keys and created times are fixed by the test.
  - Extend existing tests where one already builds the input (`tests/test_planner_memory.py`, `tests/test_main_tools_read.py`, `tests/test_main_context.py`). Do not build a second fixture.
- [ ] **Step 3: Make `test_workflow_search_and_shortlist_unchanged` compare whole hits.** Today it compares key order. It should compare every hit dict, values included, against a pinned list built from the seeded recipes. Do not drop any of its current asserts.
- [ ] **Step 4: Write the result snapshot files** with `MMD_WRITE_SNAPSHOTS=1`. Read each one and check that it shows today's behaviour: notes on agent hits, none on workflow hits, the memory lines only in the agent opening. Then run without the variable. Run `$py -m pytest tests/test_tool_snapshots.py tests/test_dish_memory.py -q`. Expected: pass, with 2 xfailed.
- [ ] **Step 5: Docs.**
  - `docs/local-development.md`: the two regeneration commands, and the rule that a snapshot is rewritten only when a change to what models see was accepted.
  - `docs/phase-1-carryover.md`: create the section "Deferred from the main agent tools review plan" (empty list for now).
- [ ] **Step 6: Run the full backend suite** (`$py -m pytest -q`). Expected: pass.
- [ ] **Step 7: Commit** (user): `git commit -m "test: tool spec and result snapshots"`.

### Task 2: One dish type order (A0b)

**Files:**
- Create: `backend/minemydinner/dish_types.py`
- Modify:
  - `backend/minemydinner/agent/follow_up.py:21`;
  - `backend/minemydinner/planning/tools.py:148`;
  - `backend/tests/test_tool_snapshots.py`;
  - `docs/prompt-versions.md`.

**Interfaces:**
- Produces `minemydinner/dish_types.py`:
  - `PlannerDishType = Literal["meat dish", "vegetable dish", "soup", "staple food", "dessert", "snack"]`;
  - `PLANNER_DISH_TYPES: tuple[str, ...] = get_args(PlannerDishType)`.
  - It is a leaf module: it imports nothing from `minemydinner`.
- `follow_up.DishType = PlannerDishType` and `planning.tools.SearchDishType = PlannerDishType`. Both names stay, so importers do not change.
- Task 9 uses `PLANNER_DISH_TYPES`.

- [ ] **Step 1: Remove the two `xfail` marks.** Run `$py -m pytest tests/test_tool_snapshots.py -q`. Expected: `main_tools_first` and `memory_runner_first` FAIL on the planner `dish_type` enum order.
- [ ] **Step 2: Implement.** Make the two aliases as in Interfaces. `DISH_TYPES` in `constants.py` is not touched. Add a test `test_dish_type_literals_are_one`: `follow_up.DishType is planning.tools.SearchDishType`, and `set(PLANNER_DISH_TYPES) == set(DISH_TYPES) - {"other"}`.
- [ ] **Step 3: Run** `$py -m pytest tests/test_tool_snapshots.py tests/test_planning_tools.py tests/test_follow_up.py -q`. Expected: pass, no xfail.
- [ ] **Step 4: `docs/prompt-versions.md`.** Add a note with the date: before this change, the memory runner (`evaluation.memory`) sent the planner's and the picker's search schema with `snack` before `dessert` (planner `ec260ff5e2a8`, picker `1d316e693fc3`, never recorded, since memory runs record only `MAIN_TOOLS_VERSION`). From now on it sends the app's order. The app and the planning runner are unchanged.
- [ ] **Step 5: Run the full suite.** Expected: pass.
- [ ] **Step 6: Commit** (user): `git commit -m "refactor: one dish type literal"`.

### Task 3: One prompt hasher (A6)

**Files:**
- Create: `backend/minemydinner/prompt_hash.py`
- Modify:
  - `backend/minemydinner/evaluation/planning.py` (`prompt_files`, `agent_conditions`);
  - `backend/minemydinner/evaluation/memory.py` (`prompt_files`, `main_prompt_sha256`, `_file_info` for prompt files);
  - `backend/tests/test_main_engine.py` and `backend/tests/test_agent_request.py` (the frozen-prompt tests);
  - `docs/prompt-versions.md`.
- Test: `backend/tests/test_prompt_hash.py`

**Interfaces:**
- Produces `prompt_sha256(path: Path) -> str`: SHA-256 of the file's bytes with `b"\r\n"` replaced by `b"\n"`.
- `_file_info` in both runners keeps raw bytes for non-prompt files. This is the designer's pick of the builder's call, so `docs/local-development.md` does not change. Prompt files hashed through `_file_info` use `prompt_sha256`.

- [ ] **Step 1: Write the failing tests** in `test_prompt_hash.py`:
  - `test_prompt_hash_reads_crlf_as_lf`: two temp files, `b"a\r\nb\n"` and `b"a\nb\n"`, give the same hash, equal to `hashlib.sha256(b"a\nb\n").hexdigest()`.
  - `test_runner_records_use_prompt_hash`: `agent_conditions`' `prompt_sha256` and `planner_prompt_sha256`, both runners' `prompt_files` values, and `main_prompt_sha256()` equal `prompt_sha256` of the same files. Build `agent_conditions` with the fake client the existing planning eval tests use.
  - `test_main_v4_lf_hash`: `prompt_sha256` of `main_v4.md` is `0d26ccb2d2147b892f5b3bc069a6870799f663679b5b8f60ed6154b9a844fcd1`.
- [ ] **Step 2: Run them** (`$py -m pytest tests/test_prompt_hash.py -q`). Expected: the record test fails (raw hashes of CRLF files).
- [ ] **Step 3: Implement.**
  - Every prompt hash in the two runners calls `prompt_sha256`.
  - The frozen-prompt tests call it in place of their inline `read_bytes().replace(...)`. Their pinned digests do not change.
- [ ] **Step 4: Run** the new tests, `tests/test_main_engine.py`, `tests/test_agent_request.py`, `tests/test_planning_eval.py` and `tests/test_memory_eval.py`. Expected: pass.
- [ ] **Step 5: `docs/prompt-versions.md`.** Add a note with the date:
  - run records written from this change on hash prompts with CRLF read as LF;
  - earlier records keep raw-byte hashes;
  - for a file that was LF in the working tree both give the same value (so `ef20…` of `planner_v6`'s dev and held-out runs is its LF hash).
- [ ] **Step 6: Run the full suite.** Expected: pass.
- [ ] **Step 7: Commit** (user): `git commit -m "refactor: one prompt hasher for run records"`.

### Task 4: The main agent's own argument schemas (A1)

**Files:**
- Create: `backend/minemydinner/agent/main/schemas.py`
- Modify:
  - `backend/minemydinner/agent/request.py` (extract shared validator logic only);
  - `backend/minemydinner/agent/follow_up.py` (the same, if `ReadConditions` has validators);
  - `backend/minemydinner/agent/main/tools_plan.py`, `tools_diners.py`, `tools_conditions.py`.
- Test: `backend/tests/test_main_schemas.py`

**Interfaces:**
- Produces `agent/main/schemas.py`, with the same class names, fields, types, defaults, descriptions and validators as today:
  - `AvoidItem`, `StatedRules`, `StatedGuest`, `StatedFriendRules`, `ReadAvoidGroup`, `ParsedRequest` and the bound and count Literals they use, copied from `agent/request.py:100-326`;
  - `ReadConditions`, copied from `agent/follow_up.py:86`. Its dish type is `PlannerDishType` from Task 2.
- Validator bodies are not copied. Each validator calls one module-level function in its home module, and both copies call it. For example, `StatedRules._known_allergens` calls `known_allergen_names(...)` in `agent/request.py`. The names are the builder's; they are public.
- `make_plan.request` and `change_diners.people` take `schemas.ParsedRequest`, and `ConditionArgs` subclasses `schemas.ReadConditions`.
- The tools still pass `model_dump()` dicts on, so code below the tool boundary does not change.

- [ ] **Step 1: Write the failing tests** in `test_main_schemas.py`:
  - `test_main_schemas_are_main_owned`: `make_plan`'s args schema class is not `agent.request.ParsedRequest`; the `change_conditions` args model is not a subclass of `follow_up.ReadConditions`.
  - `test_copies_have_identical_json_schema`: for each pair (main copy, workflow model), `model_json_schema()` is equal as JSON text.
  - `test_copies_dump_the_same_dict`: the same inputs, validated by both, `model_dump()` equal. Use one full request with guests, friend rules, avoid groups, counts and a Chinese `query` (`"想吃点清淡的"`), and one condition change.
  - `test_copies_reject_the_same_input`: an unknown allergen and an out-of-range count raise `ValidationError` in both.
- [ ] **Step 2: Run them.** Expected: the first fails.
- [ ] **Step 3: Implement** as in Interfaces.
- [ ] **Step 4: Run** `$py -m pytest tests/test_main_schemas.py tests/test_tool_snapshots.py tests/test_main_diners.py tests/test_main_conditions.py tests/test_agent_request.py -q`. Expected: pass; the `main_tools` spec snapshot is unchanged.
- [ ] **Step 5: Run the full suite.** Expected: pass.
- [ ] **Step 6: Commit** (user): `git commit -m "refactor: main agent owns its argument schemas"`.

### Task 5: Public names for shared helpers (A2, A5)

**Files:**
- Create: `backend/minemydinner/evaluation/dictionary.py`
- Modify: the defining modules and every caller found by `grep` (`agent/edits.py`, `agent/graph.py`, `agent/state.py`, `planning/tools.py`, `memory/apply.py`, `memory/store.py`, `evaluation/planning.py`, `evaluation/memory.py`, `agent/main/*.py`, tests).

**Interfaces** (pure renames; every caller and test uses the new name; no alias left behind):

| Old | New |
|---|---|
| `edits._check` | `edits.check_edit` |
| `edits._conflicts` | `edits.find_conflicts` |
| `edits._log_override` | `edits.log_override` |
| `edits._now` | `edits.now_iso` |
| `graph._reply_card` | `graph.reply_card` |
| `graph._button_card` | `graph.button_card` |
| `state._latest` | `state.latest_value` |
| `planning.tools._run` | `planning.tools.run_tool` |
| `memory.apply._dish_decision`, `_preference_decision`, `_rule_decision` | `dish_decision`, `preference_decision`, `rule_decision` |
| `memory.store._notes_namespace` | `memory.store.notes_namespace` |
| `evaluation.planning._one` | `evaluation.dictionary.dictionary_row(session, model, name_zh)` |

- The three imports outside the tools (`_fits_stock_mode`, `api.chat._snapshot`, `stock._held`) stay.
- `memory.store._now` is not in the list and stays.

- [ ] **Step 1: Write the failing test** `test_no_private_cross_module_imports` in `backend/tests/test_imports.py`:
  - parse every `.py` under `minemydinner/agent/main/`, `minemydinner/evaluation/` and `minemydinner/planning/tools.py` with `ast`;
  - fail on any `from minemydinner... import _name`, except the three left as they are (listed in the test with the reason).
- [ ] **Step 2: Run it.** Expected: FAIL, listing today's private imports.
- [ ] **Step 3: Rename** as in the table.
- [ ] **Step 4: Run** the new test and `tests/test_tool_snapshots.py`. Expected: pass. Then run the full suite. Expected: pass.
- [ ] **Step 5: Commit** (user): `git commit -m "refactor: public names for shared helpers"`.

### Task 6: One Store call for many dishes (A4)

**Files:**
- Modify: `backend/minemydinner/memory/store.py`, `backend/minemydinner/planning/dish_memory.py`
- Test: `backend/tests/test_dish_memory.py`

**Interfaces:**
- Produces in `memory/store.py`:
  - `planning_notes_many(store: BaseStore, recipe_ids: Sequence[int]) -> dict[int, list[dict]]`;
  - it makes one `store.batch([SearchOp(notes_namespace(id), limit=SEARCH_LIMIT) for id in ids])` call;
  - each id's items are then selected as `planning_notes` does today. The selection is one shared function, `_select_planning_notes(items) -> list[dict]`, private to the module.
- `planning_notes(store, recipe_id)` keeps its signature and result. It calls the same selection.
- `dish_memory` calls `planning_notes_many` once.
- The context block's `labelled_dish_notes` stays as it is (the designer's call: it lists every note of a dish, not the planning selection).

- [ ] **Step 1: Write the failing test** `test_dish_memory_reads_the_store_once`: wrap an `InMemoryStore` so that it counts `batch` calls. `dish_memory` for three dishes with notes makes exactly one call. The result equals the per-dish `planning_notes` results.
- [ ] **Step 2: Run it.** Expected: FAIL (three calls).
- [ ] **Step 3: Implement** as in Interfaces.
- [ ] **Step 4: Run** `tests/test_dish_memory.py`, `tests/test_planner_memory.py`, `tests/test_main_tools_read.py`, `tests/test_tool_snapshots.py`. Expected: pass, snapshots unchanged. Then run the full suite. Expected: pass.
- [ ] **Step 5: Commit** (user): `git commit -m "perf: one store call for dish notes"`.

### Task 7: Shared small pieces (A7)

**Files:**
- Create: `backend/minemydinner/text_lines.py`
- Modify:
  - `planning/dish_memory.py`, `planning/tools.py`;
  - `agent/main/tool_message.py`, `tools_read.py`, `tools_change.py`, `tools_conditions.py`, `tools_counts.py`, `tools_diners.py`, `tools_button.py`, `tools_plan.py`, `turn.py`, `context.py`, the tool modules that define tool names;
  - `agent/planner_memory.py`, `agent/graph.py` (callers of `turn_words`);
  - tests that call the renamed functions.

**Interfaces:**
- `text_lines.one_line(text: str, limit: int | None = None) -> str` is `" ".join(text.split())`, then cut to `limit`. It replaces the three `_one_line` functions: `context.py` (no limit), `planner_memory.py`, `dish_memory.py`.
- `dish_memory.hit_notes(memory: dict[int, dict], recipe_id: int) -> dict` returns `{"notes": memory[recipe_id]["notes"]}`. Both searches spread it last into each hit, so key order is as today. Task 8 (A3) extends this module.
- `tool_message.py`:
  - `has_dishes(plan: dict | None) -> bool`;
  - `no_plan_command(runtime: ToolRuntime, **extra: Any) -> Command` sends `{"status": "no_plan", **extra}`.
  - `change_conditions`, `change_counts`, `change_diners`, `change_plan`, `confirm_conflicts` call `no_plan_command(runtime)`.
  - `apply_button` keeps its own condition and calls `no_plan_command(runtime, button=action)`.
- `agent/main/plan_counts.py`: `present_counts(dishes: Sequence[dict]) -> dict` is `count_categories(r["dish_type"] for r in dishes)`. It is used by `change_conditions`, `change_counts`, `apply_button` and `change_diners`.
- `_states_counts` is defined once, as `states_counts(fields: dict) -> bool` in `plan_counts.py`, and used by `tools_plan.py` and `tools_diners.py`.
- Renames:
  - `tools_change.turn_words` → `turn_user_text(state: dict) -> str`;
  - `planner_memory.turn_words` → `newest_user_words(messages) -> str | None`.
- Tool name constants:
  - each tool module defines its tools' names as constants (`MAKE_PLAN = "make_plan"`, …) and passes them to `@tool(...)`. `APPLY_BUTTON` and `SAVE_PLAN` exist already;
  - `turn.py`'s `SOLO_TOOLS`, `RULE_TOOLS` and `PLAN_WRITING_TOOLS` use the constants.
- `get_recipe` and `get_inventory` stay two tools each.

- [ ] **Step 1: Write the failing tests:**
  - `test_one_line` in `backend/tests/test_text_lines.py`: `one_line("a\n b  c")` is `"a b c"`, and `one_line("abcdef", 3)` is `"abc"`.
  - `test_tool_sets_use_defined_names` in `tests/test_main_engine.py`: every name in `SOLO_TOOLS | PLAN_WRITING_TOOLS | RULE_TOOLS` is the name of a tool in `ALL_TOOLS`.
  - `test_no_plan_payloads` in `tests/test_main_buttons.py` or `tests/test_main_changes.py`, whichever already has a no-plan case: each of the six tools with no current plan returns today's payload. That is `{"status": "no_plan"}`, plus `"button"` for `apply_button`.
- [ ] **Step 2: Run them.** Expected: `test_one_line` fails (no module). The other two may pass already: they pin today's behaviour for the refactor.
- [ ] **Step 3: Implement** as in Interfaces.
- [ ] **Step 4: Run** the new tests and `tests/test_tool_snapshots.py`. Expected: pass, snapshots unchanged. Then run the full suite. Expected: pass.
- [ ] **Step 5: Commit** (user): `git commit -m "refactor: shared small pieces of the main agent tools"`.

### Task 8: A failed memory read does not fail the turn (A3)

**Files:**
- Modify:
  - `planning/dish_memory.py`, `planning/tools.py` (`PlannerDeps`, the planner's search);
  - `agent/graph.py` (`build_opening`, `planner_context`);
  - `agent/planner_memory.py` (`memory_lines`);
  - `agent/main/tools_read.py`, `agent/main/context.py`, `agent/main/turn.py` (the context middleware);
  - `docs/planner-what-each-model-sees.md`.
- Test: `backend/tests/test_memory_unavailable.py`

**Interfaces:**
- `dish_memory` returns `DishMemory`, a `dict[int, dict]` subclass with `unavailable: bool`:
  - when the Store call raises any `Exception`, the result has every id with its database rating and `"notes": []`, and `unavailable=True`;
  - the log line is `logger.warning("memory read failed: %s", type(exc).__name__)`, so no message text and no URL;
  - existing callers and tests that treat it as a dict do not change.
- `dish_memory.memory_fields(memory: DishMemory) -> dict` returns `{"memory_unavailable": True}` when unavailable, else `{}`. Both searches spread it last into the top-level result.
- `memory_lines(today, preferences: Sequence[str] | None, words, brief, notes_unavailable: bool = False)`:
  - `preferences=None` gives `The user's taste preferences (soft, the user's own): unavailable this time`;
  - `notes_unavailable=True` adds `Dish notes: unavailable this time, so the notes lists are empty.` right after the preference line(s);
  - with today's arguments the text is unchanged.
- `build_opening` guards `list_taste_preferences` (passing `None` on failure) and uses `memory.unavailable`.
- Context block:
  - `_memory_lines` guards `list_taste_preferences` and the Store read inside `_note_lines` (`dish_labels`);
  - on a failure it prints `Preferences: unavailable this time` / `Notes: unavailable this time` in place of that list;
  - `context_block(..., on_memory_unavailable: Callable[[], None] | None = None)` calls the callback once per build when either read failed.
- The event is `{"kind": "memory_unavailable", "where": "opening" | "planner_search" | "main_search" | "context_block"}`:
  - `opening`: `build_opening`'s caller records it on the planner's run (`state["run_id"]`);
  - `planner_search`: `PlannerDeps.on_memory_unavailable: Callable[[str], None] | None = None`. `planner_context` sets it to record on `state["run_id"]` on the agent engine only;
  - `main_search`: the main agent's search records on `runtime.state["turn_run_id"]` through `deps.recorder`;
  - `context_block`: the middleware records on `turn_run_id`. It keeps a `set[int]` of run ids it has recorded for, so a turn gets the event once.
  - No event is recorded when `turn_run_id` or `run_id` is `None`.
- Only Store calls are guarded. Session and SQL errors are not caught here.

- [ ] **Step 1: Write the failing tests** in `test_memory_unavailable.py`. Use `class BrokenStore(InMemoryStore)` whose `batch` raises `RuntimeError("store down")`, and a recorder fake that collects events.
  - `test_store_failure_keeps_ratings`: `dish_memory` with `BrokenStore` gives the seeded rating, `notes == []` and `unavailable is True`.
  - `test_main_search_memory_unavailable`: the main agent's search returns hits with `"notes": []`, blocked reasons as normal, `"memory_unavailable": true` as the last top-level key, and one event `where == "main_search"` on the turn run.
  - `test_planner_search_memory_unavailable`: the same for the planner's search with `memory_store=BrokenStore()`, with the event through `on_memory_unavailable("planner_search")`.
  - `test_opening_memory_unavailable`: the agent opening contains both exact lines from Interfaces, and the run gets `where == "opening"`.
  - `test_context_block_memory_unavailable`: the block contains `Preferences: unavailable this time` and `Notes: unavailable this time`.
  - `test_context_block_event_once_per_turn`: two model calls in one turn give one `context_block` event.
  - `test_database_error_still_fails_the_tool`: a session factory that raises `OperationalError` makes the main search return `{"error": "tool_failed"}` as today.
  - `test_memory_lines_unchanged_without_failure`: `memory_lines` with a list of preferences and the default `notes_unavailable` equals the exact text `test_memory_lines_exact` pins.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement** as in Interfaces.
- [ ] **Step 4: Run** the new tests, `tests/test_tool_snapshots.py`, `tests/test_planner_memory.py`, `tests/test_main_context.py`, `tests/test_dish_memory.py`, `tests/test_main_tools_read.py`. Expected: pass, snapshots unchanged.
- [ ] **Step 5: `docs/planner-what-each-model-sees.md`.** Add the A3 lines and the search field, in the sections on the opening, the search results and the context block. Say that they appear only when a memory read fails.
- [ ] **Step 6: Run the full suite.** Expected: pass.
- [ ] **Step 7: Commit** (user): `git commit -m "feat: planning goes on when memory cannot be read"`.

### Task 9: A wrong `dish_type` in the main agent's search (K1-a)

**Files:**
- Modify: `backend/minemydinner/agent/main/tools_read.py`, `docs/planner-what-each-model-sees.md` (Section 16)
- Test: `backend/tests/test_main_tools_read.py`

**Interfaces:**
- `resolve_dish_type(value: str | None) -> tuple[str | None, bool]`, in `tools_read.py`. It returns `(dish_type or None, ok)`:
  - `None`, `""` or spaces only give `(None, True)`;
  - a value that is a `DISH_TYPES` value (`other` included) gives `(value, True)`, unchanged;
  - otherwise it folds the value (strip, lower case) and looks it up in a table built at import time;
  - the table holds every word of `DISH_TYPE_WORDS`, plus `meat` → `meat dish`, `vegetable` and `veg` → `vegetable dish`, `staple` → `staple food`;
  - if the folded value is not in the table, the lookup tries it again without a trailing `s`, then without a trailing `es`;
  - no other Chinese word is added in code;
  - anything else gives `(None, False)`.
- When `ok` is `False`, the tool returns `{"error": "unknown_dish_type", "dish_types": list(PLANNER_DISH_TYPES)}` without searching.
- The argument stays `dish_type: str` with today's description, so the `main_tools` spec snapshot does not move.

- [ ] **Step 1: Write the failing tests:**
  - `test_dish_type_exact_values`: each `DISH_TYPES` value and `None`/`""`/`"  "` resolve as in Interfaces. A search with `"Soup"` gives the same tool content as a search with `"soup"`.
  - `test_dish_type_words`:
    - `"meat"`, `"MEAT"` and `"meat dishes"` → `meat dish`;
    - `"汤"` and `" Soups "` → `soup`;
    - `"veg"` and `"vegetables"` → `vegetable dish`;
    - `"主食"` and `"staples"` → `staple food`;
    - `"desserts"` → `dessert`; `"小吃"` → `snack`.
  - `test_dish_type_unknown_word`: `"甜点"` and `"fish"` return exactly `{"error": "unknown_dish_type", "dish_types": ["meat dish", "vegetable dish", "soup", "staple food", "dessert", "snack"]}`, and no search runs (patch `search_recipes` to fail if called).
- [ ] **Step 2: Run them.** Expected: the word and unknown tests fail.
- [ ] **Step 3: Implement** as in Interfaces.
- [ ] **Step 4: Run** `tests/test_main_tools_read.py` and `tests/test_tool_snapshots.py`. Expected: pass, specs unchanged.
- [ ] **Step 5: Section 16 of `docs/planner-what-each-model-sees.md`:** the error result, and the recognised words with where they come from.
- [ ] **Step 6: Run the full suite.** Expected: pass.
- [ ] **Step 7: Commit** (user): `git commit -m "fix: main search reads or rejects an unknown dish type"`.

### Task 10: Docs, carryover and the fresh database run (controller)

**Files:** `docs/phase-1-carryover.md`, `docs/investigations/2026-12-29-main-agent-tools-review.md` (a status line in 5.C only)

- [ ] **Step 1: Close items in the carryover.** Move these under "Closed items", each with a status line naming the task:
  - the private-imports items;
  - one Store search per hit;
  - the Store failure item;
  - the prompt hash items;
  - the `dish_type` items (K1; K1-b stays open for plan 4);
  - "Schema archive small gaps" for the `DishType` order;
  - "`change_counts` repeats the plan load";
  - "The workflow search test checks key order".
- [ ] **Step 2: Check the new section.** It holds every finding the task reviews deferred, each with a status tag.
- [ ] **Step 3: Run the full suite on a fresh empty scratch database,** as CI does. Point `DATABASE_URL` for that run only at a new scratch database; the user creates and drops it, and gives the command. Expected: pass, with the result snapshots unchanged.
- [ ] **Step 4: Check the versions in the app's process.** Run `$py -c "import minemydinner.main; from tests.snapshots import current_versions; print(current_versions())"` from `backend/`. Expected: the five values of the Global Constraints.
- [ ] **Step 5: Final whole-branch review** (subagent-driven-development's last step). Deferred findings go to the carryover section.
- [ ] **Step 6: Commit** (user): `git commit -m "docs: close main agent tools review items"`.
