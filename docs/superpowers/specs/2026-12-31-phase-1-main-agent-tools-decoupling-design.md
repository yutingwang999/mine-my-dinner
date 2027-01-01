# Phase 1: main agent tools decoupling, `main_v5` (design)

Branch `feat/phase-1-main-v5`. The second plan 4 branch (user, 2026-12-30), measured against the `main_v4` baseline of the agent change-scoring branch (chat-agent round 10).

## Intent

The user wants three things, in this order and over three branches (user, 2026-12-31):

1. **This branch: decouple the main agent's tools.** Remove the places where two tools do the same job, and let the tools' results carry the facts the agent now has to fetch or work out itself. The prompt changes only as far as the tools change (`main_v5`).
2. **Next branch: a shorter prompt (`main_v6`)** on the new tools, with the reading misses that remain, and a new held-out set written by the user, run last.
3. **Then: memory on the agent engine** (the "`main_v4` misses the memory thresholds" carryover item and its neighbours).

One branch for all three would be too large to review, and a paid round could not tell which change moved a number. Tools come first because the prompt is written against the tools: shortening it first would mean writing it twice.

The rule for every tool change (user, 2026-12-31): **facts come from code, decisions are made by the agent.** Code computes gaps, candidates, conflicts and the reasons a dish was refused; the agent chooses which dish, whether to fill or ask, what to tell the user. Code never picks a dish for the agent, and no model hidden inside a tool decides for it. Guarantees stay in code (rules and allergies need the user's confirmation; locked dishes need the user's words; stated conditions hold for dishes the agent chose itself).

Why now: `main_v4` (18.5k characters) spends much of its length on how the tools fit together: one plan-writing tool per message, refill after four different tools, two routes to relax the split, two places for this meal's avoidance, two places for the user's own rules, `confirm_conflicts` repeating `change_plan`'s arguments. The largest group of round-10 misses (8 scenarios: a change left short or not made) is the agent skipping the "read the gap, search, refill" step; the second (4: a change breaks a fridge-only meal) is a dish the agent picked against a stated condition, which code only reported afterwards.

## Goals

- One entry per job: one way to relax the split, one place for this meal's avoidance, the user's own lasting rules only through the memory tools, one tool for changing dishes (with or without asking for confirmation).
- Every result that leaves the plan short carries ready refill candidates; a result with no candidates says why, by reason.
- Dishes the agent chose itself cannot break the meal's fridge-only mode (stated or the default) or a stated time limit; a dish the user named can, with the user's words quoted, and the result says which condition it breaks.
- Every refused dish in a result is named, with its facts.
- The code-only carryover items listed under "Scope" are done.
- `main_v5`: `main_v4` with what code now does removed and the new tool use added; no rewrite.
- The bar: not worse than before (user, 2026-12-31), see "Evaluation".

## Non-goals

- No change to `make_plan`'s inside: the shortlist, the planner (`planner_v7`, frozen) and the first plan stay as they are (user, 2026-12-31). The planner-side shortlist items in the carryover go to a later planner branch.
- No prompt rewrite or shortening beyond what the tools need (that is the next branch).
- No new held-out set in this branch.
- No change to the workflow engine.
- No query tool for older saved dishes (decided in the memory branch, from its records; user, 2026-12-31).
- No conversation trimming, limit counters or default engine switch (moved out of plan 4; user, 2026-12-30).

## Anti-goals (a failure even if it works)

- Code deciding for the agent: picking the refill dish, removing a surplus dish, or asking in the agent's place.
- A workflow result that moves: every workflow test and workflow spec/result snapshot passes unchanged. If one would have to change, work stops and the user is told.
- Scenario expectations edited to fit the new tools without the user's approval.
- Editing `main_v4` or any other recorded prompt version.

## Constraints

