# Main Agent Tools Decoupling (`main_v5`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove the overlaps between the main agent's tools, let tool results carry the facts the agent now works out itself (refill candidates, named refusals), make the code-only carryover fixes, and ship `main_v5` against them, no worse than the re-judged round-10 baseline.

**Architecture:** All changes sit in the agent engine (`backend/minemydinner/agent/main/`), its context block and its evaluation; the workflow engine and every workflow snapshot stay byte for byte the same. One shared candidates helper serves every result that leaves a gap (`condition_change` and `apply_agent_change`). `confirm_conflicts` folds into `change_plan` (`confirm` flag, same interrupt). `main_v5` is created in the first tool task and edited by each later tool task, because `test_main_prompt_names_every_tool` needs the live prompt to name every tool at every commit; Task 9 does the whole-prompt pass.

**Tech Stack:** Python 3.13, LangGraph / LangChain tools, Pydantic v2, SQLAlchemy, pytest; Next.js frontend (vitest).

**Spec:** `docs/superpowers/specs/2026-12-31-phase-1-main-agent-tools-decoupling-design.md`

## Global Constraints

- Facts come from code, decisions are made by the agent: code never picks a refill dish, never removes a surplus dish, never asks in the agent's place.
- `main_v4`, `planner_v7` and every recorded prompt are never edited; the new prompt is `main_v5`. Its sha256 is pinned in `test_used_main_prompts_are_frozen` after its first recorded run (Task 11).
- Workflow: every workflow test passes unchanged; in `tests/snapshots/specs.json` and `tests/snapshots/results/` only main-agent entries may change. If a workflow entry would change, stop and report to the user.
- Main snapshots are rewritten only for an accepted change: `python -m tests.snapshots --write-specs` and `MMD_WRITE_SNAPSHOTS=1` on the result tests, from `backend/`.
- Python: the interpreter in `.vscode/settings.json` `python.defaultInterpreterPath` (read it each time; below `$py`). No package installs.
- One pytest run at a time (two concurrent suites corrupt the shared test database); test database or `minemydinner_check` only.
- Frontend tests in PowerShell from `frontend/`; if Next.js suggests `next upgrade`, do not run it, rerun the command.
- Git: the user runs every repository-changing git command. Each "Commit" step = give the user the exact commands (one-line message) and wait for "已提交".
- Files in English; replies to the user in Chinese.
- Subagents never open `docs/private/`, files with "heldout" in the name, `.env`, or `backend/eval_data/` beyond development sets and `runs/`; subagents run no paid evaluation.
- Deferred review findings of each task go to `docs/phase-1-carryover.md`, new section "Deferred from the main agent tools decoupling plan", each with a status tag.
- Paid runs: quote first, user approves, clean work tree, `--with-embeddings`, regression sets before anything held-out.

## Review Focus

