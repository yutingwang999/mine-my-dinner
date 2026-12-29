# Favourites in planning Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The main agent sets a `favourites` switch (`liked` / `often` / `both`) on `make_plan`. On the agent engine, code then puts the matching dishes that pass tonight's conditions first in the planner's shortlist and marks them. Matching dishes that are left out are reported with a reason. `planner_v7` tells the planner what the marked dishes are.

**Architecture:**
- Tasks 1–3 are planning code. Each is unused until Task 5 wires it in:
  - one saved-plan query shared with the recency filter;
  - the favourites lookup;
  - the shortlist placement;
  - the left-out reasons.
- Task 4 adds the switch to the main agent's schema and keeps it through every path that rebuilds the request.
- Task 5 wires it into the agent engine's opening, the planner's search, the run record and the `make_plan` result.
- Task 6 is `planner_v7`.
- Task 7 is the evaluation keys and the development set.
- Task 8 covers the docs and a fresh-database run.
- Task 9 is the paid evaluation rounds. Only the controller runs them, after a quote and the user's yes.

**Tech Stack:** LangGraph 1.2 / langchain 1.4 (`create_agent`, `ToolRuntime`), SQLAlchemy, pydantic, pytest.

**Spec:** `docs/superpowers/specs/2026-12-29-phase-1-main-agent-favourites-design.md` (approved by the user 2026-12-30). Its "My calls" section is part of it.

