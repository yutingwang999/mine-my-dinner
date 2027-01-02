# Local Development

How to start the app locally and how to inspect the evaluation data in the database.

All commands are for PowerShell and start from the repository root unless a step says otherwise.

## Services

| Service | Address | Started by |
|---|---|---|
| Postgres | `127.0.0.1:15433` | Docker container `minemydinner-db` |
| Backend (FastAPI) | `http://127.0.0.1:8000` | uvicorn |
| Frontend (Next.js) | `http://localhost:3000` | `npm run dev` |

Check which ports are already in use before starting anything:

```powershell
Get-NetTCPConnection -State Listen -LocalPort 8000,3000,15433 -ErrorAction SilentlyContinue
docker ps
```

## Configuration

The app reads its settings from environment variables, loaded from `.env`. Copy `.env.example` to `.env` and fill in the values. Never commit `.env`.

`CHAT_ENGINE` (`workflow` by default, or `agent`) picks the engine of new chat threads: the planning workflow, or the main agent (one tool-calling agent, `backend/minemydinner/agent/main/`). It is read when a thread is created, and a thread keeps the engine it was created with, so changing the setting never moves an existing thread. Only a thread created while `CHAT_ENGINE=agent` runs on the main agent; restart the backend after changing it. The main agent's model calls use the task `chat_agent` in `backend/config/models.yaml` (`chat_agent_eval` in the planning evaluation). Its per-turn limits are constants in `agent/main/engine.py`, not settings: `MAIN_MODEL_CALL_LIMIT` (8 model calls), `MAIN_TOOL_CALL_LIMIT` (12 tool calls) and `MAIN_INPUT_TOKEN_BUDGET` (32000 input tokens for one model call). A turn that a limit ends gets a fixed reply.

## Python interpreter

Use the interpreter set by `python.defaultInterpreterPath` in `.vscode/settings.json`. Read it into a variable in each new terminal:

```powershell
$py = (Get-Content .vscode/settings.json -Raw | ConvertFrom-Json).'python.defaultInterpreterPath'
$env:PYTHONNOUSERSITE = "1"
$env:PYTHONUTF8 = "1"
```

The backend and evaluation commands below use `$py`.

## Start the app

### 1. Database

```powershell
docker compose up -d
```

The container also creates the `minemydinner_test` database, which tests and checks against the real app use.

### 2. Backend

```powershell
cd backend
& $py -m alembic upgrade head      # only after new migrations
& $py -m uvicorn minemydinner.main:app --host 127.0.0.1 --port 8000
```

Restart the backend after every backend code change.

### 3. Frontend

In a second terminal:

```powershell
cd frontend
npm run dev
```

Open `http://localhost:3000`. The frontend hot-reloads, but new message keys need a hard refresh (Ctrl+F5).

The review queue lives only in browser memory. Save or finish open drafts before reloading the page or restarting the frontend.

## Model-facing snapshots

`backend/tests/test_tool_snapshots.py` checks that what models see stays byte for byte the same: every model-facing tool spec and schema and the pinned tool and schema versions (`backend/tests/snapshots/specs.json`, compared in fresh processes in more than one import order), and key tool results, the planner's openings and the main agent's context block (`backend/tests/snapshots/results/*.txt`).

Rewrite a snapshot only when a change to what models see was accepted. Never rewrite one to make a refactor pass. Run from `backend/`:

```powershell
cd backend
& $py -m tests.snapshots --write-specs     # rewrites specs.json in the app's import order
$env:MMD_WRITE_SNAPSHOTS = "1"
& $py -m pytest tests/test_tool_snapshots.py -q     # rewrites the result files; each written one fails with "snapshot written"
Remove-Item Env:MMD_WRITE_SNAPSHOTS
& $py -m pytest tests/test_tool_snapshots.py -q     # now passes
```

The pinned versions live in `VERSIONS` in `backend/tests/snapshots.py`; `--write-specs` does not change them. Read the diff of every rewritten file before committing it. The snapshot files are marked `-text` in `.gitattributes`, so a checkout never changes their line endings.

## Evaluation data

Each saved review writes one row to `extraction_logs`: the input text, the model output, the user's corrected result, the model name, and the prompt version. Each model call writes one row to `llm_calls` with its task, tokens, cost estimate, latency, and success.

### Query the tables directly

These queries only read data.

List the evaluation samples:

```powershell
docker exec minemydinner-db psql -U postgres -d minemydinner -c "SELECT id, model_name, prompt_version, user_corrected->>'lang' AS lang, user_corrected->>'title' AS title, cardinality(image_files) AS images, created_at FROM extraction_logs ORDER BY id;"
```

Show one sample in full (replace `5` with the id):

