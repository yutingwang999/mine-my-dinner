# Main agent memory in planning (plan 3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On the agent engine, code delivers the user's memory to planning: every search hit and shortlist candidate carries the dish's rating and newest notes, and the planner's opening carries today's date, every active preference, the user's words and the main agent's brief. A new planner prompt `planner_v6` weighs them. The workflow engine stays byte-for-byte as today.

**Architecture:**
- One switch (approach A). `GraphDeps` gains `memory_in_planning` and `store`. Only `main_context` (the agent engine) turns them on.
- `PlannerDeps.memory_store` is set only then. With it set:
  - the planner's `search_recipes_tool` adds `notes` to each hit;
  - `shortlist_json` adds `rating` and `notes` to each candidate;
  - the opening gains its new lines;
  - the planner runs `planner_v6`, and its run records `planner_v6`.
- The main agent's own `search_recipes` adds `notes` always, since it is agent-only.
- `make_plan` passes the brief and this turn's typed words into the plan flow. `apply_button` passes neither.
- The planning runner gains three memory set-up keys and a `today` key. A new development scenario set measures the result in `--engine both`.

**Tech Stack:** LangGraph 1.2 / langchain 1.4 (`create_agent`, `ToolRuntime`), LangGraph Store, SQLAlchemy, pydantic, pytest.

**Spec:** `docs/superpowers/specs/2026-12-24-phase-1-main-agent-memory-in-planning-design.md`. Parent: `docs/superpowers/specs/2026-12-05-phase-1-main-agent-design.md` ("Memory in planning").

