# Phase 1: a shorter main prompt, `main_v6` (design)

Branch `feat/phase-1-main-v6`. The third plan 4 branch, after the main agent tools decoupling branch (`2026-12-31-phase-1-main-agent-tools-decoupling-design.md`, which shipped `main_v5`).

## Intent

The user wants `main_v6` to be **maintainable** (user, 2027-01-01). Each miss so far has added a line to the main prompt (`main_v1` 5.1k characters, `main_v5` 20.4k characters), so it is now hard to tell which line does what, which lines pull against each other, and why a scenario fails. The branch also fixes the agent behaviour misses `main_v5` left (chat-agent round 12, memory round 7), and builds a new held-out set whose sentences the user writes.

"Shorter" is a result, not the measure. The measure:

1. **One place per behaviour.** Today, for example, refilling after a change is spread over five sections (Counts, Memory, Conditions and diners, After a change, Buttons).
2. **The prompt holds decisions, not facts.** What a tool description or result already says (field meanings, refusal reasons, what code does) is not restated; the prompt says when to act, when to ask, and what the reply says. This is the previous branch's rule, "facts come from code, decisions are made by the agent", applied to the prompt.
3. **Scenario patches become general principles** (user, 2027-01-01). A line written for one scenario (for example `main_v5`'s "With a fridge-only refusal of a seafood dish, 允许购物 is followed by `change_plan`…") is rewritten as the principle it stands for; examples are kept only where a rule is easy to misread.
4. **A rule list** (`docs/main-prompt-rules.md`, committed) names every rule of `main_v6`, where it sits, and where it came from (a user decision or an evaluation round), and records every `main_v5` patch line or example that was removed, with the scenario it served. When a scenario fails later, the list shows whether a rule is missing, conflicts with another, or is there and was not followed, before anything is added.

## Goals

- `main_v6` meets the four-point measure above. Its only length rule: it is not longer than `main_v5` (20,398 characters, line ends read as LF; user, 2027-01-01), checked by a test. There is no smaller budget; the count is reported. If a needed rule would take it past `main_v5`, work stops and the user is told; a rule is never cut or narrowed to fit.
- The round-12 behaviour misses listed under "Scope" are fixed in code, scoring or the prompt.
- The bar (see "Evaluation"): not below round 12's three runs of `main_v5` on every regression set, and not below `main_v5` on the new held-out set, run side by side.
- The rule list exists, is pinned by a test, and is the first thing read before any later change to the main prompt.

## Non-goals

- No change to `make_plan`'s inside (the shortlist, `planner_v7`, the first plan).
- No memory redesign (the third plan 4 branch, memory on the agent engine); only the memory false gates named below.
- No change to the workflow engine or its prompts.
- No limit counters, conversation trimming or default engine switch (out of plan 4).
- No new tools. Tool descriptions may change where a fact moves out of the prompt into them (this changes `MAIN_TOOLS_VERSION`).

## Anti-goals (a failure even if it works)

- A rule narrowed to a literal phrase, or dropped, in the rewrite (`parse_v11` before its review).
- A prompt tuned to the regression sets' sentences that does worse on sentences it has not seen (`parse_v12`, `follow_up_v14`).
- A decision judged on one run.
- Editing `main_v5` or any other recorded prompt version; editing scenario expectations without the user's approval.
- A workflow result that moves: every workflow test and snapshot passes unchanged.

## Why the two earlier shortenings lost, and what this design does about each

| Earlier | What happened | Here |
|---|---|---|
| `parse_v11` / `parse_v12` (round 23) | Written from a checklist into a 10,000-character budget; a review had to restore three rules narrowed to literal phrases; the budget then forced more trimming. 36/36 on the development sets, 8/11 on the new held-out set, two must failures. | No budget below `main_v5`'s length, only a ceiling at it, and a rule is never cut to fit (the user is told instead). The rule list is written and reviewed by the user **before** the prompt; a fresh subagent then checks the prompt against the list for narrowed or missing rules; a test checks each rule by a key phrase. |
| `follow_up_v13` / `v14` (rounds 19-20) | Written from scratch with fewer examples; perfect on the development set, below the regression bar (48.67 against 50.0) with one must failure; a people rule lost in the rewrite came back only after a run showed it. | The rewrite starts from `main_v5`'s own rules (the list), not from a blank page. Every removed example is recorded with its scenario, so a failing scenario points at what was removed. |
| Both | Tuned on development sentences; judged partly on single runs. | The nine change sets are regression sets now, so reading their misses and editing is tuning. At most two edit-and-run rounds after the first full run; after that, no edit from reading misses. Every comparison is three runs. The new held-out set is run last, once per version (three runs each), and no subagent opens it. |
| Both | The held-out bar was an absolute gate, with no same-day reference. | On the new held-out set `main_v5` and `main_v6` are run side by side, three runs each, on the same code, so the question "did the shorter prompt generalize worse" is answered directly. |

## Constraints

- `main_v5` is frozen; the new prompt is `main_v6`. `MAIN_PROMPT_VERSION` becomes `main_v6`; its sha256 is pinned after its first recorded run; `docs/prompt-versions.md` gets its entry.
- For the side-by-side held-out runs the evaluation can run `main_v5` on the branch's code (a way to choose the main prompt version per run, recorded in `summary.json`; the builder picks the mechanism). Tool descriptions changed in this branch reach both versions alike.
- Paid evaluations only after a quote the user accepts; clean work tree; `--with-embeddings`; regression sets before the held-out set. Each round goes into `docs/chat-agent-evaluation-history.md` and the memory round into `docs/memory-evaluation-history.md`.
- Test database or `minemydinner_check` only; one pytest run at a time; frontend tests in PowerShell.
- The held-out set: the user writes the sentences; Claude builds the yaml in the main session; subagents never open it; it is committed; its sentences never go into prompts, docs, tests or other scenarios (docs name scenarios by id only).
- Deferred review findings go to `docs/phase-1-carryover.md` with a status tag.

## Approaches

**Fixes and shortening: one version or two** (user chose A, 2027-01-01):

- **A. One version, code first (chosen).** Code and scoring changes first; then the rule list; then `main_v6` written from the list with the fixes in it; one full paid round. One paid round, and each behaviour is written once. A moved number cannot be split between "fix" and "shortening"; the rule list makes a failing scenario traceable to a rule instead.
- B. `main_v6` a restructure with no intended behaviour change, then `main_v7` with the fixes. Shows cleanly whether shortening alone hurts, at about twice the cost, and the fixes go back to being lines added on top. Not chosen.
- C. Fixes added to `main_v5`'s structure, no shortening. Against the branch's purpose. Rejected.

**Scenario patches** (user chose A, 2027-01-01): rewritten as general principles, each removed line recorded in the rule list (rather than kept verbatim and only moved).

**Held-out comparison** (user, 2027-01-01): `main_v5` and `main_v6` side by side on the new set.

## Scope

### 1. Code and scoring first

Facts by code, decisions by the agent.

1. **Candidates mark dishes removed earlier** (carryover: "Candidates can list a dish removed earlier in the same turn", widened in the final review; user, 2027-01-01: code marks the fact, the agent decides). A refill candidate that was removed earlier is still listed, with a mark, and ranked after the unmarked candidates of its category: `"removed": "by_user"` for a dish the user removed in this thread since the last new meal (`user_removes`, a locked dish removed with a quote, a dish removed by hand on the card), else `"removed": "this_turn"` for a dish removed earlier in this turn by any tool. A dish this same call removes stays excluded, as today. A dish removed and later added back is on the plan and so not a candidate; if it leaves again, the mark follows its latest removal. The marks are read from the thread's cards (their edit logs) and the turn's snapshot, with no new thread state, and start over at each `make_plan` (a new meal). `main_v6` gets the principle: a dish the user removed is picked again only when the user asks for it; a dish removed this turn is not put back. Adding a dish the user names is never blocked: `search_recipes` and `change_plan` ignore the marks.
2. **A `quote` is for a dish the user named** (carryover: "One `quote` lets every stock or time refusal of the call through"). The user first chose a code check (the quote must contain the dish's title or alias), then, when the build found that recipes have no aliases and that one dish goes by other names (the user may say 西红柿牛腩 for a library dish 番茄牛肉), chose the prompt (user, 2027-01-01): whether the user's words name a dish is the agent's judgement. Code keeps today's check (the quote is the user's words from this message). `change_plan`'s description says the quote is the user's words from this message that name this dish (its title, a near name or a short name), never for a dish the agent chose itself to meet a wish. `main_v6` states the principle (Scope 3). The regression runs show whether a wish still lets an unstocked dish through.
3. **An unmet wish said in a reply counts when no card was made** (carryover: "The unmet-wish check cannot see a refusal that made no card"; `fridge_only_spicy_unmet` and `rice_instead_of_noodles_english` fail in every run). When the turn's `change_plan` results were all refused and no card was made, `expect_wish_unmet` passes on a code-written fact of the turn (every entry refused, each with its reason) together with a reply that is not empty. My call: the facts of the refusal count, not the reply's wording; no LLM judge.
4. **The gap check's edges** (carryover, Task 10 review): a turn that paused on a card and was resumed is not `gap_left_unfilled`; `agent_gap_failures` skips a limit-ended turn (`LIMIT_REPLY`) as it skips a rollback; the `_stub_drive` stub checks that the last entry is the judged turn.
5. **The import link on a gap card** (carryover: "A gap card shows the import link without the agent offering it"; user, 2027-01-01). `next_actions` (`agent/card_text.py`) adds `import_recipes` for `not_enough_in_library`, `H4`, `named_ingredient` and `H7`. On an agent change card (`agent/main/conditions.py`, the caller of `next_actions` for cards built by the agent's changes) the link is dropped when `H4` is its only source: a count gap after a change usually means the agent has not refilled, not that the library lacks dishes. The other three sources keep the link; `make_plan`'s cards and every workflow card are unchanged (`next_actions` itself is not edited). The four scenarios expecting the link were checked: `new_plan_unmeetable_wish` (revise) and `one_meat_one_vegetable_no_safe_meat` (plan2a) are first-plan cards, unaffected; `named_dish_not_in_library` already gets it from `offer_action`; `partial_named_missing_and_soup` then gets it only from `offer_action` for the named dish not in the library, which `main_v5` already asks for (its round-12 failures got the link from `H4` because the soup was not added).
6. **Offered buttons in button order** (carryover, final review): `_with_actions` sorts the merged list by `NEXT_ACTION_ORDER`, unknown actions last.
7. **`fav_liked_with_chicken` investigated first** (carryover; failed in every round-12 run): read the three runs' transcripts, report the cause to the user, and only then decide whether it is a code, prompt or expectation matter. My call: if the cause is inside `make_plan` (the favourites shortlist or the planner), it is reported and carried over to the planner branch, not fixed here (non-goal); the favourites set's bar does not count on it.

After 1-6, round 12's run folders are re-judged with the new scoring (`python -m minemydinner.evaluation.rejudge`). Items 3-4 move judged results; items 1, 2, 5 and 6 change tool behaviour and are measured only by the paid round. The re-judged round 12 (mean of three runs) is this branch's bar.

### 2. The rule list (`docs/main-prompt-rules.md`)

Written before `main_v6` and reviewed by the user. One row per rule:

- id, the rule in one sentence, the section of `main_v6` it lives in;
- source: the user decision (date) or the evaluation round and scenario ids that led to it;
- for a `main_v5` line: kept as is, rewritten as a principle (which), moved to a tool description, or dropped because a tool result now says it;
- for a removed patch line or example: the scenario ids it served.

A second table lists the new rules for the round-12 fixes (below). The list ends with "How to change the main prompt": read the list first; decide whether the miss is a missing rule, a conflict, or a rule not followed; a rule not followed is not fixed by restating it.

A test (`tests/test_main_engine.py`) checks each rule of the list by a key phrase in `main_v6`, as `parse_v11`'s test did, so a later edit that drops a rule fails.

### 3. `main_v6`

Written from the rule list, section by section, not by trimming `main_v5`'s text. Sections by job (for example: role and context; tools; a new meal; changing the plan and refilling; memory; replies and asking; guarantees), each behaviour in one of them. Facts that tool descriptions or results carry leave the prompt; where a fact is needed and no description carries it, it moves into that tool's description (tools version changes).

New principles for the round-12 misses (carryover, "Deferred from the main agent tools decoupling plan"):

- **Act when the meaning is clear** ("The agent asks where the tools already give what to do"; must failures in all three runs): when the user's meaning is clear and a result gives candidates or surplus dishes, pick and say what was picked; ask only when the choice is the user's (several readings, or a wish the candidates cannot tell apart). Never say a change was made that no tool made.
- **No candidates means stop and explain** (`add_one_everything_else_has_egg`, every run): an empty candidate list with its `left_out` reasons is the answer; say that nothing fits and why, offer the button the reason supports, and do not search again for the same gap.
- **A lasting preference never changes the card by itself** (memory round 7 false gates): a preference (`save_preference`, a taste such as "喜欢清淡") that conflicts with a card dish is saved and the conflict named, with a swap offered; the plan changes only when the user asks. This is `main_v5`'s low-rating rule widened to preferences. It does not cover rules or allergies: `save_rule` and `offer_allergy` keep removing the dishes they break, with the designed refill, and the user's allergy decisions of 2027-01-01 stand. The cases it aims at are the preference-conflict cases of the memory sets (development `pref_add_spicy_conflict_zh`, `pref_same_restated_conflict_zh`, `pref_conflict_en`, and the held-out set's preference-conflict cases, by id only).
- **A quote is the user's naming of a dish** (with Scope 1.2).
- **A removed dish comes back only when the user asks** (with Scope 1.1): a candidate marked `by_user` is picked only when the user asks for it again; one marked `this_turn` is not put back.
- **The reply states only facts a tool result gave** (Task 1 investigation, user 2027-01-01): for example, never that the plan's dishes are the only highly rated ones when no result said so.
- "再配个素菜" read as a one-dish meal (previous design, "a reading miss for the next branch"): covered by the counts principle if the rewrite states relative counts; checked in the regression runs, no patch line.

### 4. The new held-out set

- The user writes the sentences and, with them, what each should do. Claude in the main session builds the scenarios (context, library, first plan or first message, expectations), shows the expectations to the user for approval, and commits the yaml with `role: held-out`.
- Coverage (my proposal, for the user): change turns on the agent engine across the round-12 miss kinds (a gap with candidates, a surplus, empty candidates, a named dish not in stock, a wish the plan cannot meet, a preference conflicting with a card dish) and a few ordinary turns (a question, a save, a greeting), Chinese and English, about 15-20 scenarios. The file name and library choice are the builder's (a new library is preferred, so the held-out sentences do not lean on dishes the regression sets use).
- Run last, after the regression bar is met; `main_v5` and `main_v6` three runs each. Not opened by any subagent; no edit to `main_v6` after reading it.

## Evaluation

### Scoring changes, free

Scope 1 items 3-4, then re-judge round 12's three runs of the nine sets and the four first-plan sets. The re-judged means are the bar.

### Paid rounds (quote first, each step)

1. **Development runs** (at most two edit-and-run rounds, each a single run of the nine sets, about $0.46 each), to catch a broken rewrite before three-run rounds; stop editing after the second.
2. **Full round, three runs**: the nine sets (about $0.46 per run), the four first-plan sets (about $0.15 per run), the memory sets (about $0.28 per round of three sets, three rounds). About $2.7 in all.
3. **Held-out, side by side**: `main_v5` and `main_v6`, three runs each (about $0.05 per run for 15-20 scenarios, so about $0.3).

### The bar

- Nine sets: mean of three runs as expected at least the re-judged round-12 mean, and mean must failures no more than its mean.
- The three scenarios with must failures in every round-12 run (`fridge_only_and_three_dishes`, `partial_named_missing_and_soup`, `add_one_everything_else_has_egg`) pass in at least two of three runs. My proposal, since they are the branch's purpose.
- Each first-plan set: mean not below round 12's mean.
- Memory: each set's cases passed in all three runs not below round 7's mean, and false gates below round 7's (development 3.7-5, held-out about 5).
- Held-out: `main_v6`'s mean as expected not below `main_v5`'s, and no more must failures.
- A set that misses: the user decides on what the runs show; no rerun to chase a better number.

### Browser check

On `minemydinner_check` (backed up first, to `docs/private/backups/`), by the user: a change with candidates acted on without a question, an empty-candidate answer with its button, a preference conflicting with a card dish.

## Order of work

1. Investigate `fav_liked_with_chicken`; report.
2. Code items 1, 2, 5, 6 (Scope 1).
3. Scoring items 3, 4; re-judge round 12; record the bar.
4. The rule list; the user reviews it.
5. `main_v6`, tool description moves, tools version, the rule-list test; a subagent review against the rule list.
6. Development runs (quote first, at most two).
7. Full round (quote first), history docs.
8. The user writes the held-out sentences; Claude builds and commits the set; side-by-side runs (quote first).
9. Browser check by the user; carryover; final review.

The user commits after each task.

## Workflow impact

None intended. The `quote` change is a `change_plan` description (agent only; the workflow's quote check in `agent/frame.py` is not touched). The import-link change is in the agent's caller of `next_actions`, not in `next_actions`, which the workflow's `graph.py`, `plan_card.py` and `change_step.py` share. Every workflow test and snapshot must pass unchanged (anti-goal).

## Open for the user

- The held-out set's coverage and size (Scope 4); needed only before step 8.

## My calls (for the user to check)

- `expect_wish_unmet` counts an all-refused, no-card turn by its code-written facts.
- "Removed by the user" for the candidate mark: `user_removes`, quoted locked removals and hand removals, not `replace` outs; reset at `make_plan`. Marked candidates rank after unmarked ones; a dish this same call removes stays excluded.
- The preference principle covers `save_preference` only, not rules or allergies.
- `fav_liked_with_chicken`: a cause inside `make_plan` is reported and carried over, not fixed here.
- At most two development edit-and-run rounds.
- The must-failure rule for the three stable scenarios (two of three runs).
- Memory's false gates must fall below round 7's.
- The rule list's location and shape.

## Left to the builder

- The section names and order of `main_v6`.
- How the evaluation runs `main_v5` on the branch's code for the side-by-side run.
- The held-out file and library names.
