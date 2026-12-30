# Agent change-turn scoring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The planning evaluation scores the main agent's change turns. The judged turn's kind, route and questions come from the tools the agent called. Two tool checks and agent-only expectations are added, and a re-judge command reads saved runs. A paid `main_v4` baseline round is then recorded.

**Architecture:**
- Task 1 is a pure module, `evaluation/agent_turn.py`. It reads the judged turn's tool calls and results from the thread's messages, and decides kind, route, question, counts and tool checks.
- Task 2 adds the new scenario keys and the agent form of a scenario.
- Task 3 moves the end of `run_scenario` into one pure judging function, whose inputs can be saved as JSON. No behaviour changes.
- Task 4 wires Task 1 into `run_scenario` on the agent engine.
- Task 5 is the re-judge command.
- Task 6 edits the development scenario files.
- Task 7 covers the docs.
- Task 8 is the paid baseline round. Only the controller runs it.

**Tech Stack:** Python 3.13, LangGraph 1.2 / langchain 1.4 messages (`AIMessage.tool_calls`, `ToolMessage.tool_call_id`), pytest, PyYAML.

**Spec:** `docs/superpowers/specs/2026-12-30-phase-1-agent-change-scoring-design.md` (approved by the user 2026-12-30). Its "My calls" and "Decided by the user" sections are part of it.

**Code map** (branch start `64edfab` + the design commits):
- **Runner:** `run_scenario` is at `backend/minemydinner/evaluation/planning.py:1975`.
  - The agent's turn records are left out at `:2161`.
  - The turn kind is set at `:2196-2205` and the route at `:2206`.
  - `shared` is built at `:2219`, the facts at `:2267-2281`, and the failures at `:2285-2321`.
  - `RunOutcome` is at `:200`, `Scenario` at `:323`, `load_scenarios` at `:1179`, `summarize` at `:476`, `_entry` at `:2870` and `write_run` at `:3253`.
- **Judging:** in `backend/minemydinner/evaluation/revise_eval.py`:
  - `TurnFacts` at `:347`, `route_of` at `:460`, `follow_up_failures` at `:502`, `_3b1b_failures` at `:547` and `must_failures` at `:1112`;
  - `NOT_IN_ANY_OF` at `:76` and `FOLLOW_UP_KEYS` at `:62`.
- **Agent:** in `backend/minemydinner/agent/`:
  - The recorder writes a `model_call` event with `response.tool_calls` at `middleware.py:138`.
  - A tool that returns a `Command` (every plan and change tool) is **not** recorded as a tool event (`middleware.py:160-162`). Its result is only in the thread's messages and in the next model call's `messages`.
  - `ButtonMiddleware` (`main/turn.py:420`) injects the `apply_button` call without recording a model call.
  - `TurnStartMiddleware` sets `turn_start` at `main/turn.py:261`. It is the index of the turn's first message after the user's.
  - `count_view` (`main/counts.py:406`) gives every plan and change result `target`, `target_from_defaults`, `present`, `count_gaps` and `count_surplus`.
  - `make_plan` returns `{"status": "needs_answers", ...}` when the user must answer first (`main/tools_plan.py:164`).
  - The tool name constants: `MAKE_PLAN` and `SAVE_PLAN` in `main/tools_plan.py`; `CHANGE_PLAN` and `CONFIRM_CONFLICTS` in `main/tools_change.py`; `CHANGE_CONDITIONS` in `main/tools_conditions.py`; `CHANGE_COUNTS` in `main/tools_counts.py`; `CHANGE_DINERS` in `main/tools_diners.py`; `APPLY_BUTTON` in `main/tools_button.py`; `SEARCH_RECIPES` in `main/tools_read.py`; `ALL_TOOLS` in `main/tools.py`.
- **Test helpers:**
  - `StubGraph`, `_stub_drive`, `_first_turn` and `_change_turn` in `backend/tests/test_planning_eval.py:3443-3530`. They show how to drive `run_scenario` without models.
  - `env`, `say` and `turn_run` in `backend/tests/test_main_engine.py:87-140` drive the main graph with a `ScriptedChatModel` (`tests/agentfakes.py`).

## Global Constraints