- Prompt versions any record used are frozen (`main_v4`, `planner_v7` and earlier); the new prompt is `main_v5`. The tool set changes, so `MAIN_TOOLS_VERSION` changes; the main tools' spec and result snapshots are rewritten only for the accepted changes (`MMD_WRITE_SNAPSHOTS=1`).
- Paid evaluations only after a quote the user accepts, with a clean work tree, `--with-embeddings`, regression sets first. Every round goes into `docs/chat-agent-evaluation-history.md` (and the memory round into `docs/memory-evaluation-history.md`).
- Test database or the check database `minemydinner_check` only; one pytest run at a time; frontend tests in PowerShell from `frontend/`.
- Deferred review findings of each task go to `docs/phase-1-carryover.md` with a status tag.

## Approaches

**Who fills the plan after a change** (the main decision; the user chose B by the rule above):

- A. Code fills the gap itself with the first fitting dish from the search. Cheapest and steady, but blind to the user's wish, and code makes the decision. Rejected.
- **B. Code returns candidates, the agent picks (chosen).** The result carries up to five fitting dishes per missing category with their facts; the agent adds one with `change_plan` or asks. One call instead of search plus change; the agent still has to act on the gap, so the evaluation checks that it did.
- C. The tool calls the workflow's picker model inside and fills the plan. Removes the step from the agent, but the decision sits in a hidden model the agent cannot see or overrule. Rejected.

**Stated conditions on a change** (user, 2026-12-31): report only (today: the dish goes in, `problems` says it breaks fridge-only) or refuse. Chosen: refuse dishes the agent picked; let a dish the user named through with a quote, and say what it breaks. This matches the user's rule that a named swap over the time limit is made and then warned about.

**Saved dishes in the context block vs a query tool** (user, 2026-12-31): a tool would add a main-model call (about 20k input tokens) to every message about a past dish, which the list (about 300 tokens) avoids, and the note labels (n1, n2...) hang on the listed dishes. Chosen: keep the list and add ratings; a query tool for older dishes may come in the memory branch as an addition.

## Scope

### Tool changes

1. **`change_plan` refusals with facts.**
   - In a meal whose `mode` is `fridge_only`, whether the user stated it or it is the default (`agent/request.py` sets an unstated mode to `fridge_only` and lists it in `defaults_used`; user, 2026-12-31: the card says fridge-only, so the plan keeps to it, as the workflow's change path does in `agent/frame.py`), a dish added or brought in by `replace` that misses a stock ingredient is refused `not_in_stock` with the missing ingredients. A dish over a stated time limit (the firm limit of `over_time_limit` in `planning/search.py`) is refused `over_time_limit` with its time and the limit.
   - A refused dish of these two kinds goes through when `quote` holds the user's own words from this message, copied exactly (checked as for a locked dish's removal). The dish then enters the plan, and the result lists the condition it breaks (in `problems`, as today), so the reply can warn.
   - The pair rule stays: a refused replacement leaves the old dish in place; other parts of the same call apply.
   - Every `refused` entry, old reasons included (`not_in_plan`, `locked_without_quote`, `not_in_library`, `already_in_plan`, `past_target`, `breaks_split`), carries the dish title and the facts of its reason.