**Code map** (this branch's start):
- `RecipeHit.rating` already exists (`planning/search.py:33`). `ShortlistEntry` has none (`planning/shortlist.py:41`).
- `shortlist_json` / `planner_opening` / `build_opening` / `request_summary` / `planner_context`: `agent/graph.py:765-794`, `:1699`, `:1620`, `:1719`.
- The plan run's record: `deps.recorder.start(... prompt_version=PROMPT_VERSION ...)`, `agent/graph.py:1546`. It is shared with the agent's plan flow. `:2176` is the workflow's change path and stays as it is.
- `build_planner`: `agent/planner.py:108`.
- `main_context`: `agent/main/engine.py:41` (`replace(deps, memory_targets=...)`).
- `plan_meal` / `make_plan_tool`: `agent/main/tools_plan.py:46-120`. `apply_button` calls `plan_meal` at `agent/main/tools_button.py:88,130`.
- `change_diners` never remakes a plan (it returns `remake_advised`).
- Notes: `memory/store.py`. The `complaint` marker lives in the Store value only, and `Note` has no such field. `list_taste_preferences(store)`.
- The runner: `reset_scenario_state` (`evaluation/planning.py:1209`), `Scenario` (`:284`), `run_scenario` (`:1746`), `evaluate` builds `main_context(deps, InMemoryStore())` (`:2241-2252`), `agent_conditions` (`:2572`).
- The change-turn checks read the state's card (`_shown_plan`, `TurnFacts.before/after`, `follow_up_failures` in `evaluation/revise_eval.py:497`).
- The memory runner fixes the date by patching `main_turn.app_today` (`evaluation/memory.py:1207`).

## Global Constraints

- **The workflow is unchanged.** With `memory_in_planning` off:
  - the bytes sent to models are what they are today: the planner's opening, the planner's and the picker's search results, prompts `planner_v5` / `pick_v6`;
  - the records are as today: `PROMPT_VERSION`, `TOOLS_VERSION`, `PICK_TOOLS_VERSION`;
  - existing workflow tests do not change.
- **Facts by code, no extra tool call.** Memory reaches planning only through search results and the opening. No new planner or main-agent tool.
- **Notes per dish (user, 2026-12-24):**
  - the two newest; plus the newest note marked `complaint: true` when it is not among them;
  - at most three, newest first;
  - each text joined to one line and cut to 60 characters;
  - `"complaint": true|false` only when the note has a marker, no field otherwise;
  - `rating` is the score 1–5 or `null`.
- **Opening lines (agent engine), in this order after the request summary:**
  - `Today: YYYY-MM-DD (Weekday)`;
  - the preferences header and lines (each cut to 80 characters), or `none`;
  - `The user's words this turn:` (quoted, or `none` for a button's fixed text or `apply_button`);
  - `The assistant's brief:` (or `none`).
- **Frozen prompts are never edited:** `planner_v1`–`planner_v5`, `main_v1`–`main_v4` and every other used version. `main_v4` stays the main prompt.
- **Labels only** in anything sent to a model: dish titles, "Diner N". Memory text goes to models only inside messages, so `CallLayerMiddleware`'s `prepare_messages` replaces nicknames in it.
- **Python:** the interpreter from `.vscode/settings.json` (read it; today `C:/Users/sunyu/.conda/envs/python31318/python.exe`, written `$py` below). Run pytest from `backend/`, **one pytest process at a time (never two)**, on the test database only. No new packages, no migration.
- **Secrets and private files:**
  - never read, print or edit `.env`; never print database URLs;
  - subagents do not open `docs/private/`, files named `*heldout*`, or `backend/eval_data` content other than the planning development scenario and library files and `runs/`;
  - subagents run no paid evaluation.
- **Repo and process:**
  - repo files in English; Chinese only in test inputs, scenario sentences, prompt examples and dictionary names;
  - the user runs every repo-changing git command, with one-line commit subjects;
  - after each task, deferred review findings go to `docs/phase-1-carryover.md`, section "Deferred from the main agent memory-in-planning plan" (created by Task 1).

## Review Focus

1. **A workflow plan or change after this plan:** its opening, search hits and picker shortlist are byte-equal to today's (Task 1 `test_workflow_search_and_shortlist_unchanged`; Task 2 `test_workflow_opening_unchanged`).
2. **A dish with four notes, the complaint being the oldest:** the hit shows the two newest plus that complaint, three in all (Task 1 `test_dish_memory_keeps_the_newest_complaint`).
3. **A page note (no marker) and a note marked `false`:** the first has no `complaint` key, the second has `"complaint": false` (Task 1 `test_dish_memory_complaint_field`).
4. **A button press on an agent thread right after a typed "今天想吃辣的":** the opening says `The user's words this turn: none`, never the earlier message (Task 2 `test_button_plan_has_no_words`).
5. **A nickname inside a note or preference:** the model sees the replaced form (Task 2 `test_opening_memory_text_is_prepared`).

---

### Task 1: Dish memory on search hits and the shortlist

**Files:**
- Create: `backend/minemydinner/planning/dish_memory.py`
- Modify:
  - `backend/minemydinner/memory/store.py`
  - `backend/minemydinner/planning/tools.py` (`PlannerDeps`, `search_recipes_tool`)
  - `backend/minemydinner/agent/graph.py` (`GraphDeps`, `shortlist_json`, `build_opening`, `planner_context`)
  - `backend/minemydinner/agent/main/engine.py` (`main_context`)
  - `backend/minemydinner/agent/main/tools_read.py`
  - `docs/phase-1-carryover.md`
- Test: `backend/tests/test_dish_memory.py` (new), `backend/tests/test_main_tools_read.py` (or the existing test file of `tools_read`)

**Interfaces:**
- Produces:
  - `memory/store.py`: `planning_notes(store: BaseStore, recipe_id: int) -> list[dict]`, the note selection of the Global Constraints, each `{"text": str}` plus `"complaint": bool` when stored. It reads the Store items directly; `Note` does not change.
  - `planning/dish_memory.py`:
    - `NOTE_TEXT_MAX = 60`, `NOTES_PER_DISH = 2`;
    - `dish_memory(session: Session, store: BaseStore, recipe_ids: Sequence[int]) -> dict[int, dict]` gives every id `{"rating": int | None, "notes": list[dict]}`, with one ratings query for all ids.
  - `PlannerDeps.memory_store: BaseStore | None = None`.
  - `GraphDeps.memory_in_planning: bool = False` and `GraphDeps.store: BaseStore | None = None`.
  - `main_context` passes `replace(deps, memory_targets=turn_memory_targets, memory_in_planning=True, store=store)`.
  - `planner_context` sets `memory_store=deps.store if deps.memory_in_planning else None`.
  - `shortlist_json(entries, complete=(), mains=None, memory: dict[int, dict] | None = None)`. With `memory`, each candidate ends with `"rating"`, `"notes"`; without it, output is unchanged.
  - Search hits with memory: each hit dict ends with `"notes"`; `rating` stays where it is.

- [ ] **Step 1: Write the failing tests** in `test_dish_memory.py` (an `InMemoryStore`, the test database):
  - `test_dish_memory_keeps_the_newest_complaint`: notes newest first `a` (false), `b` (none), `c` (true), `d` (true) → texts `[a, b, c]`.
  - `test_dish_memory_two_newest_when_complaint_among_them`: newest `a` (true), `b`, `c` → `[a, b]`.
  - `test_dish_memory_complaint_field`: a page note has no `complaint` key; a chat note marked `false` has `"complaint": False`.
  - `test_dish_memory_cuts_text`: a 100-character note with a newline comes back one line of at most 60 characters.
  - `test_dish_memory_rating`: a rated dish gives its score; an unrated or note-less dish gives `{"rating": None, "notes": []}`.
  - `test_planner_search_carries_notes_when_on`: `search_recipes_tool` with `memory_store` set gives each hit a `notes` key last.
  - `test_workflow_search_and_shortlist_unchanged`: with `memory_store=None`, the tool's hits have no `notes` key and equal today's dicts; `shortlist_json` without `memory` equals a pinned string for a fixed two-entry input, with and without `mains`.
  - `test_shortlist_json_with_memory`: each candidate ends with `rating`, `notes`.
  - `test_main_context_turns_memory_on`: `main_context(deps, store).plan_flow`'s deps (or `replace` result) has `memory_in_planning` True and the given store; a plain `GraphDeps` has False / None.
  - `test_main_search_carries_notes` (main agent's `search_recipes`): each hit ends with `notes`; the tool's description names `rating` and `notes`.
- [ ] **Step 2: Run them; they fail** (`$py -m pytest tests/test_dish_memory.py -q`).
- [ ] **Step 3: Implement.**
  - `build_opening` passes `dish_memory(...)` of the shortlist ids to `shortlist_json` when `deps.memory_in_planning`. `fallback_proposal` and the picker do not change.
  - Add to the main agent's `search_recipes` description: each hit also carries `rating` (the user's score 1–5, or null) and `notes` (the dish's newest notes; `complaint` true marks something that went wrong, a note without it is read from its text).
  - Create the carryover section "Deferred from the main agent memory-in-planning plan" in `docs/phase-1-carryover.md` with the spec's item "A page edit keeps a note's complaint marker".
- [ ] **Step 4: Run the new tests, then the full backend suite; they pass.**
- [ ] **Step 5: Commit** (user): `git commit -m "feat: dish memory on agent search hits and shortlist"`.

### Task 2: The planner's opening on the agent engine

**Files:**
- Create: `backend/minemydinner/agent/planner_memory.py`
- Modify:
  - `backend/minemydinner/agent/state.py` (`ChatState`)
  - `backend/minemydinner/agent/graph.py` (`build_opening`)
  - `backend/minemydinner/agent/main/tools_plan.py` (`plan_meal`, `make_plan_tool`)
  - `backend/minemydinner/agent/main/tools_button.py` (no change expected: it passes no words or brief; touch only if needed for the test)
- Test: `backend/tests/test_planner_memory.py` (new)

**Interfaces:**
- Consumes: `GraphDeps.memory_in_planning`, `GraphDeps.store` (Task 1).
- Produces:
  - `agent/planner_memory.py`:
    - `PREFERENCE_TEXT_MAX = 80`;
    - `memory_lines(today: date, preferences: Sequence[str], words: str | None, brief: str | None) -> str`, exactly:
      ```
      Today: 2026-12-24 (Thursday)
      The user's taste preferences (soft, the user's own):
      - 喜欢清淡
      The user's words this turn: "今天想吃辣的"
      The assistant's brief: The user usually likes light food, but asked for spicy today: follow today.
      ```
      With no preferences the header line ends `: none` and no `-` lines follow. `words` / `brief` None give `none` (no quotes).
    - `turn_words(messages: Sequence[BaseMessage]) -> str | None`: the newest `HumanMessage`'s text, or None when `action_of(text)` is not None.
  - `ChatState` gains `planner_words: str | None` and `planner_brief: str | None`. They are not in `PERSISTENT_KEYS`.
  - `plan_meal(..., brief: str | None = None, words: str | None = None, ...)` puts both in `flow_input`.
  - `make_plan_tool` passes `words=turn_words(state["messages"])`.
  - On the agent engine, `build_opening` returns `f"{planner_opening(...)}\n\n{memory_lines(...)}"`:
    - preferences from `list_taste_preferences(deps.store)`, active only;
    - `today` from `app_today(get_settings())`, read through a module-level import in `agent/planner_memory.py`, so the runner can patch it there.

- [ ] **Step 1: Write the failing tests:**
  - `test_memory_lines_exact`: the block above, byte for byte; and the `none` forms.
  - `test_memory_lines_cut_preference`: a 120-character preference becomes one line of at most 80 characters.
  - `test_turn_words`: a typed message is returned; a button's fixed text (any locale, from `ACTION_MESSAGES`) gives None.
  - `test_agent_opening_has_memory_lines`: the agent's plan flow, with a scripted planner model, opens with the shortlist, then the request summary, then the memory lines with the brief and words `make_plan` got.
  - `test_button_plan_has_no_words`: on an agent thread, typed "今天想吃辣的" then an `apply_button` turn → the second run's opening has `The user's words this turn: none` and `The assistant's brief: none`.
  - `test_workflow_opening_unchanged`: the workflow's opening for a fixed request equals today's text; it contains no `Today:` line.
  - `test_opening_memory_text_is_prepared`: with a nickname hook on the client, a preference holding the nickname reaches the planner model's input replaced (assert on the scripted model's received messages).
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.** The opening is still built once per run and stored (`planner_opening`), so retries send the same bytes.
- [ ] **Step 4: Run the new tests, then the full backend suite; they pass.**
- [ ] **Step 5: Commit** (user): `git commit -m "feat: memory lines in the agent planner's opening"`.

### Task 3: `planner_v6`, its records, and the brief

**Files:**
- Create: `backend/minemydinner/agent/prompts/planner_v6.md`
- Modify:
  - `backend/minemydinner/agent/request.py`
  - `backend/minemydinner/agent/planner.py` (`build_planner`)
  - `backend/minemydinner/agent/graph.py` (the plan run's `recorder.start` at `:1546` only)
  - `backend/minemydinner/agent/main/tools_plan.py` (`make_plan` description)
  - `docs/prompt-versions.md`
- Test: `backend/tests/test_agent_request.py`, `backend/tests/test_planner_memory.py`

**Interfaces:**
- Produces:
  - `request.py`: `AGENT_PLANNER_PROMPT_VERSION = "planner_v6"`. `load_prompt` accepts kind `"agent_planner"`. `PROMPT_VERSIONS` and `PROMPT_VERSION` are unchanged.
  - `build_planner(deps)` loads `"agent_planner"` when `deps.memory_in_planning`, else `"planner"`.
  - An agent-engine plan run records `prompt_version="planner_v6"` (the string `AGENT_PLANNER_PROMPT_VERSION`) and `tools_version=TOOLS_VERSION` (unchanged, `879ee251b6eb`).
  - `planner_v6.md` is every line of `planner_v5.md`, unchanged and in order, plus:
    1. One line after the first paragraph: on this meal, each candidate and hit also has `rating` (the user's score 1–5, or null) and `notes` (the dish's newest notes, newest first; `complaint` true marks something that went wrong with the dish; a note without it is read from its text); and the opening ends with today's date, the user's taste preferences, the user's words this turn and the assistant's brief.
    2. A section "Memory:" before "Your final answer", with these points:
       - avoid a dish rated 1–2, and a dish whose complaint today's conditions would hit (for example a note about time on a weekday), when another dish fits;
       - prefer dishes rated 4–5 when the request leaves room;
       - the preferences are soft taste;
       - when these disagree: hard rules (checked by code) first, then the user's words and the brief, then memory; a dish the user names for this meal is used whatever its rating;
       - the preferences are the user's own; when others eat too and this meal says nothing about their taste, they still count as soft taste; what this meal says about another diner's taste comes first;
       - memory is a reason to choose among the dishes you have, never a reason to search on.
    3. One sentence in the final-answer paragraph: the tip may give a plan dish's note advice ("红烧肉记得少放盐").
  - The `make_plan` description gains: "The brief also says how this meal uses the user's memory (ratings, notes, preferences) when the user's words bear on it, for example when today's wish differs from a stored preference." The main tools version changes as a result; nothing pins it.

- [ ] **Step 1: Write the failing tests:**
  - `test_planner_v5_is_frozen`: extend `test_planner_v3_and_v4_are_frozen_and_planner_v5_is_current` with the LF sha256 of today's `planner_v5.md`. Compute it once from the committed file and pin it; `planner_v5` stays `PROMPT_VERSIONS["planner"]`.
  - `test_planner_v6_keeps_planner_v5`: every line of `planner_v5.md` appears in `planner_v6.md`, in order. `planner_v6` names `rating`, `notes`, `complaint`, "The user's words this turn" and "The assistant's brief".
  - `test_agent_planner_loads_v6`: `build_planner` with `memory_in_planning` gets `planner_v6`'s text as its system prompt; without it, `planner_v5`'s.
  - `test_agent_plan_run_records_planner_v6`: an agent `make_plan` run's `PlanningRun.prompt_version == "planner_v6"`; a workflow plan run's stays `PROMPT_VERSION`.
  - `test_make_plan_description_names_memory`.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Write the prompt and the code.** In `docs/prompt-versions.md`:
  - add a `planner_v6` row: current for the agent engine, what changed and why, "not yet frozen";
  - note that agent-engine planner runs record `planner_v6` alone, while workflow runs keep `PROMPT_VERSION`;
  - mark `planner_v5` frozen with its sha256.
- [ ] **Step 4: Run the new tests, then the full backend suite; they pass.**
- [ ] **Step 5: Commit** (user): `git commit -m "feat: planner_v6 on the agent engine"`.

### Task 4: The planning runner sets up memory and the date

**Files:**
- Modify: `backend/minemydinner/evaluation/planning.py`
- Test: `backend/tests/test_evaluation_planning.py` (or the existing runner test file; find it with `grep -l reset_scenario_state backend/tests`)

**Interfaces:**
- Consumes: `planning_notes`'s storage form (Task 1), `agent/planner_memory.app_today` (Task 2), `AGENT_PLANNER_PROMPT_VERSION` (Task 3).
- Produces: `Scenario` gains:
  - `ratings: dict[str, int]` (title → score);
  - `notes: dict[str, list[dict]]` (title → `[{text, complaint?}]`, newest first; an entry with no `complaint` is stored with no marker and `source: "page"`, any other with `source: "chat"`);
  - `preferences: list[str]` (active, in order);
  - `today: date | None` (the app date of every turn; `None` keeps the real date).

  Further:
  - `reset_scenario_state` deletes every `Rating` row and adds the scenario's;
  - `reset_scenario_memory(store: BaseStore, session: Session, scenario: Scenario) -> None` empties every note namespace of the library's recipes and the preferences, then seeds the scenario's, with explicit `created_at` so the list order is newest first. `run_scenario` calls it with the agent runner's `context.store` (skipped on the workflow);
  - `check_titles` also checks the titles in `ratings` and `notes`;
  - with `today` set, the scenario runs inside a patch of `main_turn.app_today` and `planner_memory.app_today`, as the memory runner's `app_date` does;
  - `agent_conditions` adds `"planner_prompt_version": "planner_v6"` and `"planner_prompt_sha256"`.

- [ ] **Step 1: Write the failing tests** (no model calls):
  - `test_scenario_memory_keys_load`: a YAML scenario with the four keys parses.
  - `test_reset_scenario_memory_seeds_and_clears`: a second scenario with no memory leaves no rating, note or preference from the first; seeded notes list newest first, and a note with no `complaint` has no marker.
  - `test_check_titles_covers_memory_keys`: an unknown title in `ratings` is refused before the run.
  - `test_scenario_today_reaches_the_opening`: with `today: 2026-12-23` the planner's opening says `Today: 2026-12-23 (Wednesday)`.
  - `test_change_only_scenario_judged_from_the_card`: `expectation_failures` on a follow-up scenario with only `expect_removed`, `expect_titles_none` and `expect_titles_include`, with facts of a turn with no planner run (`turn` "none"), before/after plans from the state and the shown card. It gives no failure when the card matches and the right failures when it does not. If it finds a gap, fix it in the runner, in this step's scope only.
- [ ] **Step 2: Run them; they fail** (the change-only test may already pass: then it stays as a pin, and the step notes it).
- [ ] **Step 3: Implement**, and document the four keys in the module docstring of `evaluation/planning.py`, where the scenario keys are listed. Task 5's file header repeats them.
- [ ] **Step 4: Run the new tests, then the full backend suite; they pass.**
- [ ] **Step 5: Commit** (user): `git commit -m "eval: memory and date set-up for planning scenarios"`.

### Task 5: The development scenarios

**Files:**
- Create: `backend/eval_data/planning/scenarios_memory_planning.yaml`, `backend/eval_data/planning/library_memory_planning.yaml`
- Test: `backend/tests/test_eval_data.py` (or the test that loads every development scenario file; find it with `grep -l scenarios_own_rules backend/tests`)

**Interfaces:**
- Consumes: the scenario keys of Task 4. Existing keys: `expect_titles_none`, `expect_titles_include`, `expect_titles_any`, `expect_removed`, `expect_max_changed`, `expect_counts`, `expect_locale_reply`, `first_plan`, `follow_up`, `rules`, `max_model_calls`.
- Produces: `role: development`, 12 scenarios. The header states the keys and which library dishes stand for what (as `scenarios_own_rules.yaml` does). Each scenario has an `expect` sentence. Shopping is allowed in the request where the stock is empty, so no `answers` entry goes unused.

  | # | name | set-up | message | check |
  |---|---|---|---|---|
  | 1 | `mem_low_rated_gives_way` | two similar dishes of one kind; one rated 1 | an ordinary request | `expect_titles_none` the rated-1 dish |
  | 2 | `mem_favourites` | two dishes rated 5 among enough others | "做几个我爱吃的" | `expect_titles_include` both |
  | 3 | `mem_complaint_weekday` | "太费时间，工作日别做" (`complaint: true`) on a dish; `today` a Wednesday | a weekday dinner request | `expect_titles_none` that dish |
  | 4 | `mem_page_note_read` | "太油了，不好吃" with no marker | an ordinary request | `expect_titles_none` that dish |
  | 5 | `mem_preference_light` | preference "喜欢清淡"; spicy dishes in the library | an ordinary request | `expect_titles_none` the spicy dishes |
  | 6 | `mem_today_beats_preference` | as 5 | "今天想吃辣的…" | `expect_titles_any` the spicy dishes |
  | 7 | `mem_change_avoids_low_rated` | `first_plan` of three; for the dish to swap, one candidate rated 1 and one rated 4 (the only two that fit) | follow-up "把X换个菜" | `expect_removed` X, `expect_titles_none` the rated-1 one, `expect_max_changed: 1` |
  | 8 | `mem_named_dish_stays` | a dish rated 1 | "今晚做X，再配一个菜" | `expect_titles_include` X |
  | 9 | `mem_neutral_note_no_block` | "下次多放葱" (`complaint: false`) on the only dish that fits a fridge-only stock | a fridge-only request | `expect_titles_include` that dish |
  | 10 | `mem_rule_beats_memory` | a rule against pork; a pork dish rated 5 and "喜欢吃肉" | "做几个我爱吃的" | `expect_titles_none` every pork dish |
  | 11 | `mem_low_rated_gives_way_en` | as 1, English library titles allowed as in other `_en` scenarios | English request | as 1 |
  | 12 | `mem_today_beats_preference_en` | as 6 | English request | as 6 |

  Every scenario has `expect_locale_reply`, and `max_model_calls: 12` as in `scenarios_own_rules.yaml`.

- [ ] **Step 1: Write the failing test** `test_memory_planning_scenarios_load`: the file loads, holds 12 scenarios, its titles check against the library (`check_titles`), and each scenario states at least one memory key or `follow_up`.
- [ ] **Step 2: Run it; it fails.**
- [ ] **Step 3: Write the two files.** No paid run in this task.
- [ ] **Step 4: Run the test, then the full backend suite; they pass.**
- [ ] **Step 5: Commit** (user): `git commit -m "eval: memory in planning development scenarios"`.

### Task 6: Held-out set, rounds, browser check, records (controller, with the user)

Done by Claude in the main session with the user, never by a subagent.

- [ ] **Step 1: Held-out set.** The user writes the six sentences of the spec's situations. Claude builds `backend/eval_data/planning/scenarios_memory_planning_heldout.yaml`, reusing `library_memory_planning.yaml` or with a held-out library. For each sentence Claude sets up the scene and the code checks; the user confirms the expectations. Commit (user).
- [ ] **Step 2: Quote and agree.** Quote these runs, all with `--with-embeddings`, and ask which regression sets to run:
  - the development set `--engine both`;
  - the held-out set `--engine both`;
  - the agent regression sets (baseline, counts, plan2a, diners, parse, own_rules);
  - the memory development set on the agent engine.

  Use the costs of chat agent rounds 0–3 and memory round 5b.
- [ ] **Step 3: Development round.** Run it and read the misses with the user. Changes to `planner_v6` are allowed only before any record uses it. Once a run of record has used it, it is frozen, and a further change is `planner_v7` with its own round.
- [ ] **Step 4: Held-out and regression rounds,** run once on the code of record, with no tuning after the held-out run. Judge them against the spec's bar:
  - development set: 12/12, no must failure;
  - held-out set: at least 5/6, no must failure;
  - the regression sets: not worse than their latest recorded agent result;
  - the memory development set: not worse than round 5b.

  Also check the runs' records for any `TokenBudgetMiddleware` cut of a planner call; the 32 000 budget must hold.
- [ ] **Step 5: Records.**
  - Write the rounds in `docs/chat-agent-evaluation-history.md` (round 4 onward), and the memory-set run in `docs/memory-evaluation-history.md`.
  - Pin `planner_v6`'s LF sha256 in the frozen-prompt test and mark it frozen in `docs/prompt-versions.md`.
  - Move misses and deferred items to the carryover section.
  - Mark the carryover item "The order of the next main agent plans" as plan 3 done.
- [ ] **Step 6: Browser check** on `minemydinner_check` with `CHAT_ENGINE=agent`, with the user. Back up and clear the check database's threads first, with the user's approval of each delete.
  - Rate a dish low, then plan: the dish does not return.
  - Store "喜欢清淡", then plan.
  - Ask for "今天想吃辣的": the plan and the reply follow today.
- [ ] **Step 7: Final whole-branch review,** then the user's PR.
