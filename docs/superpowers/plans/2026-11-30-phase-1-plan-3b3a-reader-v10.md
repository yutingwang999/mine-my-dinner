# Phase 1 Plan 3b-3a: The Next Reader Version Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the evaluation runner and re-measure `follow_up_v7` as the baseline, move two meaning decisions from code to models, add typed saving, then build and evaluate two reader versions (`follow_up_v10` edited from v7, `follow_up_v11` rewritten and shorter) and ship one of them or keep v7.

**Architecture:**
- The reading schema (`agent/follow_up.py`, `FollowUpReading`) gains a kind `accept`, a flag that a change message also accepts, and a category per `meal_avoid` word. Both new prompts use this one schema.
- Code changes are small and checked: `meal_rules` takes the reader's categories; `_meet_counts` stops choosing a side for a total raised with no split; a new graph node saves on `accept` through the plan 3c save function, refactored so it can run inside a run.
- Each reader version is the shipped prompt at its own commit (`PROMPT_VERSIONS["follow_up"]` in `agent/request.py`), so its evaluation round runs at that commit.

**Tech Stack:** Python 3.13, FastAPI, LangGraph, pydantic, pytest; DeepSeek through the project's LLM layer; Next.js and React, vitest.

**Spec:** `docs/superpowers/specs/2026-11-30-phase-1-plan-3b3a-reader-v10-design.md`, cited as "spec 5.x". Analysis behind it: `docs/private/reader-v7-v9-regressions.zh.md` (private).

## Global Constraints

