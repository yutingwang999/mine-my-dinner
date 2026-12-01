# Phase 1 Plan 3b-3b: The Parse States What Code Used to Decide — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Measure `parse_v8` as the baseline, move three meaning decisions from code to the parse ("at least" counts, group-word categories on a new plan, who an unnamed person is), fix two small carryover items, then build and evaluate two parse versions (`parse_v9` edited from v8, `parse_v10` rewritten and shorter) and ship one of them or keep v8.

**Architecture:**
- `ParsedRequest` (`agent/request.py`) gains `avoid_groups` (the reader's `ReadAvoidGroup` shape) and `StatedGuest` gains `already_eating`; both prompts use this one schema.
- Code only checks: `request_problem` treats two exact sides below the total as a contradiction; `with_meal_avoid` takes the parse's categories through its existing checks; `build_follow_up_card` and `_guests_covered` match `already_eating` unnamed guests against the confirmed set as a fact check.
- The parse gets the who-eats lines (`confirmed_set_lines`) whenever the thread has a confirmed set.
- Each parse version is the shipped prompt at its own commit (`PROMPT_VERSIONS["parse"]`), so its evaluation round runs at that commit.

**Tech Stack:** Python 3.13, LangGraph, pydantic, pytest; DeepSeek through the project's LLM layer.

**Spec:** `docs/superpowers/specs/2026-12-01-phase-1-plan-3b3b-parse-design.md`, cited as "spec 5.x".

## Global Constraints

- **Order (spec 6.5):** this plan approved → the user writes the held-out sentences (Task 1) → the set-lost check (Task 2) → the baseline round (Task 2) → code (Tasks 3-5) → development scenarios (Task 6) → `parse_v9` and its round (Task 7) → `parse_v10` and its round (Task 8) → choose (Task 9).
- **Code checks, models understand.** No code reads the user's words to decide meaning. Every fact code states is true.
- **Frozen prompts.** `parse_v1` to `parse_v8`, `route_v6`, `planner_v5`, `follow_up_v1` to `follow_up_v14`, `pick_v6` stay byte for byte (hash tests). `parse_v9` and `parse_v10` are frozen once a recorded run used them; a later change takes the next free number.
- **Schema identity of the reader.** `ReadAvoidGroup` keeps its class name, field names and descriptions byte for byte, so `follow_up_v12`'s schema does not change (a test compares its JSON schema before and after).
- **Budgets (spec 2):** `parse_v9.md` at most 16,500 characters, `parse_v10.md` at most 10,000 (as `load_prompt` reads them; a test asserts each).
- **Held-out files.** Implementers and reviewers never open `scenarios_*heldout*.yaml`, `docs/private/heldout-requests.md` or `docs/private/scenario-review/`, and never grep or glob `backend/eval_data` broadly (open a named non-held-out file by exact path only). Held-out sentences never go into prompts, docs, tests or development scenarios; docs name scenarios only. Only the controller (Claude in the main session) opens held-out files, to set them up.
- **Regression expectations and set-ups** change only with the user's approval.
- **The standard (spec 6.2):** gate sets `scenarios_baseline`, `scenarios_plan2a`, `scenarios_counts`, `scenarios_diners`, `scenarios_heldout`, `scenarios_heldout_core`, `scenarios_diner_heldout`, three runs each: average total at least the Task 2 baseline; no set's average more than 1 below its baseline average. `scenarios_revise_heldout`, `_heldout2`, `_heldout3` once each. Must-never-be-wrong (`must_failures`) 0 in every run of every set. Development (`scenarios_diner_changes.yaml` + Task 6's file) at least 90%. The new held-out set (Task 1) once per version: must 0, at least 80%.
- **Fallback calls:** after every paid run, count calls with `fallback_used` in its records; a run with a fallback call in a judged turn does not count and is rerun (with the user's approval for the cost).
- **Choosing (spec 4):** both versions meet the standard → `parse_v10` unless `parse_v9`'s average total is higher by at least 1.0; one meets it → that one; neither → keep `parse_v8`. Keeping `parse_v8` also means reverting Tasks 3 and 4's behaviour changes (v8 relies on code's at-least rewrite and the group-word map); Task 9 says how.
- **Paid runs:** a cost estimate and the user's approval before each paid step; the test database only (`DATABASE_URL` set to the test URL for the command). A round in `docs/planning-evaluation-history.md` after every evaluation.
- **No compatibility branches.** New fields have defaults, so stored parsed requests read as before. If a change still makes saved threads unreadable, say so in the task report; the real database's threads are then backed up to `docs/private/backups/` and cleared only after the user confirms.
- **Python:** the interpreter in `.vscode/settings.json` (`python.defaultInterpreterPath`), here `$py`, run from `backend/`; never install packages; one pytest process at a time; never touch `.env`.
- **Git:** the user makes every commit. A "Commit" step means: stop, report the files and a one-line message, and wait for "已提交".
- **Docs:** English in the repository; Chinese copies in `docs/private/` change with their source; deferred review findings go to `docs/phase-1-carryover.md`, new section "Deferred from Phase 1 plan 3b-3b", each with a status tag.

## Review Focus

1. **The parse still gives "三个菜，一荤一素" as 1 exact + 1 exact** → the count question is asked; no plan with silently changed counts. (Task 3 `test_exact_sides_below_total_is_a_contradiction`.)
2. **The parse labels a single food as a category on a first turn** ("芹菜" → `vegetable`) → only celery is left out. (Task 3 `test_parse_category_on_one_food_is_ignored`.)
3. **`avoid_groups` names a word that is not in `meal_avoid`, or a category outside `CATEGORIES`** → ignored; no rule is built for it. (Task 3 `test_parse_avoid_group_outside_meal_avoid_is_ignored`, `test_parse_unknown_category_is_matched_as_one_food`.)
4. **Two unnamed guests stated as already eating, with rules, against a set holding one unnamed guest row and `others` 1** → the first rule on the row, the second on a new row taken from `others`; total unchanged. (Task 4 `test_two_restated_unnamed_guests_take_row_then_others`.)
5. **An unnamed guest stated as already eating when the set has no unnamed person** → listed as a new guest (the statement contradicts the set). (Task 4 `test_already_eating_without_room_is_new`.)

---

### Task 1: The new held-out set (after the user writes the sentences)

**Files:** Create `backend/eval_data/planning/scenarios_parse_heldout.yaml` (library chosen by the controller among the existing ones, a new `library_parse_heldout.yaml` only if the sentences need dishes none has); modify `docs/planning-evaluation-history.md` ("Scenario sets" table).

Controller task, not a subagent: only the controller may read the sentences.

- [ ] **Step 1:** Give the user the cases and the count (spec 6.4), about 12 sentences: both sides named below a total (3, one in English); one side named with a total (1); a group word outside the old map (2); a single food that must not become a category (1); an unnamed person joining a confirmed set (1); an unnamed person restated with no rule (1); restated with a rule, one unnamed person in the set (1); restated with a rule, several unnamed people or only "others" (2). Wait for the sentences.
- [ ] **Step 2:** Set each scenario up (`role: held-out`, existing expectation keys; `expect_question` for counts the parse should not leave impossible).
- [ ] **Step 3:** Show the user every scenario's expectations in Chinese and get approval.
- [ ] **Step 4: Commit (user).** Message: `eval: held-out set for parse v9`

### Task 2: The set-lost check and the `parse_v8` baseline

**Files:** Modify `backend/minemydinner/evaluation/revise_eval.py` (`_set_lost_failures`); test `backend/tests/test_planning_eval.py`; modify `docs/planning-evaluation-history.md`.

**Interfaces:** Produces the baseline numbers the standard uses (recorded as round 21).

- [ ] **Step 1: Failing tests** in `test_planning_eval.py` (build `TurnFacts` as the existing set-lost tests do):
  - `test_set_lost_allows_others_moved_to_unnamed_rows`: before `others` 2, no guests; after `others` 1 and one new guest key with name None; card accepted as shown, no stated total → no failure.
  - `test_set_lost_still_fails_when_others_drop_without_rows`: before `others` 2; after `others` 1, no new guest → the "set lost others" failure.
  - `test_set_lost_fails_when_rows_do_not_match_the_drop`: before `others` 2; after `others` 0 and one new unnamed guest → failure.
  - `test_expect_headcount_checks_the_set_after`: a new `Scenario.expect_headcount: int | None` (allowed in `expect_any_of`) fails when the judged turn's `settled_after["headcount"]` differs, and passes when equal; with no `settled_after` it fails with "no confirmed set".
  - `test_run_summary_counts_fallback_calls`: a run whose recorded model calls include two with `fallback_used` true → the run summary's `fallback_calls` is 2, and each scenario's result lists its own count; the console summary prints it (carryover "The evaluation runner does not flag fallback calls", plan 3b-3a).
- [ ] **Step 2: Run, expect failures.** `& $py -m pytest tests/test_planning_eval.py -k set_lost -q`
- [ ] **Step 3: Implement:** `others` going down by k is not a loss when exactly k guest keys absent from `settled_before` and with name None are in `settled_after`; `others_answer` must still match. Add `expect_headcount` (scenario key, loader, judgement) and the fallback-call count (per scenario in `results.jsonl`, per run in `summary.json` and the printed summary) from the model-call records' `fallback_used`. Then the controller's `scenarios_parse_heldout.yaml` (Task 1) loads; commit it with this task.
- [ ] **Step 4: Run.** Same command, then `& $py -m pytest -q`.
- [ ] **Step 5: Commit (user).** Message: `eval: set-lost check allows others moved to rows`
- [ ] **Step 6: Baseline (paid, controller; give the estimate from recent runs' costs, about $0.3; approval first):** at that commit (`parse_v8` shipped), with embeddings: the seven gate sets three times each, the three revise regression sets once each, `scenarios_diner_changes.yaml` once. Check `fallback_used` in every run.
- [ ] **Step 7:** Record round 21 ("`parse_v8` baseline"): per-run as-expected, averages, must-never-be-wrong, misses by scenario name, and the standard's numbers for `parse_v9`/`parse_v10`.
- [ ] **Step 8: Commit (user).** Message: `eval: parse_v8 baseline (round 21)`

### Task 3: The parse states "at least" and group categories

**Files:** Modify `backend/minemydinner/agent/request.py` (`ParsedRequest.avoid_groups`, `request_problem`, `apply_defaults`), `agent/follow_up.py` (only if `ReadAvoidGroup` must move to `request.py` for import order; then `follow_up.py` imports it), `agent/plan_card.py` (remove `MEAL_GROUP_WORDS`, `parsed_avoid_categories`), `agent/graph.py` (`load_context`'s new-plan path); tests `tests/test_agent_request.py`, `tests/test_plan_card.py`, `tests/test_agent_graph.py`, `tests/test_follow_up.py`.

**Interfaces:**
- Produces `ParsedRequest.avoid_groups: list[ReadAvoidGroup]` (default empty, `max_length` 10), description adapted from the reader's: the words of `meal_avoid` that mean a whole kind of food, each with its dictionary category; nothing for a word that means one food.
- Produces `parsed_categories(parsed: ParsedRequest) -> dict[str, str]` in `agent/plan_card.py`: word → category for each `avoid_groups` entry whose word (stripped) is in `meal_avoid`; the category check stays in `with_meal_avoid`.
- Produces `unmatched_avoid_words(session, parsed: ParsedRequest) -> list[str]` in `agent/plan_card.py` (words of `meal_avoid` with no valid category from `parsed_categories` and no `match_ingredient` entry), the re-ask in `parse_request` (`agent/graph.py`) only on turns whose parse `meal_avoid` becomes the meal's rules, the fixed problem text and the fixed reply sentence in `agent/change_text.py` or `agent/card_text.py` (spec 5.2 wording), a `parse_reask` record event, and `parse_reasks` in the evaluation run summary.
- Produces `request_problem(parsed)` returning `"split_conflicts_total"` also when `meat_dishes` and `vegetable_dishes` are both set, both bounds exact (`_bound`), `dishes` is set, and their sum is below `dishes`. `ranges_for` (`planning/composition.py`) is unchanged (spec 5.1).

- [ ] **Step 1: Failing tests:**
  - `test_exact_sides_below_total_is_a_contradiction` (Review Focus 1): `ParsedRequest(dishes=3, meat_dishes=1, meat_bound="exact", vegetable_dishes=1, vegetable_bound="exact")` → `request_problem` is `"split_conflicts_total"`.
  - `test_at_least_sides_below_total_is_fine`: the same with both bounds `at_least` → `None`; `apply_defaults` gives spec bounds `at_least`, `dishes` 3.
  - `test_exact_sides_equal_total_is_fine`: 2 + 1 of 3, exact → `None`.
  - `test_exact_sides_without_total_is_fine`: 1 + 1, `dishes` None → `None`, `dishes` 2 after `apply_defaults`.
  - `test_graph_asks_when_parse_gives_exact_sides_below_total`: a scripted parse with the first case → the count question, no planner call.
  - `test_parse_category_builds_category_rules`: scripted first turn, `meal_avoid ["荤腥"]`, `avoid_groups [{"word": "荤腥", "category": "meat"}]` → constraints' meal rules cover every `meat` entry; `meal_avoid_categories == {"荤腥": "meat"}`.
  - `test_parse_category_on_one_food_is_ignored` (Review Focus 2): `["芹菜"]` with category `vegetable` → one rule for 芹菜 only.
  - `test_parse_avoid_group_outside_meal_avoid_is_ignored` and `test_parse_unknown_category_is_matched_as_one_food` (Review Focus 3).
  - `test_parse_group_as_listed_foods`: scripted first turn, `meal_avoid ["猪肉", "牛肉", "羊肉"]`, no `avoid_groups` → no pork, beef or lamb dish on the shortlist; a chicken dish is still on it (spec 5.2, a group narrower than a category).
  - `test_unmatched_avoid_word_reasks_parse_once`: scripted parse 1 gives `meal_avoid ["内脏"]` (no category, no dictionary entry); the parse is called a second time with the problem text naming "内脏"; its answer `meal_avoid ["猪肝"]` is used; a `parse_reask` record event holds both word lists.
  - `test_matched_words_do_not_reask`: `meal_avoid ["牛肉"]` → one parse call.
  - `test_still_unmatched_word_is_said_in_reply`: both parses give `["内脏"]` → a text rule as today, and the new-plan reply holds the fixed unmatched sentence with “内脏” (zh and en texts per spec 5.2).
  - `test_run_summary_counts_parse_reasks` in `test_planning_eval.py`: the run summary's `parse_reasks` counts the `parse_reask` events.
  - `test_parse_word_without_category_is_one_food`: `meal_avoid ["肉"]`, no `avoid_groups` → matched as one food (the map is gone).
  - `test_parse_category_kept_on_later_change`: turn 1 parse gives `肉 → meat`; a later reading restates `meal_avoid ["肉"]` with no category → meat entries still covered.
  - `test_stored_parsed_request_without_new_fields_loads`: `ParsedRequest.model_validate` of a dict without `avoid_groups` (and guests without `already_eating`) works.
  - `test_reader_schema_unchanged`: `FollowUpReading.model_json_schema()` equals a fixture saved from the commit before this task.
- [ ] **Step 2: Run, expect failures.** `& $py -m pytest tests/test_agent_request.py tests/test_plan_card.py tests/test_agent_graph.py tests/test_follow_up.py -k "contradiction or sides or parse_category or avoid_group or unknown_category or without_category or new_fields or reader_schema or listed_foods or reask or unmatched" -q` (and `tests/test_planning_eval.py -k parse_reasks`)
- [ ] **Step 3: Implement** per Interfaces. Remove the `apply_defaults` branch (unreachable after `request_problem`). The button-turn update of categories from the card's request stays. Check `carry_unstated` and `on_plan_counts` for reliance on the removed branch (spec 5.1); report what was found.
- [ ] **Step 4: Run.** Same command, then `& $py -m pytest -q`. Existing tests that pinned the old rewrite or `MEAL_GROUP_WORDS` change to the new rule; list each in the report.
- [ ] **Step 5: Docs:** `docs/planner-what-each-model-sees.md` (parse output fields; "Who decides what": the defaults row and the group-word grey area; "Code interprets here" items for counts and group words removed, the `ranges_for` remainder named), `docs/planner-request-and-counts.md`, `design.md` where it states the at-least rule or the map, and their `.zh` copies.
- [ ] **Step 6: Commit (user).** Message: `feat: parse states at-least sides and avoid categories`

### Task 4: The parse states who an unnamed person is

**Files:** Modify `backend/minemydinner/agent/request.py` (`StatedGuest.already_eating`), `agent/diners.py` (`build_follow_up_card`, `_guests_covered`, `card_needed`'s use), `agent/graph.py` (`parse_request`); tests `tests/test_agent_diners.py`, `tests/test_agent_graph.py`.

**Interfaces:**
- Produces `StatedGuest.already_eating: bool = False`, description: true when the words are about someone the who-eats lines already include; false when the person joins now.
- Produces `match_unnamed(parsed: ParsedRequest, settled: dict) -> UnnamedMatch` in `agent/diners.py`, used by both `build_follow_up_card` and `_guests_covered` so they agree:
  - `UnnamedMatch.covered: list[int]` (indexes into `parsed.guests` matched to an existing unnamed person),
  - `UnnamedMatch.rules_on_rows: dict[str, list[int]]` (settled unnamed guest key → guest indexes whose rules are proposed on it),
  - `UnnamedMatch.from_others: list[int]` (guest indexes that become new unnamed rows taken from `others`),
  - `UnnamedMatch.new: list[int]` (listed as new guests).
  Matching per spec 5.3's table: in `parsed.guests` order, an unnamed `already_eating` guest takes, if it has a rule, the first unused unnamed guest row by guest number, else one of `others`; with no rule, any unused unnamed person (rows first, then `others`) and is covered; with none left it is new. A guest not `already_eating` is new. Named guests keep `guest_key` matching.
- A row taken from `others` appears on the follow-up card as a guest with `key` None and the proposed rules, and the card's `others` is one lower, so the total is unchanged (the card fields the builder already uses for new guests and `others`).
- `parse_request` appends one app-note line with the who-eats lines whenever `state["settled_diners"]` is set: inside the existing `current_plan_line` note on a revise turn, else a separate `[App note, not written by the user]` message after the conversation. It uses `confirmed_set_lines(settled, current_labels.get().table, settled["headcount"])`.

- [ ] **Step 1: Failing tests:**
  - `test_restated_unnamed_without_rule_is_covered`: set with `others` 2; one unnamed guest `already_eating`, no rule → not on the card as new; `card_needed` False for it.
  - `test_restated_unnamed_rule_goes_on_the_row`: set with two unnamed guest rows; a guest `already_eating` with avoid 辣椒 → proposed on the lower-numbered row; no new row.
  - `test_restated_unnamed_rule_from_others`: set with `others` 2 and no rows → a new unnamed row with the rule, card `others` 1, total unchanged.
  - `test_two_restated_unnamed_guests_take_row_then_others` (Review Focus 4).
  - `test_already_eating_without_room_is_new` (Review Focus 5).
  - `test_joining_unnamed_is_new`: `already_eating` False with room in the set → listed as new; `card_needed` True.
  - `test_first_turn_ignores_already_eating`: no settled set → every guest new.
  - `test_parse_gets_who_eats_lines_with_a_set`: scripted graph, a `new_meal` turn and a `people` turn on a thread with a confirmed set → the parse's messages hold the who-eats lines (labels only; assert no saved nickname and no guest name text); a first turn → none.
- [ ] **Step 2: Run, expect failures.** `& $py -m pytest tests/test_agent_diners.py tests/test_agent_graph.py -k "unnamed or already_eating or who_eats_lines" -q`
- [ ] **Step 3: Implement** per Interfaces. The `unnamed_room` reading is removed from both functions; the carryover `Note` "Unnamed guests restated on a follow-up card" becomes `Superseded` in Task 9.
- [ ] **Step 4: Run.** Same, then `& $py -m pytest -q`.
- [ ] **Step 5: Docs:** `docs/planner-what-each-model-sees.md` (parse input on turns with a set, the new field, the follow-up card row of "Who decides what", the "who an unnamed person is" item removed), `docs/planner-chat-flow.md`, and their `.zh` copies.
- [ ] **Step 6: Commit (user).** Message: `feat: parse states whether an unnamed person already eats`

### Task 5: The two small carryover items

**Files:** Modify `backend/minemydinner/agent/graph.py` (`select_diners`; the `locked_count_kept` call site in `present_change`); tests `tests/test_agent_graph.py`.

- [ ] **Step 1: Failing tests:**
  - `test_restated_headcount_after_no_parse_card_asks_nothing` (spec 5.4): a confirmed set from "今晚三个人"; a friend in it deleted; "plan again" shows the card, confirmed; then a typed message whose parse states headcount 3 → no card.
  - `test_count_not_met_blames_locks_only_when_locked`: a people turn lowering the headcount; the dishes above the moved count all locked → the sentence is in the reply.
  - `test_count_not_met_without_locks_states_no_cause`: the same with an unlocked dish left above the count (the picker's drop choice not made) → no `locked_count_kept` sentence.
- [ ] **Step 2: Run, expect failures.** `& $py -m pytest tests/test_agent_graph.py -k "restated_headcount or count_not_met" -q`
- [ ] **Step 3: Implement:** a no-parse card turn keeps the earlier set's `stated_headcount`; the sentence is added only when, for every moved count the result exceeds, the result's dishes of that type are locked beyond the count (`locked_ids(live) - open_conflict_ids(live)`).
- [ ] **Step 4: Run.** Same, then `& $py -m pytest -q`.
- [ ] **Step 5: Commit (user).** Message: `fix: keep stated headcount; true cause for count not met`

### Task 6: Development scenarios

**Files:** Create `backend/eval_data/planning/scenarios_parse.yaml` (`role: development`, `library_revise.yaml`); modify `docs/planning-evaluation-history.md` ("Scenario sets" table).

- [ ] **Step 1:** About 12 Claude-written scenarios (no held-out sentences, no prompt examples), spec 6.3: both sides below a total in three wordings (Chinese, English, with a soup); one side alone with a total; group words outside the old map (two); a single food that must stay one food; an unnamed person joining; restated with no rule; restated with a rule with one unnamed row, with several, with only `others`; a restated headcount after a plan-again card; a people turn whose missed count is not caused by locks.
- [ ] **Step 2:** Load check with the runner's loader (as Task 5 of plan 3b-3a did).
- [ ] **Step 3: Commit (user).** Message: `eval: development scenarios for parse v9`

### Task 7: `parse_v9`

**Files:** Create `backend/minemydinner/agent/prompts/parse_v9.md`; modify `agent/request.py` (`PROMPT_VERSIONS["parse"] = "parse_v9"`), `docs/prompt-versions.md`; tests `tests/test_agent_request.py` (budget <= 16,500; `parse_v8` pinned by hash).

- [ ] **Step 1:** Write v9 from v8: the at-least rule with spec 5.1's table as examples (the v8 example "三个菜，一荤一素 … exact" replaced); `avoid_groups` (a whole kind of food gets a category; one food gets none; a group that is neither is written in `meal_avoid` as the foods it covers, which the model judges, spec 5.2); reading the who-eats lines and `already_eating`. No held-out sentence.
- [ ] **Step 2: Tests:** budget, frozen hashes.
- [ ] **Step 3: Development runs (paid, controller, estimate first, approval first):** `scenarios_parse.yaml` and `scenarios_diner_changes.yaml`; adjust v9 between runs (unfrozen until a recorded round). Check `fallback_used`.
- [ ] **Step 4: Commit (user).** Message: `feat: parse_v9`
- [ ] **Step 5: Round 22 (paid, controller, estimate first, approval first):** at the commit, the runs of the standard (gate sets ×3, revise sets ×1, development once, `scenarios_parse_heldout.yaml` once). Check `fallback_used`. Record round 22 against the standard. v9 is frozen from here.
- [ ] **Step 6: Commit (user).** Message: `eval: parse_v9 (round 22)`

### Task 8: `parse_v10`

**Files:** Create `backend/minemydinner/agent/prompts/parse_v10.md`; modify `agent/request.py` (shipped `parse_v10`), `docs/prompt-versions.md`; tests (budget <= 10,000; v9 hash frozen).

- [ ] **Step 1:** Write v10 from the rules only, without starting from v8 or v9's text; same schema.
- [ ] **Step 2: Tests** as Task 7 Step 2.
- [ ] **Step 3: Development runs (paid, approval first).**
- [ ] **Step 4: Commit (user).** Message: `feat: parse_v10`
- [ ] **Step 5: Round 23 (paid, approval first):** the same runs as round 22. Record it.
- [ ] **Step 6: Commit (user).** Message: `eval: parse_v10 (round 23)`

### Task 9: Choose, ship, finish

**Files:** Modify `agent/request.py` (the chosen version); `docs/planning-evaluation-history.md` (decision), `docs/planner-what-each-model-sees.md` (+ `.zh`; the shipped parse's section and version names), `docs/private/architecture-overview.md` (+ `.zh`), `docs/phase-1-carryover.md`.

- [ ] **Step 1:** Apply the choosing rule; state the numbers to the user and wait for agreement before switching.
- [ ] **Step 1b:** If neither version meets the standard: tell the user that keeping `parse_v8` needs Tasks 3 and 4's behaviour reverted (v8 relies on the at-least rewrite and the group-word map, and does not state `already_eating`); give the exact `git revert` commands for those commits and wait. Task 2's check and Task 5's fixes stay.
- [ ] **Step 2:** Carryover: close "Code interprets the user's words" (status line: the parse's three places done; the `ranges_for` remainder on the change path added as a new `Open` item → the next reader plan; a second new `Open` item → the next reader plan: the reader may also express a group narrower than a category as the foods it covers, spec 5.2); close the `stated_headcount` and `locked_count_kept` items; mark the unnamed-guest `Note` `Superseded`; add every deferred finding under "Deferred from Phase 1 plan 3b-3b"; update the counts table.
- [ ] **Step 3: Browser check** on the test database (controller): "三个菜，一荤一素" plans with the third dish of either side; "今天不想吃荤腥" leaves meat out; after a set with two unnamed friends, "有个朋友不吃辣" puts the rule on one of them with the total unchanged.
- [ ] **Step 4: Commit (user).** Message: `docs: plan 3b-3b results and docs`
