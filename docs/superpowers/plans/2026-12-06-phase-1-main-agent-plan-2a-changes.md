# Main agent, plan 2a (conditions, diners, buttons) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On an agent thread, the main agent can change the current plan's conditions and who eats, and the card's next-action buttons and "plan again" work, run by code.

**Architecture:**
- One code helper, `condition_change`, does a change of conditions on the current plan:
  - it writes the new request, spec and meal constraints, the way the workflow's `build_change` does;
  - it validates the kept dishes;
  - it removes the unlocked dishes that now break a rule, and keeps the locked ones as open conflicts;
  - it returns a new card version and a short outcome for the agent.
- Three callers use it:
  - the `change_conditions` tool;
  - the `change_diners` tool, after a nested diner-card flow;
  - the `apply_button` tool, which code calls in place of the model's first call on a button turn.
- The agent fills any gaps with `change_plan`. No picker model runs on agent threads.
- The end-of-turn guarantee check judges only dishes that entered the plan in the turn.
- A new prompt, `main_v2`, describes the new tools.

**Tech Stack:** FastAPI, LangGraph 1.2 / langchain 1.4 (`create_agent`, `AgentMiddleware`, `interrupt`, `ToolRuntime`), SQLAlchemy, pydantic, pytest.

**Spec:** `docs/superpowers/specs/2026-12-05-phase-1-main-agent-design.md` (sections "Tools (first version)": `change_conditions`, `change_diners`; "Reply and card"; "Rollout": next-action buttons and "plan again").

Plan 2 was split by the user (2026-12-06): **2a** (this plan) is the plan changes and buttons; **2b** is the memory tools, the offered allergy as a hard rule, and the memory facts in the context block. Plan 3 is memory in planning, plan 4 the runner, held-out set, tuning and default switch.