```powershell
docker exec minemydinner-db psql -U postgres -d minemydinner -c "SELECT input_text, jsonb_pretty(model_output), jsonb_pretty(user_corrected) FROM extraction_logs WHERE id = 5;"
```

Summarize model calls by task and model:

```powershell
docker exec minemydinner-db psql -U postgres -d minemydinner -c "SELECT task, model, count(*) AS calls, sum(CASE WHEN success THEN 1 ELSE 0 END) AS ok, round(sum(cost_estimate), 4) AS cost_usd FROM llm_calls GROUP BY 1, 2 ORDER BY 1, 2;"
```

### Score the samples

Run from `backend/`, with `$py` and the environment variables set as above:

```powershell
cd backend
& $py -m minemydinner.evaluation.export --out data/eval.jsonl
& $py -m minemydinner.evaluation.run --input data/eval.jsonl
```

`export` writes every log that holds a user correction to a JSONL file. `run` reports ingredient F1, amount accuracy, amount type accuracy, fabrication rate, and valid JSON rate, plus each model's call count, success rate, cost per item, and latency from `llm_calls`.

`data/` is listed in `.gitignore`. Keep exported files there, because evaluation data from real recipes must never enter the repository.

### Planning evaluation

The planning evaluation runs fictional scenarios against the test database with real models, so each run costs money; run it only on purpose. Its scenarios and fictional recipe libraries are hand-written and committed in `backend/eval_data/planning/`:

- `scenarios_baseline.yaml` with `library.yaml`: the fixed baseline set, kept unchanged so results compare across plans.
- `scenarios_plan2a.yaml` with `library_extended.yaml`: scenarios for the planner-efficiency features.
- `scenarios_counts.yaml` with `library_extended.yaml`: meat and vegetable bounds ("至少" / "最多"), the implied side, and the next-action buttons' messages (added in plan 2a Task 11; these scenarios took no part in earlier tuning). A scenario with `follow_up` sends a second user message on the same thread; the second turn is the one scored, and `expect_first_reasons` checks why the first turn stopped.
- `scenarios_diners.yaml` with `library_diners.yaml`: the plan 2b development set (several diners, saved friends, guests, nicknames, ask-first answers, plan again after an allergen confirmation). Claude wrote it; during plan 2b it was used while building, and tuning against it happened only in plan 2b Task 12 with the user's approval of each round. Since plan 3b-1 it is a regression set (`role: regression`).
- `scenarios_heldout.yaml` and `scenarios_heldout_core.yaml` with `library_diners.yaml`: the plan 2b held-out sets, whose requests the user wrote; regression sets since plan 3b-1.
- `scenarios_revise.yaml` with `library_revise.yaml`: the plan 3b-2 development set (follow-ups on a plan: drops, replaces and adds, ambiguous messages, one-meal avoidances and taking one back, a condition and a count in one message, changes that can be done only in part, a must-use ingredient, a reference that matches no dish, a message after a button, buttons after a failed change, messages that are not about the plan, people). Plan 3b-2 Task 10 rewrote it for the two layers below, with new follow-up sentences. Its header defines every follow-up key; every key is also in `Scenario` (`evaluation/planning.py`).
- `scenarios_revise_heldout.yaml` with `library_revise.yaml`: the plan 3b-1 held-out set, a regression set since plan 3b-1b. `scenarios_revise_heldout2.yaml` with `library_revise2.yaml`: the plan 3b-1b held-out set.
- `scenarios_own_rules.yaml` with `library_own_rules.yaml`: the plan 2b development set for the user's own rules (an allergy or rule stated with a meal request or a change: peanut, pork, shrimp on a plan and added by hand, beef, a meal avoidance, an English sesame allergy, a note on a dish, a diet word). It adds one field, `expect_no_memory`, checked on the agent engine only (the thread has no memory line). Run it with `--engine both`; on the agent engine the graders count an allergy the agent offered.

Each file states its role in a top-level `role:` key (`development`, `regression`, or `held-out`); the table of all sets, their roles, and when a role changed is at the top of `docs/planning-evaluation-history.md`. A held-out set runs only once its plan's code is final. What it shows is recorded in the history and the carryover; nothing (code, prompts, tests, or the development set) is tuned against it, and no request from it may be copied into prompts, tests, or the development set.

Scenario keys for diners (plan 2b):

