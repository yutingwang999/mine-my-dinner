# Phase 1: scoring the main agent's change turns (design)

Branch `feat/phase-1-agent-change-scoring`. The first of the two plan 4 branches (user, 2026-12-30): this one makes the evaluation able to score the main agent's change turns and records a baseline with today's `main_v4`; the second writes `main_v5` and the small tool fixes, and is measured against that baseline.

## Intent

The user's goal for plan 4 is to fix the main agent's open problems in `docs/phase-1-carryover.md` (about 25 items marked "→ plan 4" or "`main_v5`"); whether the agent becomes the default engine is decided later. Many of those problems show on change turns (a follow-up message after a plan), and today the evaluation cannot score a change turn on the agent engine at all. A fix there could not be measured. This branch fixes the measuring first, with the agent left as it is, so the second branch has a "before" to compare with.

How much is not scored today (the latest agent run of each set):

| Set | Agent scenarios | With a follow-up | Judged turn "none" | Not as expected |
|---|---|---|---|---|
| revise (`20261205T194047Z`) | 55 | 52 | 48 | 43 |
| diner_changes (`20261206T111250Z`) | 18 | 18 | 17 | 18 |
| parse (`20261230T002616Z`) | 18 | 8 | 7 | 12 |
| own_rules (`20261230T002817Z`) | 9 | 5 | 5 | 0 |
| memory_planning and its held-out set | 18 | 3 | 3 | 0 |

The most common failure in each of the first three is `route None, expected revise` (29, 17 and 6 times).

## Goals

- A change turn on the agent engine is judged with the same scenario keys as on the workflow: the judged turn has a kind and a route, and every key about what the user sees is checked.
- A few tool checks catch the problems the shown result cannot show.
- A scenario can state an expectation for the agent engine alone, used only where the user has approved that the agent's way differs from the workflow's.
- A baseline of `main_v4` on every set with follow-ups, recorded in `docs/chat-agent-evaluation-history.md`, with each miss sorted as "the agent is wrong" or "a different way the user approves".

## Non-goals

- No change to the main agent: no new prompt version, no tool or schema change (that is the second branch).
- No conversation trimming, no limit counters, no default engine switch (moved out of plan 4; user, 2026-12-30).
- No scoring of each tool call's arguments (approach C below).
- No change to how the workflow engine is judged.

## Anti-goals (a failure even if it works)

- Agent scenarios that pass because a check was dropped on the agent engine: a key is skipped only where the agent has nothing that corresponds to it, and every skip is listed.
- Expectations bent to fit `main_v4`: an agent-only expectation is written only after the user approves that difference, never to raise the baseline.
- Workflow results that move: the workflow's judging and its numbers stay byte for byte the same.

## Constraints

- Project rules (CLAUDE.md): the user does every repo-changing git operation; the interpreter comes from `.vscode/settings.json`; no package installs; no `.env`; files in English.
- One pytest at a time; the evaluation uses only the test database.
- Paid evaluation: a quote first and the user's yes; planning evaluation always with `--with-embeddings`; every round goes into `docs/chat-agent-evaluation-history.md`.
- Subagents never open held-out files or `docs/private/`. The held-out sets of the revise step (`scenarios_revise_heldout*.yaml`) and others are run by the controller only.
- No prompt file changes (none is needed here).

## Approaches

The user chose B with a few tool checks (2026-12-30).

- **A. Judge only what the user sees.** Skip every workflow-only check on the agent engine. Simplest, but it loses whether the agent understood what the message asked: a plan that happens to be right after a wrong action passes.
- **B. Translate the agent's tool calls into the same judgments (chosen).** What the user sees is checked as today; the judged turn's kind and route are read from the tools the agent called that turn. The workflow's own reading of the message (the frame, which locked dishes may move) has no agent counterpart and is skipped. The two engines' route accuracy can be compared directly.
- **C. A separate scoring for the agent.** Check each tool call and its arguments. Finest, but about 100 follow-up scenarios would need new expectations, one request often has several right tool paths, and the second branch changes the tools, so the expectations would have to be rewritten exactly when they are needed as the "before".
- **Chosen: B plus a few tool checks** that only ask whether a tool was called, never its arguments, so the second branch's tool changes do not move them.

## Design

### The judged turn on the agent engine

