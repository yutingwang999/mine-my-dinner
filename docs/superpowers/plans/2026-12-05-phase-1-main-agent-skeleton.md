# Main agent, plan 1 (skeleton) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A second chat engine, behind a setting: one main agent that reads the whole conversation and acts through tools. It searches with blocked dishes shown with their reasons, makes a whole meal through the existing planning flow, changes dishes by id with the user's confirmation for blocked ones, and saves the plan. It is measured against the old engine on the existing planning scenarios.

**Architecture:**
- The old workflow's planning nodes (style question, diner card, context, feasibility, planner, validate, present) are reassembled, unchanged, into a second compiled graph, the *plan flow*. The `make_plan` tool invokes it as a nested graph, so its interrupts pause and resume the main agent's turn.
- The main agent is a `create_agent` graph with the existing call-layer, token-budget and call-limit middleware, plus three new middleware:
  - one that injects the context block;
  - one that sets the diner labels;
  - one that ends the turn (card on the reply, guarantee check).
- A thread records its engine in its checkpoint. The API picks the graph per thread.
- The planning evaluation gains an `--engine` option.

**Tech Stack:** FastAPI, LangGraph 1.2 / langchain 1.4 (`create_agent`, `AgentMiddleware`, `interrupt`, `ToolRuntime`), SQLAlchemy, pydantic, pytest; Next.js, next-intl, vitest.

**Spec:** `docs/superpowers/specs/2026-12-05-phase-1-main-agent-design.md`.

This plan covers these spec sections:
- Shape;
- What the agent sees;
- the Read tools;
- `make_plan`, `change_plan`, `confirm_conflicts`, `ask_diners` and `ask_style` (reached through the plan flow), and `save_plan`;
- Reply and card;
- Limits and models;
- Rollout;
- the first part of Evaluation.

Left for later plans:
- Plan 2: `change_conditions`, `change_diners` and the memory tools.
- Plan 3: memory in planning (`planner_v6`, dish memory on search hits).
- Plan 4: memory cases in the runner, the new held-out set, tuning and the switch of the default.

## Global Constraints

- **The three guarantees, enforced in code (tools and end of turn), never by the prompt alone:**
  1. no dish that breaks a diner rule or has unknown allergens enters the plan without the user's confirmation, given through the same conflicts and `H2Override` as a hand-added dish;
  2. only library recipes, by id;
  3. (memory: plan 2).
- **The old engine is unchanged.**
  - With `CHAT_ENGINE` unset or `workflow`, behaviour, events, prompts and records are as before.
  - The whole existing backend suite passes after every task.
- **A thread keeps the engine it was created with.** No compatibility branch for old threads.
- **Frozen prompts are never edited:** every file under `agent/prompts/` and `memory/prompts/` that a record used. The new prompt is `agent/prompts/main_v1.md`. Once an evaluation run records `main_v1`, it is frozen and pinned in a test; tuning then makes `main_v2`.
- **No new package and no database migration.**
- **New config task `chat_agent`** in `backend/config/models.yaml`: primary `deepseek`, fallback `openai`, `requires: [tool_calling]`, `essential: true`, `timeout_seconds: 60`. The evaluation uses `chat_agent_eval`, which has the same models and `essential: false`.
- **Main agent limits per turn:**
  - `MAIN_MODEL_CALL_LIMIT = 8`;
  - `MAIN_TOOL_CALL_LIMIT = 12`;
  - `MAIN_INPUT_TOKEN_BUDGET = 32000`.
  
  When a limit ends the turn with no final reply, the reply is the fixed text:
  - zh: "这次没处理完，请换个说法再试一次。"
  - en: "I couldn't finish that. Please try saying it another way."
- **Backend tests and frontend checks:**
  - Backend tests use `C:/Users/sunyu/.conda/envs/python31318/python.exe -m pytest`, run from `backend/`, on the test database only. Never run two pytest processes at once.
  - Frontend vitest, lint and build run in PowerShell from `frontend/`. When Next.js says to run `next upgrade`, do not; rerun the command once.
- **Git:** the user runs every repository-changing git command; implementers never `git add` or `git commit`. Commit messages are one short line.
- **Subagents never:**
  - open `docs/private/`;
  - open a file whose name contains `heldout`;
  - grep or glob `backend/eval_data`, except `backend/eval_data/planning/*dev*.yaml`, the library files the dev scenarios name, and `runs/`;
  - read `.env`;
  - run a paid evaluation.
- **Language:** code, comments and docs in English. Chinese only in UI translations, test inputs, prompt examples and the fixed zh reply text.

## Review Focus

1. **An agent turn that hits a limit mid-plan** (the planner flow ran, then the model-call limit ended the agent) still shows the new card and gives the fixed reply. It never leaves a card without a reply, or a reply that points at no card. (Task 3)
2. **A diner card raised inside `make_plan`.**
   - Answered: the turn resumes into the planner.
   - Skipped: it plans as the workflow does after a skip.
   - Reloading the page while the card waits shows it again from `GET /threads/{id}` `pending`.
   
   (Tasks 3, 5)