1. A `quote` copied from an earlier message (not this turn's) must not let a `not_in_stock` / `over_time_limit` dish through. → Task 2 test `test_quote_from_earlier_message_does_not_pass_stock`.
2. A default fridge-only meal with an empty stock: every candidate is excluded; the result is an empty list with reason counts, never an error. → Task 4 test `test_candidates_empty_stock_default_fridge`.
3. `change_plan` with `confirm: true` beside another plan-writing call in one model message: the other call is not run (the confirmation interrupts). → Task 3 test `test_change_plan_confirm_runs_alone`.
4. A resumed `change_plan(confirm=True)` after the user confirmed writes one plan version, not two; a decline writes none. → Task 3 tests `test_confirm_resume_writes_once`, `test_confirm_declined_changes_nothing`.
5. A dish removed in this same change (or already on the plan) never appears among that result's candidates. → Task 4 test `test_candidates_leave_out_plan_and_removed_dishes`.

---

### Task 1: Investigations (no code change)

**Files:**
- Create: `docs/investigations/2026-12-31-main-v5-investigations.md`
- Read: round-10 run `backend/eval_data/planning/runs/20261230T114244Z-revise-shortlist-vectors-agent/` (`results.jsonl`, `transcripts.md`, scenario `partial_named_missing_and_soup`), `backend/minemydinner/agent/main/turn.py`, `backend/minemydinner/api/chat.py`

- [ ] **Step 1:** From the run's saved turn, list every `change_plan` call of `partial_named_missing_and_soup` with its arguments and its `refused` reasons, and explain why each was refused (`agent/main/changes.py` rules). Say whether the cause is a tool defect, a model reading, or a limit.
- [ ] **Step 2:** Find whether text in an `AIMessage` that also has `tool_calls` reaches the chat reply (`FinishTurnMiddleware.after_agent` keeps only the last message; check `api/chat.py` and the frontend stream handling for intermediate text). Give the code path and one reproducing test idea.
- [ ] **Step 3:** Write both findings to the investigation file (English, plain), with a recommended fix for each, or "no defect".
- [ ] **Step 4:** Report the findings to the user in Chinese and **stop**: the user decides whether either becomes a fix, and in which task. Record the decision in the investigation file.
- [ ] **Step 5: Commit** — `git add docs/investigations/2026-12-31-main-v5-investigations.md` / `git commit -m "docs: main_v5 investigations"`.

---

### Task 2: `change_plan` refusals with facts; `main_v5` created

**Files:**
- Modify: `backend/minemydinner/agent/main/changes.py` (`apply_agent_change`, `ChangeOutcome`)
- Modify: `backend/minemydinner/agent/main/tools_change.py` (`_ARGS_TEXT`, `change_plan` description)
- Create: `backend/minemydinner/agent/prompts/main_v5.md` (copy of `main_v4.md`, then edited)
- Modify: `backend/minemydinner/agent/request.py:33` (`MAIN_PROMPT_VERSION = "main_v5"`)
- Modify: `backend/tests/test_main_engine.py` (`test_main_prompt_names_every_tool` expects `main_v5`; add `test_main_v5_exists_and_main_v4_unchanged` relying on the frozen-hash test)
- Test: `backend/tests/test_main_changes.py`

**Interfaces:**
- Consumes: `planning.stock.compute_missing(session, ctx, ids) -> dict[int, list[MissingLine]]`; `planning.search.over_time_limit(time_min, time_source, max_time) -> bool`; `_quote_ok(quote, words)` (`changes.py`).
- Produces:
  - `refused` entries: `{"id": int, "title": str, "reason": str, **facts}` for every reason. Facts: `not_in_stock` → `"missing": list[str]` (ingredient names); `over_time_limit` → `"time_min": int, "limit_min": int`; `past_target` / `breaks_split` → `"category": str`; others none.
  - New refusal reasons `"not_in_stock"`, `"over_time_limit"`.
  - `ChangeOutcome.problems` keeps the condition a quoted (named) dish breaks, in `unmet_for_user` words, as today.
  - Helper `stated_mode(values: dict) -> str` in `changes.py`: the plan spec's `mode` (`fridge_only` when unset, default included).

- [ ] **Step 1: Write the failing tests** in `tests/test_main_changes.py` (reuse the file's existing plan/state fixtures):
  - `test_replace_refused_not_in_stock_on_default_fridge`: plan spec `mode="fridge_only"` with `"mode"` in `defaults_used`; `replace` to a dish missing 鸡翅 → outcome `plan is None`, `refused == [{"id": X, "title": "可乐鸡翅", "reason": "not_in_stock", "missing": ["鸡翅"]}]`.
  - `test_add_refused_over_time_limit`: stated `time_limit_min=30`, dish with firm time 60 → `{"reason": "over_time_limit", "time_min": 60, "limit_min": 30, ...}`.
  - `test_named_dish_with_quote_passes_and_warns`: same as the stock case with `quote` = an exact substring of this turn's words → plan changed, the dish is in, `problems` names the missing stock.
  - `test_quote_from_earlier_message_does_not_pass_stock`: `quote` copied from an earlier user message, not this turn's → refused `not_in_stock` (Review Focus 1).
  - `test_shopping_mode_does_not_refuse_missing_stock`: `mode="shopping"` → the dish goes in, no refusal.
  - `test_every_refusal_names_the_dish`: one call producing `not_in_plan`, `already_in_plan`, `past_target` → every entry has `title`; `past_target` has `category`.
- [ ] **Step 2: Run** `$py -m pytest tests/test_main_changes.py -q` from `backend/` → the new tests FAIL.
- [ ] **Step 3: Implement** in `apply_agent_change`: after the existing `addable` check of each added or incoming dish, and before counting, check stock (when `stated_mode(values) == "fridge_only"`, `compute_missing` on the dish's required lines) and time (`over_time_limit` against `values["spec"]` / plan spec `time_limit_min`); a hit is refused unless `_quote_ok(change.quote, words)`; a pair applies whole or not at all, as today. Build titles for refused ids from the plan and the `Recipe` rows already queried.
- [ ] **Step 4:** Update `change_plan`'s description and `_ARGS_TEXT`: refused entries name the dish and the reason's facts; on a fridge-only meal (stated or default) and under a stated time limit, a dish you choose that misses stock or runs over is refused; `quote` also lets a dish the user named in this message through, which then breaks the condition (tell the user).
- [ ] **Step 5:** Create `main_v5.md` as a byte copy of `main_v4.md`; set `MAIN_PROMPT_VERSION = "main_v5"`; in `main_v5.md` "Changes" add one line: refused dishes come back named with their facts; on a fridge-only meal or under a time limit the dishes you choose must fit; for a dish the user named, put the user's words in `quote` and warn in the reply.
- [ ] **Step 6: Run** `$py -m pytest tests/test_main_changes.py tests/test_main_engine.py -q` → PASS. Then `$py -m pytest tests/test_tool_snapshots.py -q`; for the main `change_plan` entries only, rewrite with `python -m tests.snapshots --write-specs` / `MMD_WRITE_SNAPSHOTS=1`, and `git diff --stat tests/snapshots` shows only main entries.
- [ ] **Step 7: Run the full backend suite** once (`$py -m pytest -q`) → all pass.
- [ ] **Step 8: Commit** — `git add` the files above / `git commit -m "feat: change_plan refuses stock and time with facts"`.

---

### Task 3: `confirm_conflicts` folded into `change_plan`

**Files:**
- Modify: `backend/minemydinner/agent/main/tools_change.py` (remove `confirm_conflicts_tool`; `change_plan_tool` gains `confirm: bool = False`; `CHANGE_TOOLS = [change_plan_tool]`; keep the interrupt payload `{"kind": "confirm_conflicts", ...}` and `CONFIRM` resume key unchanged)
- Modify: `backend/minemydinner/agent/main/turn.py` (`SOLO_TOOLS`, `PLAN_WRITING_TOOLS`, the solo check in `wrap_tool_call`)
- Modify: `backend/minemydinner/evaluation/agent_turn.py` (keep recognising the old name for saved runs)
- Modify: `backend/minemydinner/agent/prompts/main_v5.md` (Tools list, Changes, the crab example)
- Test: `backend/tests/test_main_changes.py`, `backend/tests/test_main_engine.py`, `backend/tests/test_agent_turn_eval.py`

**Interfaces:**
- Consumes: `_change`, `_result`, `_confirmed` (`tools_change.py`).
- Produces:
  - `change_plan_tool(runtime, remove=None, add=None, replace=None, quote="", user_removes=None, confirm=False) -> Command`. `confirm=False`: today's `change_plan`. `confirm=True` with conflicts: today's `confirm_conflicts` path (interrupt, resume, `declined`).
  - `turn.is_solo_call(call: dict) -> bool`: `call["name"] in SOLO_TOOLS or (call["name"] == CHANGE_PLAN and bool((call.get("args") or {}).get("confirm")))`. `SOLO_TOOLS = {MAKE_PLAN, CHANGE_DINERS, APPLY_BUTTON}`; `CONFIRM_CONFLICTS` leaves `SOLO_TOOLS` and `PLAN_WRITING_TOOLS`.
  - `evaluation.agent_turn.LEGACY_CONFIRM_CONFLICTS = "confirm_conflicts"` stays in `CHANGE_TOOLS` so round-10 runs re-judge the same.

- [ ] **Step 1: Write the failing tests** (port each existing `confirm_conflicts` test to `change_plan(confirm=True)`; names):
  - `test_change_plan_confirm_false_returns_needs_confirmation` (unchanged behaviour).
  - `test_change_plan_confirm_true_interrupts_with_conflicts` (interrupt payload kind `confirm_conflicts`, titles).
  - `test_confirm_resume_writes_once` (Review Focus 4): resume with the conflicts → exactly one new entry in `plan_versions`.
  - `test_confirm_declined_changes_nothing`: resume with anything else → `{"status": "declined"}`, `current_plan` unchanged.
  - `test_change_plan_confirm_runs_alone` (Review Focus 3, in `test_main_engine.py`): one model message with `change_plan(confirm=True)` and `change_conditions` → only `change_plan` runs; the other gets the existing not-run result.
  - `test_confirm_conflicts_no_longer_a_tool`: `"confirm_conflicts" not in {t.name for t in ALL_TOOLS}`.
  - `test_legacy_confirm_conflicts_still_a_change_turn` (`test_agent_turn_eval.py`): a saved turn calling `confirm_conflicts` reads as kind `revision`.
- [ ] **Step 2: Run** the three test files → new tests FAIL.
- [ ] **Step 3: Implement** the merge, `is_solo_call` and its use where `wrap_tool_call` reads `c["name"] in SOLO_TOOLS`; update `test_tool_sets_use_defined_names` as needed (sets still ⊆ tool names).
- [ ] **Step 4:** `main_v5.md`: drop the `confirm_conflicts` entries; `change_plan` line says `confirm: true` asks the user to confirm conflicts of dishes the user asked for, and then the call runs alone; rewrite the crab example to one call `change_plan {add: [crab], confirm: true}`.
- [ ] **Step 5: Run** the three files, then the snapshot tests (rewrite main entries only), then the full suite → PASS.
- [ ] **Step 6: Commit** — `git commit -m "refactor: confirm_conflicts folded into change_plan"`.

---

### Task 4: Refill candidates

**Files:**
- Create: `backend/minemydinner/agent/main/candidates.py`
- Modify: `backend/minemydinner/agent/main/conditions.py` (`ConditionChange.candidates`, `.surplus_dishes`; computed in `condition_change` when the view has gaps or surplus; `condition_change` gains keyword `client: LLMClient | None = None`)
- Modify: `backend/minemydinner/agent/main/tools_conditions.py` (`condition_payload` adds `candidates` and `surplus_dishes` when non-empty; every caller passes `runtime.context.client`)
- Modify: callers of `condition_change`: `tools_conditions.py`, `tools_diners.py`, `tools_counts.py`, `tools_button.py`, `tools_memory.py` (`_fix_plan`)
- Modify: `backend/minemydinner/agent/main/changes.py` + `tools_change.py` (`ChangeOutcome.candidates`, `.surplus_dishes`, in the `changed` / `unchanged` payloads)
- Modify: tool descriptions of `change_conditions`, `change_diners`, `change_counts`, `save_rule`, `offer_allergy`, `change_plan` (one sentence each: the result carries `candidates` for each gap)
- Modify: `main_v5.md` (the four "fill gaps" paragraphs point to `candidates`)
- Test: `backend/tests/test_main_candidates.py` (new), `backend/tests/test_main_conditions.py`

**Interfaces:**
- Consumes: `planning.search.search_recipes(session, client, ctx, query=..., max_time=..., dish_types=[...], exclude_ids=..., limit=..., makeable_only=..., show_blocked=...)`, `RecipeHit` fields (`missing`, `missing_cookware`, `rating`, `time_min`), `DISH_TYPE_OF_CATEGORY` (`planning/composition.py`).
- Produces (in `candidates.py`):
  - `CANDIDATE_LIMIT = 5`
  - `class Candidate(BaseModel)`: `id: int, title: str, dish_type: str, time_min: int | None, missing: list[str], rating: int | None`.
  - `class CategoryCandidates(BaseModel)`: `dishes: list[Candidate]`, `left_out: dict[str, int]` (reason → count; filled only when `dishes` is empty; reasons `"diner_rule"`, `"unknown_allergens"`, `"not_in_stock"`, `"over_time_limit"`, `"missing_cookware"`).
  - `refill_candidates(session: Session, client: LLMClient | None, ctx: PlanningContext, spec: dict, request: dict, gaps: dict[str, int], exclude_ids: Sequence[int]) -> dict[str, CategoryCandidates]` — one entry per category with a non-zero gap; rank by `search_recipes` with `query=request.get("query")`, `max_time=spec["time_limit_min"]`, `makeable_only` when `spec["mode"]` is `fridge_only` (default included), `exclude_ids`; drop hits with `missing_cookware`; at most `CANDIDATE_LIMIT`. When none: a second `show_blocked=True`, unfiltered search of that dish type counts `left_out` by reason.
  - `surplus_dishes(plan: dict, surplus: dict[str, int]) -> list[dict]`: unlocked plan dishes of each category with a surplus, `{"id", "title", "dish_type"}`.
  - Payload keys: `"candidates": {category: CategoryCandidates dump}`, `"surplus_dishes": [...]` — present only when non-empty.

- [ ] **Step 1: Write the failing tests** in `tests/test_main_candidates.py` (seed a small library and stock as the existing `test_main_conditions.py` fixtures do):
  - `test_candidates_per_gap_category`: gaps `{"dishes": 1, "meat_dishes": 1, "soups": 1}` → keys for the meat and soup categories (a `dishes` gap with a side gap is one meat dish, as `count_gaps` reads it), each ≤ 5, rank order of `search_recipes`.
  - `test_candidates_fridge_only_default_leaves_out_missing_stock`.
  - `test_candidates_leave_out_blocked_over_time_and_missing_cookware`.
  - `test_candidates_leave_out_plan_and_removed_dishes` (Review Focus 5).
  - `test_candidates_empty_stock_default_fridge` (Review Focus 2): empty stock → `dishes == []`, `left_out["not_in_stock"] > 0`, no exception.
  - `test_candidates_carry_rating_and_missing_in_shopping_mode`.
  - `test_surplus_dishes_lists_unlocked_only`.
  - In `test_main_conditions.py`: `test_change_conditions_result_has_candidates_after_a_removal` and `test_change_plan_own_remove_result_has_candidates`.
- [ ] **Step 2: Run** `$py -m pytest tests/test_main_candidates.py tests/test_main_conditions.py -q` → FAIL.
- [ ] **Step 3: Implement** `candidates.py`, then wire it into `condition_change` (after `view` is computed; `exclude_ids` = plan ids plus removed ids) and `apply_agent_change` (on the new card's view; `exclude_ids` = card ids plus the removals of this change). Code removes and adds nothing because of candidates.
- [ ] **Step 4:** Tool descriptions and `main_v5.md`: "fill gaps" paragraphs become: the result's `candidates` lists fitting dishes per missing category (with facts); pick one with `change_plan`, search yourself for a specific wish, or ask; an empty list's `left_out` says why — tell the user and offer what could help (shopping, fewer dishes). `surplus_dishes` lists dishes that could go: remove with `change_plan` or ask which.
- [ ] **Step 5:** If `planning/shortlist.py` or its test file was touched, do that file's "any later touch" carryover items in this task; otherwise leave them.
- [ ] **Step 6: Run** the two files, the snapshot tests (main entries only), then the full suite → PASS. Check the largest main-agent input stays far below 32,000 tokens by printing one `change_conditions` payload size in a test log (no paid call).
- [ ] **Step 7: Commit** — `git commit -m "feat: refill candidates in main agent results"`.

---

### Task 5: One entry per job

**Files:**
- Modify: `backend/minemydinner/agent/main/schemas.py` (`ReadConditions` drops `any_mix`; `ParsedRequest.self_rules` becomes `SelfDietWords | None`; main `StatedRules` moves allergens outside the list into `avoid`)
- Modify: `backend/minemydinner/agent/main/tools_conditions.py` (drop the `any_mix` branch and its imports)
- Modify: `backend/minemydinner/agent/main/tools_plan.py`, `tools_diners.py` (descriptions; result field `not_on_allergen_list` when the request moved names)
- Modify: `main_v5.md` (Conditions and diners, Memory: the own-rules exception paragraph shrinks to diet words; drop "the user's own avoided food for this meal only" from `change_diners`)
- Test: `backend/tests/test_main_schemas.py`, `backend/tests/test_main_conditions.py`, `backend/tests/test_main_diners.py`

**Interfaces:**
- Produces (in `schemas.py`):
  - `class SelfDietWords(BaseModel)`: `diet_words: list[str]` (same description and `max_length=5` as today's `StatedRules.diet_words`).
  - `StatedRules.moved_allergens: list[str]` — excluded from the model schema (`SkipJsonSchema`, `exclude=True`), filled by a `model_validator(mode="before")` that moves names not in `ALLERGENS` to `avoid` as `{"name": name, "kind": "restriction"}`. The shared `agent/request.py` `known_allergen_names` is not changed.
  - Helper `moved_allergen_names(request: ParsedRequest) -> list[str]` (guests' and friends' rules).
- Workflow guard: `agent/request.py`, `agent/follow_up.py`, `agent/diners.py` untouched; `tests/snapshots/specs.json` workflow entries (`_parsed_request`, `_follow_up_reading`, `_intent`) unchanged.

- [ ] **Step 1: Write the failing tests:**
  - `test_condition_args_have_no_any_mix` (`"any_mix" not in ConditionArgs.model_json_schema()["properties"]`).
  - `test_self_rules_only_diet_words` (schema of `self_rules` has only `diet_words`; `{"self_rules": {"allergens": ["peanut"]}}` validates with the extra key ignored, as the main schemas set no `extra` config: `ParsedRequest.model_validate(...).self_rules.model_dump() == {"diet_words": []}`).
  - `test_unknown_allergen_becomes_avoid_item`: guest `allergens=["peanut", "芒果"]` → `allergens == ["peanut"]`, `avoid` holds 芒果 (`restriction`), `moved_allergens == ["芒果"]`, and `"moved_allergens" not in` the JSON schema.
  - `test_change_diners_result_names_moved_allergens` and `test_make_plan_result_names_moved_allergens` → `not_on_allergen_list == ["芒果"]`.
  - `test_workflow_parse_schema_unchanged` (`test_tool_snapshots.py` already pins it: run it unchanged).
- [ ] **Step 2: Run** the files → FAIL.
- [ ] **Step 3: Implement.** The diner flow (`agent/diners.py`) keeps reading `self_rules` through the workflow `ParsedRequest`, where missing allergens and avoid default to empty: verify with the existing diner tests, change nothing there.
- [ ] **Step 4:** `main_v5.md` edits as listed under Files.
- [ ] **Step 5: Run** files, snapshots (main only), full suite → PASS.
- [ ] **Step 6: Commit** — `git commit -m "refactor: one entry per job in main agent tools"`.

---

### Task 6: `change_diners` fixes

**Files:**
- Modify: `backend/minemydinner/agent/main/conditions.py` (`condition_change`: which locked breakers are removed on a diner change)
- Modify: `backend/minemydinner/agent/main/tools_diners.py` (the `unclear` exit)
- Test: `backend/tests/test_main_diners.py`

**Interfaces:**
- Consumes: the workflow's diner-change rule for locked dishes: read it from the workflow's people turn (`agent/graph.py` / `agent/change_step.py` people path and `agent/edits.py` `locked_ids` / `open_conflict_ids`) and mirror it exactly; record the rule in a comment citing the workflow function.
- Produces: `condition_change(..., joining_saved_allergies: bool = False)` — when true (passed by `change_diners_tool` only), a locked dish whose `H2` finding is a **saved allergy** of a diner not in the plan's previous `diner_ids` is removed (in `removed`, reason `diner_rule`), unless the plan carries an override for that same conflict key. Offered-not-confirmed allergies and saved dislikes/restrictions keep today's behaviour (kept, `kept_conflicts`).

- [ ] **Step 1: Write the failing tests:**
  - `test_joining_saved_allergy_removes_hand_added_dish` (阿芳, crustacean, 油焖大虾 hand-added → removed with rule "Diner 2: crustaceans").
  - `test_joining_saved_allergy_keeps_dish_confirmed_for_that_conflict`.
  - `test_joining_saved_dislike_keeps_hand_added_dish` (kept_conflicts).
  - `test_offered_allergy_keeps_hand_added_dish` (as `own_allergy_shrimp_hand_added`).
  - `test_unclear_counts_change_nothing`: contradictory stated counts → payload `status == "unclear"`, and `constraints`, `settled_diners`, `plan_request`, `current_plan` all as before.
  - `test_workflow_people_turn_unchanged`: run the existing workflow people-turn tests unchanged.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** On `change.problem is not None` in `change_diners_tool`, return only the message (no `settled_diners`, no `constraints` update).
- [ ] **Step 4:** `main_v5.md` "Conditions and diners": one line that a joining diner's saved allergy removes even a hand-added dish (say why); on `unclear` nothing changed — ask.
- [ ] **Step 5: Run** file, snapshots, full suite → PASS.
- [ ] **Step 6: Commit** — `git commit -m "fix: change_diners joining allergy and unclear exit"`.

---

### Task 7: Small facts and fixes

**Files:**
- Modify: `backend/minemydinner/agent/main/tools_read.py` (`dish_type: Literal[PLANNER_DISH_TYPES] | None`; `get_recipe` adds `rating` and `notes` via `planning.dish_memory`)
- Modify: `backend/minemydinner/agent/main/context.py` (`_plan_lines`, `_recent_lines`: `rated N` when rated)
- Modify: `backend/minemydinner/agent/main/conditions.py` (`button_actions` returns `[]` for a card with no dishes) and `changes.py` (same at its `button_actions` call)
- Modify: `backend/minemydinner/agent/main/tools_counts.py` (`SetArg` gains `meat_bound`, `vegetable_bound: Bound | None`) and `counts.py` (`SetCounts` same fields; `_set` uses the bound instead of `"exact"` when given)
- Modify: `backend/minemydinner/agent/main/tools_plan.py` (`make_plan` description: `favourites_left_out`, `favourites_none`)
- Modify: `main_v5.md` (Counts: "至少一道荤菜" = `set` with `meat_bound: at_least`; Memory: ratings shown on the plan and recent dishes)
- Test: `tests/test_main_tools_read.py`, `tests/test_main_context.py`, `tests/test_main_conditions.py`, `tests/test_main_counts.py`, `tests/test_main_counts_tool.py`, `tests/test_main_hand_edits.py`

**Interfaces:**
- Context line formats (exact): plan `- {id} {title} ({dish_type}, rated {n})` and recent `- {id} {title} (saved {date}, rated {n})`; unrated lines unchanged.
- `get_recipe` result adds `"rating": int | None`, `"notes": [...]` in the shape `hit_notes` gives search hits.

- [ ] **Step 1: Write the failing tests:**
  - `test_search_dish_type_is_an_enum` (schema `enum` equals `PLANNER_DISH_TYPES`).
  - `test_get_recipe_has_rating_and_notes`.
  - `test_context_plan_and_recent_lines_show_rating` and `test_context_unrated_lines_unchanged`.
  - `test_empty_agent_card_has_no_buttons`.
  - `test_set_at_least_meat_bound` (`set` `meat_dishes=1, meat_bound="at_least"` → target meat 1 at_least; total kept as given).
  - `test_hand_edits_same_after_set_bound` (`test_main_hand_edits.py` existing cases pass unchanged).
  - `test_make_plan_description_explains_favourites_fields` (both names in the description).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** Remove the now-unreachable `unknown_dish_type` branch only if the enum makes it unreachable; keep `resolve_dish_type` if other callers use it (grep).
- [ ] **Step 4:** `main_v5.md` edits.
- [ ] **Step 5: Run** files, snapshots (main only), full suite → PASS.
- [ ] **Step 6: Commit** — `git commit -m "feat: small main agent tool facts and fixes"`.

---

### Task 8: `offer_action`

**Files:**
- Create: `backend/minemydinner/agent/main/tools_action.py` (`OFFER_ACTION = "offer_action"`, `ACTION_TOOLS`)
- Modify: `backend/minemydinner/agent/main/tools.py` (add `ACTION_TOOLS`)
- Modify: `backend/minemydinner/agent/main/state.py` (turn key `turn_actions: list[str]`, reset at turn start where `turn_card` is reset in `turn.py`)
- Modify: `backend/minemydinner/agent/main/turn.py` (`FinishTurnMiddleware.after_agent`: if `turn_actions` and no `turn_card` and the plan has dishes, the reply card is a copy of `current_plan` with `next_actions` = its own plus the turn's actions, no new plan version; with a `turn_card`, the actions are added to it)
- Modify: `main_v5.md` (Tools list + one example: a named dish a search does not find → reply says so and `offer_action {action: "import_recipes", dish: "鱼香茄子"}`)
- Frontend: check `frontend/src/components/PlanCard.tsx` renders `import_recipes` on an agent thread's card (it is in `KNOWN_ACTIONS` and links to `/import`); change only if an agent card does not show it, with a vitest case in `PlanCard.test.tsx`.
- Test: `backend/tests/test_main_action.py` (new)

**Interfaces:**
- Produces: `offer_action_tool(runtime, action: Literal["import_recipes"], dish: str) -> Command` → result `{"status": "offered", "action": "import_recipes", "dish": dish}`; with no plan dishes → `{"status": "no_plan"}` (`no_plan_command`), nothing shown. Not in `PLAN_WRITING_TOOLS` or `SOLO_TOOLS` (it writes only `turn_actions`, which needs a list-append reducer).

- [ ] **Step 1: Write the failing tests:** `test_offer_action_shows_import_on_kept_card` (reply card = current plan, `next_actions` contains `import_recipes`, `plan_versions` length unchanged); `test_offer_action_adds_to_turn_card`; `test_offer_action_unknown_action_is_rejected` (schema enum); `test_offer_action_without_plan_shows_nothing`; `test_offer_action_beside_change_plan_in_one_message`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** `main_v5.md` edits; `test_main_prompt_names_every_tool` passes.
- [ ] **Step 5: Run** the file, snapshots (main only), full suite; frontend `npm test` in PowerShell from `frontend/` if the frontend changed → PASS.
- [ ] **Step 6: Commit** — `git commit -m "feat: offer_action tool for the import button"`.

---

### Task 9: `main_v5` whole pass and the tools version

**Files:**
- Modify: `backend/minemydinner/agent/prompts/main_v5.md`
- Modify: `docs/prompt-versions.md` (entry for `main_v5`: what changed from `main_v4`, tools version)
- Test: `backend/tests/test_main_engine.py` (`test_main_v5_drops_removed_tools`)

- [ ] **Step 1: Write the failing test** `test_main_v5_drops_removed_tools`: `main_v5.md` contains none of `confirm_conflicts`, `any_mix`, "Search with `search_recipes` and add fitting dishes"; it names `candidates`, `offer_action`, `confirm`.
- [ ] **Step 2:** Read `main_v5.md` top to bottom against the final tool descriptions: remove text the tools now carry, merge the repeated refill guidance into one "After a change" paragraph, keep every memory and first-plan line that no tool changed word for word. No rewrite beyond that (the shortening is the next branch). Report the character count against `main_v4` (18,534).
- [ ] **Step 3: Run** `test_main_engine.py`, snapshot tests (final main entries; record the new `MAIN_TOOLS_VERSION`), full suite → PASS.
- [ ] **Step 4: Commit** — `git commit -m "feat: main_v5 prompt"`.

---

### Task 10: Scoring changes and the re-judged baseline

**Files:**
- Modify: `backend/minemydinner/evaluation/agent_turn.py` (`agent_gap_failures`)
- Modify: `backend/minemydinner/evaluation/planning.py` (call it for agent change turns, next to `agent_tool_failures`; uses `JudgeInputs.reply` and the existing asked-by-card signal)
- Modify: development scenario files only after the user approves each change (`backend/eval_data/planning/scenarios_*.yaml`, development sets; the three revise held-out files are changed by the controller only)
- Modify: `docs/local-development.md` (Planning evaluation: the new check)
- Test: `backend/tests/test_agent_turn_eval.py`, `backend/tests/test_rejudge.py`

**Interfaces:**
- Produces: `agent_gap_failures(turn: AgentTurn, reply: str, asked_by_card: bool) -> list[str]` → `["gap_left_unfilled: {gaps}"]` when the last result among `CHANGE_TOOLS | RULE_TOOL_NAMES` that carries `count_gaps` has a non-zero gap, the turn called no `make_plan`, `asked_by_card` is false and `reply` has no `？`/`?`; else `[]`. Not a must failure. `RULE_TOOL_NAMES = frozenset({"save_rule", "offer_allergy"})`.

- [ ] **Step 1: Write the failing tests:** `test_gap_left_unfilled_counts_a_miss`; `test_gap_with_question_mark_is_not_a_miss`; `test_gap_with_pausing_card_is_not_a_miss`; `test_default_target_gap_counts`; `test_make_plan_turn_not_checked`; `test_rule_tool_gap_counts`; `test_rejudge_applies_gap_check` (a saved round-10-shaped judge input re-judges with the new failure).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS, full suite → PASS.
- [ ] **Step 5 (controller):** List, for the user, every scenario whose expectation the new tool behaviour may change (fridge-only refusal, named dish let through, `expect_next_actions: [import_recipes]` back into `named_dish_not_in_library`'s `agent_expect`, `friend_joins_rule_breaks_locked`), each with the reason. Write only the approved changes, each with an `agent_why` naming the approval.
- [ ] **Step 6 (controller):** Re-judge the nine round-10 run folders against the edited files (`$py -m minemydinner.evaluation.rejudge <run folder>`); record the new baseline total and must failures per set in `docs/chat-agent-evaluation-history.md` under a new round-11 heading ("baseline re-judged") and change the three revise held-out sets' role to regression in that doc's set table.
- [ ] **Step 7: Commit** — `git commit -m "eval: gap check and re-judged baseline"`.

---

### Task 11: Paid rounds (controller only)

- [ ] **Step 1:** Quote to the user (by round 10, 8 and 5 costs): nine sets ≈ $0.45–0.6; baseline, plan2a, diners, favourites ≈ $0.15; memory dev + two held-out, three runs each ≈ $0.35; about $1 in all. Wait for approval. Ask the user to commit so the work tree is clean.
- [ ] **Step 2:** Back up and clear the test database between sets as in round 10 (each clear needs the user's approval). Run the nine sets, each `--engine agent --with-embeddings` with its library as in round 10; then the four first-plan sets; then the memory sets `--engine agent --with-embeddings`, three runs each.
- [ ] **Step 3:** Pin `main_v5`'s sha256 in `test_used_main_prompts_are_frozen` (it is now recorded).
- [ ] **Step 4:** Judge against the bar: nine sets ≥ the re-judged baseline total and ≤ its must failures; each first-plan set ≥ its latest record (rounds 7–8); memory ≥ round 5 (dev 45/84 all three runs, held-out 17/27, held-out 2 13/18). A dropped set runs three more times before a judgement; the user decides.
- [ ] **Step 5:** Write round 11 into `docs/chat-agent-evaluation-history.md` and the memory round into `docs/memory-evaluation-history.md`; misses to the carryover (status tags); close the carryover items this branch did (status `Done`, status line, under "Closed items"; recount the counts table).
- [ ] **Step 6: Commit** — `git commit -m "eval: round 11 main_v5"`.

---

### Task 12: Browser check and final review

- [ ] **Step 1:** Back up `minemydinner_check` to `docs/private/backups/` (user approves), migrate if needed, start the servers (`docs/local-development.md`); the user checks: the import button after a named dish not in the library; a conflict confirmed through `change_plan`; a refill after a rule or a diner change; a change refused on a default fridge-only meal and explained.
- [ ] **Step 2:** Fix what the check finds (each as its own small commit with a test), or record it in the carryover.
- [ ] **Step 3:** Final whole-branch review (most capable model); fix wave; deferred findings to the carryover.
- [ ] **Step 4:** Update `docs/phase-1-carryover.md` header counts; give the user the PR text.