- `friends`: saved friends, `[{name, rules: [{type, allergen?, ingredient?, text?}]}]`. Before each scenario the runner deletes every diner except the user (with their rules) and creates these; the user's own rules come from `rules`, as before.
- `request_style`: `ask_first` or `plan_then_adjust` (the default).
- `answers`: replies to the questions the assistant asks (the ask-first question, or a contradiction question), in order. A question with no answer left stops the scenario (`note: stopped at a question: question`).
- `diners_answer`: how the runner answers the diner card. Absent or `accept`: the card's preselection, every proposed rule ticked for this meal only (on the selected rows and the guests), and "none" (no dietary limits) for the unmatched people. A mapping replaces single parts of that: `selected` (names and `me`; the proposed rules of each selected row are ticked), `guests` (`[{name, rules, save}]`, rules in the `friends` format), `others` (an integer), `others_answer` (`none` or `unsure`).
- `expect_card`: absent, the card is not checked, but a card that appears is still answered (by `diners_answer`, default accept) and the scenario goes on. `false`: a card appearing in any turn is a mismatch. A mapping: a card must appear, and the first card is checked on the parts given: `preselected` (names and `me`; exactly these rows selected), `others`, `nudge`, `diet_words` (some row or guest shows the diet-word hint), `guests` (`[{name?, allergens?, avoid?: [{name, kind?}], diet_words?}]`; each listed guest must be a different guest on the card with at least these values, and a left-out `kind` accepts either), and `self_proposed` (`[{allergen? | ingredient?}]`, proposed rules on the user's row).
- `expect_rules_applied` / `expect_rules_not_applied`: `[{who: name | me | guest, allergen? | ingredient?}]`, checked against the rules of the planning context of the judged (last) turn. An ingredient matches a dictionary entry by any of its names or aliases, or a text rule by its wording.
- `between_turns`: `[{confirm_allergens: {name, allergens: []}}]`, database actions done after the first turn and before `follow_up` (so it needs `follow_up`). It confirms the allergens of an unmatched recipe line's name the way the dictionary page does (`resolve_allergens`): a new user entry with those allergens, and matching unlinked lines linked to it. A name some entry already owns is refused. The next scenario's reset undoes it (the user entries are removed and their lines unlinked again), so scenarios do not depend on their order.

Follow-ups on a plan are judged in two layers (plan 3b-2 design, section 6):

- What must never be wrong is checked in code on every scenario of every set (`must_failures` in `evaluation/revise_eval.py`; each failure starts with `must:`, is listed in the scenario's `must_failures`, and also makes the scenario not as expected): no locked dish removed without its quote (from the turn's own message, and acted on by the frame), a diner rule or this meal's avoidance (stock, cookware and the time limit never move a locked dish); no dish removed or added that the scenario does not allow; the counts the message stated are met (unless the reply says a part bearing on a stated count could not be done); no dish that breaks a diner rule or this meal's avoidance stays; no "not in the library" for a library dish (its title, or a name inside exactly one title, such as 小白菜 for 清炒小白菜); no "0 道菜" / "0 dishes"; an unmet wish the change path recorded is said; no internal words shown (the plan-line marks such as `LOCKED`, dish ids, "Diner N"). A check that needs what only the change path records (the frame, the reading, the outcome) applies only where it was recorded, so the older new-plan sets get the checks that apply to them.
- What is acceptable is stated by the scenario's keys, with `expect_any_of` where a sentence has more than one reasonable reading. Which dishes may change comes from `expect_removed`, `expect_removed_any`, `expect_max_changed`, `expect_unchanged` and `expect_titles_include`, with the frame the run recorded: named removals (and dishes the frame found breaking the new request) may go; with no named removal, the dishes the frame let go (drops, replaced dishes, choice candidates); titles in `expect_titles_include` may not go; `expect_unchanged: true` lets nothing go or come; no more new dishes come in than the frame made room for. A scenario with none of these keys is checked only by the other must checks. New plans are not judged on which dishes changed.
- A follow-up that ends with a question other than the empty-plan question and the which-dish question, while the scenario's keys accept a change (`change_allowed`; not when they expect a question, `expect_route: other`, or the plan kept with no new version), is an unnecessary question: counted apart (`unnecessary_question`), never a failure by itself.
- `expect_route` is what the turn was taken as: a follow-up on a plan is read, and the reading's kind stands for the route (`change` and `people`: `revise`, `new_meal`: `plan`, `other`: `other`); a first message keeps the route model's answer. The values are `plan`, `revise` and `other`; the removed choice card's keys (`expect_choice_card`, `choice_answer`) and the route `unsure` are no longer accepted, and a scenario that sets one fails to load.
- `expect_some_next_action: bool`: true, the judged turn's shown card offers at least one next action (any kind); false, it offers none. (`expect_next_actions` names actions that must all be offered.)
- `button_before: <action>` presses that next-action button of the newest card after the first message, before `first_plan` and the follow-up, so the follow-up is a message after a button (it needs `follow_up`; a card that does not offer it stops the scenario, not as expected).

Turns on the agent engine (`--engine agent` or `both`) are judged with the same scenario keys. The judged turn's facts come from the tools the main agent called in it, read from the thread's messages (`evaluation/agent_turn.py`); the workflow's judging is unchanged.

| Tools called in the turn | Turn kind | Route |
|---|---|---|
| `make_plan` (with or without others) | `plan` | `plan` |
| else `change_plan` (also with `confirm`; `confirm_conflicts` in runs before `main_v5`), `change_conditions`, `change_counts`, `change_diners` or `apply_button` | `revision` | `revise` |
| else | `none` | `other` |

- "Called" means attempted, whatever the result (refused, failed, no-op, or arguments that could not be read). A button turn is recognized by the `apply_button` call that code injects. A plan turn is judged on the planner's run; a revision on the agent's own turn record (passed, and the checks below).
- A question is a card that pauses the turn (as on the workflow), a `make_plan` result with status `needs_answers`, or a turn that called none of the tools in the table and whose last reply holds `？` or `?` (a question "by text"). A turn that called one of those tools asks by text in no case. As on the workflow, `expect_question` on a follow-up also needs no new plan version.
- Stated counts on a revision are read from the last plan or change result that reports them: any non-zero `count_gaps` or `count_surplus` is a must failure, unless `target_from_defaults` is true. A result with gaps or surplus also carries `candidates` and `surplus_dishes` for the agent; the checks do not read them.
- A gap nothing can fill is judged by code facts (`agent_gap_unfillable`): when the last gap result has only empty candidate lists and the turn offered a condition button, the plan is judged not passed and neither the stated-counts must failure nor `gap_left_unfilled` applies.
- A plan left short without a question is a miss on every agent turn that made no `make_plan` call: `gap_left_unfilled`, when the last change or rule result (`save_rule`, `offer_allergy`) that reports `count_gaps` has a non-zero gap, the turn did not pause on a card, and the reply holds no `？` or `?`. Gaps against a default target count. It is not a must failure; on a stated count the must failure above is given too. A card counts as a pause whether or not it was answered and the turn went on. A saved run records the pause as `paused_on_card`; for a run saved before that, re-judging reads it from the entry's transcript (what its last turn asked). A turn whose plan the guarantee check put back, or that a limit ended (the fixed reply), is not checked.
- A turn that offered a button (`offer_action`) and made no card of its own shows a copy of the current plan. That card is not the turn's: the unmet wish is not read from it, and the saved turn record's `final_plan` is null. Its buttons are still checked as the ones shown.
- A locked dish removed on a revision is excused only when `expect_removed` or `expect_removed_any` names it (also inside `expect_any_of`, and also on a turn with a follow-up diner card); there is no reading to quote.
- Tool checks: `expect_tools_not_called` (below), and on every agent turn a `search_recipes` call made after a `make_plan` result with status `no_plan` had been seen (a later model message) is a failure. The development sets put `expect_tools_not_called: [change_counts]` on follow-ups whose message states no count; a follow-up that does state one has a `# counts stated:` comment.

Skipped on agent revisions, because the agent records nothing that corresponds:

- the frame's bound counts;
- "not in the library" said for a library dish (read from the workflow's change record);
- the recorded unmet wish (`expect_wish_unmet` is still judged, from the card and the code-written sentences, and on a revision also from the tools: a turn that called `change_plan`, got only `unchanged` results with a non-empty `refused`, and made no card with any change or rule tool (no `changed` result) counts as the wish said; re-judging a saved run reads this from its saved tool results; a wish worded only in the agent's own reply is not detected otherwise);
- the frame and reading parts of the allowed changes (the scenario's own keys decide);
- the stated counts, when no plan or change result reports them;
- the codes of `expect_any_code` that only the workflow writes (`not_in_library`, `not_done`, `breaks_rule`, `unfilled`, `removed`), at the top level and in `expect_any_of` entries, on every agent turn: the codes left are judged, a list left empty is not checked, and `expect_any_code` is recorded as skipped. An `expect_any_of` entry left with no key is dropped; with every entry dropped, `expect_any_of` is not checked and is recorded as skipped. Loading refuses an `agent_expect` that only removes these codes (the scenario's own codes are all among them, and its replacement names no other).

On any agent turn that made no planner run (a revision, an answer, or a `make_plan` that returned `needs_answers`), the favourites keys (`expect_favourites`, `expect_favourites_left_out`) are not judged and are recorded as skipped (`favourites`).

`expect_request_kept` reads the planner run's parsed request on a plan turn and the thread's current request otherwise. With no request on the thread it is skipped, not failed, also inside `expect_any_of` entries. A plan turn whose `make_plan` returned `needs_answers` makes no planner run, so it has no request to read and the key is skipped there too, even when the thread holds a request. Of the skips, `summary.json` records only `stated counts`, `expect_request_kept`, `expect_any_code`, `expect_any_of` and `favourites` by name (`skipped_checks`).

Scenario keys for the agent engine (also defined in the header of `scenarios_revise.yaml`):

- `expect_tools_not_called: [tool names]`: the judged turn must not call these main agent tools. The workflow never reads it.
- `agent_expect: {expect_...: value}`: `expect_*` keys that replace the scenario's own on the agent engine, for every check. Only for a difference from the workflow that the user approved.
- `agent_why`: the approval and its date; required with `agent_expect`, and refused without it.

Two automatic checks run on every scenario and count as mismatches:

- `nickname sent`: a saved friend's nickname (from `friends`) in any model-bound message, that is the content and tool-call arguments of the non-system `messages` of every `model_call` event (route, parse, and planner) of every planning run of the thread. System prompts are skipped: they are fixed text the nickname replacement leaves as written, and their examples hold names. An occurrence inside a longer food word ("鱼" in "鲈鱼") does not count, the same rule the nickname replacement follows. A guest saved as a friend on the card is not checked: the parse saw their name as a guest's before the card, which the design accepts.
- `label shown`: a "Diner N" label (`diner` and a number, with or without a space, any case) in what the user sees: every assistant message of the thread, every diner card shown, and the final plan.

Each scenario records `card_shown`, `cards_shown` (cards over every turn; a "plan again" follow-up should not show a second one, since it reuses the settled diners and asks again only when a friend in them was deleted), and, in `results.jsonl` only, the first card's value (`card`; it holds names).

Friends' names in the exports are an accepted exception: the evaluation friends are fictional scenario data, `results.jsonl` (git-ignored) holds the first card with their display names, and a failure string in `summary.json` may name one (for example "rule not applied: Alex"). The rule that no saved nickname appears in any evaluation export is about model-bound text and the planning records of real users; the model-bound messages in an export are still checked by `nickname sent`.

Run from `backend/`, with `DATABASE_URL` pointing at the test database (the script refuses the main database and a non-empty test database):

```powershell
cd backend
$env:DATABASE_URL = (& $py -c "from minemydinner.settings import Settings; print(Settings().test_database_url)")
& $py -m minemydinner.evaluation.planning --scenarios eval_data/planning/scenarios_baseline.yaml --library eval_data/planning/library.yaml
Remove-Item Env:DATABASE_URL
```

Options:

- `--no-shortlist` runs the planner without the code-built shortlist, for comparison.
- `--with-embeddings` computes embeddings for the fictional recipes after loading them, so meaning-based search is tested too (a few cheap embedding calls, counted separately).
- `--engine {workflow,agent,both}` picks the chat engine the scenarios run on: `workflow` (the default), `agent` (the main agent, its model calls on the task `chat_agent_eval`) or `both` (each scenario on each engine, in one run folder, with the metrics and scenarios of each engine under `engines` in `summary.json`). A check-only scenario runs on each engine, so it runs twice with `both`.
- `--agent-model <catalog name>` runs the main agent's `chat_agent_eval` task on that tool-calling catalog model, with no fallback. It only matters when the agent runs (`--engine agent` or `both`). The planner that the agent starts for a new meal keeps the task `planning_eval`, whose model `--planning-model` sets.
- `--planning-model <catalog name>` runs the whole `planning_eval` task (route, parse, and planner) on that catalog model, with no fallback, so models can be compared. Only tool-calling catalog models in `backend/config/models.yaml` are valid; an unknown name exits with an error that lists them. Production defaults are not changed. The run id then ends with the model name, and `summary.json` records it in `conditions.planning_model` (the configured default when the flag is absent).

`MMD_MAIN_PROMPT_VERSION` (an environment variable, for the evaluations only) runs the main agent on another prompt version, such as a new one before it becomes the default: `$env:MMD_MAIN_PROMPT_VERSION = "main_v5"` (the version before `main_v6`) before the run, `Remove-Item Env:MMD_MAIN_PROMPT_VERSION` after it. Unset or empty, the default in `backend/minemydinner/agent/request.py` (`MAIN_PROMPT_VERSION`) is used. It is read once, when the code is imported; a version with no file in `backend/minemydinner/agent/prompts/` stops the import with a `ValueError`. It reaches the memory evaluation too. `summary.json` records the version used and the sha256 of its file, so a run on the override is told apart from one on the default. Do not set it for the app.

The script refuses to start when the working tree has uncommitted changes (run folders excepted; new schema archive files written by a run do not count, commit them with the round), so every run belongs to one commit.

Each run writes a folder `backend/eval_data/planning/runs/<run id>/`, where the run id is `<UTC time>-<scenario set>-<shortlist|no-shortlist>-<vectors|no-vectors>` (with `-agent` or `-both` added after the `<vectors|no-vectors>` part when `--engine` is not `workflow`, then `-<planning model>` when `--planning-model` is given and `-<agent model>` when `--agent-model` is given):

- `summary.json` (committed): conditions (commit, data file hashes, the prompt version label, the version of each prompt and the SHA-256 of each prompt file in use, each prompt's length in characters as `load_prompt` reads it (`prompt_lengths`), the tool version, `schema_versions`, models and prices, settings; see `docs/prompt-versions.md`), metrics by area, and each scenario's metrics. It holds no model text. `conditions.schema_versions` has one fingerprint per model surface: `planner` and `pick` (the tools versions, also kept as `tools_version` and `pick_tools_version`), `route`, `parse` and `follow_up` (the structured-call schemas).
- `transcripts.md` (git-ignored; written when a scenario ran turns): per scenario, each engine's turns as `User:` and `Assistant:` lines, the questions asked and the newest card's dishes after each turn, with the engines side by side in one table when the run used `both`. It holds the user's and the model's text, so it stays on the machine.
- `results.jsonl` (git-ignored): each scenario's full planning record and model calls, including model output. The record's events include the route and parse model calls (`step` is `route`, `parse` or `planner`) as well as the planner's; a "plan again" turn reuses the previous parsed request and has a `parse_reused` event in their place; the metrics in `summary.json` count `llm_calls` rows and are not affected by these events. `planning_runs` lists every planning run on the scenario's thread in order (two for a `follow_up` scenario); `planning_run` is the last one. Keep a private copy outside Git if the run matters.

A run folder holds no copy of the prompts or the tool and answer schemas. To see what a run used:

- A prompt: `conditions.prompt_versions` names each version; the text is in `backend/minemydinner/agent/prompts/` (used versions are frozen). `conditions.prompt_files` has the SHA-256 of each file, and `git_commit` the commit.
- A schema or tool set: `conditions.schema_versions.<surface>` is the fingerprint, and the file `backend/eval_data/planning/schemas/<surface>_<fingerprint>.json` (committed) holds exactly the content it is computed from. A run writes the file only when it does not exist yet. Hashing a file's content again gives the fingerprint in its name. Older summaries carry only `tools_version` and `pick_tools_version`: look up `planner_<tools_version>.json` and `pick_<pick_tools_version>.json`. The `revise_*` files archive the retired revise step's answer schema; their names are the old versions, which were hashed over more than the file holds.

A saved run can be judged again against the current scenario files, to check an expectation change without a model call (it opens no database and writes nothing):

```powershell
cd backend
& $py -m minemydinner.evaluation.rejudge eval_data/planning/runs/<run id> --scenarios eval_data/planning/scenarios_diner_changes.yaml --library eval_data/planning/library_revise.yaml
```

It prints the scenarios whose result changed, with their failures, then the number re-judged, changed and not re-judged. It reads each scenario's `judge_inputs` in `results.jsonl`, so a run made before they were saved cannot be re-judged, and check-only scenarios have none. The diner card, rule, memory and nickname checks were computed during the run from the database and keep their saved result, so a change to their keys needs a new run. It exits with 2 when a file cannot be read.

How to read the metrics in `summary.json`:

- `model_time_ms` is the sum of one scenario's model-call latencies. `wall_ms` is the scenario from start to finish, with database and tool time included. `per_call_ms` covers the individual model calls (`planning_eval` task), not scenarios.
- Latency is reported as avg, p50, and p95 (nearest rank); wall time also has the max. Cost and tokens have totals and per-scenario averages.
- Metrics come in three groups: `all`, `expect_plan` (scenarios that should end with a plan), and `expect_stop` (scenarios that should stop early with a reason). Check-only scenarios are in no group; their pass count is `metrics.checks`.
- Compare aggregates only between runs of the same scenario set. When the sets differ, compare same-named scenarios.
- `metrics.roles` lists the role of the scenario file (its top-level `role:` key: `development`, `regression` or `held-out`; `unset` when the file states none). `outcomes.as_expected_by_role` gives `as_expected` per role, so a regression set never counts toward the held-out rate; scenarios with `deferred_to` are counted apart in `outcomes.deferred`.
- `revisions` covers the change turns (since plan 3b-2 the reader, frame and picker path; a turn whose run records `revision`; before it, the revise step): `pass_rate` (the share that made a new version), `locked_removed` (locked dishes removed without their quote, rule or avoidance; target 0; also a must check), `avg_changed`, and `avg_turn_model_calls` / `max_turn_model_calls` (the model calls of each change turn; target at most 2.5 on average and 7 at most; when a next-action button follows a follow-up change, that change counts as a change turn too, and the scenario lists its calls in `earlier_revise_calls`).
- `two_layers` (plan 3b-2): `must_violations` (must lines over every scenario, deferred ones included; one fault gives one line where cheap; target 0) and `must_violation_scenarios` (scenarios with at least one); only the judged turn is must-checked, so with `button_after` the follow-up before the button is not (the thread's shown texts are); `unnecessary_questions` over `change_allowed_follow_ups` (the rated follow-up scenarios whose keys accept a change), with `unnecessary_question_rate` (target at most 0.2).
- Runs with agent-engine outcomes also have `text_questions` (turns that asked by text) and `skipped_checks` (check name to number of runs) in each metrics group, and `agent_tools` (the judged turn's calls in order), `question_by_text` and `skipped_checks` on each agent scenario entry. A workflow-only run has none of these keys. `route_as_expected` compares the engines directly.
- `change_path` (plan 3b-2): `reader_calls`, `picker_calls` (each model call of the picker), `picker_attempts` and `frame_ignored` (parts of a reading the frame builder set aside, such as a dish id not in the plan), over every run of every scenario. An "other" reply makes no planning run, so its reader call is counted from the turn. Each scenario lists the same counts, its `must_failures`, `change_allowed` and `unnecessary_question`.
- `replies` counts, over every scenario: `zero_dishes_shown` (a reply or unmet text says the plan has "0 道菜" / "0 dishes"; target 0), `wish_unmet_not_said` (a scenario with `expect_wish_unmet: true` whose reply gave no code-written sign that the wish was not met; target 0), `buttons` (as expected / total over scenarios that press a next-action button with `button_after`), `fallbacks` (attempts whose dishes code picked because the planner gave no answer) and `fallback_scenarios`. Every follow-up key (`button_after`, `expect_wish_unmet`, and the others) is described in the header of `scenarios_revise.yaml` and in `Scenario` (`evaluation/planning.py`).
- `notes` (in every group) checks the model's own note of each shown plan (design 5.5 of the chat page redesign; the fixed closest-attempt text is left out): `checked` is the number of notes, `flags` counts each flag, and `flagged_rate` is the share of notes with at least one of `outside_dish`, `counts_dishes`, or `wrong_locale`. `multi_sentence` is counted in `flags` but left out of `flagged_rate`: it measures only the one-sentence rule and is reported separately. The flags are `outside_dish` (a library dish that is not in the plan is named), `counts_dishes` (a number next to 道, 个菜, 荤, 素, dish, meat, or vegetable), `multi_sentence` (more than one sentence), and `wrong_locale` (the same rule as `expect_locale_reply`). The checks are heuristics: read the flagged notes before trusting a rate. `counts_dishes` in particular matches number and dish-word patterns, so it is a hint, not a ranking metric. In round 7 the note checks disagreed widely with the user's ratings (see "Model comparison" in `docs/planning-evaluation-history.md`); the user's ratings decide note quality. Each scenario in `summary.json` lists its flags (`note_flags`); the note text is only in `results.jsonl` (`reply_note`).

To rate the notes by hand, export them from one or more run folders (the CSV holds model text, so it is git-ignored under the runs folder, which is also the default place):

```powershell
cd backend
& $py -m minemydinner.evaluation.notes_review --runs eval_data/planning/runs/<run id> eval_data/planning/runs/<other run id> --out eval_data/planning/runs/notes_review.csv
```

It writes one row per scenario with a checked note, per run: `model, run_id, scenario, plan_titles, note, flags, quality, should_not_appear, comment`. For the model comparison, export one run per model (pass one run folder per model to `--runs`). Fill in the last three columns; they are left empty for you:

- `quality`: 3 = a useful, correct practical tip that reads naturally; 2 = harmless but vague or wordy; 1 = useless, wrong, or awkward.
- `should_not_appear`: `y` or `n`. `y` when the note counts dishes, lists the plan's dishes, names a dish outside the plan or suggests a swap, is in the wrong language, or makes an allergy safety claim.
- `comment`: optional; when `should_not_appear` is `y`, name which kind.

After every evaluation, add a round to `docs/planning-evaluation-history.md`: what changed since the previous round, the runs made, and a row per run in its comparison tables.

### Memory evaluation

The memory evaluation runs the memory case sets in `backend/eval_data/memory/` with real models, so each run costs money; run it only on purpose. The case format, the scoring and the history of rounds are in the module docstring of `backend/minemydinner/evaluation/memory.py` and in `docs/memory-evaluation-history.md`. Run from `backend/`, with `DATABASE_URL` pointing at the empty test database and a clean, committed tree (the script refuses otherwise):

```powershell
cd backend
$env:DATABASE_URL = (& $py -c "from minemydinner.settings import Settings; print(Settings().test_database_url)")
& $py -m minemydinner.evaluation.memory --cases eval_data/memory/cases_dev.yaml --runs 3
Remove-Item Env:DATABASE_URL
```

`--engine {extraction,agent}` picks what runs each case:

- `extraction` (the default): the workflow's memory extraction (task `memory_eval`), dish matching and the plan conflict call, as in every round before plan 2b.
- `agent`: each case is one main-agent turn (task `chat_agent_eval`, prompt `main_v4` or later) on a new thread, and the memory lines its tools write are scored with the same matching and metrics. `summary.json` records `conditions.engine`, the main prompt version, the sha256 of its file with CRLF read as LF, and the tools version.

`--with-embeddings` (agent engine only; with `--engine extraction` the script stops with an error, since extraction searches no recipes) computes embeddings for each case's seeded recipes the way the planning evaluation does for its library, so `search_recipes` can find them by meaning. A recipe text already embedded in the run reuses its vector, so each distinct library costs a few cheap embedding calls once per run; those calls count in the case that made them. `summary.json` records `conditions.flags.with_embeddings` and, when the flag is on, `conditions.embeddings` (the embedding calls made and the recipes that failed). Agent rounds should use it; a round without it says so in the history.

How the case fields map to the agent engine:

| Case field | Agent engine |
|---|---|
| `library` | Recipe rows with the case's `recipe_id` as primary key and its title; dish type "meat dish", no ingredient lines. The read tools run on them. |
| `recent` | Saved `MealPlan` rows, one per `saved_on` date (a dish without one is saved on `today`), listed in the context block with their dates. |
| `card` (else `conversation`) | The thread's current plan: a card built by code for those dishes (no planner runs), on the newest assistant message of `earlier`, or on a fixed plan reply added after it. Its dishes come first in the note listing. |
| `earlier` | The thread's earlier messages, in order. |
| `rules` | The user's saved rules (a listed allergen, else a dictionary entry, else the text). |
| `preferences` | Store preferences under the case's own keys. |
| `notes` | Store notes of their dishes, newest first. Each case gets a new Store. |
| `today` | The app date of the turn (the default date when absent): the context block's date and the recent-dish window. |
| `expect` | Matched to the turn's memory lines, read from each line's decision and its call's arguments. `choose` matches an `ask_which_dish` line whose candidates hold the ids; `not_found` matches a `not_found` line. Note targets map back from Store keys to the case's labels, preference targets to the case's keys. |
| `only_memory: true` | A plan-writing tool that ran is a false gate (threshold 0). Plan-writing tools (all but `save_rule` and `offer_allergy`) and `save_plan` are stubbed and return `{"status": "done"}`; a call the agent's own ordering refused is not counted. On other cases the gate is not scored. |
| `expect_conflicts` | Reported only: whether the final reply names each expected dish by title (`reply_names`). Never a failure. |
| `expect: []` | False memory when any line was written. |

Limits of the agent engine:

- A case the seeding cannot represent stops the run before any model call, with an error naming the case: more than 3 save dates (the context block lists the last 3 saved plans only), a save date outside the 14-day recent window, or a `card` and a `conversation` that differ (a thread has one current plan). The window is measured from 18:00 on the case's date, and seeded plans are saved at 12:00, so with the default date 2026-12-04 a plan saved on 2026-11-21 is in and one saved on 2026-11-20 is out.
- Every seeded recipe is a "meat dish" with no ingredient lines, so no seeded dish breaks a rule and dish-type words cannot be checked against real types.
- `search_recipes` (a read tool, not stubbed) may make a paid query-embedding call; without `--with-embeddings` it finds nothing by meaning on the seeded recipes (they have no embeddings). Per-message cost and latency therefore include calls the extraction engine never makes, and are not comparable across engines.
- The context block's date and the recent window read the case's date during the turn; the Store's and the records' times stay real.

Each case starts and ends with the memory rows, saved plans, ratings, rules and recipes cleared. After every round, add it to `docs/memory-evaluation-history.md` with its engine.

### Suggestion check

The suggestion check calls the configured `allergen_suggestions` model once for each name in `backend/eval_data/allergen_suggest/names.yaml` and compares the suggested allergens (as a set), category, and stock mode with the expected values. It reports how many match per field, lists the mismatches, and prints the cost from the `llm_calls` rows it wrote. It uses the real model, so each run costs money (about one cent for 18 names); run it only on purpose. The expected values are a household judgement; the user reviewed and approved this set on 2026-11-17. Keep the set unchanged so results of different prompt versions compare like for like; a changed set goes into a new file, and each recorded result names the set it used.

Run from `backend/`, with `DATABASE_URL` pointing at the test database (the script refuses the main database):

```powershell
cd backend
$env:DATABASE_URL = (& $py -c "from minemydinner.settings import Settings; print(Settings().test_database_url)")
& $py -m minemydinner.evaluation.allergen_suggest --names eval_data/allergen_suggest/names.yaml
Remove-Item Env:DATABASE_URL
```

Record the outcome next to `allergen_suggest_v2` in `docs/prompt-versions.md`.