Today the runner judges the last planning run of the judged turn and leaves out the main agent's turn records (`runs = [r for r in all_runs if r.prompt_version != MAIN_PROMPT_VERSION]` in `run_scenario`, `evaluation/planning.py`). A change turn writes no planner run, so it reads as turn "none" and route None.

On the agent engine the judged turn's main agent turn record (`turn_run_id`, prompt version `main_v4`) becomes the source of the turn's facts. Its events already hold every model call of the turn with the tool calls, their arguments and results, the provider and the model; the record holds the prompt and tools versions, the final card (`final_plan`) and whether the turn's guarantee check passed. No new field is needed (checked on a parse run; the builder confirms on a change turn).

The tools the agent called in the judged turn, read from that record's model-call responses, give:

| Tools called in the turn | Turn kind | Route |
|---|---|---|
| `make_plan` (with or without others) | "plan" | "plan" |
| one of `change_plan`, `confirm_conflicts`, `change_conditions`, `change_counts`, `change_diners`, or `apply_button` (a button turn) | "revision" | "revise" |
| none of these | "none" | "other" |

A tool counts as called when the model called it (attempted), whatever its result: a refused, failed, declined or no-op call still shows what the agent chose to do (my call). A button turn's `apply_button` is injected by code (`ButtonMiddleware`), not in a model response; it is read from the turn's tool messages. `make_plan` wins over the change tools when both are called (my call: a new meal replaces the plan, whatever else was tried). A turn that ran `make_plan` keeps judging the planner run it made, as today, so first-turn scenarios do not change. The workflow keeps `route_of` and its own turn kinds unchanged.

### What is checked, what is skipped