2. **`confirm_conflicts` merged into `change_plan`.** `change_plan` gains `confirm` (default false). False: conflicts of added dishes return `needs_confirmation` with the conflicts and change nothing, as today. True: the user is shown the conflicts and confirms or declines, through today's confirmation flow (the same interrupt, resume value and frontend card); `declined` changes nothing. The agent sets `confirm` only when the user asked for that dish (a guarantee: the agent can ask, never grant). `confirm_conflicts` leaves the tool set.
3. **Refill candidates.** Every plan-writing result whose `count_gaps` is not empty (`change_conditions`, `change_diners`, `save_rule` / `offer_allergy` when the rule removed dishes, a button's `apply_button` result, `change_counts` that raises a count, `change_plan` that leaves a gap) carries `candidates` per missing category. `make_plan` and the "plan again" button (which runs `make_plan`'s path) carry none: the first plan stays as it is.
   - Up to 5 dishes, in the order of the same search the planner uses, with the meal's conditions and query.
   - Each with id, title, dish type, time, missing ingredients (shopping mode), and the user's rating when there is one.
   - Left out: dishes that break a diner rule or have unknown allergens, dishes missing stock on a fridge-only meal (stated or default), dishes over a stated time limit, dishes needing cookware the user does not own (as the workflow's change path leaves them out, `agent/frame.py`), dishes already on the plan.
   - When a category has no candidate: an empty list and, per reason, how many dishes of that category were left out (for example 4 by Diner 2's peanut allergy, 2 missing stock), so the agent can explain and offer shopping or fewer dishes.
   - A result with `count_surplus` lists the unlocked plan dishes that could go; code removes none.
   - Candidates appear only in tool results, never in the context block (user, 2026-12-31).
4. **One entry per job.**
   - `any_mix` leaves `change_conditions`' arguments; relaxing the split is `change_counts` `relax_split` only (the button already runs it).
   - This meal's avoidances are written only by `change_conditions` `avoid_add` (on a plan) and `make_plan`'s `meal_avoid` (a new meal). `change_diners` no longer takes the user's own avoided food for this meal.
   - `self_rules` in `make_plan` and `change_diners` keeps only `diet_words` ("我吃素" cannot be a lasting rule, so it can still apply to this meal); the user's own allergies and avoided foods go only to `save_rule` / `offer_allergy` (carryover B5). Guests' and saved friends' rules are unchanged.
   - In the main agent's own request schema only (`agent/main/schemas.py`), an allergen outside the fixed list is kept as an avoided item, and the result says it was not on the allergen list and is avoided instead. The shared `known_allergen_names` (`agent/request.py`) is not changed, so the workflow parse keeps its behaviour; the workflow side stays an `Open` carryover item.
5. **`change_diners`.**
   - A saved allergy of a diner who joins removes a conflicting dish the user added by hand (as on the workflow), and the result says why (user, 2026-12-31). So does any allergy confirmed on the diner card in this call, a joining guest's or anyone's already eating, saved or for this meal only (user, 2027-01-01). Dietary restrictions, unknown allergens and an allergy only offered keep the dish as an open conflict. Which locked dishes this covers follows the workflow's rule for which locked dishes, with these exceptions (the builder reads it from the workflow's diner-change code and pins it with a test); a dish the agent added through `change_plan` is not locked and already leaves as today. A dish the user already confirmed against that same conflict stays. An allergy only offered in this thread and not yet confirmed keeps today's behaviour: the dish stays and the agent asks (`own_rules` `own_allergy_shrimp_hand_added`).
   - On contradictory stated counts (`unclear`), nothing is saved: the constraints, settled diners and plan stay as they were, and the result gives the problem for the agent to ask about.
6. **Small facts and fixes.**
   - `search_recipes`' `dish_type` becomes an enum in the schema (carryover K1-b).
   - `get_recipe` returns the user's rating and notes for the dish (B6).
   - The context block shows the rating after each current-plan dish and each "Recent saved dishes" line that has one ("rated 5"); nothing else is added there.
   - An agent card with no dishes offers no buttons. This covers cards emptied by changes: `make_plan`'s `no_plan` card keeps its buttons (user, 2027-01-01).
   - `change_counts` `set` can state an at-least bound on the meat and vegetable sides, as `make_plan` and `change_diners` can. `agent/main/counts.py` is also used by hand edits (`agent/edits.py`) on agent threads; a test pins that hand edits give the same results.
   - A set whose stated sides are all bounded, and no total or other category is stated, keeps the unstated categories (user, 2027-01-01).
   - `make_plan`'s description says what `favourites_left_out` and `favourites_none` mean (`favourites_none` also covers favourites only of dish types this meal does not need; the reply need not name a left-out favourite, user 2026-12-30).
7. **`offer_action` (new tool).** The agent calls it to show a button under this turn's reply; the first and only action is `import_recipes`, with the dish name. The agent decides when (for example a dish the user named that a search does not find). The frontend already has the import button (it links to `/import`); agent threads learn to show it. An unknown action is an error result. Extended by the user's decision (2027-01-01): `offer_action` also offers the condition buttons `switch_to_shopping`, `drop_time_limit`, `relax_split`, `fewer_dishes` and `relax_named`, because a change that `change_plan` refuses entirely makes no card and so no button. Code checks that a button applies to the current plan; the agent decides when to offer it. A button pressed on the copy of the current plan revises that plan. A button that no longer applies at the end of the turn is not shown. The user also decided (2027-01-01) that after a condition button is pressed, the agent makes again the change the condition blocked (one `main_v5` line).

### Investigations first (no code change unless they find a defect)

- `partial_named_missing_and_soup` (revise, round 10): why `change_plan` was refused four times before the fixed "这次没处理完" reply. The finding may change a tool task; it is reported to the user before that task starts.
- Whether text the model writes beside a tool call reaches the chat reply (carryover, memory plan browser check). The finding is reported to the user, who decides whether it becomes a fix in this branch.

### `main_v5`

Written once, after the tool changes are final: `main_v4` with the four refill paragraphs, `any_mix`, `confirm_conflicts` and the own-rules exceptions taken out, and the new use put in (pick from `candidates` or ask; quote the user's words for a named dish that breaks a condition; `confirm`; `offer_action`; the facts in `refused`). The memory and first-plan sections change only where a tool changed. `MAIN_PROMPT_VERSION` becomes `main_v5`; its sha256 is pinned after its first recorded run; `docs/prompt-versions.md` gets the entry.

### Carryover items touched by the way

The "any later touch of this file" items of a file this branch edits are done in the same task (for example the shortlist tidy-ups if `planning/shortlist.py` is touched by the candidates search). Planner-side shortlist items (variety in one meal, searching with a complete shortlist, the shortlist header line, `uses_expiring`, the favourites edges, the fallback proposal) are not in scope (user, 2026-12-31). "再配个素菜" read as a one-dish meal is a reading miss for the next branch.

## Evaluation

### Scoring changes (before any paid run)

- A new agent-only tool check: at the end of a judged agent **change** turn, the plan still has a `count_gaps` entry and the turn asked no question → a miss, `gap_left_unfilled`. It is not a must-never-be-wrong check. For this check (my call):
  - a question is a pausing card, or a reply that asks with ？ or ?, whether or not the turn called a plan or change tool, so "没有能做的了，要不要去买菜？" after an empty candidate list counts as asked;
  - gaps against a default target count as gaps (a gap is a gap whoever set the target);
  - turns that call `make_plan` (a first plan, or "plan again") are not checked: the first plan is out of scope, and the first-plan sets are measured against records that never had this check.
- The new behaviours may change what some scenarios expect (a fridge-only refusal, a named dish let through, the import button in `named_dish_not_in_library`'s `agent_expect`, the joining diner's saved allergy). Claude lists each candidate change with its reason; only the user-approved ones are written, each with an `agent_why`.
- Then the round-10 run folders are re-judged against the edited files with the new check (`python -m minemydinner.evaluation.rejudge`). That re-judged total and its must failures are the baseline of this branch.

### Paid rounds (quote first; about $1 in all by round 10, 8 and 5 costs)

1. Round 10's nine sets, once each, agent engine (about $0.45-0.6): counts, revise, diner_changes, parse, own_rules, memory_planning, revise_heldout, revise_heldout2, revise_heldout3.
2. The first-plan sets, because `make_plan`'s schema changes (`self_rules`): baseline, plan2a, diners, favourites (about $0.15).
3. The memory sets on the agent engine, three runs each, as memory round 5 (about $0.35): development, held-out, held-out 2.

### The bar: not worse than before (user, 2026-12-31)

- The nine sets together: as expected at least the re-judged baseline, and no more must-never-be-wrong failures than it.
- Each first-plan set: not below its latest recorded agent result (rounds 7-8).
- Memory: not below round 5 (development 45/84 passing all three runs, held-out 17/27, held-out 2 13/18).
- A set that drops is run three times more before a judgement (run-to-run variation is known on plan2a and diners); the user decides on what the three runs show.

### Browser check

On `minemydinner_check` (backed up first, to `docs/private/backups/`), by the user: the import button, the merged confirmation (`confirm`), a refill after a rule or diner change, and a fridge-only change refused and then explained.

## Order of work

1. Investigations (two above).
2. `change_plan` refusals with facts.
3. `confirm` merged into `change_plan`.
4. Refill candidates, empty-candidate reasons, surplus list.
5. One entry per job (`any_mix`, this meal's avoidances, `self_rules`, allergens outside the list).
6. `change_diners` (joining diner's saved allergy, `unclear` exit).
7. Small facts and fixes.
8. `offer_action` and the frontend.
9. `main_v5`, the snapshot rewrite, the new tools version.
10. Scoring changes, expectation changes approved by the user, re-judged baseline.
11. Paid rounds (quote first), history docs, carryover.
12. Browser check by the user, then the final review.

Tasks 2-8 touch the same files (`agent/main/changes.py`, `agent/main/conditions.py`, `agent/main/tools_*.py`) and run one after another. The user commits after each task.

## Decided by the user (2026-12-31)

- Three branches in the order tools, prompt, memory; this branch's goal is the tools.
- Facts from code, decisions by the agent; refill approach B.
- Up to 5 candidates per category, in tool results only.
- Fridge-only and time limit: refuse the agent's own picks; a dish the user named goes through with the quote and a warning.
- The default fridge-only mode counts as fridge-only for the refusal and the candidates. The rule applies to most plans (an unstated mode is the default), but a result changes only on a change turn where the agent would have brought in a dish missing stock; first plans are not touched, as `make_plan`'s planner already keeps to the mode. So a few scenarios beyond the four fridge-only misses may change; Claude lists each changed one for the user to judge.
- `refused` names each dish with its facts.
- The five overlaps: `any_mix` removed, this meal's avoidances in one place, `self_rules` only `diet_words`, allergens outside the list avoided with a word, `change_plan` + `confirm`.
- The first plan (`make_plan`'s inside) stays as it is.
- `offer_action` for the import button (not a button code adds by itself).
- The code-only items 1-10 as listed in the conversation (Scope 5-7 and the investigations).
- The saved-dish list stays in the context block, with ratings.
- The bar: not worse than before.
- A browser check in this branch.
- Planner-side shortlist items not in these two branches.

## Left to the builder

- The names of new result fields (the empty-candidate reasons, the allergen-outside-the-list note, the surplus list), as long as each names the dish or reason in plain words.
- How the candidates search is shared with the planner's search (one helper, no second ranking).
- The `offer_action` argument shape beyond `action` and the dish name.

## My calls (for the user to check)

- A named dish's quote is checked as the user's words from this message, as for a locked removal; code does not match the quote to the dish title (aliases would make that brittle).
- Missing cookware stays reported, not refused; only stock and the time limit are refused. Candidates do leave out dishes needing missing cookware, as the workflow's change path does.
- The `gap_left_unfilled` check's reading of a question, default targets and first plans (see "Scoring changes").
- `make_plan` and "plan again" carry no candidates.
- Which locked dishes such an allergy removes (a joining diner's saved one, or one confirmed on the card in this call) follows the workflow's rule for which locked dishes, with the exceptions above (dietary restrictions and unknown allergens keep the dish).
- The finding about text beside a tool call is reported; the user decides whether it is fixed here.
- Every result with a gap carries candidates, including `change_plan` after the agent's own removal, so there is one rule rather than a list of tools.
- Only an **allergy** removes a hand-added dish: a joining diner's saved one, or one confirmed on the card in this call, saved or for this meal only, a guest's included (user, 2027-01-01). A dietary restriction, unknown allergens or an allergy only offered keep today's behaviour (kept, asked), because the user's decisions named allergies. A dislike is soft and removes nothing.
- `gap_left_unfilled` is an ordinary miss, not a must-never-be-wrong failure.
- In this branch the three old revise held-out sets are run as regression sets: their scenarios are now named in the carryover's miss list. They change role to regression in the set table; the next branch's new set is the held-out set.
