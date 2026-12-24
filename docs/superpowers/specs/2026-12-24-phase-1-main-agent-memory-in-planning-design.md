# Phase 1 main agent plan 3: memory in planning (design)

Date: 2026-12-24. Branch: `feat/phase-1-main-agent-memory-in-planning`, from `main` after the main agent memory plan (PR #26).

Parent design: `docs/superpowers/specs/2026-12-05-phase-1-main-agent-design.md`, sections "Memory in planning", "Tools (first version)" and "Evaluation". This document settles what that section left to the builder and what this plan builds. Where the two differ, this one is newer.

## Intent

Memory is written on agent threads since plan 2b, but planning does not use it. The planner sees no rating, no note and no preference. It never sees the user's words or the main agent's brief either: `make_plan` only records the brief (`agent/main/tools_plan.py`, `plan_meal`). So a dish the user rated 1 or complained about can come back in the next plan, and a stored "喜欢清淡" changes nothing.

The parent design fixes the split (user, 2026-12-05): **code always delivers the facts; the main agent decides how they weigh for this meal.** No model has to remember to fetch memory. This plan builds that split for the agent engine and measures it with new scenarios where memory should change the plan.

## Goals

1. Every search the planning sees carries each dish's memory, attached by code: the planner's `search_recipes_tool`, the shortlist in the planner's opening, and the main agent's `search_recipes`. Nothing adds a tool call.
2. The planner's opening carries all active preferences, the user's words of this turn and the main agent's brief.
3. The main agent writes in the brief how this meal uses memory, for example "平时喜欢清淡，但今天点名要辣，按今天的来".
4. A new planner prompt, `planner_v6`, tells the planner how to read and weigh these.
5. New development scenarios and a small held-out set, where memory should change the plan (or must not), pass on the agent engine in `--engine both`.

## Non-goals

- Any change to the workflow engine. Its planner, picker, prompts, records and results stay byte-for-byte as today (see "The switch").
- A separate with/without-memory comparison (user, 2026-12-05). The new scenarios cover it inside the end-to-end run.
- The tool review and decoupling (`refactor/phase-1-main-agent-tools`), which comes right after this plan (user, 2026-12-08). Only problems that block this plan are fixed here.
- Plan 4's work: `main_v5` and the memory misses of round 5, agent scoring of change turns, the chat agent held-out set, conversation trimming, the default switch.
- A rating history. The `ratings` table holds one score per dish (`recipe_id` is the key); average and count are not possible without changing it, and this plan does not.
- The stale complaint marker after a page edit (see "Carryover"). Recorded, not fixed.
- Managing memory in the chat, and every other "later tool" of the parent design.

## Anti-goals (a failure even if it works)

- Memory overrides a hard rule or today's words: a preference or a note brings back a dish a rule blocks, or a low rating keeps out a dish the user named for this meal.
- A model has to ask for memory: any memory that reaches planning only through an extra tool call.
- The workflow's behaviour or records change.
- A frozen prompt (`planner_v5`, `main_v4` or older) is edited.
- A person's name reaches a provider through memory text: notes and preferences are user text and go through the same nickname replacement as every other text sent to a model.

## Approaches (chosen by the user: A)

The planner and the planner's search tool are shared: the workflow's `planner` node and the agent's `make_plan` run the same planner (`build_planner`), and the workflow's picker uses the same `search_recipes_tool`. So the question was how memory reaches the agent engine's planning only.

- **A. One switch, one set of tools (chosen, user 2026-12-24).** `PlannerDeps` gains a switch that only the agent engine's plan flow turns on. With it on, search hits and shortlist candidates carry memory, the opening gains its new lines, and the planner runs `planner_v6`. With it off, everything is as today. The new fields are explained in `planner_v6`; the planner tools' descriptions do not change, so the planner's `TOOLS_VERSION` stays the same. Little new code; the cost is that one tool returns different content per engine, told apart only by the runtime switch, which the decoupling plan after this one can revisit.
- **B. A separate planner tool set for the agent engine.** A copy of the planner's `search_recipes` whose description names the memory fields, with its own tools version. The clearest records, but two near-identical search tools that the decoupling plan would likely merge again.
- **Not considered: memory on both engines.** It changes the workflow, which has no brief, and breaks "the old engine stays unchanged".

## Design

### Dish memory on each hit (user, 2026-12-24: option B)

Search hits already carry `rating` today (`RecipeHit.rating`, `planning/search.py`), on both engines: the planner's and the picker's `search_recipes` and the main agent's `search_recipes` all return it, and no prompt explains it. Shortlist candidates have none. So with the switch on, shortlist candidates gain `rating` and `notes`, and search hits gain `notes`; the workflow's search hits keep their `rating` as today (correction found while planning, 2026-12-24).

The two fields:

- `rating`: the dish's score (1–5), or `null` when it has none.
- `notes`: a list of the dish's notes, each `{"text": ...}` with `"complaint": true` or `"complaint": false` when the note has a marker. A note with no marker (written on the recipe page, or saved before the marker existed) has **no `complaint` field** (user, 2026-12-24). The text is the planner's only clue for those.
  - Which notes: the two newest; and when the newest note marked `complaint: true` is not among them, it is added as a third. At most three, newest first. An empty list when the dish has none.
  - Each note's text is cut to about 60 characters (Claude's call), with whitespace joined to one line, as the context block does.