**Code map** (this branch's start, `cb9ab9d` + the design commits):
- **Shortlist:** `build_shortlist_result` at `planning/shortlist.py:224`, with `slots_for` at `:88`, `_spread` at `:128` and `ShortlistResult` at `:198`.
- **Search:**
  - `search_recipes` at `planning/search.py:130`;
  - the recency filter at `:203-213`;
  - the `max_time` filter at `:188-197`, with `FIRM_TIME_SOURCES` at `:21`;
  - `show_blocked` and `BlockedHit` at `:42`, `:238`, `:273`.
- **Opening:**
  - `request_summary`, `agent/graph.py:1643`;
  - `build_opening`, `:1722`;
  - `planner_context`, `:1764`;
  - `shortlist_json` and `_shortlist_candidate`, `:762-805`;
  - `GraphDeps.memory_in_planning`, `:375`.
- **Planner search:** `PlannerDeps` at `planning/tools.py:42`; memory is added to hits at `:323-334`.
- **Main agent:**
  - `make_plan_tool` and `plan_meal`: `agent/main/tools_plan.py:61`, `:74`;
  - `change_diners_tool`: `agent/main/tools_diners.py:126`;
  - "plan again": `agent/main/tools_button.py:86`;
  - `_blocked` (diner labels for blocked hits): `agent/main/tools_read.py:66`;
  - the schema copy: `agent/main/schemas.py:102`;
  - `MAIN_TOOLS_VERSION`: `agent/main/tools.py:26`.
- **Request carry:** `_CARRIED_CONDITIONS` and `carry_unstated`, `agent/change_rules.py:129`, `:148`.
- **Prompt:** `AGENT_PLANNER_PROMPT_VERSION`, `agent/request.py:36`; tests at `tests/test_agent_request.py:628` and `tests/test_planner_memory.py:222`.
- **Evaluation:**
  - the module docstring and keys, `evaluation/planning.py:1-17`;
  - the `Scenario` fields, `:300-470`;
  - rating seeding, `:1293`;
  - `check_titles`, `:1143`.
- **Safety net:** `tests/test_tool_snapshots.py`, `tests/snapshots.py` (`VERSIONS` at `:23`), `tests/snapshots/`.

## Global Constraints

- **With the switch off, nothing changes.** Every result snapshot in `tests/snapshots/results/` stays byte for byte, and every spec surface except `main_tools`. The workflow engine sends the same bytes to every model. Only Task 4 rewrites a snapshot (`specs.json`, for `main_tools`), and the `main` entry of `VERSIONS` is the only version that moves. Planner `879ee251b6eb`, picker `8af3a84018f5`, parse `d6b748c00cfe` and reader `cf0dd64dba2a` stay.
- **Values from the spec:**
  - liked = rating 4 or 5;
  - often = in 2 or more saved plans whose `confirmed_at` is in the last 90 days of real time, counted once per plan, any rating, with the thread's own saved plan (`own_plan_id`) left out;
  - `both` = the union;
  - per-type cap = `slots_for(count)`;
  - the candidate field is `"saved_plans_90d"`;
  - the summary line is `The user asks for: dishes they like` / `dishes they cook often` / `dishes they like or cook often`;
  - the result field is `favourites_left_out`;
  - the event is `{"kind": "favourites", "value", "added", "left_out"}`.
- **Engines:** only when `deps.memory_in_planning` and the request has `favourites`. The workflow keeps `planner_v5` and never reads the key.
- **Frozen prompts are never edited:** `planner_v1`–`planner_v6`, `main_v1`–`main_v4` and every other used version. `planner_v7` is a new file.
- **No test is loosened or deleted.** Plan 3's memory wiring tests stay green: `tests/test_planner_memory.py`, `tests/test_main_tools_read.py`, `tests/test_dish_memory.py`.
- **Python:**
  - the interpreter from `.vscode/settings.json` (read it; today `C:/Users/sunyu/.conda/envs/python31318/python.exe`, written `$py` below);
  - run pytest from `backend/`, **one pytest process at a time (never two)**, on the test database only;
  - no new packages, no migration.
- **Secrets and private files:**
  - never read, print or edit `.env`; never print database URLs;
  - subagents do not open `docs/private/`, files whose names contain `heldout`, or `backend/eval_data` content other than the development sets and `runs/`;
  - subagents run no paid evaluation (`--live` or any real model call).
- **Repo and process:**
  - repo files in English; Chinese only in test inputs, scenario sentences, prompt examples and dictionary names;
  - the user runs every repo-changing git command, with one-line commit subjects;
  - after each task, deferred review findings go to a new section of `docs/phase-1-carryover.md`, "Deferred from the main agent favourites plan" (created by Task 1), each with a status tag.

## Review Focus

1. **A user with no ratings and no saved plans asks for favourites.** The plan is made as without the switch, and the result says none were found (`favourites_none: true`), so the agent does not invent favourites. Test in Task 5.
2. **A saved plan holds the same dish twice, or a dish that was later deleted** (`recipe_id` null). The dish counts once for that plan; the null is skipped. Test in Task 1.
3. **"Plan again" right after saving in the same thread.** The thread's own plan does not raise the counts, so the favourites do not shift. Test in Task 1 (`own_plan_id`) and Task 4 (the key survives).
4. **A favourite that also ranks high among the ordinary candidates.** It is listed once, first, with the field; the type's ordinary slots are filled by other dishes. Test in Task 2.
5. **A favourite blocked by more than one condition** (an allergy and over the time limit). It gets one reason, the first in the fixed order, so the reply names the strongest cause. Test in Task 3.

---

### Task 1: Saved plans read once, and the favourites lookup

**Files:**
- Create: `backend/minemydinner/planning/saved_plans.py`, `backend/minemydinner/planning/favourites.py`
- Modify: `backend/minemydinner/planning/search.py:203-213` (the recency filter uses the helper)
- Modify: `docs/phase-1-carryover.md` (new section "Deferred from the main agent favourites plan", with a one-line intro)
- Test: `backend/tests/test_favourites.py`

**Interfaces:**
- Produces:
  - `saved_plan_items(since: datetime, own_plan_id: int | None) -> Select`. It selects `(MealPlanItem.recipe_id, MealPlan.id, MealPlan.confirmed_at)` for saved plans confirmed at or after `since`, with a non-null recipe and without `own_plan_id`.
  - In `favourites.py`:
    - `FavouriteKind = Literal["liked", "often", "both"]`;
    - `LIKED_MIN_RATING = 4`, `OFTEN_MIN_PLANS = 2`, `OFTEN_WINDOW_DAYS = 90`;
    - a frozen dataclass `Favourite(id: int, title: str, dish_type: str, rating: int | None, saved_plans_90d: int, last_saved: datetime | None)`;
    - `find_favourites(session: Session, kind: FavouriteKind, own_plan_id: int | None) -> list[Favourite]`.
  - The order of `find_favourites`: rating high to low (unrated last), then `saved_plans_90d` high to low, then `last_saved` newest first, then id.

- [ ] **Step 1: Write the failing tests** in `tests/test_favourites.py`. Seed recipes, `Rating` rows and `MealPlan`/`MealPlanItem` rows with explicit `confirmed_at` relative to `datetime.now(timezone.utc)`.
  - `test_liked_is_rated_4_or_5`: ratings 5, 4, 3 and none. `liked` gives the 5 and the 4, in that order.
  - `test_often_counts_plans_in_90_days`:
    - two plans 10 and 80 days ago holding dish A;
    - one plan 100 days ago and one 5 days ago holding dish B;
    - `often` gives A with `saved_plans_90d == 2`, and not B (one plan in the window).
  - `test_often_counts_any_rating`: an unrated dish and a dish rated 2, each in 2 plans, are both `often`.
  - `test_same_dish_twice_in_one_plan_counts_once` (Review Focus 2): two items of A in one plan plus one other plan gives 2. An item with `recipe_id=None` is ignored.
  - `test_own_plan_is_not_counted` (Review Focus 3): A in plans p1 and p2; `own_plan_id=p2` gives no `often`.
  - `test_both_is_the_union_in_order`: a liked dish not cooked often comes back with `saved_plans_90d == 0`. A dish that is both liked and cooked often is listed once.
- [ ] **Step 2: Run** `$py -m pytest tests/test_favourites.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `saved_plan_items` and `find_favourites`.
  - Point the recency filter in `search_recipes` at `select(sub.c.recipe_id)` of `saved_plan_items(since, ctx.constraints.own_plan_id)`, so the SQL meaning is unchanged.
  - `find_favourites` makes one query for ratings and one grouped query over `saved_plan_items` (`count(distinct plan id)`, `max(confirmed_at)`), joined to `Recipe` for title and dish type.
- [ ] **Step 4: Run** `$py -m pytest tests/test_favourites.py tests/test_planning_search.py tests/test_tool_snapshots.py -q`, then the full suite `$py -m pytest -q`. Expected: pass. If the search tests live in another file, run the file that holds the `exclude_recent_days` tests.
- [ ] **Step 5: Commit** (the user runs it)

```bash
git add backend/minemydinner/planning/saved_plans.py backend/minemydinner/planning/favourites.py backend/minemydinner/planning/search.py backend/tests/test_favourites.py docs/phase-1-carryover.md
git commit -m "feat: favourites lookup on a shared saved-plan query"
```

### Task 2: Favourites first in the shortlist

**Files:**
- Modify: `backend/minemydinner/planning/shortlist.py`
- Test: `backend/tests/test_planning_shortlist.py`

**Interfaces:**
- Consumes: `Favourite` (Task 1).
- Produces:
  - `build_shortlist_result(..., *, exclude_ids=(), favourites: Sequence[Favourite] | None = None)`.
  - `ShortlistResult` gains these fields, with defaults so every current caller is unchanged:
    - `favourite_ids: frozenset[int] = frozenset()`: the ones placed;
    - `over_cap: list[Favourite] = []`;
    - `no_cookware: list[tuple[Favourite, list[str]]] = []`;
    - `not_reached: list[Favourite] = []`: of a needed type, not among the search's hits.

- [ ] **Step 1: Write the failing tests**:
  - `test_no_favourites_same_shortlist`: `favourites=None` and `favourites=[]` give entries equal to today's call.
  - `test_favourites_first_in_order`:
    - two liked meat dishes ranked low by the query come first in the meat list, in `find_favourites` order;
    - the ordinary candidates follow, cut by `_spread` to `slots_for(count)` as today;
    - `favourite_ids` holds the two.
  - `test_favourite_listed_once` (Review Focus 4): a favourite that would also be in the ordinary cut is listed once, at the front. The ordinary part still has `slots_for(count)` other dishes when the type has them.
  - `test_favourites_capped_per_type`: with `slots_for(count) + 2` favourites of one type, the first `slots_for(count)` are placed and the rest go to `over_cap`.
  - `test_favourite_missing_cookware_not_placed`: a favourite hit with `missing_cookware` is not placed and goes to `no_cookware` with the names. It may still appear among the ordinary candidates as today.
  - `test_favourite_of_unneeded_type_skipped`: a liked soup when no soup is needed is in no list.
  - `test_favourite_left_out_by_filter_not_reached`: a liked meat dish over the time limit is in `not_reached`.
  - `test_complete_flag_counts_favourites`: a type where favourites plus ordinary candidates list every hit is `complete`.
- [ ] **Step 2: Run** `$py -m pytest tests/test_planning_shortlist.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** Per needed type:
  - placed = the favourites among `ranked` with no `missing_cookware`, in favourite order, at most `slots_for(count)`;
  - ordinary = `_spread` over `ranked` without the placed ids, with the same arguments as today;
  - the list is placed + ordinary;
  - `complete` is when `len(placed) + len(ordinary) == len(ranked)`.

  With `favourites` None or empty, the code path is today's.
- [ ] **Step 4: Run** `$py -m pytest tests/test_planning_shortlist.py tests/test_tool_snapshots.py -q`, then `$py -m pytest -q`. Expected: pass.
- [ ] **Step 5: Commit**

```bash
git add backend/minemydinner/planning/shortlist.py backend/tests/test_planning_shortlist.py
git commit -m "feat: favourites first in the shortlist"
```

### Task 3: Why a favourite was left out

**Files:**
- Modify: `backend/minemydinner/planning/favourites.py`, `backend/minemydinner/planning/search.py` (one shared time predicate)
- Test: `backend/tests/test_favourites.py`

**Interfaces:**
- Consumes: `ShortlistResult.not_reached`, `.no_cookware`, `.over_cap` (Task 2); `search_recipes(only_ids=..., show_blocked=True, limit=None)`.
- Produces:
  - `LEFT_OUT_REASONS = ("rule", "unknown_allergen", "all_use", "time_limit", "recent", "not_in_stock", "cookware", "over_cap", "other")`.
  - A frozen dataclass `LeftOut(id: int, title: str, reason: str, detail: list)`:
    - for `rule`, `detail` is the conflicts as `BlockedHit.conflicts` gives them (diner keys; Task 5 turns them into labels);
    - for `not_in_stock`, the missing line names;
    - for `cookware`, the cookware names;
    - for `all_use`, the names the dish lacks;
    - otherwise `[]`.
  - `left_out_reasons(session: Session, ctx: PlanningContext, spec: PlanSpec, parsed: ParsedRequest, result: ShortlistResult) -> list[LeftOut]`. It covers `not_reached`, then `no_cookware`, then `over_cap`, each in favourite order.
  - In `search.py`: `over_time_limit(time_min: int | None, time_source: str | None, max_time: int | None) -> bool`. It is the Python form of the search's `max_time` filter, and the search's filter docstring points to it.

- [ ] **Step 1: Write the failing tests:**
  - one per reason: a diner allergy (`rule`, the conflict's diner key in `detail`), an unknown allergen, an `all_use` name the dish lacks, over the time limit with a firm time, in a plan within `exclude_recent_days`, fridge-only with a missing line, missing cookware, and over the cap;
  - `test_time_estimate_is_not_over_limit`: an estimated time over the limit is not `time_limit` (the search keeps estimates);
  - `test_first_reason_wins` (Review Focus 5): an allergy plus over the time limit gives `rule`;
  - `test_unexplained_is_other`: a favourite in `not_reached` that no condition explains gets `other`;
  - `test_over_time_limit_matches_search`: for each pair of (time_source in `stated`, `user`, `estimated`, None) × (time_min under, at and over the limit), `over_time_limit` is true exactly when `search_recipes(max_time=...)` drops the recipe.
- [ ] **Step 2: Run** `$py -m pytest tests/test_favourites.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - For `not_reached`, call `search_recipes(session, None, ctx, only_ids=ids, show_blocked=True, limit=None)` with no other filter. From each hit, take the first true condition in `LEFT_OUT_REASONS` order:
    - `conflicts` gives `rule`;
    - `blocked_unknown` gives `unknown_allergen`;
    - `all_use` is checked with `recipes_using` per `spec.all_use` name;
    - `time_limit` uses `over_time_limit(..., spec.time_limit_min)`;
    - `recent` means the id is in `saved_plan_items` since `parsed.exclude_recent_days`;
    - `not_in_stock` applies when `spec.mode == "fridge_only"` and the hit has `missing`;
    - `cookware` means the hit has `missing_cookware`;
    - otherwise `other`.
  - `no_cookware` entries are `cookware` with their names; `over_cap` entries are `over_cap`.
  - Write no new rule check.
- [ ] **Step 4: Run** `$py -m pytest tests/test_favourites.py tests/test_tool_snapshots.py -q`, then `$py -m pytest -q`. Expected: pass.
- [ ] **Step 5: Commit**

```bash
git add backend/minemydinner/planning/favourites.py backend/minemydinner/planning/search.py backend/tests/test_favourites.py
git commit -m "feat: reasons for favourites left out"
```

### Task 4: The switch on `make_plan`

**Files:**
- Modify:
  - `backend/minemydinner/agent/main/schemas.py` (a `PlanRequest` subclass);
  - `backend/minemydinner/agent/main/tools_plan.py` (`make_plan_tool` takes it);
  - `backend/minemydinner/agent/change_rules.py` (`"favourites"` joins `_CARRIED_CONDITIONS`);
  - `backend/tests/snapshots/specs.json`;
  - `backend/tests/snapshots.py` (`VERSIONS["main"]`).
- Test: `backend/tests/test_main_schemas.py`, `backend/tests/test_main_tools_plan.py` (or the file that holds `make_plan` tests)

**Interfaces:**
- Produces: `schemas.PlanRequest(ParsedRequest)` with `favourites: Literal["liked", "often", "both"] | None = Field(default=None, description=...)`. The description follows the spec's five points ("The switch" section): its examples are `我爱吃的`, `我打过高分的`, `老样子`, `常做的那些`, `家里常做的、我爱吃的`; for nothing else (`想吃点好吃的`, `随便`, another person's taste); not a search query, names no dish. `make_plan`'s `request` is `PlanRequest`. `change_diners`' `people` stays `ParsedRequest`.
- After `make_plan`, the stored `request` and `plan_request` dicts carry `"favourites"`. The workflow's `ParsedRequest.model_validate` drops it.

- [ ] **Step 1: Write the failing tests:**
  - `test_change_diners_schema_unchanged`: `change_diners`' argument JSON schema equals the one in `specs.json` before this task. Read the old file in the test from a pinned copy of the `people` schema, or compare against `agent.request.ParsedRequest`'s schema, which is byte-equal today.
  - `test_plan_request_has_favourites`: `make_plan`'s schema has `favourites` with the enum `["liked", "often", "both"]` and default null. Every other property equals `ParsedRequest`'s.
  - `test_workflow_request_ignores_favourites`: `agent.request.ParsedRequest.model_validate({..., "favourites": "liked"})` has no such attribute and does not raise.
  - `test_carry_unstated_keeps_favourites`: `carry_unstated({...no favourites}, {"favourites": "often", ...})["favourites"] == "often"`, and a request with no `favourites` on either side is unchanged.
  - `test_plan_again_keeps_favourites` (Review Focus 3): on a main-agent thread with a stub plan flow (as the existing `make_plan` and button tests build it):
    - `make_plan` with `favourites: "liked"`, then "plan again", sends the flow a request with `"favourites": "liked"`;
    - the same after a `change_diners` turn between them.
- [ ] **Step 2: Run** `$py -m pytest tests/test_main_schemas.py <the make_plan test file> -q`. Expected: FAIL.
- [ ] **Step 3: Implement:**
  - the subclass;
  - the tool's type;
  - the carried key;
  - regenerate the spec snapshot with `$py tests/snapshots.py --write-specs`;
  - set `VERSIONS["main"]` to the new `MAIN_TOOLS_VERSION`.

  Then check `git diff backend/tests/snapshots/specs.json`: only `main_tools` (`make_plan`'s `request`) moves.
- [ ] **Step 4: Run** `$py -m pytest tests/test_tool_snapshots.py tests/test_main_schemas.py <the make_plan test file> tests/test_change_rules.py -q`, then `$py -m pytest -q`. Expected: pass. Use the file that holds the `carry_unstated` tests if it has another name.
- [ ] **Step 5: Commit**

```bash
git add backend/minemydinner/agent/main/schemas.py backend/minemydinner/agent/main/tools_plan.py backend/minemydinner/agent/change_rules.py backend/tests/snapshots/specs.json backend/tests/snapshots.py backend/tests/test_main_schemas.py <the make_plan test file>
git commit -m "feat: make_plan takes a favourites switch"
```

### Task 5: The agent engine uses the switch

**Files:**
- Modify:
  - `backend/minemydinner/agent/graph.py` (`request_summary`, `build_opening`, `shortlist_json` / `_shortlist_candidate`, `planner_context`);
  - `backend/minemydinner/agent/state.py` (`favourites_outcome`);
  - `backend/minemydinner/planning/tools.py` (`PlannerDeps.favourites`, the planner search's field);
  - `backend/minemydinner/agent/main/tools_plan.py` (the result fields);
  - `backend/minemydinner/agent/main/tools_read.py` (the label helper made public).
- Test: `backend/tests/test_planner_memory.py`, `backend/tests/test_favourites_flow.py`

**Interfaces:**
- Consumes: Tasks 1–4.
- Produces:
  - `ChatState.favourites_outcome: dict | None`, set once per run by `build_opening`:
    - `{"value": kind, "added": [{"id", "title"}], "left_out": [LeftOut as dict]}`;
    - None when the switch is off or on the workflow.
  - `PlannerDeps.favourites: dict[int, int] | None = None`: every dish `find_favourites` returned, id → `saved_plans_90d`. The planner's search marks any of them it finds, placed or not (the spec: "each favourite hit").
  - `shortlist_json(..., favourites: dict[int, int] | None = None)`.
  - `diner_conflicts(session, state, conflicts: list[dict]) -> list[dict]` in `tools_read.py`, the body of today's `_blocked` taking conflicts. `_blocked` calls it.

- [ ] **Step 1: Write the failing tests:**
  - `test_switch_off_opening_unchanged`: the existing A0 opening snapshots pass. Run them; no new assertion.
  - `test_opening_marks_favourites`:
    - on the agent engine with `favourites: "liked"` and two liked meat dishes, the opening's shortlist lists them first;
    - each ends with `"saved_plans_90d":N` after `"notes"`, and no other candidate has the key;
    - the summary has `The user asks for: dishes they like` right after the `The user feels like:` line, or where that line would be.
  - `test_summary_line_per_value`: `often` gives `dishes they cook often`; `both` gives `dishes they like or cook often`.
  - `test_workflow_ignores_favourites`: the workflow graph with `"favourites": "liked"` in the request builds the same opening as without it.
  - `test_planner_search_marks_favourites`: the planner's `search_recipes` hit of a favourite, including an `over_cap` one, ends with `saved_plans_90d`; other hits do not.
  - `test_shortlist_marks_only_placed`: a favourite with missing cookware that appears among the ordinary candidates has no `saved_plans_90d` in the shortlist.
  - `test_favourites_event_recorded`: the run record has one `{"kind": "favourites", "value": "liked", "added": [titles], "left_out": [{title, reason}]}`. It holds labels only, and `over_cap` entries are included.
  - `test_make_plan_reports_left_out`:
    - `make_plan`'s result has `favourites_left_out: [{"title", "reason"}]` without `over_cap` entries;
    - a `rule` entry also has `"diners"`, the labels from `diner_conflicts`;
    - no `favourites_left_out` key when the list is empty or the switch is off.
  - `test_no_favourites_found` (Review Focus 1): with the switch set and no rating or saved plan, the plan is made, the result has `favourites_none: true`, and the opening still has the summary line.
- [ ] **Step 2: Run** `$py -m pytest tests/test_planner_memory.py tests/test_favourites_flow.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
  - In `build_opening`, only when `deps.memory_in_planning` and `state["request"].get("favourites")`:
    - call `find_favourites(session, kind, ctx.constraints.own_plan_id)`;
    - pass the result to `build_shortlist_result`;
    - call `left_out_reasons`;
    - store `favourites_outcome` in the update with the opening;
    - record the event once;
    - pass `{id: saved_plans_90d}` of the placed ones to `shortlist_json`, and of every found favourite to `planner_context`.
  - `make_plan` reads `output["favourites_outcome"]` for the result fields.
  - `favourites_none` is true when nothing was placed and nothing was left out.
  - Everything else follows the Interfaces block.
- [ ] **Step 4: Run** `$py -m pytest tests/test_planner_memory.py tests/test_favourites_flow.py tests/test_tool_snapshots.py tests/test_main_tools_read.py -q`, then `$py -m pytest -q`. Expected: pass, snapshots unchanged.
- [ ] **Step 5: Commit**

```bash
git add backend/minemydinner/agent/graph.py backend/minemydinner/agent/state.py backend/minemydinner/planning/tools.py backend/minemydinner/agent/main/tools_plan.py backend/minemydinner/agent/main/tools_read.py backend/tests/test_planner_memory.py backend/tests/test_favourites_flow.py
git commit -m "feat: favourites reach the planner on the agent engine"
```

### Task 6: `planner_v7`

**Files:**
- Create: `backend/minemydinner/agent/prompts/planner_v7.md` (a copy of `planner_v6.md` with the changes below)
- Modify: `backend/minemydinner/agent/request.py:36` (`AGENT_PLANNER_PROMPT_VERSION = "planner_v7"`), `docs/prompt-versions.md`
- Test: `backend/tests/test_agent_request.py`, `backend/tests/test_planner_memory.py:222`

**Interfaces:**
- Consumes: the summary line and `saved_plans_90d` (Task 5).

The changes, and only these (the spec's `planner_v7` section):
1. **A new paragraph in the Memory section on favourites.** When the summary says "The user asks for:", the candidates with `saved_plans_90d` are the kind of dish the user asked for. Choose among them first when they also fit the user's words this turn and the other conditions. Include the example "做两个我爱吃的川菜" (only the Sichuan ones among them). Skip those that do not fit and fill from the other candidates. Do not search for more favourites; the best ones are listed.
2. **The "hard rules first, then the user's words…, then memory" line gains:** when the user asks for dishes they cook often, such a dish is not avoided for a low rating.
3. **The "Avoid a dish rated 1 or 2" line** says that an unrated dish that fits as well is chosen over it.
4. **The note rule "Name no dish that is not in the plan and suggest no swaps."** gets a firmer sentence: not even a dish from the shortlist or a search.

- [ ] **Step 1: Write the failing tests:**
  - `test_planner_v7_keeps_planner_v6`: every `planner_v6` line appears in `planner_v7` in order, except the lines changed in points 2–4, which are listed in the test by their v6 text;
    - `"saved_plans_90d"`, `"The user asks for:"` and `做两个我爱吃的川菜` are in v7;
    - `AGENT_PLANNER_PROMPT_VERSION == "planner_v7"`;
    - `planner_v7` is in neither `PROMPT_VERSION` nor `PROMPT_VERSIONS` (the workflow's).
  - Keep `test_planner_v6_keeps_planner_v5` as it is, except the two lines that go through the agent constant (`AGENT_PLANNER_PROMPT_VERSION == "planner_v6"` and `load_prompt("agent_planner")`): it now reads `planner_v6.md` from disk. Its sha256 pin and every other assertion stay. This follows a rename and loses no check.
  - `test_agent_planner_loads_v7`: the old v6 load test, now expecting `planner_v7.md` on and `planner_v5.md` off.
- [ ] **Step 2: Run** `$py -m pytest tests/test_agent_request.py tests/test_planner_memory.py -q`. Expected: FAIL.
- [ ] **Step 3: Write `planner_v7.md`** and switch the version. In `docs/prompt-versions.md`, add `planner_v7` (agent engine, this plan) and the new `MAIN_TOOLS_VERSION` (Task 4). Do not add a sha256 pin for v7 yet; Task 9 adds it after the first recorded run.
- [ ] **Step 4: Run** `$py -m pytest tests/test_agent_request.py tests/test_planner_memory.py tests/test_tool_snapshots.py -q`, then `$py -m pytest -q`. Expected: pass. The `opening_agent` snapshot does not hold the prompt, so it stays.
- [ ] **Step 5: Commit**

```bash
git add backend/minemydinner/agent/prompts/planner_v7.md backend/minemydinner/agent/request.py docs/prompt-versions.md backend/tests/test_agent_request.py backend/tests/test_planner_memory.py
git commit -m "feat: planner_v7 for favourites"
```

### Task 7: Evaluation keys and the development set

**Files:**
- Modify: `backend/minemydinner/evaluation/planning.py` (docstring, `Scenario`, seeding, checks)
- Create: `backend/eval_data/planning/scenarios_favourites.yaml` (uses `library_memory_planning.yaml`, or a new `library_favourites.yaml` when that library lacks a dish a scenario needs)
- Modify: `backend/eval_data/planning/scenarios_memory_planning.yaml` (`mem_favourites` loses `deferred_to`; the header note about it is updated)
- Test: `backend/tests/test_planning_eval_memory.py`

**Interfaces:**
- Produces scenario keys, documented in the module docstring with the memory keys:
  - `saved_plans: [{days_ago: N, titles: [...]}]`, seeded on both engines before the first message as `MealPlan` rows with `confirmed_at = now - N days` (real time), one item per title. They are cleared with the scenario's other rows.
  - `expect_favourites: liked | often | both | none`: the `favourites` value of the judged turn's run request; `none` = absent or null.
  - `expect_favourites_left_out: [{title, reason}]`: each must be in the run's `favourites` event `left_out`.
  - `check_titles` also checks `saved_plans` titles.

- [ ] **Step 1: Write the failing tests** (no model call):
  - loading a scenario with each new key;
  - a wrong `saved_plans` title is refused;
  - seeding writes the plans with `confirmed_at` within a minute of `now - N days`;
  - each `expect_*` key judges a hand-made run record both ways.
- [ ] **Step 2: Run** `$py -m pytest tests/test_planning_eval_memory.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement the keys.** Then write `scenarios_favourites.yaml`, about ten scenarios, `engines: agent` (or the file's equivalent key), `today: 2026-12-30` unquoted. Its header says which library dishes stand for each case, as `scenarios_memory_planning.yaml` does.
  - Each switch value. `often` covers an unrated dish and a 2-rated dish, each in 2 saved plans.
  - A favourite left out by a time limit, by fridge-only, and by an allergy, each with `expect_favourites_left_out`.
  - Requests that must not set the switch, with `expect_favourites: none`: `想吃点好吃的` and `随便做两个`.
  - "Plan again" keeps the switch (`expect_request_kept: [favourites]`), and also after a diner change.
  - `我爱吃的、要有鸡肉`, with `must_use` and `expect_favourites: liked`.
  - `做两个我爱吃的川菜`, with a liked non-Sichuan dish in `expect_titles_none`.
- [ ] **Step 4: Run** `$py -m pytest tests/test_planning_eval_memory.py tests/test_planning_eval.py -q`. Then check that the new set loads: `$py -m minemydinner.evaluation.planning --help`, to see how a dry load is spelled. Use the loader's check mode with no model call; if none exists, load it in a pytest that only calls `load_scenarios`. Then run `$py -m pytest -q`. Expected: pass.
- [ ] **Step 5: Commit**

```bash
git add backend/minemydinner/evaluation/planning.py backend/eval_data/planning/scenarios_favourites.yaml backend/eval_data/planning/scenarios_memory_planning.yaml backend/tests/test_planning_eval_memory.py
git commit -m "test: favourites evaluation keys and development set"
```

### Task 8: Docs and the fresh-database run (controller)

**Files:**
- Modify:
  - `docs/planner-what-each-model-sees.md`: the switch, the summary line, `saved_plans_90d`, `favourites_left_out`, `favourites_none`, `planner_v7`;
  - `docs/phase-1-carryover.md`: the items below and the plan's deferred section.

- [ ] **Step 1: Write the docs.** In the carryover:
  - "Ratings act only on dishes the search already found" gets a status line pointing at this plan (closed after Task 9's rounds pass);
  - "The planner chose a dish rated 1 with an unrated equal beside it" and "The planner's note named a dish next to the chosen one by id" get a "planner_v7" status line.
- [ ] **Step 2: Fresh-database run.** Ask the user before dropping anything. With their yes, recreate `minemydinner_test` (drop, create, `CREATE EXTENSION vector`, as on 2026-12-29), then run `$py -m pytest -q`. Expected: pass.
- [ ] **Step 3: Commit**

```bash
git add docs/planner-what-each-model-sees.md docs/phase-1-carryover.md
git commit -m "docs: favourites in planning"
```

### Task 9: Evaluation rounds (controller only, paid)

No subagent runs any part of this task. Each run is quoted first and runs only after the user's yes. Every run uses `--with-embeddings` on the agent engine. Every round is written into `docs/chat-agent-evaluation-history.md`.

- [ ] **Step 1: Development round** on `scenarios_favourites.yaml` and `scenarios_memory_planning.yaml`. Bar: the favourites set at least 90%, `mem_favourites` passes, and no must-never-be-wrong failure. A miss that needs a prompt change gets `planner_v8`, since `planner_v7` is frozen once a run used it. Describe the change to the user before writing it.
- [ ] **Step 2: Pin `planner_v7`.** Add the sha256 pin to `test_planner_v7_keeps_planner_v6`, as `planner_v6`'s is pinned.
- [ ] **Step 3: Regression round** on baseline, counts, plan2a, diners, parse and own_rules. When a set falls below its latest record in the history doc, run a control on `main` and judge each differing scenario one by one.
- [ ] **Step 4: Held-out set.**
  - The user writes 6–8 sentences about their own favourites; none about another person's taste.
  - The controller builds `scenarios_favourites_heldout.yaml` in the main session.
  - It runs once, last.
  - Bar: all as expected, or one miss with a stated reason.
- [ ] **Step 5: Close the carryover items** that the rounds settled, and record the plan's deferred findings. Then commit:

```bash
git add docs/chat-agent-evaluation-history.md docs/phase-1-carryover.md backend/tests/test_agent_request.py backend/eval_data/planning/scenarios_favourites_heldout.yaml
git commit -m "docs: favourites evaluation rounds"
```