3. **`change_plan` adding a dish that conflicts with a rule of one diner and also has unknown allergens:** both conflicts are listed. Refusing the confirmation leaves the plan exactly as before. Confirming records only those overrides. (Task 4)
4. **A hand edit on the card of an agent thread** (remove, add with confirmation, restore) works as on a workflow thread, and the next agent turn sees the edited plan. (Task 5)
5. **Two tool calls in one model message where one is `make_plan` or `confirm_conflicts`.** The interrupting tool must run alone: code refuses the other calls with a result asking the model to call them again after. A resume never runs a write twice. (Tasks 3, 4)

---

### Task 1: The plan flow as its own graph

Reassemble the workflow's planning nodes into a second graph without changing the workflow.

**Files:**
- Modify: `backend/minemydinner/agent/graph.py`. Move the node closures out of `build_graph` into `workflow_nodes(deps) -> WorkflowNodes`; `build_graph` uses it unchanged; add `build_plan_flow`.
- Modify: `backend/minemydinner/agent/state.py`: add the field `plan_gate: dict | None`.
- Test: `backend/tests/test_plan_flow.py`

**Interfaces:**
- Produces:
  - `WorkflowNodes`: a dataclass holding every node and router function `build_graph` registers today, under the same names (`route_intent`, `ask_style`, `select_diners`, `load_context`, `feasibility_step`, `planner`, `check_plan`, `present_plan`, `after_parse`, `diner_card_needed`, `with_labels`, ...).
  - `workflow_nodes(deps: GraphDeps) -> WorkflowNodes`.
  - `build_plan_flow(deps: GraphDeps) -> CompiledStateGraph`, compiled with no checkpointer, so a parent graph's checkpointer is inherited when it is invoked inside a node or tool.
    - Its state is `ChatState`.
    - Input keys:
      - `messages` (the conversation's `HumanMessage`s and its final `AIMessage` replies, with no tool messages);
      - `locale`, `request` (a `ParsedRequest` dump);
      - the thread's persistent keys (`PERSISTENT_KEYS`, below).
    - Output: a `ChatState`. On a plan it sets `current_plan`, `plan_versions`, `plan_request`, `spec`, `constraints` and `defaults_used`, and the last message is `present_plan`'s `AIMessage` note. On a gate it sets `plan_gate` and changes nothing else.
  - `PERSISTENT_KEYS: tuple[str, ...] = ("current_plan", "plan_versions", "plan_request", "reply_plans", "settled_diners", "diner_labels", "questions", "saved_plan_id", "saved_plans", "spec", "constraints", "request", "defaults_used", "asked_question")`.

- [ ] **Step 1: Write the failing tests** in `test_plan_flow.py`. Use `ScriptedChatModel`, `tool_call` and `final_proposal` from `tests/agentfakes.py`, a `make_llm_client` client, and `InMemorySaver` on a parent graph with one node that invokes the flow (to stand in for the tool).
  - `test_flow_plans_from_a_parsed_request`: a request with request style stored; the planner's scripted `final_proposal([a, b])`. Output: `current_plan["recipes"]` ids are `[a, b]` and `plan_gate` is None.
  - `test_flow_gate_needs_answers_for_ask_first`: style `ask_first`, a request missing the fields `needs_question` names. Output: `plan_gate == {"kind": "needs_answers", "fields": <needs_question result>}`, `asked_question` is True, no planning run was started, and a second invoke with the same request plans.
  - `test_flow_gate_count_problem`: a request where `request_problem` is non-empty. `plan_gate == {"kind": "needs_answers", "fields": ["composition"], "problem": <problem>}`.
  - `test_flow_asks_style_then_plans`: no stored style. The first invoke stops at an interrupt whose value is `{"kind": "request_style"}`. Resuming with `"plan_then_adjust"` plans.
  - `test_flow_diner_card_interrupts_and_resumes`: a request naming a guest with an allergy, so `diner_card_needed` holds. The interrupt value's `kind` is `"diners"`. Resuming with a `DinerAnswer` dump plans with that guest's rule in `constraints["guest_rules"]`.
  - `test_workflow_graph_unchanged`: the node names and edges of `build_graph(...).get_graph()` equal a list captured before the refactor (write the list into the test from the current code first).

- [ ] **Step 2: Run them to see them fail**

Run: `C:/Users/sunyu/.conda/envs/python31318/python.exe -m pytest tests/test_plan_flow.py -v`
Expected: FAIL. `build_plan_flow` and `workflow_nodes` are not defined; `test_workflow_graph_unchanged` passes.

- [ ] **Step 3: Implement.**
  - Move the closures into `workflow_nodes`; `build_graph` keeps its registration code, reading nodes from `WorkflowNodes`.
  - In `build_plan_flow`, add a node `plan_gate` (wrapped by `with_labels`) that returns a `Command`:
    - a count problem (`_count_problem` with `exact_sides_below_total=True`) goes to `END` with that gate;
    - no stored style goes to `ask_style`;
    - `needs_question(parsed, style)` with `asked_question` false goes to `END` with the needs-answers gate and `asked_question: True`;
    - `diner_card_needed` goes to `select_diners`;
    - anything else goes to `load_context`.
  - Edges: `ask_style` to `plan_gate`; `select_diners` to `load_context`; then `load_context`, `check_feasibility`, `planner`, `validate_plan` and `present_plan` with the workflow's edges; `present_plan` to `END`.
  - Every node is wrapped in `with_labels` as in `build_graph`.
  - `plan_gate` resets `plan_gate` to None on entry.

- [ ] **Step 4: Run the new tests, then the whole backend suite**

Run: `C:/Users/sunyu/.conda/envs/python31318/python.exe -m pytest tests/test_plan_flow.py -v`, then `C:/Users/sunyu/.conda/envs/python31318/python.exe -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Report the commit for the user:** `git add backend/minemydinner/agent/graph.py backend/minemydinner/agent/state.py backend/tests/test_plan_flow.py` / `git commit -m "refactor: plan flow graph from the workflow nodes"`

### Task 2: Main agent state, context block and read tools

**Files:**
- Create: `backend/minemydinner/agent/main/__init__.py`, `agent/main/state.py`, `agent/main/context.py`, `agent/main/tools_read.py`
- Modify: `backend/minemydinner/agent/middleware.py` and `agent/budget.py`: add a `run_key` parameter.
- Test: `backend/tests/test_main_context.py`, `backend/tests/test_main_tools_read.py`

**Interfaces:**
- Consumes: `PERSISTENT_KEYS` (Task 1); `search_recipes(..., show_blocked=True)`, `BlockedHit` (`planning/search.py`); `recipe_detail`; `inventory_snapshot`; `load_planning_context`; `meal_constraints`; `locked_ids` (`agent/edits.py`); `app_today` (`settings.py`).
- Produces:
  - `MainState(AgentState)` in `agent/main/state.py`: the `messages` of `AgentState`, plus:
    - every `ChatState` key in `PERSISTENT_KEYS`, with the same types;
    - `locale` (`Annotated[str, _latest]`);
    - `engine: str`;
    - `turn_run_id: int | None`;
    - `turn_card: dict | None` (the card the turn made, attached to the reply at the end);
    - `turn_start: int` (the message count when the turn began).
  - `MainDeps` (dataclass) in `agent/main/state.py`: `session_factory`, `client`, `recorder`, `graph_deps: GraphDeps`, `plan_flow: CompiledStateGraph`.
  - `context_block(session, values: dict, locale: str, today: date) -> str` in `agent/main/context.py`, with these lines in order:
    1. `Today: YYYY-MM-DD (Weekday)`;
    2. `Reply locale: <locale>`;
    3. `Request style: <style or "not set">`;
    4. `Current plan:` with one line per dish, `- <id> <title> (<dish_type>)`, plus ` [locked: hand-added]` or ` [locked: kept against <rule>]` for locked ones, or `none`;
    5. `Who eats:` with the settled diners as `Diner N` labels and their rules (labels only, never names), or `not settled`.
  - `CallLayerMiddleware(client, task, recorder, step="planner", run_key: str = "run_id")` and `TokenBudgetMiddleware(budget, recorder=None, run_key: str = "run_id")`: they read `state[run_key]` where they read `state["run_id"]` today.
  - Tools in `agent/main/tools_read.py`, each `@tool` taking `runtime: ToolRuntime[MainDeps]`, reading the meal's constraints from `runtime.state` via `meal_constraints` (the user alone when no plan exists):
    - `search_recipes(query: str | None = None, dish_type: str | None = None, max_time: int | None = None, must_use: list[str] | None = None) -> dict` returns `{"hits": [...]}`. Each hit is the `RecipeHit` fields plus `blocked: list[{"diner": "Diner N", "rule": str}]` and `unknown_allergens: list[str]`, both empty when the dish is free to use. It also returns `semantic_paused` and `unresolved_must_use`. It calls `search_recipes(..., show_blocked=True, limit=20)`.
    - `get_recipe(recipe_id: int) -> dict`: `recipe_detail`, or `{"error": "not_found"}`.
    - `get_inventory() -> dict`: `inventory_snapshot`.
  - `READ_TOOLS: list[BaseTool]`.

- [ ] **Step 1: Write the failing tests.**
  - In `test_main_context.py`:
    - `test_context_block_lists_plan_and_locks`: a plan with one hand-added dish and one overridden dish. The block holds both lock markers, and `Today: 2026-12-05 (Saturday)` for `today=date(2026,12,5)`.
    - `test_context_block_uses_labels_not_names`: a settled friend with a nickname. The block holds `Diner 2`, and the nickname is not in the block.
  - In `test_main_tools_read.py`:
    - `test_search_returns_blocked_dish_with_reason`: a library with 葱姜炒河蟹 and the user's crustacean allergy. The hit is present with `blocked == [{"diner": "Diner 1", "rule": <allergen rule text>}]`.
    - `test_search_marks_unknown_allergens`: a dish with an unchecked ingredient has a non-empty `unknown_allergens`.
    - `test_middleware_reads_run_key`: `CallLayerMiddleware(..., run_key="turn_run_id")` records events under `state["turn_run_id"]` and ignores `state["run_id"]`.

- [ ] **Step 2: Run them to see them fail**

Run: `C:/Users/sunyu/.conda/envs/python31318/python.exe -m pytest tests/test_main_context.py tests/test_main_tools_read.py -v`
Expected: FAIL (modules missing).

- [ ] **Step 3: Implement** the interfaces above. Build the rule text for `blocked` from `BlockedHit.conflicts` the way `search_markers` (`agent/edits.py`) words them, with the diner key mapped to its label through the current `LabelTable`.

- [ ] **Step 4: Run the new tests, then the whole suite.** Expected: all pass.

- [ ] **Step 5: Report the commit:** `git add backend/minemydinner/agent/main backend/minemydinner/agent/middleware.py backend/minemydinner/agent/budget.py backend/tests/test_main_context.py backend/tests/test_main_tools_read.py` / `git commit -m "feat: main agent state, context and read tools"`

### Task 3: The main agent graph, `make_plan`, `save_plan` and the end of a turn

**Files:**
- Create: `backend/minemydinner/agent/main/engine.py`, `agent/main/tools_plan.py`, `agent/main/turn.py`, `backend/minemydinner/agent/prompts/main_v1.md`
- Modify: `backend/config/models.yaml` (tasks `chat_agent`, `chat_agent_eval`); `backend/minemydinner/agent/request.py` (`MAIN_PROMPT_VERSION = "main_v1"`)
- Test: `backend/tests/test_main_engine.py`

**Interfaces:**
- Consumes: `build_plan_flow`, `PERSISTENT_KEYS` (Task 1); `MainState`, `MainDeps`, `context_block`, `READ_TOOLS`, `run_key` (Task 2); `save_newest`, `typed_save_text`; `ParsedRequest`; `labels_scope`, `load_label_context`, `LabelTable`.
- Produces:
  - **`build_main_graph(deps: GraphDeps, checkpointer, task: str = "chat_agent") -> CompiledStateGraph`** in `engine.py`: `create_agent` with:
    - `state_schema=MainState`, `context_schema=MainDeps`;
    - tools `READ_TOOLS + PLAN_TOOLS` (+ Task 4's `CHANGE_TOOLS`);
    - `system_prompt` = `load_prompt("main")`;
    - middleware, in this order:
      1. `TurnStartMiddleware`;
      2. `LabelsMiddleware`;
      3. `ContextMiddleware`;
      4. `CallLayerMiddleware(client, task, recorder, step="main", run_key="turn_run_id")`;
      5. `TokenBudgetMiddleware(MAIN_INPUT_TOKEN_BUDGET, recorder, run_key="turn_run_id")`;
      6. `ModelCallLimitMiddleware(run_limit=MAIN_MODEL_CALL_LIMIT)`;
      7. `ToolCallLimitMiddleware(run_limit=MAIN_TOOL_CALL_LIMIT)`;
      8. `SoloToolMiddleware`;
      9. `FinishTurnMiddleware`.
    
    The graph is compiled with `checkpointer`. A `MainDeps` is passed as the runtime context by the caller (`main_context(deps)`).
  - `main_context(deps: GraphDeps) -> MainDeps`.
  - **Middleware in `turn.py`:**
    - `TurnStartMiddleware.before_agent`: sets `turn_start` to the current message count and `turn_card` to None. It starts a `PlanningRun` with:
      - `request={"messages": [this turn's user text], "locale": ...}`;
      - `prompt_version=MAIN_PROMPT_VERSION`;
      - `tools_version=MAIN_TOOLS_VERSION`;
      - `defaults_used=[]`.
      
      It stores the id in `turn_run_id`.
    - `LabelsMiddleware`: `wrap_model_call` and `wrap_tool_call` run inside `labels_scope` for the thread's `LabelTable` (as `with_labels` does), so nicknames are replaced in every main-agent call and tool.
    - `ContextMiddleware.wrap_model_call`: sends the model `[system prompt, SystemMessage(context_block(...)), *messages]`. The block is rebuilt per call and never stored in state. Tool results older than this turn are sent as `"[earlier tool result omitted]"`.
    - `SoloToolMiddleware.wrap_tool_call`: when the AI message holds more than one tool call and one of them is in `SOLO_TOOLS = {"make_plan", "confirm_conflicts"}`, every other call in that message returns `ToolMessage("Not run: <solo tool> must be called alone. Call this again after it.")` and the solo tool runs.
    - `FinishTurnMiddleware.after_agent`:
      - if the last message is not an `AIMessage` without tool calls, it appends `AIMessage(LIMIT_REPLY[locale])`;
      - if `turn_card` is set, it writes `reply_plans[<final AIMessage id>] = turn_card` (the message gets an id if it has none);
      - it runs `check_guarantees` and finishes the run with `recorder.finish`.
  - **`check_guarantees(session, values: dict) -> list[str]`** in `turn.py`. It returns problem codes:
    - `"not_in_library"` when a plan recipe id is not a `Recipe`;
    - `"unconfirmed_rule"` when `validate_plan` on the current plan, with the plan's overrides carried (`carried_overrides`), has an H2 finding.
    
    When it returns any, `FinishTurnMiddleware` restores `current_plan` to the version before the turn, drops `turn_card`, records `{"kind": "guarantee", "problems": [...]}` and replaces the reply with:
    - zh: "这次的改动没有通过检查，方案保持原样。"
    - en: "That change did not pass the checks, so the plan stays as it was."
  - **Tools in `tools_plan.py`:**
    - `make_plan(brief: str, request: ParsedRequest, runtime: ToolRuntime[MainDeps]) -> Command`. It invokes `runtime.context.plan_flow` with `{"messages": <conversation human messages and final replies>, "locale", "request": request.model_dump(), **{k: state[k] for k in PERSISTENT_KEYS}}`, then:
      - **gate:** returns a `ToolMessage` with the JSON `{"status": "needs_answers", "fields": [...], "problem": ...}` and updates only `asked_question`.
      - **plan:** updates every `PERSISTENT_KEYS` key from the flow's output, except `reply_plans`, which keeps the main state's value. It sets `turn_card = output["current_plan"]` and returns a `ToolMessage` with the JSON:
        - `{"status": "planned" | "closest" | "no_plan", "dishes": [{"id", "title", "dish_type"}], "planner_note": <flow's last AIMessage text>, "unmet": [...], "missing": {...}, "defaults_used": [...]}`;
        - `"closest"` when the card has recipes but did not pass;
        - `"no_plan"` when it has none.
      - `brief` is recorded on the turn's run as an event `{"kind": "brief", "text": brief}`. In this plan the planner does not see it (plan 3 adds it in `planner_v6`).
    - `save_plan(runtime) -> Command`: `save_newest(session, thread_id, dict(state), locale, skip_saved=True)`, committed when `status == "saved"`. It returns `{"status": outcome.status}` and updates with `outcome.update`.
  - `PLAN_TOOLS = [make_plan_tool, save_plan_tool]`; `MAIN_TOOLS_VERSION = tools_version(READ_TOOLS + PLAN_TOOLS + CHANGE_TOOLS, [])` (Task 4 appends).
  - **`main_v1.md`**, sections in this order:
    1. Role;
    2. Tools and when to use them;
    3. Planning (fill `request` with what the user stated; never invent counts; quote the user in `brief`);
    4. Changes (by ids from the context block or search; a blocked dish needs `confirm_conflicts`);
    5. Asking (on `needs_answers` ask in the reply; one question at a time);
    6. Replies (the reply locale; name the real cause of anything not done, such as a blocked dish's rule, a shortfall or a missing item; never say the library lacks a dish that search returned blocked);
    7. Guarantees (the agent asks, it never grants).
    
    Up to six short examples. zh examples allowed.

- [ ] **Step 1: Write the failing tests** in `test_main_engine.py`. Use `ScriptedChatModel` replies with `tool_call(...)` and plain `AIMessage` finals, and `InMemorySaver`. The planner's scripted reply comes from the same scripted model queue.
  - `test_plan_turn_attaches_card_to_final_reply`: the agent calls `make_plan`, then replies. `reply_plans` has exactly the final `AIMessage` id, mapped to the new card, and `plan_versions` has one entry.
  - `test_make_plan_diner_card_pauses_the_turn`: the flow's diner card interrupt surfaces as the graph's pending interrupt with `kind == "diners"`. `invoke(Command(resume={id: answer}))` finishes the turn with a card.
  - `test_make_plan_needs_answers_returns_to_agent`: an ask-first style. The tool result JSON has `status == "needs_answers"`, and the agent's final reply ends the turn with no card.
  - `test_limit_reply_when_model_calls_run_out`: a scripted model that only calls `search_recipes`. After `MAIN_MODEL_CALL_LIMIT` calls the turn ends with `LIMIT_REPLY["en"]`.
  - `test_limit_after_plan_still_shows_card` (Review Focus 1): `make_plan` succeeds, then the scripted model keeps calling `search_recipes` until the limit. The final reply is `LIMIT_REPLY["en"]` and `reply_plans` maps its id to the new card.
  - `test_solo_tool_refuses_siblings`: one AI message with `make_plan` and `search_recipes`. The search result is the "Not run" text, and `make_plan` ran.
  - `test_guarantee_restores_plan`: patch `check_guarantees` to return `["unconfirmed_rule"]`. `current_plan` equals the version before the turn, `reply_plans` gains nothing, and the reply is the guarantee text.
  - `test_save_plan_saves_newest_card`: after a plan turn, a turn calling `save_plan` sets `saved_plan_id`.
  - `test_nicknames_never_reach_the_main_model`: a friend with a nickname in the user's message. The scripted model's recorded inputs hold `Diner 2` and not the nickname.

- [ ] **Step 2: Run them to see them fail**

Run: `C:/Users/sunyu/.conda/envs/python31318/python.exe -m pytest tests/test_main_engine.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement** the interfaces above and write `main_v1.md`.

- [ ] **Step 4: Run the new tests, then the whole suite.** Expected: all pass.

- [ ] **Step 5: Report the commit:** `git add backend/minemydinner/agent/main backend/minemydinner/agent/prompts/main_v1.md backend/minemydinner/agent/request.py backend/config/models.yaml backend/tests/test_main_engine.py` / `git commit -m "feat: main agent graph with make_plan and save_plan"`

### Task 4: `change_plan` and `confirm_conflicts`

**Files:**
- Create: `backend/minemydinner/agent/main/changes.py`, `agent/main/tools_change.py`
- Modify: `agent/main/engine.py` (register `CHANGE_TOOLS`); `agent/main/tools_plan.py` (`MAIN_TOOLS_VERSION`)
- Test: `backend/tests/test_main_changes.py`

**Interfaces:**
- Consumes: `_check`, `_conflicts`, `Conflict`, `locked_ids`, `revised_card`, `carried_overrides` (`agent/edits.py`, `agent/change_text.py`); `validate_plan`; `load_planning_context`; `meal_constraints`.
- Produces:
  - **`AgentChange(BaseModel)`**: `remove: list[int] = []`, `add: list[int] = []`, `replace: list[ReplacePair] = []` (where `ReplacePair` is `{out: int, in_: int}`, aliased `"in"`), `quote: str = ""`.
  - **`ChangeOutcome`** (dataclass): `plan: dict | None`, `needs_confirmation: list[Conflict]`, `refused: list[dict]` (each `{"id", "reason"}`), `problems: list[str]` (the validation findings the card shows).
  - **`apply_agent_change(session, ctx, values: dict, change: AgentChange, confirmed: list[Conflict], words: str, locale: str) -> ChangeOutcome`** in `changes.py`. In order:
    1. **Refusals** (in `refused`; the dish is left as is):
       - an added id that is not a recipe: `"not_in_library"`;
       - an added id already in the plan: `"already_in_plan"`;
       - a removed id not in the plan: `"not_in_plan"`;
       - a locked id (`locked_ids`) removed when `quote` is empty or not a substring of `words`: `"locked_without_quote"`.
    2. **Conflicts:** compute the result's conflicts with `_check` and `_conflicts`. If any conflict of an added dish has a `key()` not in `confirmed`, return `plan=None` with those conflicts, and change nothing.
    3. **Otherwise:**
       - record an `H2Override` for each confirmed conflict;
       - build the card with `revised_card`, as a **model** version (not `edited`), with `locked` = the old locked ids that stay, plus the dishes added with an override;
       - append it to `plan_versions`;
       - `problems` holds the `validate_plan` findings other than H2 and H5.
  - **Tools in `tools_change.py`:**
    - `change_plan(remove, add, replace, quote, runtime) -> Command`. It calls `apply_agent_change` with `confirmed=[]` and `words` = this turn's user text.
      - **Applied:** it updates `current_plan` and `plan_versions` and sets `turn_card`. It returns `{"status": "changed", "dishes": [...], "refused": [...], "problems": [...]}`.
      - **Needs confirmation:** it returns `{"status": "needs_confirmation", "conflicts": [<Conflict with diner as "Diner N">], "refused": [...]}` and changes nothing.
      - **No current plan:** `{"status": "no_plan"}`.
    - `confirm_conflicts(remove, add, replace, quote, runtime) -> Command`. It recomputes the change's conflicts, then:
      - if there are none, it applies the change like `change_plan`;
      - otherwise it raises `interrupt({"kind": "confirm_conflicts", "conflicts": [Conflict dumps with diner names restored], "titles": {id: title}})`. The resume value `"confirm"` applies the change with those conflicts confirmed (`{"status": "changed", ...}`). Any other value returns `{"status": "declined"}` and changes nothing.
      
      The interrupt is raised before any write, so a resume re-runs the tool from the start with no duplicate write.
  - `CHANGE_TOOLS = [change_plan_tool, confirm_conflicts_tool]`.

- [ ] **Step 1: Write the failing tests** in `test_main_changes.py`.
  - `test_replace_by_ids_makes_model_version`: replace dish a with b. `current_plan` recipes are `[b, ...]`, the newest version is not `edited`, and `turn_card` is set.
  - `test_blocked_add_needs_confirmation_and_changes_nothing`: a dish with crab under a crustacean allergy. `change_plan` returns `needs_confirmation` with one allergen conflict, and the state is unchanged.
  - `test_confirm_conflicts_confirm_records_override`: resume with `"confirm"`. The dish is in the plan, and `plan["edit"]["overrides"]` has exactly that diner and allergen.
  - `test_confirm_conflicts_decline_keeps_plan`: resume with None. The status is `declined` and `current_plan` is unchanged.
  - `test_rule_and_unknown_allergen_both_listed` (Review Focus 3): the dish has a rule conflict for Diner 2 and an unknown-allergen line. Both conflicts are in the interrupt value, and confirming records both overrides only.
  - `test_locked_dish_needs_quote`: removing a hand-added dish with `quote=""` is refused as `locked_without_quote`; with a quote that is a substring of the message, it is removed.
  - `test_not_in_library_refused`: adding id 99999 is refused as `not_in_library`.
  - `test_resume_does_not_write_twice` (Review Focus 5): the plan has one new version after confirm-and-resume.

- [ ] **Step 2: Run them to see them fail.** Run: `C:/Users/sunyu/.conda/envs/python31318/python.exe -m pytest tests/test_main_changes.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement** the interfaces above. Add a "Changes" example with `confirm_conflicts` to `main_v1.md` (not yet frozen).

- [ ] **Step 4: Run the new tests, then the whole suite.** Expected: all pass.

- [ ] **Step 5: Report the commit:** `git add backend/minemydinner/agent/main backend/minemydinner/agent/prompts/main_v1.md backend/tests/test_main_changes.py` / `git commit -m "feat: main agent change_plan and confirm_conflicts"`

### Task 5: Engine switch in the API

**Files:**
- Modify: `backend/minemydinner/settings.py` (`chat_engine: Literal["workflow", "agent"] = "workflow"`, env `CHAT_ENGINE`); `backend/minemydinner/api/chat.py`; `backend/minemydinner/api/plan_edits.py`; `.env.example` (`# CHAT_ENGINE=workflow`)
- Test: `backend/tests/test_chat_api_engine.py`

**Interfaces:**
- Consumes: `build_main_graph`, `main_context` (Task 3).
- Produces:
  - `ChatRuntime` gains `main_graph: CompiledStateGraph | None` and `main_deps: MainDeps | None`, built on first use like `graph`.
  - `thread_engine(checkpointer, thread_id: str) -> str` in `api/chat.py`: the raw checkpoint's `channel_values.get("engine")`, or `"workflow"` when it is absent.
  - `graph_for(runtime, thread_id) -> tuple[CompiledStateGraph, dict]`: the graph and the extra invoke kwargs (`{"context": runtime.main_deps}` for the agent engine).
  - `create_thread` seeds `{"messages": [], "locale": "en", "engine": "agent"}` through the main graph when `settings.chat_engine == "agent"`, and seeds as today otherwise.
  - `post_message` starts no memory job on an agent thread.
  - **`_events_for_update` for agent threads** (`agent_events_for_update(namespace, node, update)`):
    - `message` and `plan` events come only from the `FinishTurnMiddleware.after_agent` node's update. That update re-adds the final `AIMessage` (same id) together with `reply_plans`, so the existing message/plan logic applies.
    - `progress`: `{"step": "context"}` for the `model` node, `{"step": "check"}` for `tools`, and the existing nested mapping inside the plan flow.
  - **Resume checks:** a pending `kind == "confirm_conflicts"` accepts `"confirm"` or None; anything else is 422 `wrong_answer_type`.
  - **Plan edits:** `plan_edits._edit` writes with `update_state(..., as_node=<"present_plan" for workflow, "FinishTurnMiddleware.after_agent" for agent>)`.
  - `read_thread` works unchanged on agent threads. Its `items` come from `messages` and `reply_plans`; tool messages and AI messages with tool calls are left out of `items`.

- [ ] **Step 1: Write the failing tests** in `test_chat_api_engine.py`, using the `install(...)` pattern of `tests/test_chat_api.py` with `CHAT_ENGINE=agent` set through `monkeypatch.setenv` and `get_settings.cache_clear()`.
  - `test_new_thread_records_agent_engine`: `thread_engine` returns `"agent"`, and a thread created before the switch still returns `"workflow"`.
  - `test_agent_turn_streams_message_and_plan`: the SSE holds one `message` and one `plan` with the same `reply_id`, then `done`, and no `memory` item.
  - `test_agent_thread_reload_shows_pending_diner_card` (Review Focus 2): `GET /threads/{id}` while the diner card waits has `pending.kind == "diners"`. Resuming with a `DinerAnswer` streams the plan.
  - `test_confirm_conflicts_resume_type_check`: a `DinerAnswer` body on a pending `confirm_conflicts` gives 422 `wrong_answer_type`.
  - `test_hand_edit_on_agent_thread` (Review Focus 4): `POST .../plan/remove` on an agent thread's card succeeds, and the next agent turn's context block lists the edited plan.
  - `test_workflow_thread_unaffected`: with `CHAT_ENGINE=agent`, a thread created as workflow still streams through the workflow graph (its route model is called).

- [ ] **Step 2: Run them to see them fail.** Run: `C:/Users/sunyu/.conda/envs/python31318/python.exe -m pytest tests/test_chat_api_engine.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run the new tests, then the whole suite.** Expected: all pass.

- [ ] **Step 5: Report the commit:** `git add backend/minemydinner/settings.py backend/minemydinner/api/chat.py backend/minemydinner/api/plan_edits.py .env.example backend/tests/test_chat_api_engine.py` / `git commit -m "feat: chat engine switch per thread"`

### Task 6: The confirmation in the chat page

**Files:**
- Modify: `frontend/src/lib/chat.ts` (`Pending` gains `ConfirmConflictsPending = {kind: "confirm_conflicts"; conflicts: Conflict[]; titles: Record<string, string>}`); `frontend/src/components/MessageList.tsx`; `frontend/src/components/PlanEditor.tsx` (export `ConflictQuestion` and `ConfirmButtons` if they are not exported); `frontend/messages/zh.json` and `en.json` only if a new string is needed
- Test: `frontend/src/components/MessageList.test.tsx` (or the existing test file that covers pending kinds)

**Interfaces:**
- Consumes: `resume(threadId, value, locale)` (`lib/chat.ts`); `ConflictQuestion`, `ConfirmButtons` (`PlanEditor.tsx`).
- Produces: a pending `confirm_conflicts` renders `ConflictQuestion` with `asking = {action: "add", recipeId: <first conflict's recipe_id>, conflicts}`, and `ConfirmButtons`:
  - confirm resumes with `"confirm"`;
  - cancel resumes with `null`;
  - both are disabled while busy.
  
  The wording is the existing add-confirmation wording, with no new copy.

- [ ] **Step 1: Write the failing tests:**
  - `renders confirm_conflicts with the add question and buttons`;
  - `confirm resumes with "confirm"`;
  - `cancel resumes with null`.
- [ ] **Step 2: Run them to see them fail.** In PowerShell from `frontend/`: `npx vitest run src/components/MessageList.test.tsx`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run vitest (whole suite), lint and build** in PowerShell from `frontend/`: `npx vitest run`, `npm run lint`, `npm run build`. Expected: all pass.
- [ ] **Step 5: Report the commit:** `git add frontend/src` / `git commit -m "feat: confirm conflicts asked by the agent"`

### Task 7: The planning evaluation with `--engine`

**Files:**
- Modify: `backend/minemydinner/evaluation/planning.py`
- Test: `backend/tests/test_evaluation_engine.py`

**Interfaces:**
- Consumes: `build_main_graph`, `main_context` (Task 3); `_drive`, `run_scenario`, `evaluate`, `write_run`, `build_summary` (existing).
- Produces:
  - **CLI:** `--engine {workflow,agent,both}`, default `workflow`.
    - `agent` builds `build_main_graph(GraphDeps(..., task="planning_eval"), checkpointer, task="chat_agent_eval")` and passes `context=main_context(deps)` on every invoke.
    - `both` runs every scenario on both engines in one run folder.
    - `summary.json` gains `"engine"`, and with `both` it holds one summary per engine under `"engines": {"workflow": {...}, "agent": {...}}`.
    - `--planning-model` keeps pinning `planning_eval`. A new `--agent-model` pins `chat_agent_eval`.
  - **`_drive`** answers a pending `confirm_conflicts` with `"confirm"` when the scenario's new optional field `confirm_conflicts: bool` (default False) is true, and with None otherwise.
  - **`transcripts.md`**, written to the run folder: per scenario, each engine's turns as `User:` / `Assistant:` lines, plus the card's dish titles after each turn. With `both`, the two engines appear side by side under one scenario heading.
  - **Agent-engine model calls:** a scenario's `max_model_calls` check counts the main agent's calls plus the planner's on the agent engine. The summary reports them separately as `main_calls` and `planner_calls`.

- [ ] **Step 1: Write the failing tests** with scripted models, no paid calls.
  - `test_engine_agent_runs_scenario_and_scores`: a one-turn plan scenario on the agent engine produces a `RunOutcome` with the same expectation checks as the workflow engine.
  - `test_engine_both_writes_two_summaries_and_transcripts`: the run folder has `summary.json` with both engines and a `transcripts.md` holding both engines' replies.
  - `test_drive_answers_confirm_conflicts_from_scenario`: with `confirm_conflicts: true` the resume value is `"confirm"`, and with it absent the value is None.
- [ ] **Step 2: Run them to see them fail.** Run: `C:/Users/sunyu/.conda/envs/python31318/python.exe -m pytest tests/test_evaluation_engine.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the new tests, then the whole suite.** Expected: all pass.
- [ ] **Step 5: Report the commit:** `git add backend/minemydinner/evaluation/planning.py backend/tests/test_evaluation_engine.py` / `git commit -m "eval: planning evaluation on either engine"`

### Task 8: Docs

**Files:**
- Modify: `docs/planner-chat-flow.md` (new section "The main agent engine"); `docs/planner-what-each-model-sees.md` (new section "Main agent"); `docs/prompt-versions.md` (`main_v1`; the `chat_agent` tasks); `docs/local-development.md` (`CHAT_ENGINE`); `docs/phase-1-carryover.md` (new section "Deferred from the main agent plan 1" with the review findings deferred in Tasks 1-7, and the count table recomputed from the status tags)
- Test: none (docs only)

- [ ] **Step 1: Write the sections.**
  - The flow section shows the turn:
    - typed message → main agent ⇄ tools;
    - `make_plan` → the plan flow (nested graph; diner card and style interrupts);
    - end of turn (guarantee check, card on the reply).
  - It also lists what the workflow does that the agent engine does not do yet: changing conditions or who eats, and memory (plans 2 and 3).
  - The what-each-model-sees section lists the main agent's inputs in order: system prompt, context block, then messages with older tool results omitted.
- [ ] **Step 2: Check that every file name and function the sections cite exists** (`grep`).
- [ ] **Step 3: Report the commit:** `git add docs` / `git commit -m "docs: main agent engine, plan 1"`

### Task 9: First comparison round (paid; the user approves first)

Run by the controller in the main session, not by a subagent.

- [ ] **Step 1: Estimate the cost.**
  - Count the development planning scenarios.
  - Price one workflow run from the latest recorded round's `summary.json` cost.
  - Estimate the agent engine at up to 3 times that, from `MAIN_MODEL_CALL_LIMIT` and the context size.
  - Give the user the total for `--engine both` and wait for approval.
- [ ] **Step 2: Run on the development scenarios only:** `C:/Users/sunyu/.conda/envs/python31318/python.exe -m minemydinner.evaluation.planning --engine both --scenarios <dev scenarios> --library <its library>`, from `backend/`, on the test database.
- [ ] **Step 3: Record the round.**
  - Create `docs/chat-agent-evaluation-history.md` with round 0: the date, engines, models, pass rates per engine, cost, latency, main and planner calls, and the misses by category.
  - From now on `main_v1` is frozen. Add its sha256 to a test `test_used_main_prompts_are_frozen` (LF-normalised, as `test_used_memory_prompts_are_frozen`).
  - Give the user the commit for the run's `summary.json`, `transcripts.md`, the history doc and the test.
- [ ] **Step 4: Show the user `transcripts.md`** and the misses. The tuning decision (`main_v2`) belongs to plan 4.
