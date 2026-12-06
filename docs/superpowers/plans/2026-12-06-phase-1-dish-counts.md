# One owner of the dish counts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On agent threads, the meal's dish counts live in one stored target that changes only through one function, for the user's words, buttons, hand edits and (while the counts are the defaults) headcount changes; the agent sees the target and the present counts in every result; the user sets the default counts on the People page.

**Architecture:**
- A pure module `agent/main/counts.py` holds `MealTarget` and `apply_count_change(target, op, present, table)`. Nothing else on agent threads computes counts.
- A new persistent thread key `meal_target` (agent threads only; workflow threads never write it) and a server-only card field of the same name, so card versions, Restore and Keep carry it.
- Every agent path calls the function: `make_plan`, a new `change_counts` tool, `change_conditions` (no counts argument any more), `change_diners`, `apply_button`, `change_plan`, hand edits. The spec's count fields are derived from the target (`spec_with_target`).
- The `count_owed` patch, `revision_spec(owed=...)` and the agent's use of `revision_spec`, `on_plan_counts` and `moved_counts` are removed. Workflow code paths stay as they are.
- The default table is a user preference read by `default_composition` (both engines; identical until edited), edited on the People page.
- A new prompt `main_v3` describes the counts.

**Tech Stack:** FastAPI, LangGraph 1.2 / langchain 1.4 (`create_agent`, `AgentMiddleware`, `ToolRuntime`), SQLAlchemy, pydantic, pytest; Next.js, next-intl, vitest.

**Spec:** `docs/superpowers/specs/2026-12-06-phase-1-dish-counts-design.md` (decisions 1-12, "Design", "Left to the builder").

Facts about today's code used below: `PlanSpec` (`planning/validate.py:38`, total of all counts in `[1, 12]`); `count_categories` (`planning/composition.py:34`, keys `dishes, soups, meat_dishes, vegetable_dishes, staples, desserts, snacks`); `count_gaps` (`agent/change_rules.py`) and `_count_surplus` (`agent/main/conditions.py`); `PERSISTENT_KEYS` (`agent/graph.py:852`) plus `ChatState` (`agent/state.py:81`) — a new persistent key needs both, and `plan_meal` overwrites persistent keys from the plan flow's output.

## Global Constraints

- **The workflow engine's behaviour is unchanged.** With `CHAT_ENGINE` unset or `workflow`, behaviour, events, prompts and records are as before. Exceptions, both decided: the default table reads the user's preference (identical until edited), and the button label `fewer_dishes` becomes "少做一道菜" / "One dish fewer" in both engines. Shared helpers (`revision_spec`, `on_plan_counts`, `apply_action`, `_fewer_dishes`, `relax_split`, `moved_counts`, `carry_unstated`) keep their workflow behaviour; workflow tests change only for the label text.
- **A count changes only for the reasons in decision 2** of the spec; every change on agent threads goes through `apply_count_change`.
- **No compatibility branch for old agent threads** (a thread with a plan but no `meal_target` is not handled specially); before the browser check the check database's agent threads are backed up and cleared, each delete confirmed by the user.
- **Frozen prompts are never edited:** `main_v1`, `main_v2` and every prompt a record used. The new prompt is `agent/prompts/main_v3.md`.
- **Labels only** in tool payloads and the context block: "Diner N", dish titles, category names; no personal names.
- **The guarantees stay:** no rule-breaking or unknown-allergen dish enters without confirmation; library recipes only; saving blocked by open conflicts.
- Python: the interpreter from `.vscode/settings.json` (`C:/Users/sunyu/.conda/envs/python31318/python.exe`); pytest from `backend/`; one pytest process at a time (never two); test database only; no new packages. Frontend vitest, lint and build from `frontend/` in PowerShell; if Next.js asks to run `next upgrade`, do not, run the command again once.
- Never read, print or edit `.env`; never print database URLs. Subagents do not open `docs/private/`, files named `*heldout*`, or `backend/eval_data` (except the development scenario files and `runs/`), and run no paid evaluation.
- Repo files in English (Chinese only in UI translations, dictionary names, test inputs and prompt examples). The user runs every repo-changing git command; commit subjects are one short line. After each task, deferred review findings go to `docs/phase-1-carryover.md` (section "Deferred from the dish counts plan", created by Task 1).

## Review Focus

