# Phase 1 main agent plan 2b: memory on agent threads (design)

Date: 2026-12-06. Branch: `feat/phase-1-main-agent-memory`, from `main` after the dish counts plan.

Parent design: `docs/superpowers/specs/2026-12-05-phase-1-main-agent-design.md` ("Tools (first version)", the **Memory** paragraph, and "Evaluation"). This document settles what that design left open for memory and what this plan builds. Where the two differ, this one is newer.

## Intent

Agent threads (`CHAT_ENGINE=agent`) write no memory today. The memory job that runs beside workflow messages (`memory_v3` → `match_v1` → code writes → `conflict_v1`) is not started for agent threads. No prompt version tells the agent about memory either (`main_v1` to `main_v3`). The agent may still answer "记住了" when nothing is saved (carryover item "The agent says nothing about memory and writes none").

The parent design moves memory into the agent: ratings, notes, rules and preferences are written by the agent's own tool calls, in the same turn as any plan change. One reading of the message then decides both the meal and the memory, so the two cannot disagree about which dish a sentence meant.

This plan builds those tools and measures them on the existing memory sets, so the agent engine is known not to write worse memory than the workflow before it goes further.

## Goals

1. The agent writes the user's lasting taste through tools: a rating, a note, a rule, an offered allergy, a preference. It asks which dish when it cannot tell.
2. Every write appears as today's memory item under the user's message, with today's line states (applied, known, choose, offered, not_found) and today's undo, choose and confirm actions.
3. An allergy the agent offers counts in that thread from the moment it is offered (see "The offered allergy").
4. The context block shows the memory the agent needs to write well: the preferences with their keys, the user's own rules, the recent saved dishes with their dates, and the listed dishes' notes with labels.
5. The memory sets (development, held-out, held-out 2) run on the agent engine and are scored with the memory metrics. A paid round measures the agent against the thresholds `memory_v3` met.

## Non-goals