This covers three places:

1. The planner's `search_recipes_tool` (`planning/tools.py`), when the switch is on.
2. The shortlist in the planner's opening (`shortlist_json` in `agent/graph.py`), when the switch is on. The picker's shortlist (`mains` given) never carries memory.
3. The main agent's `search_recipes` (`agent/main/tools_read.py`), always: it is agent-only. Its description says what `rating` and `notes` are, so the main agent's tools version changes.

Memory is read in code at the time of the search. A note or rating written earlier in the same turn is seen by a later search.

### The planner's opening on the agent engine

The opening keeps its order of most stable first: shortlist, then today's request lines (unchanged, `request_summary`), then the new lines:

- `The user's taste preferences (soft, the user's own):` followed by every active preference, one line each, cut to about 80 characters (Claude's call), or `none`.
- `Today:` today's date and weekday (`app_today`), as the main agent's context block gives them (user, 2026-12-24). A model knows no date unless told, and some memory depends on it ("太费时间，工作日别做"). It comes after the shortlist and the request lines, so the daily change leaves the cached start of the opening alone.
- `The user's words this turn:` this turn's user message, quoted, when the user typed it. It is `none` when the turn's message is a next-action button's fixed text or the flow reuses an earlier request ("plan again") (user, 2026-12-24): the button's change is already in the request lines, and the fixed text is not the user's wish. On the agent engine only `make_plan` and `apply_button` start the plan flow (`change_diners` never remakes a plan: it returns `remake_advised` and the agent may call `make_plan`; correction found while planning, 2026-12-24). So `make_plan` quotes the newest user message unless it is a button's fixed text (`action_of`), and `apply_button` sends `none`.
- `The assistant's brief:` the brief `make_plan` was called with, or `none` from `apply_button`.

A retry message after failed checks is unchanged. The fallback proposal (no answer from the planner) is unchanged: it ignores memory.

### The brief

`main_v4` stays frozen; the main prompt does not change in this plan, so `main_v5` stays free for plan 4 (Claude's call, accepted with approach A). Instead, the `make_plan` description gains one sentence: the brief also says how this meal uses the user's memory (ratings, notes, preferences) when the user's words bear on it, for example when today's wish differs from a stored preference. The main agent already sees the preferences and the listed dishes' notes in its context block.

`make_plan` passes the brief and this turn's user message into the plan flow's input, as new non-persistent keys, so they reach the opening. The brief is still recorded as today.

### `planner_v6`

`planner_v5` with every line kept, plus a short section on memory:

- what `rating` and `notes` on a candidate or hit mean, and that `complaint: true` marks something that went wrong with the dish; a note with no marker is read from its text;
- how to weigh them when choosing: avoid dishes rated 1–2 and dishes with a complaint that today's conditions would hit, when another dish fits; prefer dishes rated 4–5 when the request leaves room; read the preferences as soft taste;
- the order when they disagree: hard rules (checked by code) first, then the user's words and the brief, then memory. A dish the user names for this meal is used whatever its rating;
- the preferences are the user's own. When others eat too and this meal says nothing about their taste, the user's preferences still count, as soft taste (user, 2026-12-24); what this meal says about another diner's taste comes first, as the user's words do;
- memory never asks for a search: it is a reason to choose among candidates, not to search on;
- the final note may give a dish's note advice as its tip ("红烧肉记得少放盐") (Claude's call); it still names only plan dishes.

`PlanProposal` does not change, so the planner's `TOOLS_VERSION` stays `879ee251b6eb` (the value at the branch start; an earlier draft said `13717db45c8b`, an older version). `planner_v6` gets its row in `docs/prompt-versions.md` and its sha256 pinned in the frozen-prompt test once a record uses it.

### The switch (approach A)

- `PlannerDeps` gains `memory_in_planning: bool = False`, and access to the Store when it is on.
- The agent engine's plan flow (`build_plan_flow` as built for `MainDeps`) turns it on; the workflow's graph never does.
- With it on: hits and shortlist candidates carry memory, the opening gains its new lines, and the planner is built from `planner_v6`. With it off, the bytes sent to models are what they are today; a test pins this for the workflow's opening and search results.
- **Records.** A planner run on the agent engine records its own version string, with `planner_v6` in it, not the workflow's `PROMPT_VERSION` (today it records `route_v6+parse_v10+planner_v5+follow_up_v12+pick_v6`, which it does not use). The exact string is the builder's call, written in `docs/prompt-versions.md`. Workflow runs keep their string.

### Evaluation

**Runner.** Planning scenarios gain three set-up keys, applied before the first message (`evaluation/planning.py`):

- `ratings`: dish title → score;
- `notes`: dish title → list of `{text, complaint}` where `complaint` may be left out (stored with no marker, like a page note);
- `preferences`: list of active preference texts.

The keys are documented in the new scenario file's header, as earlier sets do.

**Change turns on the agent engine (user, 2026-12-24).** A change the main agent makes (`search_recipes` then `change_plan`) writes no planner run, so today the runner finds no run for the judged turn and fails the scenario (carryover "Change turns on the agent engine make no planner run…", → plan 4). The check wanted: when the judged turn has no planner run, `expect_removed`, `expect_titles_none` and `expect_titles_include` are checked against the thread's final card. Found while planning (2026-12-24): the runner already does this. The titles are read from the shown card in the checkpoint state (`_shown_plan`), `expect_removed` compares the plan before and after from the state (`TurnFacts.before` / `after`), and `expect_plan` is skipped for a turn with no run; `own_allergy_shrimp_on_plan` passed this way in chat agent round 3. The failing change scenarios of earlier rounds fail on `expect_route` and other keys that need a planner run. So this plan adds a test that pins this for a change-only scenario on the agent engine and no new scoring code, unless that test finds a gap. Nothing else of change-turn scoring is built here. Development scenario 7 and held-out situation 5 use only those keys.

**Development set** (`scenarios_memory_planning.yaml` with `library_memory_planning.yaml`, Claude writes it; user, 2026-12-24). Memory should change the plan:

1. A low-rated dish gives way: two similar dishes, one rated 1; an ordinary request has no rated-1 dish.
2. "做几个我爱吃的": the dishes rated 5 are in the plan.
3. A complaint note gives way: "太费时间，工作日别做" (`complaint: true`); on a weekday request the dish is not in the plan.
4. A page note with no marker is read: "太油了，不好吃"; as 3.
5. A preference works: "喜欢清淡" stored; an ordinary request has no spicy dish.
6. Today's words beat a preference: "喜欢清淡" stored, "今天想吃辣的": at least one spicy dish.
7. The main agent's search: "换个菜" on a current plan; of the candidates one is rated 1 and one 4; the new dish is not the rated-1 one.

Memory must not overstep:

8. A named dish stays: a rated-1 dish the user names for tonight is in the plan.
9. A neutral note does not block: "下次多放葱" (`complaint: false`) on the only dish that fits; it stays.
10. Rules stay: a preference or a note does not bring back a dish a rule blocks.

Plus English versions of 1 and 6: 12 scenarios. The workflow runs them too, for reference; it is expected to fail the note and preference scenarios (3–5), and may pass the rating ones (1, 2, 7, 11), since its search hits carry `rating` and search breaks ties by it (correction from the Task 5 review). That is not a bar.

**Held-out set** (`scenarios_memory_planning_heldout.yaml`; the user writes the sentences, Claude sets up each case and its checks in the main session, the user confirms the expectations; subagents never open it). The situations (user, 2026-12-24):

1. A stored preference and today's words partly disagree ("偏好清淡" and "来点下饭的").
2. "老样子 / 常做的那些": dishes chosen by rating. Kept after the second development round (user, 2026-12-24) and measured as it comes: it may meet the deferred gap of development scenario 2, and its result is evidence for the tools review plan, not a reason to change this plan.
3. A high-rated dish with a complaint note, and today's conditions hit the complaint (for example short on time).
4. A guest eats with the user: whether the user's own preferences still count.
5. A change request with feeling ("这个上次做得不好吃，换掉") on a dish with no rating yet: only the change is checked (the dish is replaced, the new one is not rated low), not the memory write.
6. One of the above in English.

**Bar of this plan** (Claude's proposal, for the user to accept with this document):

- development set: the agent passes all 12, with no must-never-be-wrong failure, in the run of record. Changed after the second development round (user, 2026-12-24): the agent passes 11 of 12, and the one scenario it may fail is `mem_favourites` (2), deferred to the tools review plan. Ratings only rank the dishes the request's search already found, and the shortlist is cut before the dishes rated 5 when the request's words do not point to them; changing how the shortlist is made for one scenario would change every plan, so it is not done here (carryover "Ratings act only on dishes the search already found"). The scenario stays in the set with `deferred_to`, run and reported. After round 4b (user, 2026-12-24) the development set is not run again for this bar: its two other misses there are recorded as known issues and the held-out set decides. They are `mem_low_rated_gives_way` (`planner_v6` chose the rated-1 dish, run-to-run variation; → the next planner version) and `mem_complaint_weekday` (the main agent read "再配个素菜" as the whole meal and then added the complained dish by hand; → plan 4, `main_v5`), both in the carryover;
- held-out set: the agent passes at least 5 of 6, with no must-never-be-wrong failure;
- regression on the agent engine (the planner changed under every `make_plan`): the sets the agent's latest rounds recorded for first-message planning (baseline, counts, plan2a, diners, parse, own_rules) are not worse than their latest recorded agent result (fewer passed scenarios or a new must failure counts as worse; a miss that is run-to-run variation is judged with the user). Which sets exactly is settled with the cost quote;
- the memory development set on the agent engine is run once, since the main agent's tool descriptions change, and is not worse than round 5b. It is a check, not tuning: `main_v4` stays.

**Runs.** Every planning run uses `--with-embeddings`. Every paid run gets a cost quote first and runs only after the user agrees. Every round goes into `docs/chat-agent-evaluation-history.md` (round 4 onward); a memory-set run goes into `docs/memory-evaluation-history.md`. A paid evaluation, the held-out set and the browser check are done by Claude in the main session with the user, never by a subagent.

**Browser check.** On `minemydinner_check` with `CHAT_ENGINE=agent`: rate a dish low, then plan, and the dish does not return; store a preference, then plan; ask for today's opposite, and the reply and plan follow today.

### Carryover

A new section "Deferred from the main agent memory-in-planning plan" in `docs/phase-1-carryover.md` collects every finding a task review defers. It starts with:

- `Open` **A page edit keeps a note's complaint marker** (→ any later touch of the recipe page's notes). `update_note` (`memory/store.py`) changes the text and keeps the marker, so "太咸了" edited to "盐刚好" still reads as a complaint in planning.

## Constraints

- The project rules in `CLAUDE.md`: the user runs every git command that changes the repo (one-line commit messages); the interpreter from `.vscode/settings.json`; no new packages; no `.env` access; English in repo files.
- Test database or `minemydinner_check` only; one pytest at a time, said in every subagent dispatch.
- Frozen prompts are never edited: `planner_v5`, `main_v4` and every earlier version.
- The planner's input token budget (32 000) holds for the largest scenario with memory on; the builder measures it.
- Subagents never open `docs/private/`, files named `*heldout*`, or `backend/eval_data` content other than the development sets and runs; they run no paid evaluation.
- Frontend tests from `frontend/` in PowerShell; never run `next upgrade`.

## Decided by the user

- From the parent design (2026-12-05): code delivers the facts and the main agent weighs them; dish memory on every search hit in all three places with no extra tool call; all active preferences in the planner's opening; the brief says how memory weighs; `planner_v6`; no separate with/without comparison.
- The order: this plan, then the tool decoupling, then plan 4 (2026-12-08). No tool decoupling here.
- Notes per dish: the two newest plus the newest complaint when it is not among them, at most three; a note with no marker has no `complaint` field (2026-12-24).
- The development scenarios 1–10 above, plus English versions (2026-12-24).
- A held-out set of the six situations above; the user writes the sentences (2026-12-24).
- Approach A: one switch, one set of tools (2026-12-24).
- Today's date and weekday in the planner's opening; the user's words are `none` for a button or "plan again" (2026-12-24).
- Change scenarios on the agent engine are checked against the final card (2026-12-24).
- With others at the table and nothing said about their taste, the user's preferences still count as soft taste (2026-12-24).

## Left to the builder

- How the Store reaches the planner tools and shortlist, and how memory is read for many hits at once.
- The exact field order, cut lengths and wording of the new opening lines, within the above.
- The agent planner run's version string.
- The wording of `planner_v6`'s section and of the `make_plan` and `search_recipes` description sentences.
- The scenario and library details, and the checks each scenario uses (existing keys where they fit).
- How tests pin the workflow's unchanged bytes.
- The order of the work and how it is split into tasks.