**Decisions taken with the user (2026-12-06):**
- **Rule breakers.** When a new condition or a new person makes dishes on the plan break a rule, the tool's code removes the unlocked ones. Locked dishes (hand-added or kept against a rule) stay, as open conflicts. The agent decides whether and what to add, and says what was removed and why.
- **Buttons run in code.** A next-action button or "plan again" changes the request in code (the workflow's `route_intent` button branch); the model only fills gaps and writes the reply.
- **Typed messages.** Whether a typed message changes conditions or diners is the agent's judgement, through `main_v2`; code does not read words.

**Deviation from the spec, recorded here:** the spec's `change_diners` reran the workflow's diner-change path, including a remake through the picker when more than half the dishes must change ("Claude's call"). This plan replaces that call: `change_diners` uses the same helper as `change_conditions` (rule breakers removed in code), and when more than half had to change, it flags `remake_advised` and the agent decides whether to make the plan again with `make_plan`, refill, or ask. Reason: one behaviour for both tools, and no second model with a fixed format (spec goal 2).

## Global Constraints

- **The three guarantees, in code:** (1) no dish that breaks a diner rule or has unknown allergens enters the plan without the user's confirmation; (2) only library recipes, by id; (3) memory: plan 2b.
- **The workflow engine is unchanged.** With `CHAT_ENGINE` unset or `workflow`, behaviour, events, prompts and records are as before; the whole backend suite passes after every task. A refactor of workflow code keeps its tests green with no test edited except for an import path.
- **A thread keeps the engine it was created with.** No compatibility branch for old threads.
- **Frozen prompts are never edited:** `main_v1` and every prompt a record used. The new prompt is `agent/prompts/main_v2.md`; it is frozen once an evaluation run records it.
- **Labels only:** models see "Diner N" labels, never names (`LabelsMiddleware`, `label_table`).
- Python: the interpreter from `.vscode/settings.json` (`C:/Users/sunyu/.conda/envs/python31318/python.exe`); run pytest from `backend/`; one pytest at a time; test database only; no new packages.
- Repo files in English (Chinese only in test inputs, prompt examples and fixed zh reply text). The user runs every repo-changing git command; commit subjects are one short line.

## Review Focus

1. **A meal avoidance that hits a hand-added dish:** the dish stays, is shown as an open conflict on the card, and the turn is not rolled back by the guarantee check (Task 1 and Task 3 tests).
2. **A condition change that removes every dish:** the plan becomes empty with the removed dishes listed, never an error; the agent can refill or ask (Task 2 test `test_all_dishes_break`).
3. **A button pressed on an older card or when no card has a request:** nothing changes, and the agent replies normally with no tool forced (Task 5 test `test_button_without_request_card`).
4. **The diner card skipped on `change_diners`:** the diners and plan stay as they were (Task 4 test `test_skipped_card_changes_nothing`).
5. **A time-limit-only change keeps this meal's avoidances** (the `request_after` replace-the-list trap) (Task 2 test `test_time_limit_keeps_meal_avoid`).

---

### Task 1: The guarantee check judges only dishes entering the plan

**Files:**
- Modify: `backend/minemydinner/agent/main/turn.py` (`check_guarantees`, `_open_conflicts`)
- Test: `backend/tests/test_main_engine.py` (or the file holding the current guarantee tests)

**Interfaces:**
- Produces: `check_guarantees(session, values, before) -> list[dict]` keeps its signature. A problem is now counted only for recipe ids in the turn's final `current_plan` that were not in `before["current_plan"]` (no plan before: every dish counts). `not_in_library` is unchanged.

- [ ] **Step 1: Write the failing tests**
  - `test_kept_dish_breaking_a_new_rule_passes`: before = plan with dish A (hand-added, locked); the turn changes `constraints` so A breaks a meal avoidance; `check_guarantees` returns `[]`.
  - `test_added_dish_breaking_a_rule_fails`: before = plan with A; after = A + B where B breaks a diner rule with no override; returns one `unconfirmed_rule` problem naming B.
  - `test_added_dish_with_override_passes`: as above with B's `H2Override` in the plan; returns `[]`.
- [ ] **Step 2: Run them; the first fails** (`python -m pytest tests/test_main_engine.py -k guarantee -v`).
- [ ] **Step 3: Implement.** Replace the plan-wide subtraction of conflicts open in `before` with a filter on recipe ids new to the plan. Keep the existing guarantee tests passing (update any that asserted the old subtraction only if they now assert the same outcome through the new rule).
- [ ] **Step 4: Run the guarantee tests, then the whole suite.** Expected: pass.
- [ ] **Step 5: Report the commit:** `git add backend/minemydinner/agent/main/turn.py backend/tests/test_main_engine.py` / `git commit -m "fix: guarantee check judges dishes entering the plan"`

### Task 2: `condition_change`, the shared code of a change of conditions

**Files:**
- Create: `backend/minemydinner/agent/main/conditions.py`
- Test: `backend/tests/test_main_conditions.py`

**Interfaces:**
- Consumes (existing, read their docstrings): `live_plan` (agent/graph.py), `request_after` (agent/follow_up.py), `request_problem` (agent/request.py), `revision_spec` (agent/change_rules.py), the `clear_time_limit` / `no_longer_must_use` fix-ups and the meal-avoid category merge from `build_change` (agent/graph.py ~2025-2060), `stated_avoid_categories`, `with_meal_avoid`, `meal_constraints` (agent/plan_card.py), `load_planning_context`, `validate_plan`, `carried_overrides`, `breaking_from` (agent/frame.py), `must_unmet_names`, `locked_ids`, `open_conflict_ids`, `revised_card` (agent/edits.py), `next_actions` (agent/card_text.py), `_reply_card` (agent/graph.py; move it to a shared module if importing it from graph.py makes a cycle).
- Produces:
  - `ConditionChange(BaseModel)`: `request: dict`, `spec: dict`, `constraints: dict`, `defaults_used: list`, `card: dict | None` (None when nothing changed or the request is contradictory), `removed: list[RemovedDish]` (`recipe_id`, `title`, `reason` in `"diner_rule" | "meal_avoid"`, `rule` text with diner label), `kept_conflicts: list[RemovedDish]` (locked dishes kept that break a rule), `warnings: list[str]` (stock, cookware, time, as `unmet_for_user` words), `count_gaps: dict[str, int]` (category → missing count), `must_unmet: list[str]`, `problem: str | None` (`request_problem` text).
  - `condition_change(session, values: dict, *, reading: FollowUpReading | None = None, request: dict | None = None, people_set: dict | None = None, locale: str) -> ConditionChange`. Exactly one of `reading` / `request` is given: a reading is applied to `values["plan_request"]` with `request_after`; a request is used as is (buttons). `people_set` replaces `values["constraints"]` as the people base (diner changes); default the current constraints.
  - The new card is built with `revised_card` from the remaining dishes, then given the new `request` and `plan_kept` through `_reply_card`, and `next_actions` from the validation's reasons and unmet codes (as `present_change` does on a kept card, agent/graph.py ~2890). The card's `spec` and meal avoid fields are the new ones.
- Not done here: no state writes, no tool messages, no picker, no PlanningRun.

- [ ] **Step 1: Write the failing tests** (`tests/test_main_conditions.py`, fixtures from `tests/planningfakes.py` and the `env`/`veg`/`meat` helpers of `tests/test_main_engine.py`):
  - `test_meal_avoid_removes_unlocked_breaker`: plan [牛肉 dish, 青菜]; reading `meal_avoid=["牛肉"]`; outcome `removed` = the beef dish with reason `meal_avoid`; card dishes = [青菜]; `count_gaps` shows the missing meat dish; `constraints["meal_avoid"] == ["牛肉"]`.
  - `test_locked_breaker_is_kept_as_conflict`: the beef dish hand-added; it stays on the card, is in `kept_conflicts`, and the card lists its conflict.
  - `test_time_limit_keeps_meal_avoid`: plan with `meal_avoid=["虾"]`; reading only `conditions.time_limit_min=30` and `meal_avoid=["虾"]` passed by the caller; outcome keeps `meal_avoid == ["虾"]`, spec `time_limit_min == 30`; slow dishes appear in `warnings`, not in `removed`.
  - `test_mode_shopping_clears_stock_warnings`: fridge-only plan with a missing ingredient warning; reading `mode="shopping"`; the warning is gone and spec mode is `shopping`.
  - `test_contradictory_counts_change_nothing`: a reading whose counts contradict (as `request_problem` flags); `card is None`, `problem` set.
  - `test_all_dishes_break`: every dish breaks the new avoidance; card has no dishes, `removed` lists all, no exception.
  - `test_button_request_is_used_as_is`: `request=` given (shopping mode); the card's `request["mode"] == "shopping"` and `next_actions` no longer holds `switch_to_shopping`.
- [ ] **Step 2: Run them to see them fail** (`python -m pytest tests/test_main_conditions.py -v`).
- [ ] **Step 3: Implement `condition_change`.** Follow `build_change` steps (request, problem check, spec with the fix-ups, meal-avoid categories, constraints, validation, breakers, locks) without its frame/picker part. Removed dishes are the ids `breaking_from` marks with a `RULE_BREAKS` reason and that are not locked; unknown-allergen dishes that are not locked count as rule breakers too.
- [ ] **Step 4: Run the new tests, then the whole suite.**
- [ ] **Step 5: Report the commit:** `git add backend/minemydinner/agent/main/conditions.py backend/tests/test_main_conditions.py` / `git commit -m "feat: condition change helper for the main agent"`

### Task 3: The `change_conditions` tool, and requests and buttons on agent change cards

**Files:**
- Create: `backend/minemydinner/agent/main/tools_conditions.py`
- Create: `backend/minemydinner/agent/main/tools.py` (`ALL_TOOLS`, `MAIN_TOOLS_VERSION`, moved from tools_plan.py)
- Modify: `agent/main/engine.py` (tools from `ALL_TOOLS`), `agent/main/turn.py` and every importer of `MAIN_TOOLS_VERSION`, `agent/main/changes.py` (`apply_agent_change`'s card gets `request` and `next_actions`)
- Test: `backend/tests/test_main_conditions.py`, `backend/tests/test_main_changes.py`

**Interfaces:**
- Consumes: `condition_change`, `ConditionChange` (Task 2).
- Produces:
  - Tool `change_conditions` with args (pydantic `ConditionArgs`): `counts: ReadCounts` (absolute counts for the whole plan, only those the user changes), `mode`, `time_limit_min`, `clear_time_limit`, `must_use`, `prefer_use`, `no_longer_must_use`, `any_mix` (the `ReadConditions` fields), `avoid_add: list[str]`, `avoid_remove: list[str]`, `avoid_groups: list[ReadAvoidGroup]` (the words of `avoid_add` that mean a whole kind of food, with category). Code builds the `FollowUpReading(kind="change")` with `meal_avoid = current list + avoid_add - avoid_remove`.
  - Without a current plan with dishes, the tool returns `{"status": "no_plan"}` and changes nothing.
  - On success it writes `current_plan`, `plan_versions + [card]`, `turn_card`, `spec`, `constraints`, `request`, `plan_request`, `defaults_used`, and returns a tool message JSON: `{"status": "changed", "removed": [...], "kept_conflicts": [...], "count_gaps": {...}, "must_unmet": [...], "warnings": [...]}` with diner labels, never names. A contradiction returns `{"status": "unclear", "problem": ...}`; nothing changed returns `{"status": "unchanged"}`.
  - `ALL_TOOLS = READ_TOOLS + PLAN_TOOLS + CHANGE_TOOLS + CONDITION_TOOLS`; `MAIN_TOOLS_VERSION = tools_version(ALL_TOOLS, [])` in `agent/main/tools.py`.
  - A card made by `change_plan` / `confirm_conflicts` carries `request` (the state's `plan_request`) and `next_actions` computed from its validation, so buttons on it work in Task 5.

- [ ] **Step 1: Write the failing tests:**
  - `test_change_conditions_tool_removes_breaker` (scripted model: `change_conditions(avoid_add=["牛肉"])` then a reply): state has the new card as `turn_card`, the plan has one version more, the tool result lists the removed dish with reason `meal_avoid` and no names.
  - `test_change_conditions_then_change_plan_refills`: the scripted model then calls `change_plan(add=[<a meat dish id>])`; the final plan has two dishes and the turn passes the guarantee check.
  - `test_avoid_remove_takes_back_an_avoidance`: plan with `meal_avoid=["虾"]`; `avoid_remove=["虾"]`; new constraints have no meal avoidance.
  - `test_change_conditions_without_plan`: no plan; result `no_plan`; state unchanged.
  - `test_change_plan_card_has_request_and_actions` (in test_main_changes.py): after a change that leaves a stock warning in fridge-only mode, the card has `request` and `next_actions` contains `switch_to_shopping`.
- [ ] **Step 2: Run them to see them fail.**
- [ ] **Step 3: Implement** the tool, the tools module and the card change. Register the tool in `ALL_TOOLS`; `change_conditions` is not a solo tool.
- [ ] **Step 4: Run the new tests, then the whole suite.**
- [ ] **Step 5: Report the commit:** `git add backend/minemydinner/agent/main backend/tests/test_main_conditions.py backend/tests/test_main_changes.py` / `git commit -m "feat: change_conditions tool"`

### Task 4: The `change_diners` tool

**Files:**
- Modify: `backend/minemydinner/agent/graph.py` (new `build_diner_card_flow(deps)`: START → `select_diners` → END, from `workflow_nodes`, compiled with no checkpointer like `build_plan_flow`)
- Modify: `agent/main/state.py` (`MainDeps.diner_flow`), `agent/main/engine.py` (`main_context`), `agent/main/turn.py` (`SOLO_TOOLS` gains `change_diners`)
- Create: `backend/minemydinner/agent/main/tools_diners.py`
- Test: `backend/tests/test_main_diners.py`

**Interfaces:**
- Consumes: `condition_change` (Task 2); `select_diners` and its `DinerAnswer` resume (agent/diners.py); `people_constraints`, `moved_counts`, `must_change`, `remakes`, `message_sets_counts` (agent/diner_change.py); `carry_unstated` (agent/change_rules.py); the people fields of make_plan's `request` (`ParsedRequest`: `headcount`, `others_mentioned`, `guests`, `friends`, `self_rules` and the rest; reuse make_plan's argument model so the two tools take the same people facts).
- Produces:
  - Tool `change_diners(people: <make_plan's request model, people fields used>)`. It runs `build_diner_card_flow` nested (input: persistent keys, conversation messages, locale, `request = carry_unstated(people, plan_request)`, `parsed_headcount`, and `reading = {"kind": "people"}` so the card takes the people shape). Its interrupt pauses the agent like make_plan's; `change_diners` is a solo tool.
  - After the card: a skipped card returns `{"status": "skipped"}` and changes nothing. Otherwise `people_set = people_constraints(settled, constraints)`, the new headcount, the moved counts unless the people facts state counts, then `condition_change(values, request=..., people_set=...)`.
  - It always writes what `change_conditions` writes plus `settled_diners`: the unlocked rule breakers are removed whatever their number, so no dish that breaks the new people's rules stays on the plan. It returns `{"status": "changed", ..., "headcount": {"before": a, "after": b}, "remake_advised": bool}`.
  - `remake_advised` is true when `remakes(...)` holds (more than half the plan had to change). The agent decides: `make_plan` for a new meal, `change_plan` to refill, or a question to the user.
- Records: no planner PlanningRun (as `change_plan`).

- [ ] **Step 1: Write the failing tests** (scripted models, `resume` helper):
  - `test_friend_with_rule_removes_breaker`: plan with a shrimp dish; `change_diners` with a friend who is allergic to shrimp; the diner card interrupt appears with that friend; resume with the friend ticked and the rule confirmed; the shrimp dish is removed (reason `diner_rule`), `settled_diners` has the friend, the result names the friend as "Diner N".
  - `test_headcount_rise_reports_count_gap`: 2 → 4 people with no counts stated; the result's `count_gaps` shows the moved counts; no dish removed.
  - `test_skipped_card_changes_nothing`: resume with a skip; state's plan and `settled_diners` unchanged; result `skipped`.
  - `test_remake_advised_when_most_dishes_break`: three of four unlocked dishes break the new person's rule; the three are removed, the result has `remake_advised: true`, and the plan left has the one fitting dish.
- [ ] **Step 2: Run them to see them fail.**
- [ ] **Step 3: Implement** the flow builder, the tool, the deps wiring and the solo entry.
- [ ] **Step 4: Run the new tests, `tests/test_plan_flow.py`, then the whole suite.**
- [ ] **Step 5: Report the commit:** `git add backend/minemydinner/agent backend/tests/test_main_diners.py` / `git commit -m "feat: change_diners tool"`

### Task 5: Buttons and "plan again" run in code

**Files:**
- Modify: `backend/minemydinner/agent/graph.py` (extract the button branch of `route_intent` into `button_request(state: dict, card: dict, action: str) -> tuple[bool, dict]`, returning `(revises, request)`; `route_intent` calls it)
- Create: `backend/minemydinner/agent/main/tools_button.py` (tool `apply_button`)
- Modify: `agent/main/turn.py` (new `ButtonMiddleware`), `agent/main/engine.py` (middleware order: after `ContextMiddleware`, before `CallLayerMiddleware`), `agent/main/tools.py`
- Test: `backend/tests/test_main_buttons.py`, `backend/tests/test_chat_api_engine.py`

**Interfaces:**
- Consumes: `action_of`, `ACTION_MESSAGES`, `REPLAN_MESSAGE`, `_button_card` and `_reuses_parse` logic (agent/graph.py, agent/actions.py); `condition_change` (Task 2); make_plan's internals (call the same function make_plan's tool body uses, extracting it if it is inline).
- Produces:
  - `ButtonMiddleware.wrap_model_call`: when the turn's last human message is a fixed action text or the replan text, and no tool result exists yet in this turn, it returns an `AIMessage` with one tool call `apply_button` (id `button-<turn_run_id>`, no args) **without calling the model**. Otherwise it passes through.
  - Tool `apply_button()` (solo tool, since it may run the plan flow):
    - replan text: runs make_plan's path with the state's `request` (as `_reuses_parse`).
    - action text with a button card (`_button_card` semantics): `(revises, request) = button_request(state, card, action)`; revises → `condition_change(values, request=request)` with the writes of `change_conditions`; otherwise make_plan's path with that request.
    - no card with a request: returns `{"status": "no_card"}` and changes nothing.
    - The result has the same shape as `change_conditions` or `make_plan`, plus `"button": action`.
  - The workflow's `route_intent` behaves exactly as before.

- [ ] **Step 1: Write the failing tests:**
  - `test_shopping_button_replans_in_code` (test_main_buttons.py): a failed fridge-only make_plan card with `switch_to_shopping`; the turn's message is `ACTION_MESSAGES["switch_to_shopping"]` (locale zh); the first model is never called before `apply_button` runs (scripted model receives exactly one call, after the tool, for the reply); the new plan's request has mode `shopping`.
  - `test_button_on_kept_change_card_revises`: a card from `change_conditions` that offers `relax_split`; the button revises the current plan through `condition_change` (no make_plan run), and the plan keeps its unlocked dishes that still fit.
  - `test_replan_reuses_request`: after a plan, the replan text runs make_plan with the same request (planner called once, no new parse).
  - `test_button_without_request_card`: no card with a request; `apply_button` returns `no_card`, the model then replies, nothing else changes.
  - `test_workflow_button_unchanged`: existing workflow button tests pass untouched (run `tests/test_agent_graph.py -k button`).
  - API (`test_chat_api_engine.py`): `test_agent_thread_button_message`: post the action text to an agent thread; the SSE stream has a `plan` event with the changed request and a `message` event.
- [ ] **Step 2: Run them to see them fail.**
- [ ] **Step 3: Implement** the extraction, the middleware and the tool. Register `apply_button` in `ALL_TOOLS` and `SOLO_TOOLS`.
- [ ] **Step 4: Run the new tests, the workflow button tests, then the whole suite.**
- [ ] **Step 5: Report the commit:** `git add backend/minemydinner/agent backend/tests/test_main_buttons.py backend/tests/test_chat_api_engine.py` / `git commit -m "feat: buttons run in code on agent threads"`

### Task 6: `main_v2` and docs

**Files:**
- Create: `backend/minemydinner/agent/prompts/main_v2.md`
- Modify: `agent/request.py` (`MAIN_PROMPT_VERSION = "main_v2"`); `docs/prompt-versions.md`; `docs/planner-chat-flow.md` (section "The main agent engine"); `docs/planner-what-each-model-sees.md` (section "Main agent"); `docs/local-development.md` if a command changed; `docs/phase-1-carryover.md`
- Test: `backend/tests/test_main_engine.py`

**Interfaces:**
- `main_v2` = `main_v1` plus, in its task sections:
  - when to call `change_conditions` (counts, mode, time, must/prefer use, this meal's avoidances, with `avoid_add` / `avoid_remove`) and `change_diners` (someone joins or leaves, a person's rule for this meal);
  - after either: removed dishes and count gaps are refilled with `change_plan` from `search_recipes`, or the user is asked; the reply says what was removed and why, naming the real cause;
  - `remake_advised: true` → choose between `make_plan` (a new meal for the new people), refilling with `change_plan`, or asking the user; say which and why;
  - a turn started by a button already ran `apply_button`; reply from its result;
  - examples in Chinese, as in `main_v1`.
- `main_v1.md` is not touched.

- [ ] **Step 1: Write the failing test** `test_main_prompt_names_every_tool`: every tool name in `ALL_TOOLS` except `apply_button` appears in the prompt `MAIN_PROMPT_VERSION` loads, and the version is `main_v2`.
- [ ] **Step 2: Run it to see it fail.**
- [ ] **Step 3: Write the prompt and the docs.** Carryover: mark the item "check_guarantees subtracts open keys plan-wide" closed by Task 1; add the spec deviation of `change_diners` (no picker remake) as a `Note`; add any review findings deferred in Tasks 1-5 as a new section "Deferred from the main agent plan 2a", and recompute the count table from the status tags.
- [ ] **Step 4: Run the test, then the whole suite.**
- [ ] **Step 5: Report the commit:** `git add backend/minemydinner/agent backend/tests/test_main_engine.py docs` / `git commit -m "feat: main_v2 prompt for condition and diner changes"`

### Task 7: Comparison round 1 (paid; the user approves first)

Run by the controller in the main session, not by a subagent.

- [ ] **Step 1: Estimate the cost** from round 0's per-set costs for `diner_changes`, `revise` and `counts`, and give the user the total for `--engine both --with-embeddings`. Wait for approval.
- [ ] **Step 2: Run** those sets with `--engine both --with-embeddings`, on the test database, on a clean tree.
- [ ] **Step 3: Record** round 1 in `docs/chat-agent-evaluation-history.md`: what changed, runs, results per set and engine, must violations, cost, and the agent misses by category, comparing with round 0. Freeze `main_v2`: add its LF sha256 to `test_used_main_prompts_are_frozen`. Give the user the commit (`git add backend/eval_data/planning/runs/ docs/chat-agent-evaluation-history.md backend/tests/test_main_engine.py`, checked with `git add -n` first).
- [ ] **Step 4: Show the user** the transcripts of the change turns and the misses. Change turns on the agent engine are still not scored as revisions (plan 4); judge them from the transcripts.