- **Order (user, 2026-11-30):** this plan approved → the user writes the new held-out sentences → Task 1 sets them up → the other tasks.
- **Code checks, models understand.** No code reads the user's words to decide meaning (no keyword lists or regexes on the message). Every fact code states is true.
- **Frozen prompts.** A used prompt version is never edited: `follow_up_v1` to `follow_up_v9`, `pick_v6`, `parse_v8`, `route_v6`, `planner_v5` stay byte for byte (hash tests). `follow_up_v10` and `follow_up_v11` are frozen once a recorded run used them.
- **Budgets:** `follow_up_v10.md` under 8,000 characters, `follow_up_v11.md` under 6,000 (as `load_prompt` reads them; a test asserts each).
- **Held-out files.** Implementers and reviewers never open `scenarios_*heldout*.yaml`, `scenarios_reader_heldout.yaml`, `docs/private/heldout-requests.md`, `docs/private/scenario-review/` or `docs/private/reader-v7-v9-regressions.zh.md`, and never grep or glob `backend/eval_data` broadly. Held-out sentences never go into prompts, docs, tests or development scenarios. Only the controller (Claude in the main session, with the user's permission given 2026-11-30) opens held-out files, and only to set up or rescore them.
- **Regression expectations** change only with the user's approval.
- **The standard (spec 3):** three runs of each revise regression set; average total over the three sets at least the Task 2 baseline; no set's average more than 1 below the baseline's; must-never-be-wrong 0 in every run; development sets (`scenarios_revise.yaml` + `scenarios_diner_changes.yaml` together) at least 90%; the new held-out set (Task 1) once per version with must-never-be-wrong 0 and at least 80%.
- **Choosing (spec 4):** both versions meet the standard → `follow_up_v11` unless `follow_up_v10`'s average total is higher by at least 1.0; one meets it → that one; neither → keep `follow_up_v7`.
- **Paid runs:** a cost estimate and the user's approval before each paid step; the test database only (`DATABASE_URL` set to the test URL for the command). A round in `docs/planning-evaluation-history.md` after every evaluation.
- **No compatibility branches.** If a change makes saved threads unreadable, say so in the task report; the real database's threads are then backed up to `docs/private/backups/` and cleared before merging, after the user confirms.
- **Python:** the interpreter in `.vscode/settings.json` (`python.defaultInterpreterPath`), here `$py`, from `backend/`; never install packages; one pytest process at a time; never touch `.env`.
- **Frontend tests:** PowerShell, `npx vitest run <file>` in `frontend/`.
- **Git:** the user makes every commit. A "Commit" step means: stop, report the files and a one-line message, and wait.
- **Docs:** English in the repository; Chinese copies in `docs/private/` change with their source; deferred review findings go to `docs/phase-1-carryover.md`, section "Deferred from Phase 1 plan 3b-3a", each with a status tag.

## Review Focus

1. **"就这个了" while a red conflict is on the card** → nothing saved; the card is marked as after the button; the reply says why. (Task 4 `test_typed_save_blocked_by_conflict`.)
2. **"就这个了" on a thread whose newest reply has no dishes** (an early stop) → the fixed "nothing to save" reply, nothing written. (Task 4 `test_typed_save_without_dishes`.)
3. **"今天不要肉" then two turns later "再加个汤"** (the reading restates `meal_avoid` with no category) → meat dishes stay out; the category is not narrowed. (Task 3 `test_avoid_category_survives_a_restating_turn`.)
4. **"来四个菜" on a 3-dish plan, all meat** → one untyped slot; the picker's dish of either side is accepted; no "side" chosen by code. (Task 3 `test_raised_total_without_split_is_untyped`.)
5. **The reader returns a category outside the list** ("vegetables") → ignored; the word is matched as one food, as today. (Task 3 `test_unknown_avoid_category_falls_back`.)

---

### Task 1: The new held-out set (after the user writes the sentences)

**Files:** Create `backend/eval_data/planning/scenarios_reader_heldout.yaml` and `library_reader_heldout.yaml` (`library_revise3.yaml` plus the dishes the sentences name); modify `docs/planning-evaluation-history.md` ("Scenario sets" table).

Controller task (Claude in the main session), not a subagent: only the controller may read the sentences.

- [ ] **Step 1:** Give the user the list of cases and the count (spec 5.6): about 12 sentences — typed saving (3, including one in English), praise only (2), accept plus a change (2), a dish type said as a name (2), a total raised with no split (1), a group word on a change (2). Wait for the sentences.
- [ ] **Step 2:** Set each scenario up (`first_plan`, `follow_up`, expectations with the existing keys; `role: held-out`). For typed saving, add the runner support in Task 4 first if a key is missing (`expect_saved: bool`).
- [ ] **Step 3:** Show the user every scenario's expectations in Chinese (the `scenario_review.py` sheet) and get approval.
- [ ] **Step 4: Commit (user).** Message: `eval: new held-out set for reader v10`

### Task 2: Runner plan-flag fix and the v7 baseline

**Files:** Modify `backend/minemydinner/evaluation/planning.py` (`expectation_failures`); test `backend/tests/test_planning_eval.py`; modify `docs/planning-evaluation-history.md`.

**Interfaces:** Produces the baseline numbers the standard uses (recorded as round 17).

- [ ] **Step 1: Failing tests** in `test_planning_eval.py`:
  - `test_any_of_unchanged_entry_passes_with_unpassed_card`: a scenario with `expect_any_of: [{expect_unchanged: true}, {expect_question: true, expect_unchanged: true}]`, a turn that kept the plan with `passed=False` → no failures.
  - `test_any_of_entry_with_expect_plan_checks_it`: an entry `{expect_plan: true, expect_removed: [A]}` and a card with `passed=False` → that entry fails.
  - `test_top_level_expect_plan_still_applies_without_any_of`: no `expect_any_of`, `passed=False` → "plan passed=False, expected True".
- [ ] **Step 2: Run, expect failures.** `& $py -m pytest tests/test_planning_eval.py -k "any_of or top_level" -q`
- [ ] **Step 3: Implement:** when `scenario.expect_any_of` is non-empty, the top-level judgement runs with `check_plan_flag=False`; each entry checks the plan flag only when it states `expect_plan` (already the case).
- [ ] **Step 4: Run.** Same command, then `& $py -m pytest -q`.
- [ ] **Step 5: Commit (user).** Message: `fix: expect_any_of decides the plan flag`
- [ ] **Step 6: Baseline (paid, controller; estimate ~$0.08, approval first):** at that commit (`follow_up_v7` is shipped), three runs of each revise regression set with embeddings, plus `scenarios_revise.yaml` and `scenarios_diner_changes.yaml` once. Record round 17 ("v7 baseline under the fixed runner and the 2026-11-30 expectations"): per-run as-expected, averages, must-never-be-wrong, the standard's numbers.
- [ ] **Step 7: Investigate `eaten_too_often_ambiguous`** from the round's records: why a `replace` reading without `for_wish` left the plan unchanged (frame, lock quote, picker). Report the cause to the user with a proposed fix or rule-table line; any code fix becomes a step of Task 3 with a test, after the user agrees.
- [ ] **Step 8: Commit (user).** Message: `eval: v7 baseline under the fixed runner (round 17)`

### Task 3: Reading schema, avoid categories, untyped raised totals, neutral re-ask

**Files:** Modify `backend/minemydinner/agent/follow_up.py`, `agent/plan_card.py` (`meal_rules`, `with_meal_avoid`), `agent/frame.py` (`_meet_counts`, `_side_changes`), `agent/change_step.py` (`reader_problem`), `agent/graph.py` (where the reading's `meal_avoid` enters the constraints); tests `tests/test_follow_up.py`, `tests/test_frame.py`, `tests/test_agent_graph.py`, `tests/test_plan_card.py`.

**Interfaces:**
- Produces `FollowUpReading.kind: Literal["change", "new_meal", "people", "accept", "other"]`; `FollowUpReading.also_accepts: bool = False` (a `change` that also accepts the plan); `FollowUpReading.avoid_groups: list[ReadAvoidGroup]` with `ReadAvoidGroup(word: str, category: Literal[CATEGORIES])` — the words of `meal_avoid` that mean a whole kind of food, each with its dictionary category.
- Produces `constraints["meal_avoid_categories"]: dict[str, str]` (word → category), merged across turns: a stated category replaces the stored one for that word; a word withdrawn from `meal_avoid` loses its entry; a word with no stated category keeps its stored one.
- Produces `meal_rules(session, names: list[str], categories: dict[str, str]) -> list[RuleRef]`: a word with a category in `categories` (and in `CATEGORIES`) gives one rule per entry of that category; else `MEAL_GROUP_WORDS` (new-plan path, until plan 3b-3b); else the single-food match as today.

- [ ] **Step 1: Failing tests:**
  - `test_reading_accepts_accept_kind_and_flags` (schema round-trip; `accept` routes away from the change path).
  - `test_avoid_group_category_builds_category_rules`: categories `{"红肉": "meat"}` → rules for every `meat` entry.
  - `test_unknown_avoid_category_falls_back` (Review Focus 5): a category outside `CATEGORIES` is dropped at schema validation or ignored; the word is matched as one food.
  - `test_avoid_category_survives_a_restating_turn` (Review Focus 3): turn 1 reading `meal_avoid: ["肉"], avoid_groups: [{word: "肉", category: "meat"}]`; turn 2 reading `meal_avoid: ["肉"], avoid_groups: []` plus an add → the meal's rules still cover every meat entry.
  - `test_withdrawn_avoid_word_drops_its_category`.
  - `test_raised_total_without_split_is_untyped` (Review Focus 4): a 3-dish all-meat plan, stated `counts.dishes = 4` and no split → the frame has one add slot with `dish_type None`; a picker answer of a vegetable or a meat dish both pass; `_side_changes` no longer assigns adds to a side (its drop behaviour unchanged).
  - `test_neutral_reask_text`: `reader_problem` names no "remove" or "add" instruction (asserts the text contains neither "remove" nor "add" as instructions) and asks for the whole reading again.
- [ ] **Step 2: Run, expect failures.** `& $py -m pytest tests/test_follow_up.py tests/test_frame.py tests/test_plan_card.py tests/test_agent_graph.py -k "accept or avoid or untyped or reask" -q`
- [ ] **Step 3: Implement** per Interfaces. `accept` and `also_accepts` are only routed in this task (Task 4 builds the save): until then `accept` goes to the fixed "other" reply. `MEAL_GROUP_WORDS` stays for the parse's `meal_avoid` on the new-plan path. A step from Task 2 Step 7 lands here if the user agreed.
- [ ] **Step 4: Run.** Same command, then `& $py -m pytest -q`.
- [ ] **Step 5: Docs:** `docs/planner-what-each-model-sees.md` (reader output fields; "Who decides what": the raised-total side and the change path's group words move off code) and its `.zh` copy; `docs/planner-chat-flow.md` and its `.zh` copy.
- [ ] **Step 6: Commit (user).** Message: `feat: reader states avoid categories and accept; raised totals untyped`

### Task 4: Typed saving

**Files:** Modify `backend/minemydinner/api/saved_plans.py` (factor the save), `agent/graph.py` (node `save_by_words`, routing for `accept`, the also-accepts sentence in `present_change`), `agent/change_text.py` (fixed texts), `api/chat.py` (SSE event `saved`), `evaluation/planning.py` (`expect_saved`), `frontend/src/components/ChatPage.tsx`, `frontend/src/lib/chat.ts`, `frontend/messages/zh.json`, `en.json`; tests `tests/test_saved_plans_api.py`, `tests/test_agent_graph.py`, `tests/test_chat_api.py`, `frontend/src/components/ChatPage.test.tsx`.

**Interfaces:**
- Consumes `kind == "accept"`, `also_accepts` (Task 3).
- Produces `save_newest(session, thread_id: str, values: dict, locale: str) -> SaveOutcome` in a new module `backend/minemydinner/agent/saving_flow.py`: the plan 3c save steps without the thread lock and without the reply-id/version checks (the newest card is the target); `SaveOutcome` is one of saved (`plan_id`, list view, the state update), blocked by conflicts (the marked card's state update), or nothing to save. `api/saved_plans.save_plan` calls it under the lock after its own checks; the node calls it inside the run.
- Produces the SSE event `saved` `{plan_id}`; the frontend re-reads saved state on it.
- Produces `Scenario.expect_saved: bool | None` (the judged turn saved a plan) in the runner.
- Fixed texts: saved — "已保存，购物清单在方案卡下面。" / "Saved. The shopping list is under the plan card."; blocked — "还有未处理的冲突，先确认保留或删除标红的菜，再保存。" / "There is an unresolved conflict: keep or remove the marked dish first, then save."; nothing — "现在没有可以保存的方案。" / "There is no plan to save right now."; also-accepts — "改好了，确认没问题再点“就这个了”。" / "Changed. Press “Use this plan” when it looks right."

- [ ] **Step 1: Failing tests:**
  - `test_typed_save_saves_newest_card`: a reading `accept` → one `meal_plans` row, the draft list, `saved_plan_id` set, the saved reply text, an SSE `saved` event.
  - `test_typed_save_blocked_by_conflict` (Review Focus 1): a rule added after planning → no row; the newest card marked; the blocked text.
  - `test_typed_save_without_dishes` (Review Focus 2): an early-stop reply → the nothing text, no row.
  - `test_accept_with_change_changes_and_does_not_save`: `change` with `also_accepts: true` → a new version, no row, the also-accepts sentence after the change sentences.
  - `test_button_save_still_works` (the endpoint path after the refactor) and `test_typed_save_does_not_deadlock` (the run holds the thread lock; the node completes).
  - `test_expect_saved_key` in `test_planning_eval.py`.
  - Frontend: "a saved event shows the list under the newest card".
- [ ] **Step 2: Run, expect failures.** `& $py -m pytest tests/test_saved_plans_api.py tests/test_agent_graph.py tests/test_chat_api.py tests/test_planning_eval.py -k "typed or accept or saved or button_save" -q`
- [ ] **Step 3: Implement** per Interfaces. The node commits the database rows, then returns the state update (spec 5.4 consistency); a conflict rewrites the newest card in place.
- [ ] **Step 4: Run.** Same, then `& $py -m pytest -q`; frontend `npx tsc --noEmit; if ($?) { npx vitest run src/components/ChatPage.test.tsx }`.
- [ ] **Step 5: Docs:** `design.md` 7.3 (typed saving), `docs/planner-chat-flow.md` (+ `.zh`).
- [ ] **Step 6: Commit (user).** Message: `feat: save the plan by typed words`

### Task 5: Development scenarios

**Files:** Modify `backend/eval_data/planning/scenarios_revise.yaml` (Claude-written new sentences only; none from held-out sets or prompt examples).

- [ ] **Step 1:** Add about 10 scenarios covering spec 5.1's rows that the set lacks: a dish pointer dropped with "其他不变"; a food left out where only one dish uses it (replaced, counts kept); "再来一个 X" (add) and "来一个 X" (wish, counts kept); a complaint that a dish comes too often (replace under the wish; a new sentence, never the held-out one); a name of something no dish has (unchanged or question); a dish type as a name ("换个汤"); typed saving, praise only, accept plus a change (`expect_saved`); a raised total with no split. Each with `expect_any_of` where more than one outcome is right.
- [ ] **Step 2:** Validate the file loads: `& $py -c "from minemydinner.evaluation.planning import load_scenarios; load_scenarios('eval_data/planning/scenarios_revise.yaml')"` (or the loader the runner uses).
- [ ] **Step 3: Commit (user).** Message: `eval: development scenarios for reader v10`

### Task 6: `follow_up_v10`

**Files:** Create `backend/minemydinner/agent/prompts/follow_up_v10.md`; modify `agent/request.py` (`PROMPT_VERSIONS["follow_up"] = "follow_up_v10"`), `agent/follow_up.py` schema descriptions where the rules need them; tests `tests/test_follow_up.py` (budget < 8,000; hash tests of v1-v9 unchanged).

- [ ] **Step 1:** Write v10 from v7: spec 5.1's table (as principles with one short example each, never a held-out sentence), accept/praise/also-accepts, avoid categories, the too-often complaint (replace with `for_wish` and the complaint as `wish`; its example sentence names another dish than any held-out one), avoidance adds nothing of its own, the slip rule for a name no dish has.
- [ ] **Step 2: Tests:** budget, frozen hashes, the prompt names every kind of the schema.
- [ ] **Step 3: Development runs (paid, controller, estimate ~$0.05 each, approval first):** `scenarios_revise.yaml` and `scenarios_diner_changes.yaml`; adjust v10 between runs (unfrozen until a recorded round).
- [ ] **Step 4: Commit (user).** Message: `feat: follow_up_v10`
- [ ] **Step 5: Round 18 (paid, controller, estimate ~$0.30, approval first):** at the commit, three runs of each revise regression set, the development sets once, `scenarios_diner_heldout.yaml` once, `scenarios_reader_heldout.yaml` once. Record round 18 against the standard. v10 is frozen from here.
- [ ] **Step 6: Commit (user).** Message: `eval: follow_up_v10 (round 18)`

### Task 7: `follow_up_v11`

**Files:** Create `backend/minemydinner/agent/prompts/follow_up_v11.md`; modify `agent/request.py` (shipped version `follow_up_v11`); tests (budget < 6,000; v10 hash frozen).

- [ ] **Step 1:** Write v11 from the spec's rules only, without starting from v7 or v10's text; same schema.
- [ ] **Step 2: Tests** as Task 6 Step 2.
- [ ] **Step 3: Development runs (paid, approval first).**
- [ ] **Step 4: Commit (user).** Message: `feat: follow_up_v11`
- [ ] **Step 5: Round 19 (paid, ~$0.30, approval first):** the same runs as round 18. Record it.
- [ ] **Step 6: Commit (user).** Message: `eval: follow_up_v11 (round 19)`

### Task 8: Choose, ship, finish

**Files:** Modify `agent/request.py` (the chosen version, or `follow_up_v7`); `docs/planning-evaluation-history.md` (decision), `docs/planner-what-each-model-sees.md` (+ `.zh`; the shipped reader's section), `docs/private/architecture-overview.md` (+ `.zh`), `docs/phase-1-carryover.md`.

- [ ] **Step 1:** Apply the choosing rule (Global Constraints); state the numbers to the user and wait for agreement before switching.
- [ ] **Step 1b:** If `follow_up_v10` or `follow_up_v11` ships, remove the change path's `MEAL_GROUP_WORDS` fallback in `meal_rules` (the reader states categories from then on; the new-plan path keeps the map until plan 3b-3b), with a test; tell the user which saved threads hold a group word without a stored category, and back up and clear them only after the user confirms. If `follow_up_v7` stays, keep the fallback (ruling R4).
- [ ] **Step 2:** Carryover: close the rule table, neutral re-ask, typed saving, "素菜" as a name, and the two code-interprets places (with status lines); add every deferred finding under "Deferred from Phase 1 plan 3b-3a"; the typed-save consistency note (spec 5.4).
- [ ] **Step 3: Browser check** on the test database (controller): "就这个了" saves and shows the list; praise does nothing; accept plus a change changes and asks to confirm; a red conflict blocks typed saving.
- [ ] **Step 4: Commit (user).** Message: `docs: plan 3b-3a results and docs`
