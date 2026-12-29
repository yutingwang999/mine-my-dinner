# Phase 1: main agent tools review and decoupling (design)

Date: 2026-12-29. Branch: `refactor/phase-1-main-agent-tools` (from `main` at 6d461ac, after the memory-in-planning plan merged as PR #27).

The read-only review this design builds on is `docs/investigations/2026-12-29-main-agent-tools-review.md`. Its Section 5.C holds the user's picks. Item ids (A0, A0b, A1, ..., K1-a, F1, ...) are the review's.

## Intent

Clean up the tools of the main agent and the planner before plan 4 tunes `main_v5` against them (carryover, "The order of the next main agent plans"). After plan 4, a change to a tool's names, arguments or results would void that tuning and reach real use, so the cleanup happens now.

The cleanup must not change what any model sees, except in two narrow cases the user accepted: a wrong `dish_type` in the main agent's search (K1-a), and a failed memory read (A3). Earlier evaluation rounds stay comparable, and tests prove it. There is no paid evaluation in this plan.

## Goals

1. A safety net first: tests that fail when any model-facing tool schema or the key tool results change by one byte (A0).
2. The planner's and picker's tool schema no longer depends on import order (A0b, finding F1).
3. The main agent's tool argument schemas are its own, no longer the workflow parse's or reader's models (A1).
4. No private helper is imported across modules by the tools or the evaluation runners (A2, A5).
5. A failed Store read no longer fails a plan, a search or a turn (A3).
6. Notes for many dishes are read with one Store call (A4).
7. Run records hash prompts the way the frozen-prompt tests do (A6).
8. Repeated small pieces are written once (A7).
9. The main agent's `search_recipes` never answers a wrong `dish_type` with silent empty hits (K1-a).

## Non-goals

- No prompt change: `main_v4`, `planner_v5`, `planner_v6`, `pick_v6` and the workflow prompts stay frozen.
- No change of tool names, argument schemas or descriptions, so `MAIN_TOOLS_VERSION`, `TOOLS_VERSION`, `PICK_TOOLS_VERSION`, `PARSE_SCHEMA_VERSION` and `READER_SCHEMA_VERSION` keep their values.
- Not in this plan (review 5.C): A8 (splitting `apply_agent_change`); the favourites switch and `planner_v7` (their own plan, next); K1-b, B5, B6 and anything else of plan 4.
- No change to the workflow engine's behaviour.
- No database migration.

## Anti-goals (a failure even if it works)

- A version value changes, or a model's input changes in a case the user did not accept.
- A test is loosened or deleted to make a refactor pass.
- A refactor of the memory wiring (`memory_in_planning`, `memory_store`, `dish_memory` on the three search paths) makes any of plan 3's wiring tests fail, or turns one into a weaker check.
- The workflow engine sends different bytes to any model.

## Constraints

- The project rules in `CLAUDE.md`: the user runs every git command that changes the repo (one-line commit messages); the interpreter from `.vscode/settings.json`; no new packages; no `.env` access; files in English.
- Test database only, or the check database `minemydinner_check`. One pytest run at a time, which every subagent dispatch must say.
- Subagents never open `docs/private/`, files whose names contain `heldout`, or anything under `backend/eval_data` other than the development sets and `runs`. Subagents run no paid evaluation.
- Frontend tests run in PowerShell from `frontend/`; if Next.js suggests `next upgrade`, do not run it, run the command again.
- After each task, findings deferred by its review go to a new section "Deferred from the main agent tools review plan" in `docs/phase-1-carryover.md`, each with a status tag.

## Approaches

- **A safety net of full snapshots, then small refactors (chosen).** The first task stores the full model-facing spec of every tool surface as JSON files and compares them in fresh processes, together with byte snapshots of the key tool results. Every later task must keep the snapshots green. A failure shows which bytes changed.
- **Pin only the version hashes.** Cheaper, but a failure says only that something changed, not what. With ten refactors in a row that slows every fix. Not chosen.
- **Refactor first, check versions at the end.** A mismatch at the end could come from any task. Not chosen.

There was one sensible way; the user approved it on 2026-12-29.

## Design

The order below is the order of the work. A0 and A0b come first; A6 comes before any later paid run.

### A0. The safety net

- **Spec snapshots.** For each surface, `tools_spec` output is stored as a JSON file under `backend/tests/` (location the builder's): the main agent's `ALL_TOOLS`, the planner's `PLANNER_TOOLS` with `PlanProposal`, the picker's `PICK_TOOLS` with `PickerAnswer`, and the JSON schemas of `ParsedRequest`, `FollowUpReading` and the route's `Intent`. A test compares them byte for byte, and the literal values of the five versions in Section 0 of the review.
- **In fresh processes, in more than one import order.** The test runs the comparison in subprocesses: one that imports the app first (`minemydinner.main`), one that imports `minemydinner.agent.main.tools` first, and one that imports `minemydinner.evaluation.memory` first. Today the second and third fail (F1); A0b makes them pass. Until A0b lands, those cases are marked expected to fail, with the reason.
- **The values to pin** are the ones the app records today: main `b87a52eb7e13`, planner `879ee251b6eb`, picker `8af3a84018f5`, parse `d6b748c00cfe`, reader `cf0dd64dba2a`. The snapshot files are generated once from the app's import order and then checked in.
- **Result snapshots.** On the seeded test database, with a known Store holding notes and preferences, byte-exact expected output for: the main agent's `search_recipes` (with a blocked dish and a note), the planner's `search_recipes` on the agent engine (with notes) and on the workflow (without), the agent engine's planner opening (shortlist with ratings and notes, the memory lines), the workflow's opening, and the main agent's context block. Several existing tests cover parts of this (Section "Tests that stay green"); the builder extends them rather than duplicating them. `test_workflow_search_and_shortlist_unchanged` moves from comparing key order to comparing whole hits (carryover item, plan 3 task 1).

### A0b. One dish type order

- Cause (F1): `follow_up.DishType` and `planning/tools.SearchDishType` are equal Literals in a different order (`dessert, snack` against `snack, dessert` from `DISH_TYPES`), and the schema of whichever is built first is reused for both.
- Fix: one model-facing dish type Literal, defined once in a leaf module, in the order the app sends today (`"meat dish", "vegetable dish", "soup", "staple food", "dessert", "snack"`); `SearchDishType` and `follow_up.DishType` both use it. `DISH_TYPES` in `constants.py` is not reordered: the database checks, the UI and other code read it.
- Effect: the app and the planning runner send the same bytes as today. The memory runner's planner calls change to the app's order; memory runs record only `MAIN_TOOLS_VERSION`, which does not move. `docs/prompt-versions.md` says so.

### A1. The main agent's own argument schemas

- Today `make_plan.request` and `change_diners.people` are the parse's `ParsedRequest`; `change_conditions` is the reader's `ReadConditions` plus `ReadAvoidGroup` (F3).
- The main agent gets its own copies of the model-facing models it takes (`ParsedRequest` and the models inside it: `StatedRules`, `StatedGuest`, `StatedFriendRules`, `AvoidItem`, `ReadAvoidGroup`, the bound and count literals; and `ReadConditions`), in a module under `agent/main/`. Field names, types, defaults, descriptions, validators and class names stay exactly as today, so the JSON schemas are byte-identical: the A0 snapshot proves it.
- Shared validation logic (for example the allergen check of `StatedRules`) is called from one place, not copied, so behaviour cannot drift; only the schema text is owned twice.
- The tools turn the copies into the same dicts as today (`model_dump()`), and code below the tool boundary keeps working on dicts and on the workflow's `ParsedRequest` as it does now. A test checks that the copy and the workflow model dump the same dict for the same input.
- Why: B5 (plan 4) changes the descriptions of the main agent's request without touching the parse's schema, and a later wording fix of the workflow no longer moves `MAIN_TOOLS_VERSION`.

### A2 and A5. Public names for shared helpers

The helpers the review lists in F4 get public names where they are defined, and every caller uses the public name: `edits._check`, `_conflicts`, `_log_override`, `_now`; `graph._reply_card`, `_button_card`; `state._latest`; `planning.tools._run`; `memory.apply._dish_decision`, `_preference_decision`, `_rule_decision`; `memory.store._notes_namespace`; `evaluation.planning._one` (moved to a helper both runners import). Pure renames; no behaviour change. The names are the builder's. The three imports outside the tools (`_fits_stock_mode`, `api.chat._snapshot`, `stock._held`) are left as they are.

### A3. A failed memory read does not fail the turn

- **Which reads.** Every Store read on the model-input path: `planning_notes` inside `dish_memory` (the main agent's search, the planner's search, the opening's shortlist), `list_taste_preferences` in the opening, and the context block's preferences and notes (`agent/main/context.py`). Only the Store call is guarded; a database error behaves as today.
- **What happens.** The error is logged (with the exception, no secret), and the step goes on without memory: the hits and shortlist candidates get `"notes": []` (ratings come from the database and stay), and the opening and the context block say memory is unavailable.
- **The words the models see, only on a failure:**
  - the planner's opening: the preferences line reads `The user's taste preferences (soft, the user's own): unavailable this time`, and, when dish notes could not be read, one more line `Dish notes: unavailable this time, so the notes lists are empty.`;
  - a search result (main agent's or planner's): one more top-level field, `"memory_unavailable": true`;
  - the context block: `Preferences: unavailable this time` and `Notes: unavailable this time` in place of the lists.
  The exact wording is the builder's, within this shape: the line says memory could not be read, never that the user has none.
- **When nothing fails,** every byte is as today; the A0 result snapshots prove it.
- The run record gets an event that memory was unavailable, so an evaluation round can tell such a run apart: on the planner's run for the opening and the planner's search, on the turn's run (`turn_run_id`) for the main agent's search and the context block. The context block is rebuilt for every model call; it records the event once per turn, not once per call (designer's call).

### A4. One Store call for many dishes

`dish_memory` reads every dish's notes with one `store.batch` of one `SearchOp` per dish (the same namespace, the same `limit`), then selects as `planning_notes` does today (two newest plus the newest older complaint, newest first). `planning_notes` keeps its single-dish form for other callers. The result is byte-identical (A0). The context block's note listing (`labelled_dish_notes`) may use the same batch read; the builder decides.

### A6. One prompt hasher

- One helper hashes a prompt file's text with `\r\n` read as `\n`, as `test_used_main_prompts_are_frozen` does. Every run record that hashes a prompt uses it: `agent_conditions` (`prompt_sha256`, `planner_prompt_sha256`) and `prompt_files` in `evaluation/planning.py`, `prompt_files`, `_file_info` (for prompt files) and `main_prompt_sha256` in `evaluation/memory.py`.
- The frozen-prompt tests read through the same helper.
- Records written before this change keep their raw-byte hashes. `docs/prompt-versions.md` says from which run on the hashes are LF-normalised, and that for a prompt file that was LF in the working tree both ways give the same hash (so `ef20…` of `planner_v6`'s dev and held-out runs equals its LF hash).
- Non-prompt files hashed by `_file_info` (scenario files and the like) are the builder's call: keep raw bytes, or normalise too and say so in `docs/local-development.md`.

### A7. Shared small pieces

- One helper attaches dish memory to hits, used by both searches.
- One guard for "no current plan with dishes" returning `no_plan`, plus one helper for the live plan's present counts, used by `change_conditions`, `change_counts`, `change_diners` and `apply_button`. The guards' payloads are not all equal today (`apply_button`'s `no_plan` carries `"button"`); the shared guard keeps each payload as it is.
- One `_states_counts`.
- The two `turn_words` get names that say what they are (the turn's user text for quotes; the newest user words for the planner, `None` for a fixed text).
- `_one_line` written once where the cut length is a parameter.
- `turn.py` uses the tool name constants the tool modules define instead of string literals.
- `get_recipe` and `get_inventory` stay as two tools each (their descriptions and arguments differ, which is outward shape); their bodies may share code.

### K1-a. A wrong `dish_type` in the main agent's search

- The argument stays a free `str` and the description is unchanged, so `MAIN_TOOLS_VERSION` stays.
- A value equal to a library dish type (the `DISH_TYPES` values, `other` included) searches as today, byte for byte.
- A value code recognises is read as that type and searched: the Chinese and English words of `DISH_TYPE_WORDS` (`agent/change_text.py`, the table the change replies already use), plus short English forms (`meat` → `meat dish`, `vegetable` and `veg` → `vegetable dish`, `staple` → `staple food`, plural forms). Folding is case-insensitive and ignores surrounding spaces. No new Chinese word is added in code (the language rule); a word outside that table is not recognised.
- A missing or empty value (`None`, `""`, or spaces only) means no filter, as today.
- Any other value returns `{"error": "unknown_dish_type", "dish_types": [<the six types the planner's search offers>]}` and no hits, so the agent can call again.
- `docs/planner-what-each-model-sees.md` Section 16 gets the new result and the recognised words. Tests cover each kind of value, including `meat`, `汤` and an unknown word.

### Docs

Updated in the same change as the code they describe: `docs/planner-what-each-model-sees.md` (A3's lines, K1-a's result), `docs/prompt-versions.md` (A0b, A6), `docs/local-development.md` if the snapshot files need a regeneration command, and `docs/phase-1-carryover.md`: the items this plan closes move under "Closed items" with a status line (among them: the private imports items, one Store search per hit, the Store failure item, the prompt hash items, the `dish_type` items K1, "Schema archive small gaps" for the `DishType` order, "`change_counts` repeats the plan load", "The workflow search test checks key order"), and the new section "Deferred from the main agent tools review plan".

## Tests that stay green

Section 6 of the review lists them; in short: plan 3's memory wiring tests in `tests/test_planner_memory.py`, `tests/test_main_tools_read.py` and `tests/test_dish_memory.py`; `test_used_main_prompts_are_frozen`, `test_main_prompt_names_every_tool` and the record test in `tests/test_main_engine.py`; `tests/test_planning_tools.py`. The whole backend suite runs green at the end of every task, and once on a fresh empty scratch database at the end of the plan (as CI does), since A0 adds fixtures.

## Decided by the user

- The scope (review 5.C, 2026-12-29): A0, A0b, A1, A2, A3, A4, A5, A6, A7, K1-a; A8 left out.
- A3 shows a line that memory is unavailable, only when a Store read fails (2026-12-29).
- K1-a maps recognised words to a type and returns an error with the valid types for any other value (2026-12-29).
- The safety-net approach (2026-12-29).
- Favourites (K2) are a separate small plan after this one, with `planner_v7` (2026-12-29).

## Left to the builder

- File locations and names of the snapshots, the new modules and the public helper names.
- How the subprocess comparison is written, and the regeneration command for the snapshots.
- The exact wording of A3's lines, within the shape above.
- Whether the context block's note listing uses A4's batch read.
- Whether `_file_info` normalises non-prompt files (A6).
- The split of the work into plan tasks, keeping A0 and A0b first.