- **The workflow's judging does not move.** For every workflow scenario, turn, route, `failures`, `must_failures` and every `summary.json` value stay as they are. New summary keys are written only when at least one outcome ran on the agent engine.
- **The agent itself does not change.** No prompt file, tool, schema, middleware or recorder change. The records already hold what is needed (spec "Records").
- **Values from the spec and the user's decisions:**
  - Turn kind and route on the agent engine:
    - `make_plan` called → `("plan", "plan")`;
    - else any of `change_plan`, `confirm_conflicts`, `change_conditions`, `change_counts`, `change_diners`, `apply_button` → `("revision", "revise")`;
    - else `("none", "other")`.
  - "Called" means attempted, whatever the result. That includes calls the model sent with arguments that could not be read (`invalid_tool_calls`).
  - A question on the agent engine is one of these:
    - a pausing card (as today);
    - a `make_plan` result whose status is `needs_answers` (Ruling P1 below);
    - a turn that called none of the plan or change tools above and whose reply contains `？` or `?`. This one is a question "by text".
  - Tool checks:
    - `expect_tools_not_called: [names]` fails when the judged turn called a listed tool.
    - A `search_recipes` call after a `make_plan` result with status `no_plan` fails on every agent turn.
  - `agent_expect` is a map of `expect_*` keys that replace the scenario's own keys on the agent engine only. It needs a non-empty `agent_why`.
- **Frozen prompts are never edited.** That includes `main_v1`–`main_v4` and `planner_v1`–`planner_v7`.
- **No test is loosened or deleted.**
- **Python:**
  - Use the interpreter from `.vscode/settings.json`: read the path there each time. Today it is `C:/Users/sunyu/.conda/envs/python31318/python.exe`, written `$py` below.
  - Run pytest from `backend/`, **one pytest process at a time (never two)**, on the test database only.
  - No new packages, no migration.
- **Secrets and private files:**
  - Never read, print or edit `.env`; never print database URLs.
  - Subagents do not open `docs/private/`, files whose names contain `heldout`, or `backend/eval_data` content other than the development and regression scenario files and `runs/`. Do not grep or glob across `backend/eval_data/planning/` with a pattern that matches held-out files; name the files.
  - Subagents run no paid evaluation (`--live` or any real model call).
- **Repo and process:**
  - Write repo files in English. Chinese is allowed only in test inputs, scenario sentences and expected texts.
  - The user runs every repo-changing git command, and commit subjects are one line. Each commit step below gives the commands to hand over.
  - After each task, deferred review findings go to a new section of `docs/phase-1-carryover.md`, "Deferred from the agent change-scoring plan" (Task 1 creates it). Each finding gets a status tag.