1. **A count operation that would make the meal empty or too big** (total 0 or above 12, a side below 0): refused with a `problem`, target and plan unchanged (Task 2 `test_ops_refuse_an_empty_or_oversized_meal`; Task 5 `test_change_counts_refuses_an_empty_meal`).
2. **Restore after hand edits** brings back the target of the restored version, not the edited one (Task 6 `test_restore_brings_back_the_version_target`).
3. **Removing the last dish by hand** keeps a total of at least 1 (the card shows a gap), never an invalid spec (Task 2 `test_hand_remove_never_drops_below_one`).
4. **Hand edits on a workflow thread** write no `meal_target` and behave as before (Task 6 `test_workflow_hand_edit_unchanged`).
5. **"少做一道菜" on a one-dish meal:** nothing changes and the result says so (Task 2 `test_fewer_dishes_at_one_is_unchanged`; Task 7 `test_fewer_dishes_button_at_one_dish`).

---

### Task 1: The default table as a user preference

**Files:**
- Modify: `backend/minemydinner/agent/request.py` (`default_composition`, `dish_total`, `apply_defaults`), `backend/minemydinner/agent/graph.py` (`load_context`, the people turn's `moved_counts` call), `backend/minemydinner/agent/diner_change.py` (`moved_counts`), `backend/minemydinner/api/preferences.py`
- Create: `backend/minemydinner/agent/default_table.py`
- Modify: `frontend/src/components/PeopleManager.tsx`, `frontend/src/lib/chat.ts`, `frontend/messages/en.json`, `frontend/messages/zh.json`, `frontend/src/app/styles/people.css`
- Create: `frontend/src/components/DefaultCountsEditor.tsx`
- Test: `backend/tests/test_default_table.py`, `backend/tests/test_preferences_api.py`, `frontend/src/app/[locale]/people/people.test.tsx`
- Docs: `docs/phase-1-carryover.md` (new empty section "## Deferred from the dish counts plan" after "Deferred from the main agent plan 2a", plus its counts-table row)

**Interfaces:**
- Produces: `DEFAULT_COUNTS_KEY = "default_counts"`; `BUILTIN_TABLE: tuple[tuple[int, int], ...] = ((1, 0), (2, 0), (2, 1), (2, 1), (3, 1), (3, 1))` (rows for 1, 2, 3, 4, 5, "6 or more" people; (dishes, soups)); `DefaultTable = tuple[tuple[int, int], ...]`; `load_default_table(session) -> DefaultTable` (stored value or `BUILTIN_TABLE`); `save_default_table(session, rows: DefaultTable) -> None`; `default_composition(headcount: int, table: DefaultTable = BUILTIN_TABLE) -> tuple[int, int]`; `dish_total(parsed, headcount, table=BUILTIN_TABLE)`; `apply_defaults(parsed, self_diner_id=None, headcount=None, table=BUILTIN_TABLE)`; `moved_counts(old, new, present, table=BUILTIN_TABLE)`.
- API: `GET /api/preferences/default-counts` → `{"rows": [{"dishes": int, "soups": int} x6], "builtin": [... x6]}`; `PUT /api/preferences/default-counts` body `{"rows": [...6]}` → same shape. Validation: exactly 6 rows, `dishes` 1-12, `soups` 0-11, `dishes + soups <= 12`; else 422.

- [ ] **Step 1: Write the failing tests** in `test_default_table.py`: `test_builtin_table_matches_today` (for headcount 1..8, `default_composition(h)` equals today's values: 1→(1,0), 2→(2,0), 3→(2,1), 4→(2,1), 5→(3,1), 8→(3,1)); `test_saved_table_drives_defaults` (save rows with 3 people = (3,0); `apply_defaults(ParsedRequest(headcount=3), table=load_default_table(session))` gives spec dishes 3, soups 0); `test_six_or_more_uses_the_last_row`; `test_load_falls_back_to_builtin`. In `test_preferences_api.py`: `test_default_counts_round_trip`, `test_default_counts_reject_bad_rows` (5 rows; dishes 0; soups -1; dishes+soups 13 → 422). In `people.test.tsx`: `test` "edits and saves the default counts" (change 3-person soups to 0, save, PUT body has row 3 `{dishes: 2, soups: 0}`) and "restores the built-in table" (PUT body equals `builtin`); add the `GET /api/preferences/default-counts` mock to every `mockFetch` in the file.
- [ ] **Step 2: Run them; they fail** (`pytest tests/test_default_table.py tests/test_preferences_api.py -q`; vitest `people.test.tsx`).
- [ ] **Step 3: Implement.** Storage in `AppPreference` as `set_request_style` does (JSON list of `[dishes, soups]` pairs). `load_context` (graph.py) passes `load_default_table(session)` to `apply_defaults`; the workflow people turn passes it to `moved_counts`. `default_composition` maps headcount ≤1 to row 0, ≥6 to row 5. `DefaultCountsEditor` is a `<section className="card">` under the diner list on the People page: heading `people.defaultCounts.title`, hint `people.defaultCounts.hint` ("没说数量时使用" / "Used when you give no counts"), six rows (labels `1 人`…`6 人及以上`), two number inputs per row, one primary "保存" button, a "恢复默认" button that PUTs `builtin`, errors through `Notice`. Messages under `people.defaultCounts.*` in both files.
- [ ] **Step 4: Run the tests and the full backend suite; they pass.** Frontend: vitest, lint, build in PowerShell.
- [ ] **Step 5: Report the commit:** `git add backend/minemydinner backend/tests frontend/src frontend/messages docs/phase-1-carryover.md` / `git commit -m "feat: user default dish counts"`

### Task 2: The counts module

**Files:**
- Create: `backend/minemydinner/agent/main/counts.py`
- Test: `backend/tests/test_main_counts.py`

**Interfaces:**
- Consumes: `count_categories`, `count_gaps` (change_rules.py), `_count_surplus` (move it into counts.py as `count_surplus(spec, dish_types)` and import it back in conditions.py), `PlanSpec`, `DefaultTable`, `default_composition` (Task 1).
- Produces:
  - `class MealTarget(BaseModel)`: `dishes: int`, `meat_dishes: int | None`, `vegetable_dishes: int | None`, `meat_bound: Bound | None`, `vegetable_bound: Bound | None`, `soups: int = 0`, `staples: int = 0`, `desserts: int = 0`, `snacks: int = 0`, `from_defaults: bool`. Property `split_stated -> bool` (a side is not None).
  - Operations (pydantic models, discriminated by `op`): `SetCounts(dishes, meat_dishes, vegetable_dishes, soups, staples, desserts, snacks: int | None)`, `AddCounts(category: Category, n: int = 1)`, `RemoveCounts(category, n=1)`, `SwapSide(to: Literal["meat_dishes", "vegetable_dishes"])`, `FewerDishes()`, `RelaxSplit()`, `HandAdd(dish_type: str)`, `HandRemove(dish_type: str)`, `HeadcountChange(old: int, new: int)`; `CountOp = Annotated[Union[...], Field(discriminator="op")]`; `Category = Literal["meat_dishes", "vegetable_dishes", "dishes", "soups", "staples", "desserts", "snacks"]`.
  - `class CountProblem(Exception)` with `code: str` (`"empty_meal"`, `"too_many"`, `"below_zero"`, `"no_split"`).
  - `apply_count_change(target: MealTarget, op: CountOp, present: dict[str, int], table: DefaultTable) -> MealTarget` (pure; raises `CountProblem`; returns an equal target when nothing changes).
  - `target_from_spec(spec: dict, from_defaults: bool) -> MealTarget`; `spec_with_target(spec: dict, target: MealTarget) -> dict` (replaces the count fields and bounds of a spec dump); `request_counts(target: MealTarget) -> dict` (the `ParsedRequest` count fields and bounds for planning from the target; empty when `from_defaults`).
  - `count_view(target: MealTarget, spec: dict, dish_types: list[str]) -> dict` → `{"target": {counts, only non-zero and the sides when stated}, "target_from_defaults": bool, "present": count_categories(...) non-zero, "count_gaps": ..., "count_surplus": ...}`.

The rules (spec decisions 2-12 and the "My call" lines):
- Every op except `HeadcountChange` sets `from_defaults=False`. When `from_defaults` was true, `SetCounts` sets every category it does not name to 0 (decision 4).
- `SetCounts`: a `dishes` with no side frees the split; sides with no `dishes` set `dishes` to their sum; sides with `dishes` keep both (bounds `exact`).
- `AddCounts`/`RemoveCounts` on a side: side ± n and `dishes` ± n; while the split is free, the side becomes `present[side] ± n` with bound `at_least` (add) or `at_most` (remove), the other side stays free. On `dishes`: total ± n, split freed. On soups/staples/desserts/snacks: ± n.
- `SwapSide(to)`: total unchanged, `to` +1, the other side −1; while the split is free, both sides come from `present` ±1, exact. `no_split` when the other side would go below 0.
- `FewerDishes`: total of dishes −1 (unchanged when `dishes` is 1); with both sides exact, the side with a gap (`present` below target) loses one; with no gap, both sides keep their numbers clipped to the new total with bound `at_most`; while free, sides stay free.
- `RelaxSplit`: sides and bounds None, total kept.
- `HandAdd(dish_type)`: its category has a gap (`present` below the target) → unchanged; else +1 (a side also raises `dishes`). `HandRemove`: its category has a surplus → unchanged; else −1, never below a meal total of 1. Dish types outside the counted categories change nothing.
- `HeadcountChange(old, new)`: only while `from_defaults`: `dishes, soups = default_composition(new, table)`, sides None; otherwise unchanged.
- After every op: total of all categories in `[1, 12]` (`empty_meal` / `too_many`), no count below 0 (`below_zero`), sides never above `dishes` (clip, keeping the side the op named).

- [ ] **Step 1: Write the failing tests**, one per rule, with the spec's table as data: `test_add_meat_grows_the_total` (3 = 1 meat + 2 veg → 4 = 2 + 2), `test_remove_vegetable_shrinks_the_total` (→ 2 = 1 + 1), `test_swap_keeps_the_total` (→ 3 = 2 + 1), `test_add_soup` (soups 0 → 1, dishes 3), `test_set_total_frees_the_split` (4, sides None), `test_set_from_defaults_zeroes_unnamed` (from defaults 2+1 soup, `SetCounts(dishes=4)` → soups 0), `test_add_side_with_free_split` (dishes 3 free, present meat 1 → dishes 4, meat 2 at_least), `test_fewer_dishes_takes_the_short_side` (3 = 2 + 1 exact, present meat 1 veg 1 → 2 = 1 + 1), `test_fewer_dishes_without_gap_bounds_both` (present 2 + 1 → dishes 2, meat 2 at_most, veg 1 at_most), `test_fewer_dishes_at_one_is_unchanged`, `test_relax_split_keeps_the_total`, `test_hand_add_fills_a_gap`, `test_hand_add_without_gap_grows`, `test_hand_remove_takes_a_surplus`, `test_hand_remove_without_surplus_shrinks`, `test_hand_remove_never_drops_below_one`, `test_headcount_moves_only_defaults` (from defaults 2 → 3 people: (2,0) → (2,1); stated target unchanged; with a saved table row 3 = (3,0) → (3,0)), `test_ops_refuse_an_empty_or_oversized_meal`, `test_every_op_but_headcount_ends_defaults`, `test_spec_with_target_round_trip`, `test_count_view_reports_gap_and_surplus`.
- [ ] **Step 2: Run them; they fail** (`pytest tests/test_main_counts.py -q`).
- [ ] **Step 3: Implement `counts.py`** as specified.
- [ ] **Step 4: Run them and the full backend suite; they pass.**
- [ ] **Step 5: Report the commit:** `git add backend/minemydinner/agent backend/tests/test_main_counts.py` / `git commit -m "feat: dish counts module"`

### Task 3: The target on agent threads; make_plan and change_conditions use it; count_owed removed

**Files:**
- Modify: `backend/minemydinner/agent/graph.py` (`PERSISTENT_KEYS` + `"meal_target"`), `backend/minemydinner/agent/state.py` (`ChatState.meal_target: dict | None`), `backend/minemydinner/agent/plan_card.py` (`SERVER_ONLY_CARD_FIELDS`: drop `"count_owed"`, add `"meal_target"`), `backend/minemydinner/agent/main/tools_plan.py` (`plan_meal`), `backend/minemydinner/agent/main/conditions.py`, `backend/minemydinner/agent/main/tools_conditions.py`, `backend/minemydinner/agent/change_rules.py` (remove `COUNT_OWED`, `owed_after`, `owed_counts`, `_with_owed`, the `owed` parameter), `backend/minemydinner/agent/main/changes.py`, `backend/minemydinner/agent/edits.py`, `backend/minemydinner/agent/main/tools_diners.py` (only the `owed` lines; Task 7 rewrites the rest)
- Test: `backend/tests/test_main_conditions.py`, `backend/tests/test_main_engine.py`, `backend/tests/test_main_buttons.py`, `backend/tests/test_main_diners.py`

**Interfaces:**
- Consumes: Task 2 (`MealTarget`, `target_from_spec`, `spec_with_target`, `request_counts`, `count_view`), Task 1 (`load_default_table`).
- Produces: `values["meal_target"]` (a `MealTarget` dump) on every agent thread with a plan, and the same dump on every agent card as `card["meal_target"]`; `current_target(values) -> MealTarget` in counts.py (raises `ValueError` when the thread has no target); `condition_change(session, values, *, reading=None, request=None, target: MealTarget, people_set=None, locale) -> ConditionChange` (the spec's counts come from `target`; `ConditionChange.target: MealTarget`; `count_gaps`/`count_surplus` replaced by `ConditionChange.view: dict` = `count_view`); `condition_payload` carries `**change.view`; `condition_update` writes `meal_target`.

- [ ] **Step 1: Write the failing tests:** `test_make_plan_stores_the_target` (request with no counts, 2 people → `meal_target` = 2 dishes, `from_defaults` true; payload has `target`, `present`); `test_make_plan_with_stated_counts` ("两荤一素" → 3 = 2 + 1 exact, `from_defaults` false); `test_short_make_plan_keeps_its_target` (library short of a meat dish → target 3, `count_gaps` `{"dishes": 1, "meat_dishes": 1}`); `test_typed_replan_keeps_a_stated_target` (a stated target of 4, then `make_plan` with no counts → the plan flow gets `request_counts(target)`; a `from_defaults` target is re-derived from the defaults); `test_rule_change_keeps_the_target` (the browser thread: 3 = 2 + 1, "no beef" then "no tripe" with no refill → target still 3 = 2 + 1, gaps `{"dishes": 2, "meat_dishes": 2}`); `test_change_conditions_has_no_counts_argument` (the tool schema has no `counts`). Rewrite every test that pins `count_owed` against the target — in test_main_conditions.py: `test_owed_count_stays_on_a_change_that_states_none`, `test_owed_count_without_a_removal`, `test_refill_settles_the_owed_count`, `test_grown_plan_keeps_its_size`, `test_stated_count_replaces_an_owed_count`, `test_hand_removal_is_not_owed`, `test_hand_removal_keeps_the_count_owed_before`, `test_hand_removal_on_the_card_keeps_the_count_owed_before`, `test_stated_side_stays_owed_with_the_total_met`, `test_owed_side_stays_after_a_dish_of_the_other_side`, `test_restore_keeps_the_count_owed`, `test_confirmed_add_carries_the_count_owed`; in test_main_diners.py: `test_headcount_move_keeps_an_owed_count`, `test_second_headcount_move_keeps_the_count_owed`; in test_main_buttons.py: `test_fewer_dishes_replaces_an_owed_count` (hand-edit and button ones may wait for Tasks 6 and 7, marked `xfail` with the task named until then): keep each one whose rule still holds (a shortfall stays, a hand removal is not asked for again, a stated count replaces), delete only those whose behaviour the spec removes, and list each kept/rewritten/deleted test with its reason in the report.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.** `plan_meal` sets `meal_target` after the flow: when the thread has a target that is not `from_defaults` and the request states no count, the request passed to the flow gets `request_counts(target)` first; after planning, `target_from_spec(output["spec"], from_defaults=not stated)` (stated = the request passed to the flow states a count). The card gets `card["meal_target"]`. `change_conditions` drops `ConditionArgs.counts`, its description loses the counts sentences and gains "Counts change with `change_counts`"; `condition_change` takes the spec's counts from `target` and no longer calls `revision_spec` for counts (conditions still come from `request_after` / `_cleared_conditions`); the "unchanged" test compares the spec built from the same target. `apply_agent_change` (changes.py) copies `meal_target` from the plan to the new card (Task 5 adds its rules). `edits.py` loses the `COUNT_OWED` lines (Task 6 adds the target rules).
- [ ] **Step 4: Run the tests and the full backend suite; they pass.**
- [ ] **Step 5: Report the commit:** `git add backend/minemydinner backend/tests` / `git commit -m "feat: meal target on agent threads"`

### Task 4: The change_counts tool

**Files:**
- Create: `backend/minemydinner/agent/main/tools_counts.py`
- Modify: `backend/minemydinner/agent/main/tools.py` (`ALL_TOOLS` + `COUNT_TOOLS`), `backend/minemydinner/agent/main/turn.py` (`PLAN_WRITING_TOOLS` + `"change_counts"`)
- Test: `backend/tests/test_main_counts_tool.py`

**Interfaces:**
- Consumes: Task 2 ops, Task 3 `condition_change(..., target=...)`, `condition_payload`, `condition_update`, `current_target`.
- Produces: tool `change_counts(changes: list[CountChangeArg])` where `CountChangeArg` is the model-facing form of `SetCounts | AddCounts | RemoveCounts | SwapSide | RelaxSplit` (no button or hand ops); applies them in order to the current target, then runs `condition_change` with no reading (`request` = the thread's `plan_request`) and the new target. Payload: `condition_payload` (`status`, `removed`, `kept_conflicts`, `**count_view`, `must_unmet`, `warnings`) or `{"status": "problem", "problem": code}` (target and plan unchanged) or `{"status": "no_plan"}`. Description: "Change how many dishes the meal asks for, only when the user says so. add/remove move the total with the side ("再加一道荤菜" = add meat_dishes 1); swap keeps the total ("把一道素菜换成荤菜"); set gives exact numbers ("一共做 4 道"); relax_split frees meat/vegetable. Ask the user instead of calling this for a vague wish."

- [ ] **Step 1: Write the failing tests:** `test_add_a_meat_dish` (3 = 1 + 2 → result target 4 = 2 + 2, `count_gaps` `{"dishes": 1, "meat_dishes": 1}`, state `meal_target` updated, a new card version); `test_swap_a_vegetable_for_meat`; `test_set_four_dishes`; `test_change_counts_refuses_an_empty_meal` (remove 3 of 3 → `{"status": "problem", "problem": "empty_meal"}`, state unchanged); `test_change_counts_without_plan`; `test_change_counts_is_a_plan_writer` (two plan writers in one model message: the second is "Not run").
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement** the tool, register it, add it to `PLAN_WRITING_TOOLS`.
- [ ] **Step 4: Run the tests and the full backend suite; they pass.**
- [ ] **Step 5: Report the commit:** `git add backend/minemydinner/agent/main backend/tests/test_main_counts_tool.py` / `git commit -m "feat: change_counts tool"`

### Task 5: change_plan within the target; removals the user asked for

**Files:**
- Modify: `backend/minemydinner/agent/main/changes.py` (`AgentChange`, `apply_agent_change`), `backend/minemydinner/agent/main/tools_change.py` (args, `_result`, descriptions)
- Test: `backend/tests/test_main_changes.py`

**Interfaces:**
- Consumes: Task 2 (`apply_count_change`, `HandRemove`, `count_view`), Task 3 (`current_target`, `card["meal_target"]`).
- Produces: `AgentChange.user_removes: list[int]` (ids among `remove` the user asked to drop, "去掉 X" / "X 不要了"); new `refused` reasons `"past_target"` (an add beyond the target's total or a counted category) and `"breaks_split"` (a swap that moves a dish across sides when `split_stated`); `_result` payloads `changed` and `needs_confirmation` carry `**count_view`; `confirm_conflicts` the same.

- [ ] **Step 1: Write the failing tests:** `test_add_past_the_target_is_refused` (target 3, plan 3, add one → refused `past_target`, plan unchanged); `test_fill_a_gap_is_allowed`; `test_swap_across_a_stated_split_is_refused` (target 2 + 1 exact, replace a meat dish with a vegetable dish → `breaks_split`); `test_swap_across_a_default_split_is_allowed` (from defaults, sides free); `test_user_removal_lowers_the_target` (`user_removes` → target 3 → 2, no gap); `test_agent_removal_leaves_a_gap` (remove without `user_removes` → target 3, gap 1); `test_user_removal_of_a_surplus_keeps_the_target` (decision 11); `test_change_plan_reports_counts`.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.** Checks run on the plan after removals and replacements and before adds are accepted; refused adds are listed per id like the other `refused` reasons. `user_removes` ids apply `HandRemove` in order against the present counts before each removal. Tool descriptions: `remove` for the agent's own removals; `user_removes` when the user asked to drop the dish; "you cannot add past the target or change a stated meat/vegetable split: ask the user, then use change_counts".
- [ ] **Step 4: Run the tests and the full backend suite; they pass.**
- [ ] **Step 5: Report the commit:** `git add backend/minemydinner/agent/main backend/tests/test_main_changes.py` / `git commit -m "feat: change_plan keeps to the target"`

### Task 6: Hand edits move the target on agent threads

**Files:**
- Modify: `backend/minemydinner/agent/edits.py` (`apply_edit`, `_edited_card`, `_restored_card`, `_update`)
- Test: `backend/tests/test_agent_edits.py`, `backend/tests/test_main_conditions.py` (or a new `test_main_hand_edits.py`)

**Interfaces:**
- Consumes: Task 2 (`HandAdd`, `HandRemove`, `spec_with_target`), Task 3 (`card["meal_target"]`).
- Produces: on agent threads (`values.get("engine") == "agent"`), `Add` applies `HandAdd`, `Remove` applies `HandRemove` against the card's present counts before the edit; the edited card and the update carry the new `meal_target` and the matching `spec`; `Restore` and Keep's "conflict gone" path take `meal_target` (and the spec counts) from the restored model version. Workflow threads: no `meal_target`, today's behaviour.

- [ ] **Step 1: Write the failing tests:** `test_hand_remove_lowers_the_target` (3 → 2, no gap on the card); `test_hand_add_fills_the_gap` (short card, add a vegetable dish → target unchanged, gap closed); `test_hand_add_grows_the_target`; `test_restore_brings_back_the_version_target` (remove by hand → 2; Restore → 3); `test_keep_carries_the_target`; `test_workflow_hand_edit_unchanged` (a workflow thread's Remove: no `meal_target` in the update, spec unchanged, card as before).
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.** `_update` adds `meal_target` and `spec` for agent threads.
- [ ] **Step 4: Run the tests and the full backend suite; they pass.**
- [ ] **Step 5: Report the commit:** `git add backend/minemydinner/agent/edits.py backend/tests` / `git commit -m "feat: hand edits move the meal target"`

### Task 7: change_diners, buttons and "plan again" through the target; button label

**Files:**
- Modify: `backend/minemydinner/agent/main/tools_diners.py` (drop `changed_request`'s moved counts, `with_meal_counts`, the `moved_counts` call), `backend/minemydinner/agent/main/tools_button.py`, `backend/minemydinner/agent/request.py` (`ACTION_MESSAGES` fewer_dishes: zh "少做一道菜", en "One dish fewer"), `frontend/messages/zh.json` and `en.json` (`chat.action.fewer_dishes`, `chat.actionMessage.fewer_dishes`), frontend tests and backend tests that name the old label (`test_agent_request.py`, `test_agent_graph.py:3004`, `ChatPage.test.tsx`, `PlanCard.test.tsx`)
- Test: `backend/tests/test_main_diners.py`, `backend/tests/test_main_buttons.py`

**Interfaces:**
- Consumes: Task 2 (`HeadcountChange`, `FewerDishes`, `RelaxSplit`, `request_counts`), Task 3 (`condition_change(..., target=...)`, `plan_meal`).
- Produces: `change_diners` applies `HeadcountChange(old, new)` with the user's table, then `condition_change` with the new people and target; payload adds `"defaults_moved": true` when the target moved. `apply_button`: `fewer_dishes` / `relax_split` apply `FewerDishes` / `RelaxSplit` to the target; on a card that kept its plan (`plan_kept`) → `condition_change` with the new target; on a fresh card → `plan_meal` with `request_counts(new target)`; other buttons keep today's routing and plan from the current target; "plan again" plans with `request_counts(current target)` (or the defaults when `from_defaults`). Stored `request`/`plan_request` after a diner change hold the request with `request_counts(target)`.

- [ ] **Step 1: Write the failing tests:** `test_two_to_three_people_from_defaults` (2 → 3 people, no stated counts → target (2 dishes, 1 soup), `defaults_moved` true); `test_two_to_three_people_with_stated_counts` ("两菜一汤", then a friend joins → target unchanged, no soup gap); `test_two_to_three_people_then_plan_again` (keep: 2 dishes + 1 soup); `test_saved_table_moves_the_defaults`; `test_fewer_dishes_counts_from_the_target` (target 3, short card shows 2 → target 2, no surplus; replaces `test_fewer_dishes_replaces_an_owed_count`); `test_fewer_dishes_on_a_full_card_leaves_a_surplus` (3 shown, fails for a missing ingredient → target 2, `count_surplus` `{"dishes": 1, ...}`); `test_fewer_dishes_button_at_one_dish`; `test_relax_split_keeps_the_target_total` (short card after "no beef": total stays 3); `test_count_button_on_a_fresh_card_plans_again`; `test_replan_from_the_target`. Update the label assertions to "少做一道菜" / "One dish fewer".
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.** Workflow threads keep `button_request`, `on_plan_counts` and `moved_counts` unchanged; the agent's `apply_button` uses `button_request` only for the non-count fields of the button's request and never its count rebase; `with_meal_counts` and the moved-counts part of `changed_request` are deleted with their tests rewritten (`test_three_to_five_people_keeps_the_soup`, `test_people_facts_counts_replace_the_stored_counts`, `test_stored_sides_below_the_total_are_minimums`).
- [ ] **Step 4: Run the backend suite, and frontend vitest, lint and build in PowerShell; they pass.**
- [ ] **Step 5: Report the commit:** `git add backend frontend/messages frontend/src` / `git commit -m "feat: diners and buttons use the meal target"`

### Task 8: The context block, the main_v3 prompt and the docs

**Files:**
- Modify: `backend/minemydinner/agent/main/context.py` (`_plan_lines` or a new `_count_lines`), `backend/minemydinner/agent/request.py` (`MAIN_PROMPT_VERSION = "main_v3"`)
- Create: `backend/minemydinner/agent/prompts/main_v3.md` (a copy of `main_v2.md` with the count changes)
- Modify: `backend/tests/test_main_engine.py` (`test_main_prompt_names_every_tool` expects `main_v3`), `backend/tests/test_main_context.py`
- Docs: `docs/prompt-versions.md` (row `main_v3` (current); `main_v2` loses "(current)"), `docs/planner-chat-flow.md` Section 6 (items 3, 4, 7, 8, 9 and a new item for `change_counts`; the mermaid node), `docs/planner-what-each-model-sees.md` §16 (heading `main_v3`, the context block's counts line, the tool list, the payload fields; delete "the counts ... are not in the context block"), `docs/phase-1-carryover.md` (mark the "One owner of the dish counts" item and its risks (a)-(j) `Done` with one status line each, or `Open` with a target for any this plan leaves; plan-4 references to `main_v3` become `main_v4`; the workflow people-turn item stays `Open`, "known issue, the workflow is not changed")

**Interfaces:**
- Consumes: Task 2 `count_view`, Task 3 `current_target`.
- Produces: context block line after "Current plan:" items: `Counts: target <counts>[ (from the default table)]; present <counts>[; gaps <...>][; surplus <...>]`, labels only.

`main_v3` changes from `main_v2`, and nothing else:
1. Counts: the target is the user's; change it only with `change_counts`, only when the user asks; "再加一道荤菜" = add, "把一道素菜换成荤菜" = swap, an exact number = set; a vague wish → ask.
2. `change_conditions` no longer takes counts.
3. Read `target`, `present`, `count_gaps`, `count_surplus` from results and the context block; fill gaps and remove surplus with `change_plan`; never add past the target or swap across a stated split; ask the user, then `change_counts`.
4. A removal the user asked for goes in `user_removes`; "换掉 X" is a replacement.
5. When `defaults_moved` is true, say the defaults changed the counts ("人多了，按默认加了一个汤"); never state the default table from memory, read it from the target.
6. A gap on one side with a surplus on the other means swap one dish.

- [ ] **Step 1: Write the failing tests:** `test_context_block_shows_the_counts` (target 3 = 2 + 1, present 2 → the line with "gaps dishes 1, meat_dishes 1"); `test_context_block_marks_defaults`; `test_main_prompt_names_every_tool` (now `main_v3`, includes `change_counts`).
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement** the context lines, write `main_v3.md`, update the docs.
- [ ] **Step 4: Run the full backend suite; it passes.**
- [ ] **Step 5: Report the commit:** `git add backend docs` / `git commit -m "feat: main_v3 prompt for the meal target"`

### Task 9: Browser check preparation and the optional evaluation round

**Files:** none in the repository unless the user approves the round (then `backend/eval_data/planning/runs/...` and `docs/chat-agent-evaluation-history.md`).

- [ ] **Step 1:** Back up the check database's agent threads to `docs/private/backups/` (checkpoint tables of threads whose `engine` is `agent`), list them for the user, and delete them only after the user confirms each delete.
- [ ] **Step 2:** Start the check servers (backend 8100 on `minemydinner_check` with `CHAT_ENGINE=agent`, frontend 3400) and walk the browser check with the user: the plan 2a threads (short plan after "no beef / no tripe"; 2 → 3 people then plan again; save after Keep), the People page table, "再加一道荤菜", "把一道素菜换成荤菜", a hand removal, "少做一道菜" on a short card.
- [ ] **Step 3:** Ask the user whether to run a paid round of the `counts` and `diner_changes` development sets with `--engine both --with-embeddings`; give a cost estimate first; run only on approval; record it in `docs/chat-agent-evaluation-history.md`; once a run records `main_v3`, add it to `test_used_main_prompts_are_frozen`.