- Memory in planning (dish memory on search hits, preferences in the planner's opening, `planner_v6`). That is plan 3.
- Managing older memory in the chat ("把那条说太咸的笔记删掉"). This is a later tool, per the parent design.
- Lasting rules of friends ("老周以后不吃羊肉"). Those go through `change_diners` and the diner card, as today. Memory covers the user's own taste only, as `memory_v3` does.
- Changing the workflow engine or its memory job.
- Changing `memory_v3`, `match_v1` or `conflict_v1`. They stay as the workflow's.
- The new chat agent held-out set and the scoring of agent change turns. Both are plan 4.

## Anti-goals

- A memory write the user cannot see or undo.
- False memory above today's level: a message with nothing to remember that writes something.
- A plan made in the same turn as an allergy offer that contains the allergen.
- An unlocked dish that breaks a rule or allergy stated in the turn, left on the plan at the turn's end.
- "记住了" or the like when no line was written.

## Approaches (chosen by the user: A)

- **A. One tool per kind of memory; dishes by id (chosen).** The tools are those of the parent design. The agent takes dish ids from the context block (the current plan, the recent saved dishes) or from `search_recipes`. Code reuses the writes and decisions of `memory/apply.py`.
  - For: simple, separately checked arguments. One reading picks the dish for the plan and for the memory. No `match_v1` call.
  - Against: six more tools and a longer prompt. Telling which dish was meant is now the model's job, which the memory round measures.
- **B. One `remember(items)` tool in `memory_v3`'s extraction format, with dish names matched by code (`apply_extraction` + `match_v1`).**
  - For: the most reuse; the metrics map one to one.
  - Against: it leaves the parent design's tool list. Dishes the agent already knows by id would be matched again by name, so one dish could be read two ways, which is the mismatch the design removes.
- **Not considered: keep the memory job beside agent turns.** It contradicts the parent design's goal 4 (memory in the same turn, from one reading).

## Design

### Tools

All memory tools of one turn write into one `MemoryWrite` row for the turn's user message: one line (decision) per call, in call order.
- The row is created by the turn's first memory call.
- `prompt_version` is the main prompt's version; `model` is the agent's model.
- `extraction` holds the turn's memory calls with their arguments.

The tools write; they do not end the turn. They are not plan-writing tools, so the limit of one plan-writing tool per message does not apply to them.

**Memory before the plan, in one message** (my call, discussed with the user 2026-12-06). The plan waits for the memory, never the other way round: a rule or an allergy written in a turn must count in any plan made or changed after it. Memory writes are database writes with no model call, so the wait is short.
- Ratings, notes and preferences touch no plan, so they may share a message with any tool.
- A rule or allergy call in the same message as another plan-writing call runs first, and the plan call is refused and called again in the next message (changed while planning: the tools of one message read one state snapshot, so a plan call in the same message could not see the rule's removal). This costs one model round trip in that case only.
- `main_v4` also tells the agent to write memory first, as a second line of defence.
- A memory call never waits for a plan. A note or rating about a dish that the same message replaces is written on the dish the user named.

Each tool returns the line it wrote (its state and what the reply may say), so the reply can tell the user what was written.

- **`save_rating(recipe_id, score)`.** `score` is 1 to 5, as in `RatingItem`. `recipe_id` must be a library recipe; otherwise the result is an error to the agent and no line is written. The write is `apply_rating`.
- **`save_note(recipe_id, text, complaint, action, target)`.**
  - The fields are those of `NoteItem`. `target` is a note label from the context block ("n2"), required for `same` and `replaces`.
  - `note_actions` checks the action against the dish's listed notes, as today: an unknown label, or a label of another dish, falls back to `add`. Then `apply_note` writes.
  - The line has today's states: `applied`, or `known` for `same`.
- **`save_rule(food, kind)`.**
  - `kind` is `restriction` or `dislike`.
  - The food is resolved to the ingredient dictionary, and the decision is today's `_rule_decision`: `applied`, `known`, `hint` for a diet word, `not_found`.
  - An allergy stated with `save_rule` is refused with "use `offer_allergy`".
  - The rule is the user's own (`ensure_self_diner`).
- **`offer_allergy(food)`.** Today's `_allergy_decision`: an `offered` line, or `known` when a rule covering it is already saved. Nothing is saved until the user confirms the line. See "The offered allergy".
- **`save_preference(text, action, target)`.** The fields are those of `PreferenceItem`. `target` is a preference key from the context block. The write is `_preference_decision`.
- **`ask_which_dish(name, candidates, kind, ...)`.**
  - For a rating or note whose dish the agent cannot tell. It carries the pending rating or note, and the candidate recipe ids (at least two, all library recipes).
  - It makes today's `choose` line. Nothing is written until the user picks (`choose_line`).
  - A dish the agent cannot find at all gives a `not_found` line instead. Builder's call whether that is a separate tool or an argument of `ask_which_dish`.

**The user's own rules have one path: the memory tools** (my call, builder check). "我对花生过敏，帮我做个晚饭" and "我不吃猪肉" are written with `offer_allergy` / `save_rule`, and the plan tools take them from there, as saved or offered rules.
- The agent does not also pass them to `make_plan` or `change_diners` as the user's `self_rules`.
- When a diner card is shown in the same turn and proposes one of the user's own rules that the turn's memory lines already hold, the card marks it the way `mark_memory_rules` does on workflow threads. The marks are read from the turn's `MemoryWrite` lines, since agent threads have no memory job. So the card never shows a second save box for the same rule.
- `change_diners` keeps everything about other people, and the user's own avoidance for this meal only ("今晚我不吃辣"), which is this meal's avoidance, not memory.

The parent design's `save_rule` covered allergies through `offer_allergy`. Keeping `kind` free of `allergy` (my call) makes it impossible to save an allergy without the user's confirmation.

### The offered allergy (user, 2026-12-06)

While an `offered` allergy line of the thread waits, every plan and change in that thread treats the allergy as a hard rule of the user, the same as a saved allergy:
- `make_plan`, `change_plan`, `change_conditions`, `change_diners`, `change_counts` and the buttons;
- `search_recipes` marks hits `blocked`.

This holds from the call that offered it, in the same turn. So "我对花生过敏，帮我做个晚饭" never gets peanuts.

- **Confirming** the line saves the rule to the user's profile (today's `confirm_line`). From then on it is an ordinary saved rule.
- **Refusing** the line (or undoing it) ends it. Later plans no longer count it. A plan already made with it stays as it is.
- **Where the offer is read from:** code reads the thread's `MemoryWrite` lines whose state is still `offered` each time it builds the rule set (my call). Nothing is copied into the graph state, so the line actions, which run outside the graph, need no state update.
- **Where the rule comes from:** the rule applies to the user (Diner 1). The context block lists it under the user's rules, marked "offered, not yet confirmed".
- **Guarantee check:** the turn-end guarantee check (`check_guarantees`) counts a conflict with an offered allergy like one with a saved allergy.

### A new rule against the current plan (user, 2026-12-06: approach A, for allergies and for rules)

When the user states a rule or an allergy and the current plan, made in an earlier turn, has dishes that break it, the plan is fixed in the same turn. The agent does not merely mention it. This matches what the workflow does today and how `change_conditions` treats a new avoidance.
- **Code removes, the agent refills.** `save_rule` (applied or known) and `offer_allergy` (offered or known) check the current plan against the rule.
  - Unlocked dishes that break it are removed by code, as `change_conditions` removes rule breakers. This makes a new plan version.
  - Locked dishes stay as open conflicts.
  - The result carries `removed`, `kept_conflicts`, `count_gaps` and `count_surplus`, as the plan tools' results do. The agent then refills with `search_recipes` and `change_plan`, or asks, as after `change_conditions`. It says which locked dishes were kept and which rule they break, and asks whether to swap them.
  - The meal target does not change: a removal leaves a gap.
- **A rule that does not resolve** (`hint`, `not_found`) changes no dish.
- **The guarantee check** (`check_guarantees`) no longer exempts a conflict with a rule written or offered in this turn under its rule (a) ("open before the turn"). A locked dish kept under rule (b) stays exempt, as decided in plan 2a. This is a backstop: code has already removed the unlocked dishes.
- **Undo, refuse or confirm** of the line later does not put removed dishes back.
- **With `make_plan` in the same message,** the memory calls run first (above). The new plan is made with the rule, so nothing is left to fix.

### The context block

Code adds memory to the context block each turn (`agent/main/context.py`):
- **The user's own saved rules** (Diner 1), with an offered allergy marked as such. They are already shown when diners are settled; they are now shown always.
- **The active preferences, with their keys,** as `memory_v3` sees them.
- **The recent saved dishes, with `saved_on`:** those of the last `RECENT_PLANS` saved plans within `RECENT_DAYS` days, with recipe ids.
- **The listed dishes' notes,** labelled n1… and unique in the block, at most `NOTES_PER_DISH` per dish, newest first. The listed dishes are those of the current plan and the recent saved dishes, as in `memory_v3`.

The block reuses `memory/extraction.py`'s context builders where they fit. Labels map to Store keys only on the server; the model sees labels only.

**Context budget.** The block must stay within the input budget (`MAIN_INPUT_TOKEN_BUDGET`, 32,000). The builder measures the block on the evaluation seeds and on a large account. If it grows too much, the notes are cut first, then the preferences, with a count of what was left out.

### The prompt: `main_v4`

`main_v3` is frozen. This plan writes `main_v4`: `main_v3` plus a section "Memory". Every `main_v3` line is kept except one: the `change_diners` line no longer takes the user's own lasting rules, which go to the memory tools (see "Tools").

Plan 4's tuning items, from the round 2 misses and the browser checks, are not part of this version. Plan 4 makes `main_v5`.

The section says:
- **What memory is:** the user's own lasting taste. A rating, a note on a dish, a rule (doesn't eat, doesn't like), an allergy (offered only), a preference.
- **What is not memory:**
  - this meal's wishes and avoidances ("今晚不要辣"), which belong to the plan tools;
  - other people's rules;
  - a question.
- **When to write:** only what the message says. Write nothing when in doubt. It carries over `memory_v3`'s rules and examples, rewritten for tools:
  - ratings from clear praise or blame of a dish;
  - notes as short advice for next time, with the complaint marker;
  - `same` and `replaces` against the listed notes and preferences;
  - "最近不吃X" is a rule;
  - a dish type ("素菜") is a count, not a rule.
- **Which dish:**
  - Ids come from the context block or a search.
  - When the dish is not clear, use `ask_which_dish`; never guess.
  - A dish the user names that is not in the library is not written: the reply says so.
- **The reply** says what was written, in plain words, and never claims a write that no tool made.
- **A low rating or a complaint about a dish on the current plan:** the agent may offer to swap it, in the reply. This replaces `conflict_v1` on agent threads. Nothing is changed without the user's word.
- **One message can ask for a meal and state memory.** Do both, memory first (so an offered allergy counts in the plan).

`test_main_prompt_names_every_tool` covers the new tools.

### Line actions and the frontend

The memory item, undo, choose and confirm are today's, unchanged. They read `MemoryWrite` rows by thread and user message index, whatever engine wrote them.
- **Builder checks:** the agent row's `user_index` matches the message as the chat API counts it. The item shows on reload (`_items`).
- **No new frontend work is expected.** If the agent's lines need a field the frontend lacks, the builder adds it the way today's lines carry theirs.

### Safety: no line written twice

A memory tool call may run again when the turn resumes after an interrupt (the diner card, `confirm_conflicts`, the request-style question). A rerun must not write a second line or a second rating.

The builder makes the writes idempotent per turn and tool call: for example, by the tool call id stored on the line, with the row found by thread and user index. This was left to the builder in the parent design and must be pinned by a test that resumes a turn after an interrupt.

### Evaluation

**The runner.** `evaluation/memory.py` gains `--engine {extraction,agent}`. `extraction`, the default, is today's run. `agent` drives each case as one agent turn on an empty test database:
- the case's library, card, recent dishes, notes, preferences and rules are set up in the database and the Store, as the case describes;
- `earlier` becomes the conversation's earlier messages;
- `today` is the app date for the turn;
- any interrupt is answered as the planning runner answers it.

It scores the turn's memory lines with the existing matching and metrics. Each line's kind, dish, score, note action and target, preference action and target, and rule food and kind are read from the decision the tool wrote.

**Mapping the case fields** (my call; the builder writes it in the runner's docs):
- `expect` items are matched to the lines.
- A `choose` expectation matches an `ask_which_dish` line whose candidates hold the expected ids.
- `not_found` matches a `not_found` line.
- **Plan-writing tools are stubbed in the memory run** (my call, builder check). The cases describe dishes by id and title only, with no ingredients or dish types, and the memory metrics do not score plans. So `make_plan`, `change_plan`, `confirm_conflicts`, `change_counts`, `change_conditions`, `change_diners` and `save_plan` are recorded and return a fixed "done, nothing to report" result. The read tools run on the seeded library (recipe rows with the cases' titles). Planning behaviour, including the offered allergy in a plan, is checked by the planning sets and tests (see "The offered allergy in the planning sets").
- **The gate** (my call, builder check). `only_memory: false` covers more than meal requests (thanks, questions, a friend's rule), so "no plan tool called" cannot be scored on it. The agent's gate metric is scored on `only_memory: true` cases only: a **false gate** there is a plan-writing tool called on a message that only states memory. The threshold stays 0. A meal request the agent ignores is not scored by the memory sets; the planning sets cover it.
- **`expect_conflicts`** becomes "the reply names each expected dish and offers a swap". It is reported, not a threshold: it is judged from text. The builder checks with dish titles in the reply, and the round's notes give the user's reading of a sample.
- **False memory:** a case with `expect: []` where any line was written.

**Thresholds** (the same as `memory_v3`'s; agreed with the user 2026-12-04):
- In every run of every set: false memory 0, false gates 0, rule precision and recall 1.00, `complaint_missed` 0, `note_lost` 0.
- Cases passed in all three runs: development at least 90%, held-out at least 85%, held-out 2 at least 85%.

**The round.**
- Three runs per set, as the memory rounds are run, with a cost estimate given first and the user's approval.
- The round is recorded in `docs/memory-evaluation-history.md` as an agent round, with the engine in its row, and summarised in `docs/chat-agent-evaluation-history.md`.
- `main_v4` is frozen once a run records it.
- **Held-out sets:** subagents never open them. The main session runs them and reads only the scores and the failing cases' summaries, as for earlier held-out rounds.

**The offered allergy in the planning sets.** The planning development scenarios gain a few cases where the user states their own allergy or rule together with a meal request or a change ("我对花生过敏，帮我做个晚饭" with a peanut dish in the library), checked by the existing `must_failures`: no dish that breaks the rule. They run in the planning round of this plan, on both engines.

**What a miss leads to.** A threshold missed is recorded as it is. The fixes go to the carryover for plan 4's prompt tuning, unless the miss is a code fault, which is fixed on this branch.

### Other changes

- `api/chat.py` keeps not starting the memory job on agent threads.
- The carryover item "The agent says nothing about memory and writes none" is closed by this plan.

## Constraints

- The project rules in `CLAUDE.md`:
  - the user runs every git command that changes the repo;
  - the interpreter from `.vscode/settings.json`;
  - no new packages;
  - no `.env` access;
  - repo files in English.
- Test database only, or the check database `minemydinner_check`. One pytest at a time.
- Paid evaluation runs need a cost estimate and the user's approval first.
- Frozen prompt versions are never edited.
- Subagents never open `docs/private/`, files named `*heldout*`, or `backend/eval_data` beyond the development case files and `runs/`.

## Decided by the user

- Plan 2b builds the memory tools and also makes the memory sets run on the agent engine, with a paid round (2026-12-06).
- Approach A: one tool per kind of memory, dishes by id (2026-12-06).
- An offered allergy counts as a hard rule in its thread until refused (2026-12-06).
- A new rule or allergy that dishes on the current plan break is fixed in the same turn: code removes the unlocked dishes and the agent refills; locked dishes are kept and asked about (approach A, for allergies and rules, 2026-12-06).
- The plan waits for the memory in a turn, never the reverse (discussed 2026-12-06; how one message orders a rule call and a plan call is my call, see "Memory before the plan, in one message").

## Left to the builder

- The exact tool argument names and result fields, within the above.
- Whether `not_found` is its own tool or part of `ask_which_dish`.
- The idempotency key for memory writes on a resumed turn.
- How the offered allergies are fed into each plan path's rule set (one helper for all paths).
- The context block's layout and the cut order details within the budget.
- The runner's seeding of the Store and database for agent cases, and the mapping docs.