- Checked as today, on both engines: everything built from the plan before and after the follow-up and from what the user saw: `expect_removed`, `expect_unchanged`, `expect_max_changed`, `expect_removed_any`, the counts and titles keys, questions (`expect_question`, `expect_no_question`, with the agent rule below), `expect_saved`, the diner card and headcount keys, `expect_next_actions`, the locale, and the must-never-be-wrong checks that need only these (no locked dish removed, no dish breaking a rule left, stated counts met, no "not in the library" for a library dish, no "0 道菜", no internal words).
- Questions on the agent engine (`expect_question`, `expect_no_question`): a card that pauses the turn counts as a question, as today (the plan flow's question and style cards, the diner card, the conflict card). The agent has no tool for asking, so it also asks in its reply: an agent turn that called no plan or change tool (none of those that decide the turn kind above) and whose reply contains `？` or `?` also counts as having asked. A polite closing question on a turn that only answered is then counted as a question; the baseline review lists every turn counted this way so such misses can be sorted, and the rule is tightened only if they are common (decided by the user, 2026-12-30).
- Counts on an agent change turn: the stated-counts must check reads the code-written `target`, `present` and `count_gaps` of the turn's last plan or change tool result (every plan tool result carries them), not the workflow's `change_outcome`; where the turn made no such call, it is listed as skipped for that scenario (my call).
- Locked dishes: without a reading's quote, a locked dish removed on an agent turn is excused when the scenario's own keys ask for its removal (`expect_removed`, `expect_removed_any`); otherwise it is a must failure, as on the workflow (my call).
- `expect_wish_unmet` is judged as today, through the card's `wish_unmet` entries and the code-written sentences (the agent's change cards come from the same code); a wish the agent words only in its own reply is not detected, and such misses are sorted in the baseline review (my call).
- Skipped on the agent engine, because the agent records nothing that corresponds: the frame and the reading (`allowed_changes` falls back to the scenario's own keys, as it already does where no frame was recorded), `wish_unmet_recorded` (the agent has no recorded wish line) and the checks of the parsed request where the turn made no planner run. The builder lists every check that is skipped in the evaluation docstring and in `docs/local-development.md`.
- `expect_request_kept` on an agent change turn reads the request the current plan was made or changed with (the thread state's request), not a parse; if no such request is held, the key is reported as skipped, not failed.

### Tool checks (agent engine only)

- **`expect_tools_not_called: [tool names]`**, a new scenario key: fails when the judged turn called a listed tool. In the development sets, follow-up scenarios whose message states no count get `expect_tools_not_called: [change_counts]` (the carryover item "The agent changes the counts unasked"). Held-out files are not edited.
- **No search after `make_plan` could not plan**: on every agent turn, a `search_recipes` call after a `make_plan` result whose status is `no_plan` fails the scenario (the carryover item "Extra searches after `make_plan` reports the meal cannot be made").
- Two checks the user agreed to are already covered and need nothing new: a save request without `save_plan` leaves the plan unsaved, which `expect_saved` already fails; `make_plan` called on a change message reads as route "plan", which `expect_route: revise` already fails.

### Agent-only expectations

A scenario may hold `agent_expect: {key: value}`, a map of `expect_*` keys that replace the scenario's own on the agent engine only, with `agent_why: "..."`, a required sentence naming the user's approval and its date. The loader refuses `agent_expect` without `agent_why` and any key that is not an `expect_*` key of the scenario schema. The workflow never reads either.

The first use is the one difference the user already approved (2026-12-06, carryover "diner_changes expectations encode the workflow's count rule"): on a stated target, a headcount change keeps the target and the agent asks. The diner_changes scenarios that item names get `agent_expect` with the target kept, a question about adding or removing a dish, and no dish changed for the count.

### The baseline round

After the code, one paid round of `main_v4` on the agent engine, `--with-embeddings`: revise, `scenarios_revise_heldout.yaml`, `_heldout2`, `_heldout3`, diner_changes, parse, own_rules, counts and memory_planning (the controller runs the held-out files). A quote first. Every miss is then sorted by the controller into "the agent is wrong" and "a different way"; the user approves or rejects each "different way", and only approved ones become `agent_expect` entries (in development sets; a held-out file's entry is written by the controller in the main session). A second run is not needed for those edits: the facts already recorded show whether the new expectation holds, and the builder adds a re-judge step (below) to check that.

**Re-judge from a run record.** A small command re-judges a saved run's `results.jsonl` against the current scenario files without calling a model, so an expectation change can be checked for free. My call: it re-judges only what the saved facts allow, and says which scenarios it cannot re-judge.

### Records

Nothing new is stored for this branch. The agent's turn record already keeps the turn's whole tool trace with the versions and the final card (see "The judged turn"); the builder adds a test that a change turn's record holds the tool calls, their results and the final card, so later work can rely on it.

### Docs

`docs/local-development.md` (the agent change-turn judging, the skipped checks, the new keys, the re-judge command), the evaluation module docstring, `docs/chat-agent-evaluation-history.md` (the baseline round), `docs/phase-1-carryover.md` (close "Change turns on the agent engine make no planner run"; update "diner_changes expectations encode the workflow's count rule"; the new deferred section).

## Tests that stay green

The whole suite, and in particular every workflow judging test: the workflow's turn kind, route and failures must not change for any scenario. A test runs one recorded workflow follow-up through the judging before and after and compares.

## Decided by the user

- Plan 4 first fixes the carryover problems; the default switch is decided later (2026-12-30).
- Two branches: scoring first, then `main_v5` (2026-12-30).
- Trimming and limit counters move out of plan 4 (2026-12-30).
- The same expectations for both engines, with agent-only ones only for approved differences (2026-12-30).
- Approach B with a few tool checks (2026-12-30).
- On a stated target a headcount change keeps the target and the agent asks (2026-12-06).
- On the agent engine a question is a pausing card, or a turn with no plan or change tool whose reply has a question mark (2026-12-30).

## Left to the builder

- Where the agent turn facts are read (a helper beside `route_of` in `evaluation/revise_eval.py` is the natural place).
- How the summary reports agent route accuracy (beside the workflow's, per engine).
- The exact form of the re-judge command.

## My calls (for the user to check)

- `make_plan` wins over change tools in the same turn.
- A turn with no plan or change tool reads as route "other". A scenario whose right answer is a question on a plan message (`expect_question: true` with `expect_route: revise`) may then fail on the route; such misses are sorted in the baseline review, not changed beforehand.
- Two of the four agreed tool checks are covered by existing keys (above), so only two are new.
- No new record field: the turn record already holds what is needed.
- `expect_tools_not_called: [change_counts]` is added only in development sets; an attempted call fails it.
- "Called" means attempted; a button's `apply_button` is read from the turn's tool messages.
- The stated-counts check reads the plan tools' code-written counts; a locked removal is excused by the scenario's removal keys; `expect_wish_unmet` stays code-written only.
- A re-judge command, so approved expectations can be checked without a second paid run.