**Rulings made while planning** (spec gaps, for the user to check at plan review):
- **P1.** On the agent engine, the plan flow's own question is not a card: `make_plan` returns `needs_answers` and tells the agent to ask in its reply. That turn called `make_plan`, so the question-mark rule alone would never count it. It counts as a question. It is the same code-decided question the workflow shows as a card.
- **P2.** The judged turn is read from the thread's messages from `turn_start` on, not from the turn record's events. The record has no result for any tool that returns a `Command`, and the injected `apply_button` call has no `model_call` event. Messages hold every attempted call and every result. Task 4's record test pins what the record itself keeps, as the spec asks.
- **P3.** These checks are skipped on agent change turns because nothing the agent records corresponds to them. Each is listed in the docs:
  - the frame's bound counts (`_count_range_failures`);
  - "not in the library" said for a library dish (`said_not_in_library`, which reads the workflow's change record);
  - `wish_unmet_recorded`;
  - the frame and reading parts of `allowed_changes`.
- **P4.** The stated-counts check on an agent change turn reads the last plan or change result. It runs only when `target_from_defaults` is false. It fails on any non-zero `count_gaps` or `count_surplus`, which matches the workflow's "equal to the stated count".
- **P5.** `expect_tools_not_called: [change_counts]` is added to the follow-ups of files whose role is `development`. Regression and held-out files are not edited.
- **P6.** On the diner_changes people turns, the approved difference is "the target is kept and the agent asks". Their `agent_expect` keeps the target counts and no count move. It cannot require the question: the turn called `change_diners`, so the user's question rule does not count a text question there.
- **P7.** The re-judge command needs the judging inputs saved. They go into `results.jsonl` (git-ignored, written by the evaluation), not into the database. Runs made before this branch cannot be re-judged, and the command says so.

## Review Focus

1. **A turn left at an unanswered card.** The call has no `ToolMessage`. It still counts as called, with `result=None`, and nothing crashes. (Task 1 test `test_a_call_without_a_result_still_counts`.)
2. **A tool result that is not a JSON object**, such as an error string or a JSON list. It gives `result=None` and still counts as called. (Task 1 test `test_a_result_that_is_not_an_object_is_none`.)
3. **A scenario that failed with an exception mid-turn** (`note` "failed: ..."). The judged agent turn is read from whatever messages exist, and the outcome is written. (Task 4 test `test_a_failed_agent_turn_is_still_judged`.)
4. **A `results.jsonl` from before this branch** (no `judge_inputs`), or a scenario name missing from the scenario file. Re-judge lists these as not re-judged and exits 0. (Task 5 test `test_old_entries_are_listed_not_rejudged`.)
5. **The question-mark rule reads only the judged turn's last reply.** A question mark in an earlier reply of the thread, or in the user's message, does not count. (Task 4 test `test_only_the_judged_reply_counts_for_a_text_question`.)

---

### Task 1: The agent turn reader

**Files:**
- Create: `backend/minemydinner/evaluation/agent_turn.py`
- Create: `backend/tests/test_agent_turn_eval.py`
- Modify: `docs/phase-1-carryover.md` (new empty section "Deferred from the agent change-scoring plan")

**Interfaces:**
- Produces (all pure):
  - `@dataclass(frozen=True) class ToolUse: name: str; result: dict | None`. `result` is the tool message's JSON object, or None when there is no message or the message is not a JSON object.
  - `@dataclass(frozen=True) class AgentTurn: uses: tuple[ToolUse, ...]`, with `def called(self) -> tuple[str, ...]` giving the names in call order.
  - `PLAN_TOOLS: frozenset[str] = {MAKE_PLAN}` and `CHANGE_TOOLS: frozenset[str] = {CHANGE_PLAN, CONFIRM_CONFLICTS, CHANGE_CONDITIONS, CHANGE_COUNTS, CHANGE_DINERS, APPLY_BUTTON}`, built from the agent's constants.
  - `read_agent_turn(messages: Sequence[BaseMessage], start: int) -> AgentTurn`. It reads every `AIMessage` from `start` on, in order: each `tool_calls` entry, then each `invalid_tool_calls` entry. Results are paired by `tool_call_id`.
  - `agent_turn_kind(turn: AgentTurn) -> tuple[str, str]`.
  - `agent_question(turn: AgentTurn, reply: str) -> str | None`. It returns `"needs_answers"` when a `make_plan` result has that status. It returns `"text"` when no `PLAN_TOOLS | CHANGE_TOOLS` call was made and the reply contains `？` or `?`. Otherwise it returns None.
  - `agent_count_failures(turn: AgentTurn) -> list[str] | None`. It reads the last `PLAN_TOOLS | CHANGE_TOOLS` use whose result holds `count_gaps`. It returns None when there is no such use (skipped), and `[]` when `target_from_defaults` is true. Otherwise it returns `[f"stated counts not met (gaps, surplus): {gaps}, {surplus}"]` when either has a non-zero value, else `[]`.
  - `agent_tool_failures(turn: AgentTurn, not_called: Sequence[str]) -> list[str]` can give two lines:
    - `f"tools called that the scenario rules out: {names}"`, with the names in call order, each once;
    - `"search_recipes called after make_plan reported no_plan"`.
  - `turn_to_json(turn: AgentTurn) -> list[dict]` and `turn_from_json(items: list[dict]) -> AgentTurn`.

- [ ] **Step 1: Write the failing tests** in `tests/test_agent_turn_eval.py`. Build messages by hand: `HumanMessage`, `AIMessage(content, tool_calls=[{"name", "args", "id", "type": "tool_call"}])`, and `ToolMessage(json.dumps(payload), tool_call_id=...)`.
  - `test_calls_and_results_are_paired_by_id`: two calls in one message, with the results in reverse order. `uses` has both, in call order, each with its own result.
  - `test_messages_before_start_are_ignored`: a `change_plan` call before `start` does not appear.
  - `test_a_call_without_a_result_still_counts`: `called() == ("change_diners",)` and `uses[0].result is None`.
  - `test_a_result_that_is_not_an_object_is_none`: the results `"tool failed"` and `"[1, 2]"` both give `result is None`.
  - `test_invalid_tool_calls_count_as_called`: an `AIMessage` with `invalid_tool_calls=[{"name": "change_counts", "args": "{bad", "id": "x", "error": "..."}]` gives `"change_counts" in called()`.
  - `test_kind_and_route`:
    - `make_plan` with `change_plan` → `("plan", "plan")`;
    - `apply_button` alone → `("revision", "revise")`;
    - `search_recipes` alone → `("none", "other")`;
    - no calls → `("none", "other")`.
  - `test_questions`:
    - a needs_answers `make_plan` → `"needs_answers"`;
    - no calls and the reply `"来几位朋友？"` → `"text"`;
    - the same reply on a turn that called `change_plan` → None;
    - a `save_rating` call and the reply `"Anything else?"` → `"text"`, because memory tools are not plan or change tools;
    - no calls and the reply `"好的。"` → None.
  - `test_counts_stated_and_default`:
    - a `change_plan` result `{"target": {"dishes": 2}, "target_from_defaults": False, "present": {"dishes": 3}, "count_gaps": {}, "count_surplus": {"dishes": 1}}` gives a single line containing `"stated counts not met"`;
    - the same with `target_from_defaults: True` → `[]`;
    - no plan or change result → None;
    - two results: only the last is read.
  - `test_tool_checks`:
    - `change_counts` called with `not_called=["change_counts"]` → one line naming it;
    - `make_plan` `no_plan` then `search_recipes` → the search line;
    - `search_recipes` before a `no_plan` `make_plan` → no line.
  - `test_json_round_trip`: `turn_from_json(turn_to_json(t)) == t`.
- [ ] **Step 2: Run** `$py -m pytest tests/test_agent_turn_eval.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** the module. Its docstring says it reads the main agent's judged turn for the planning evaluation, and that it reads messages, not the turn record (Ruling P2).
- [ ] **Step 4: Run** the same file. Expected: PASS.
- [ ] **Step 5: Commit** (the user runs it)

```bash
git add backend/minemydinner/evaluation/agent_turn.py backend/tests/test_agent_turn_eval.py docs/phase-1-carryover.md
git commit -m "feat: read the agent's judged turn"
```

### Task 2: Scenario keys for the agent engine

**Files:**
- Modify: `backend/minemydinner/evaluation/planning.py` (`Scenario`, `load_scenarios` and its checks)
- Modify: `backend/minemydinner/evaluation/revise_eval.py` (`NOT_IN_ANY_OF`)
- Test: `backend/tests/test_planning_eval.py`

**Interfaces:**
- Produces:
  - The new `Scenario` fields: `expect_tools_not_called: list[str] = field(default_factory=list)`, `agent_expect: dict[str, Any] = field(default_factory=dict)` and `agent_why: str | None = None`.
  - `for_engine(scenario: Scenario, engine: str) -> Scenario`: on `"agent"` it returns `replace(scenario, **scenario.agent_expect)`, else the scenario itself. Pure.
  - `expect_tools_not_called` and `agent_expect` join `NOT_IN_ANY_OF`.

- [ ] **Step 1: Write the failing tests:**
  - `test_for_engine_replaces_keys_on_the_agent_only`: with `agent_expect={"expect_counts": {"dishes": 2}}` and `agent_why="..."`, `for_engine(s, "agent").expect_counts == {"dishes": 2}` and `for_engine(s, "workflow") is s`.
  - `test_the_loader_refuses_bad_agent_keys`: each of these raises `ValueError` naming the scenario:
    - `agent_expect` without `agent_why`;
    - `agent_why` without `agent_expect`;
    - `agent_expect: {follow_up: x}` (not an `expect_*` key);
    - `agent_expect: {expect_agent_expect: 1}` (not a field);
    - `expect_tools_not_called: [no_such_tool]`.
  - `test_the_agent_form_is_checked_like_the_scenario`: an `agent_expect` whose value the existing checks refuse fails to load, for example `expect_removed` naming a title missing from the library when `library_titles` is given.
- [ ] **Step 2: Run** `$py -m pytest tests/test_planning_eval.py -q -k "for_engine or agent_keys or agent_form"`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - The loader checks the new keys after it builds each scenario, raising the `ValueError` the loader already uses.
  - The tool names come from `ALL_TOOLS`.
  - It then runs its existing per-scenario checks on `for_engine(scenario, "agent")` as well.
  - Describe the three keys in the scenario key comments at the top of `scenarios_revise.yaml`, where the other keys are documented.
- [ ] **Step 4: Run** the full `$py -m pytest tests/test_planning_eval.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** (the user runs it)

```bash
git add backend/minemydinner/evaluation/planning.py backend/minemydinner/evaluation/revise_eval.py backend/tests/test_planning_eval.py backend/eval_data/planning/scenarios_revise.yaml
git commit -m "feat: agent-only scenario keys"
```

### Task 3: One judging function with saved inputs

**Files:**
- Modify: `backend/minemydinner/evaluation/planning.py` (the tail of `run_scenario`, plus new types)
- Test: `backend/tests/test_planning_eval.py`

**Interfaces:**
- Consumes: `AgentTurn`, `turn_to_json` and `turn_from_json` (Task 1), and `for_engine` (Task 2).
- Produces, in `planning.py`:
  - `@dataclass(frozen=True) class JudgeInputs` with these fields: `facts: TurnFacts`, `plan: dict | None`, `passed: bool`, `first_passed: bool`, `model_calls: int`, `reply: str`, `first_plan: dict | None`, `check_plan_flag: bool`, `diner_checks: tuple[str, ...]`, `run_request: dict`, `run_events: tuple[dict, ...]`, `engine: str`, `agent_turn: AgentTurn | None = None`, `setup_note: str | None = None`.
  - `@dataclass(frozen=True) class Judgement: failures: list[str]; must: list[str]; skipped: list[str]`.
  - `judge_turn(scenario: Scenario, inputs: JudgeInputs, library_titles: Sequence[str] = (), ingredient_names: Sequence[str] = ()) -> Judgement`. It is pure.
    - It works on `for_engine(scenario, inputs.engine)`.
    - The order of `failures`: `expectation_failures`, `diner_checks`, `favourites_failures`, `must_failures`, then `f"follow-up not sent: {setup_note}"` when a setup note is set.
    - Task 4 adds the agent parts to it.
  - `judge_inputs_to_json(inputs: JudgeInputs) -> dict` and `judge_inputs_from_json(data: dict) -> JudgeInputs`. They restore `TurnFacts` exactly: the int keys of `before`, `after`, `breaking` and `types_before`; `locked_before` as a frozenset; the tuple fields as tuples.
  - `RunOutcome.judge_inputs: dict = field(default_factory=dict)`, for `results.jsonl` only. `summary.json` never reads it.

- [ ] **Step 1: Write the characterization test first, on the current code.** `test_workflow_judging_is_unchanged` runs three stubbed workflow scenarios through `run_scenario`:
  - the change turn of `test_the_runner_judges_both_layers_from_the_records`;
  - a follow-up that ends as "other" (no run);
  - a follow-up whose setup fails.

  For each, assert the exact `turn`, `route_intent`, `failures` and `must_failures`. Run it on the unchanged code, paste the observed values into the asserts, and run it again. Expected: PASS before any change.
- [ ] **Step 2: Write the failing tests:**
  - `test_judge_inputs_round_trip`: a `TurnFacts` with every field set to a non-default value (int-keyed dicts, a frozenset, tuples) survives `judge_inputs_from_json(json.loads(json.dumps(judge_inputs_to_json(x))))` equal to `x`.
  - `test_run_scenario_saves_its_judge_inputs`: the stubbed change turn's `outcome.judge_inputs`, read back with `judge_inputs_from_json` and passed to `judge_turn`, gives `outcome.failures`.
- [ ] **Step 3: Run** them. Expected: the characterization test PASSES and the two new tests FAIL.
- [ ] **Step 4: Implement.** `run_scenario` builds `JudgeInputs` where it now calls `expectation_failures`. It takes `failures` and `must` from `judge_turn` and saves `judge_inputs_to_json(...)` on the outcome. Nothing else in the outcome changes.
- [ ] **Step 5: Run** the full suite `$py -m pytest -q`. Expected: PASS, with the characterization test unchanged.
- [ ] **Step 6: Commit** (the user runs it)

```bash
git add backend/minemydinner/evaluation/planning.py backend/tests/test_planning_eval.py
git commit -m "refactor: one judging function with saved inputs"
```

### Task 4: Judge agent turns from the tools called

**Files:**
- Modify: `backend/minemydinner/evaluation/planning.py` (`run_scenario`, `judge_turn`, `RunOutcome`, `summarize`, `METRICS_BASIS`)
- Test: `backend/tests/test_planning_eval.py`, `backend/tests/test_main_engine.py`

**Interfaces:**
- Consumes Tasks 1–3.
- Produces:
  - New `RunOutcome` fields: `agent_tools: list[str]` (the judged turn's `called()`; empty on the workflow), `question_by_text: bool = False` and `skipped_checks: list[str]`.
  - Two new summary keys, written only when an outcome ran on the agent engine: `text_questions` (how many outcomes had `question_by_text`) and `skipped_checks` (`{name: count}`).

- [ ] **Step 1: Write the failing tests.**

  Use a stubbed agent runner:
  - a `StubGraph` with a `context` holding an `InMemoryStore`, for `reset_scenario_memory`;
  - its `_drive` stub writes the state's `messages`, `turn_start`, `current_plan`, `plan_versions` and `reply_plans`, and a turn record (`recorder.start(..., prompt_version=MAIN_PROMPT_VERSION, ...)` and then `recorder.finish`);
  - `engine="agent"`.

  The tests:
  - `test_an_agent_change_turn_is_a_revision`: the follow-up calls `change_plan` and removes 红烧茄子, the turn record passes, and the scenario has `expect_route: revise` and `expect_removed: [红烧茄子]`. Expect `turn == "revision"`, `route_intent == "revise"`, `as_expected` and `agent_tools == ["change_plan"]`.
  - `test_an_agent_change_turn_takes_passed_from_its_record`: the same turn with a turn record that failed. Expect `"plan passed=False, expected True"` in the failures.
  - `test_an_agent_answer_is_route_other`: no tool is called and the reply is `"好的。"`. Expect `turn == "none"` and `route_intent == "other"`, and the plan flag is not judged.
  - `test_an_agent_text_question_counts`: no tool, the reply `"来几位朋友？"`, and `expect_question: true`. Expect `as_expected` and `question_by_text`. The same turn with `expect_no_question: true` fails with `"a question was asked"`.
  - `test_only_the_judged_reply_counts_for_a_text_question`: the first turn's reply has a `？` and the follow-up's reply has none. Expect `question_by_text` false.
  - `test_needs_answers_is_a_question`: a first message whose `make_plan` returns `needs_answers`, with `expect_question: true`. Expect `as_expected` and `question_by_text` false.
  - `test_tools_not_called_and_search_after_no_plan`: `change_counts` with `expect_tools_not_called: [change_counts]` fails with the line from Task 1. A `no_plan` then `search_recipes` turn fails with the search line.
  - `test_stated_counts_on_an_agent_change`: a `change_plan` result with stated-target gaps gives a `"must: stated counts not met"` line. A turn with no plan or change result has `"stated counts"` in `skipped_checks`.
  - `test_request_kept_reads_the_thread_request`: state `request` `{"query": "海鲜"}` with `expect_request_kept: [query]` passes. With no `request` in the state, the key is in `skipped_checks` and is not a failure.
  - `test_agent_expect_is_used_on_the_agent_only`: an `agent_expect` that flips `expect_unchanged` passes on the agent stub and is ignored by the workflow characterization scenario.
  - `test_a_button_turn_on_the_agent_reads_apply_button`: the injected `apply_button` call (id prefix `BUTTON_CALL_PREFIX`) gives `turn == "revision"` and does not fail `"request was not built in code"`.
  - `test_a_failed_agent_turn_is_still_judged`: `_drive` returns `"failed: AllModelsFailed"` after the `change_plan` call, with no reply. The outcome is written, `agent_tools == ["change_plan"]`, and there is no exception.
  - `test_the_summary_counts_text_questions_on_the_agent_only`: an agent outcome with `question_by_text` gives `text_questions == 1`, and a workflow-only summary has neither new key.
  - In `tests/test_main_engine.py`, `test_a_change_turn_record_holds_the_tool_trace` (spec "Records") uses the scripted model: a plan turn, then a `change_plan` turn. The newest turn record has these:
    - a `model_call` event (step `"main"`) whose `response.tool_calls` names `change_plan`;
    - a later `model_call` whose `messages` hold the `change_plan` tool message with its `status`;
    - a `final_plan` with the changed recipes.
- [ ] **Step 2: Run** `$py -m pytest tests/test_planning_eval.py tests/test_main_engine.py -q -k "agent or text_question or needs_answers or tool_trace or tools_not_called"`. Expected: FAIL.
- [ ] **Step 3: Implement** in `run_scenario`, on the agent engine only:
  - Read the turn as `read_agent_turn(state["messages"], state.get("turn_start", 0))`.
  - Set kind and route from `agent_turn_kind`.
    - On `"plan"`, the turn is judged on the planner run, as today.
    - On `"revision"`, `run` stays None. `passed` and `first_passed` come from the newest turn record with `id > run_mark` (prompt version `MAIN_PROMPT_VERSION`), and the plan flag is judged.
    - On `"none"`, the plan flag is not judged.
  - The route replaces `route_of` on the agent engine.
  - For questions, read `agent_question(turn, reply)`:
    - A result that is not None adds one to `questions`, sets `question` (for a follow-up, only while the version count is unchanged), and gives `ended_with == "question"`.
    - `question_by_text` is `agent_question(...) == "text"`.
  - When `apply_button` was called, `button` is `scenario.button_after`.
  - On a revision or "none" turn, `request` is the state's `request` (None when absent).
  - Fill `JudgeInputs.agent_turn`.

  Then in `judge_turn`, when `inputs.agent_turn` is set:
  - Use `expect_request_kept=[]` and add `"expect_request_kept"` to `skipped` when `facts.request` is None and the key is stated.
  - On a revision, add `agent_count_failures` lines as `"must: "` lines (or `"stated counts"` to `skipped` when it returns None).
  - After the must lines, add `agent_tool_failures(turn, scenario.expect_tools_not_called)`.

  Finally, write the new summary keys and add a sentence to `METRICS_BASIS` saying how agent turns are judged, with the skipped checks of Ruling P3.
- [ ] **Step 4: Run** the full suite `$py -m pytest -q`. Expected: PASS, with Task 3's characterization test unchanged.
- [ ] **Step 5: Commit** (the user runs it)

```bash
git add backend/minemydinner/evaluation/planning.py backend/tests/test_planning_eval.py backend/tests/test_main_engine.py
git commit -m "feat: judge agent change turns from the tools called"
```

### Task 5: The re-judge command

**Files:**
- Create: `backend/minemydinner/evaluation/rejudge.py`
- Create: `backend/tests/test_rejudge.py`

**Interfaces:**
- Consumes: `judge_turn`, `judge_inputs_from_json`, `load_scenarios`, `read_library` and `library_ingredient_names` from `planning.py`.
- Produces:
  - `@dataclass(frozen=True) class Rejudged: name: str; engine: str; was: bool; now: bool; failures: list[str]`.
  - `@dataclass(frozen=True) class RejudgeReport: rejudged: list[Rejudged]; not_rejudged: dict[str, str]`. `not_rejudged` maps a name to `"no judge inputs"` or `"not in the scenario file"`.
  - `rejudge(entries: list[dict], scenarios: Sequence[Scenario], library_titles: Sequence[str], ingredient_names: Sequence[str]) -> RejudgeReport`. It is pure.
  - `main(argv: list[str] | None = None) -> int`, run as `python -m minemydinner.evaluation.rejudge RUN_FOLDER --scenarios FILE --library FILE`. It reads `RUN_FOLDER/results.jsonl`, prints one line per scenario whose result changed (`name [engine]: as expected X -> Y`, then its failures), then the counts and the not-re-judged names. It writes no file, opens no database and calls no model. It returns 0.

- [ ] **Step 1: Write the failing tests:**
  - `test_rejudge_follows_a_changed_expectation`: build an entry from a real `JudgeInputs`, `as_expected` false because `expect_unchanged` is true. Re-judged against the scenario with `agent_expect: {expect_unchanged: false}` and an `agent_why`, it gives `was False, now True`.
  - `test_old_entries_are_listed_not_rejudged`: an entry without `judge_inputs`, and an entry whose name is not in the scenarios. Both are in `not_rejudged` with their reasons, and nothing raises.
  - `test_main_prints_and_returns_zero`: `main` on a `tmp_path` run folder returns 0 and prints the changed line. Write the library and scenario files as small YAML files in `tmp_path`.
- [ ] **Step 2: Run** `$py -m pytest tests/test_rejudge.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** Entries with `engine == "agent"` and `"workflow"` are both re-judged. The scenario is matched by `name`.
- [ ] **Step 4: Run** the same file. Expected: PASS.
- [ ] **Step 5: Commit** (the user runs it)

```bash
git add backend/minemydinner/evaluation/rejudge.py backend/tests/test_rejudge.py
git commit -m "feat: re-judge a saved planning run"
```

### Task 6: Development scenario edits

**Files:**
- Modify: `backend/eval_data/planning/scenarios_revise.yaml`, `scenarios_diner_changes.yaml`, `scenarios_parse.yaml`, `scenarios_own_rules.yaml`, `scenarios_favourites.yaml`, `scenarios_memory_planning.yaml` (the `role: development` files; open only these by name)
- Test: `backend/tests/test_planning_eval.py`

**Interfaces:**
- Consumes the keys from Task 2.

- [ ] **Step 1: Write the failing test.** `test_development_follow_ups_rule_out_unasked_count_changes` loads each of the six files. It asserts that every scenario with a `follow_up` either has `change_counts` in `expect_tools_not_called` or carries a YAML comment line `# counts stated: <words>` directly above its `follow_up`. The test reads the raw file text for those comments.
- [ ] **Step 2: Run** it. Expected: FAIL.
- [ ] **Step 3: Edit the files.**
  - For each follow-up, add `expect_tools_not_called: [change_counts]` when its message (and its `button_after`, if any) asks for no count change. When the message does ask for one ("再加一个汤", "少一个菜", "三个菜就行"), add the comment `# counts stated: <the words>` instead.
  - In `scenarios_diner_changes.yaml`, give these eight scenarios an `agent_expect` and an `agent_why`: `friend_joins_rule_breaks_unlocked`, `join_after_a_solo_plan`, `join_breaks_most_dishes_made_again`, `join_plus_removal`, `guest_without_rule_moves_the_count`, `person_leaves_runner_unticks`, `only_me_after_a_shared_set` and `skipped_follow_up_card`.
    - Each `agent_expect` replaces the scenario's count keys (`expect_counts`, `expect_count_range`, and any `expect_max_changed` or `expect_removed_any` that exists only because the count moves) with the counts of the first message's stated target. The other keys stay.
    - `agent_why: "User, 2026-12-06: on a stated target a headcount change keeps the target and the agent asks (carryover: diner_changes expectations encode the workflow's count rule)."`
    - Where a scenario's count key also guards something else, keep that guard and say so in a YAML comment.
- [ ] **Step 4: Run** `$py -m pytest tests/test_planning_eval.py -q`. Also load each edited file with its library (`load_scenarios(Path, library_titles)`; the libraries are listed in `docs/local-development.md`). Expected: PASS, and every file loads.
- [ ] **Step 5: Commit** (the user runs it)

```bash
git add backend/eval_data/planning/scenarios_revise.yaml backend/eval_data/planning/scenarios_diner_changes.yaml backend/eval_data/planning/scenarios_parse.yaml backend/eval_data/planning/scenarios_own_rules.yaml backend/eval_data/planning/scenarios_favourites.yaml backend/eval_data/planning/scenarios_memory_planning.yaml backend/tests/test_planning_eval.py
git commit -m "test: agent tool checks in the development sets"
```

### Task 7: Docs

**Files:**
- Modify: `docs/local-development.md`, the `evaluation/planning.py` module docstring, `docs/phase-1-carryover.md`

- [ ] **Step 1:** In `docs/local-development.md`, in the planning evaluation section, add:
  - how an agent turn is judged: the kind and route table, the question rule with Ruling P1, the stated-counts check (P4) and the two tool checks;
  - every skipped check (P3, plus `expect_request_kept` without a thread request);
  - the three new keys;
  - the re-judge command with an example from `backend/`;
  - the new summary keys.
- [ ] **Step 2:** Add the same, in short, to the module docstring of `evaluation/planning.py`.
- [ ] **Step 3:** In `docs/phase-1-carryover.md`:
  - Close "Change turns on the agent engine make no planner run" (`Closed`, this branch). Fold it under "Closed items".
  - Update "diner_changes expectations encode the workflow's count rule": the eight scenarios now carry `agent_expect`; the status stays `Open` until the baseline round is read.
  - Note on "The agent changes the counts unasked" and "Extra searches after `make_plan`" that both are now checked.
- [ ] **Step 4: Run** `$py -m pytest -q`. Expected: PASS, because a docs test may read the docstring.
- [ ] **Step 5: Commit** (the user runs it)

```bash
git add docs/local-development.md backend/minemydinner/evaluation/planning.py docs/phase-1-carryover.md
git commit -m "docs: agent change-turn scoring"
```

### Task 8: The baseline round (controller only)

Only the controller runs this task, in the main session. No subagent runs it, and nothing runs without the user's yes.

- [ ] **Step 1:** Give the user a quote. Use the cost per scenario from the last agent run of each set in `backend/eval_data/runs/*/summary.json`, times the scenarios of each set. The sets, in this order (regression first, held-out last):
  1. counts (`library_extended.yaml`)
  2. revise (`library_revise.yaml`)
  3. diner_changes (`library_diners.yaml`)
  4. parse (`library_revise3.yaml`)
  5. own_rules (`library_own_rules.yaml`)
  6. memory_planning (`library_memory_planning.yaml`)
  7. `scenarios_revise_heldout.yaml`, `_heldout2` and `_heldout3` (each with the library its file names)

  Every run is `--engine agent --with-embeddings`, on the test database. Clear the database between sets only with the user's approval. Wait for the user's yes.
- [ ] **Step 2:** Run the sets in that order, after the user has committed everything.
- [ ] **Step 3:** Write round 10 in `docs/chat-agent-evaluation-history.md`. For each set, give as expected, must violations, route accuracy, `text_questions` and `skipped_checks`, with each run folder. Also list every `question_by_text` turn with the user's message and the agent's reply, so the user can judge the question-mark rule.
- [ ] **Step 4:** Sort every miss into "the agent is wrong" (a carryover item for the `main_v5` branch) or "a different way". Bring the "different way" list to the user, one line each. For every one the user approves, write an `agent_expect` with an `agent_why` naming the approval and its date. The controller writes the entries for held-out files.
- [ ] **Step 5:** Re-judge the round's run folders with the edited files (`python -m minemydinner.evaluation.rejudge`). Add the re-judged numbers to round 10, marked as re-judged.
- [ ] **Step 6:** Give the user the commit commands for the history doc, the scenario edits and the carryover.
