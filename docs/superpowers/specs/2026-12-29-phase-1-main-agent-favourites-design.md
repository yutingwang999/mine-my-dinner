# Phase 1: favourites in planning (design)

Date: 2026-12-29. Branch: `feat/phase-1-main-agent-favourites` (from `main` at c58cfb1, after the tools review plan merged as PR #28).

Background: the tools review (`docs/investigations/2026-12-29-main-agent-tools-review.md`, K2 in Sections 4 and 5.B, and 5.C) and the carryover item "Ratings act only on dishes the search already found" (section "Deferred from the main agent memory-in-planning plan").

## Intent

When the user asks for "the dishes I love" or "the usual", today's plan often misses them. The shortlist is ranked by the request's query and cut per dish type before ratings count, so a dish rated 5 that nothing in the request points to never reaches the planner (`mem_favourites`, deferred since 2026-12-24). This plan lets the main agent say what kind of favourites the user asked for, lets code put those dishes in front of the planner, and teaches the planner (`planner_v7`) what they are. It should work in real use at the end of this plan, not only in an evaluation.

## Goals

1. A `make_plan` request field `favourites` with three values, `liked`, `often` and `both`, set by the main agent; absent means off.
2. With it set, code adds the matching dishes that pass every condition of tonight's request to the front of their dish type's shortlist.
3. The planner sees which candidates these are, by a field present only when the switch is set, and `planner_v7` tells it what to do with them.
4. A matching dish that tonight's conditions leave out is reported with the reason, to the main agent and in the run record.
5. "Plan again" keeps the switch.
6. A development set, an agent regression round and a held-out set show it works and breaks nothing.

## Non-goals

- "跟上次一样" (the last saved plan again): a different feature, not built here.
- Another diner's taste ("孩子爱吃的"): not a favourites request (user, 2026-12-29). The switch is about the user's own ratings and saved plans.
- The main agent's own `search_recipes` gets no new order or field (B2' not done, review 5.C).
- No change to `main_v4` (frozen; teaching the switch in a prompt is `main_v5`, plan 4), to the workflow engine, or to the workflow parse's `ParsedRequest` (`PARSE_SCHEMA_VERSION` stays).
- K1-b, B5, B6 and every other plan 4 item.

## Anti-goals (a failure even if it works)

- A plan without the switch changes: same shortlist, same opening, same hits as today (snapshots prove it).
- A favourite dish breaks a condition the user set tonight (allergy, diet rule, time limit, fridge-only, recency, a named ingredient).
- The switch turns on for a request that does not ask for the user's favourites ("想吃点好吃的", "随便做两个").
- The workflow engine sends different bytes to any model.

## Constraints

- The project rules in `CLAUDE.md`: the user runs every repo-changing git command (one-line commit messages); the interpreter from `.vscode/settings.json`; no new packages; no `.env` access; files in English.
- Test database only, or the check database `minemydinner_check`. One pytest run at a time, which every subagent dispatch must say.
- Subagents never open `docs/private/`, files whose names contain `heldout`, or anything under `backend/eval_data` other than the development sets and `runs`. Subagents run no paid evaluation.
- Used prompt versions are never edited: `planner_v7` is a new file; `planner_v6` and `main_v4` stay as they are.
- Paid evaluation: a quote first and the user's yes; always `--with-embeddings`; regression before the held-out set; every round written into `docs/chat-agent-evaluation-history.md`.
- After each task, findings deferred by its review go to a new section "Deferred from the main agent favourites plan" in `docs/phase-1-carryover.md`, each with a status tag.

## Approaches

The user chose between three (2026-12-29):

- **A. Pick from the shortlist's own search (chosen).** The shortlist's search already returns every dish that passes tonight's conditions (`limit=None`). With the switch set, code takes the matching dishes out of those hits and puts them first in their type. A matching dish that is not among the hits was left out by tonight's conditions; code looks it up once more with blocked reasons to say why. Every condition is checked in one place.
- **B. A separate favourites list, checked again and merged.** The conditions would be checked in a second place, and the two would drift apart when the search's filters change.
- **C. Rank the search by rating or times saved when the switch is set.** The query's relevance would stop counting ("爱吃的、要有鸡肉"), the added dishes could not be marked, and the planner's search, shared with the workflow, would change.

## Design

### The switch

- The main agent's `make_plan` request gains `favourites: "liked" | "often" | "both" | null` (default null). It is on `make_plan`'s request only: `change_diners`' `people` schema does not change. The main agent's own schema copy (`agent/main/schemas.py`, from the tools plan's A1) is what makes this possible without touching the workflow parse. How the field is attached (a subclass for `make_plan`, or a field on the main copy that `change_diners` leaves out) is the builder's, as long as `change_diners`' JSON schema stays byte for byte.
- Its description is the only teaching the main agent gets in this plan (`main_v4` is frozen). It says, in English, in the style of the other descriptions:
  - `liked`: the user asks for dishes they like or rate highly ("我爱吃的", "我打过高分的");
  - `often`: the user asks for what they usually cook ("老样子", "常做的那些");
  - `both`: both at once ("家里常做的、我爱吃的");
  - leave it out for anything else, including a general wish for good food ("想吃点好吃的"), "随便", and another person's taste;
  - it is not a search query and names no dish: code finds the dishes.
  The exact wording is the builder's within these points.
- `MAIN_TOOLS_VERSION` changes. The A0 spec snapshot (`backend/tests/snapshots/specs.json`) is regenerated for this accepted change, and the pinned main value moves to the new one; every other surface and version stays.
- The value is stored with the request (`request`, `plan_request`), so "plan again" and buttons that plan again keep it. Code reads it from the request dict; the workflow's `ParsedRequest` ignores the key and is not changed (it has no `model_config`, so pydantic's default drops unknown keys on validation). Any place that rebuilds the stored request from a validated workflow model (`model_dump()` of it, for example in `agent/actions.py` or the change-diners path) would lose the key: the builder finds those places and keeps the key through them, with a test that "plan again" after a diner change still has it.

### Which dishes count

Decided by the user (2026-12-29):

- **Liked:** a rating of 4 or 5.
- **Cooked often:** in 2 or more saved plans in the last 90 days, whatever the rating (an unrated dish counts; so does a dish rated 1 or 2: the user's words say what they want, code does not presume).
- `liked` takes the liked dishes, `often` the often-cooked ones, `both` the union.
- "Saved plan" and its date are those `exclude_recent_days` already uses (`meal_plans` / `meal_plan_items`); a plan counts once per dish however many times the dish appears in it. The 90-day window uses the same clock as `exclude_recent_days` (the real current time against `MealPlan.confirmed_at`), not `app_today`, so the two rules agree and nothing outside this feature changes (my call). The thread's own saved plan (`own_plan_id`) is left out of the count, as the recency filter leaves it out, so planning again after saving does not raise the counts (my call).

### Into the shortlist (approach A)

- Only when `deps.memory_in_planning` (the agent engine) and the request's `favourites` is set. Otherwise the code path is not entered and every byte is as today.
- One query reads the liked set, one the often set with each dish's saved-plan count (and its newest saved date for ordering). They live in a new module, `planning/favourites.py`.
- From the shortlist search's hits (all of tonight's passing dishes), code takes the matching dishes of each needed type and puts them first in that type, before the ranked candidates, without duplicates. Per type at most `slots_for(count)` of them, the same number as the type's ordinary slots, so the list is at most twice as long.
- Tonight's query does not narrow them (decided by the user, 2026-12-29). With embeddings the search gives every dish a distance to the query, not a yes or no, so code cannot tell whether a favourite fits "川菜" or "清淡"; the planner judges that (see `planner_v7`). The ordinary candidates after them are as today, so the dishes that fit the query are still there. `must_use` does not narrow them either: it asks for at least one dish, which an ordinary candidate can supply.
- Favourites past a type's cap are not shown; they go into the run record with the reason `over_cap` and are not reported to the user (my call).
- A favourite of a dish type tonight's request does not need is skipped silently: not added, not reported (my call).
- Order among them: rating high to low (unrated after rated), then saved-plan count high to low, then newest saved date, then the search's own order.
- A type's `complete` flag keeps its meaning: true when every passing dish of the type is listed.
- The picker's shortlist (workflow) and `fallback_ids` are unchanged.

### What the planner sees

- Each favourite candidate in the shortlist, and each favourite hit of the planner's own `search_recipes` on the same run, ends with `"saved_plans_90d": <count>` (0 for a liked dish not saved in the window). No other candidate or hit has the field. `rating` and `notes` stay where they are.
- The opening's request summary gains one line, only when the switch is set: `The user asks for: dishes they like` / `dishes they cook often` / `dishes they like or cook often`. Its exact place in the summary is the builder's; the A0 opening snapshots must not move when the switch is off.
- The planner's search knows the run's favourites through `PlannerDeps` (a set by the plan flow on the agent engine only).

### `planner_v7`

A copy of `planner_v6` with these changes only, used on the agent engine for every plan (the workflow keeps `planner_v5`):

- **A favourites rule:** when the summary has "The user asks for:", the candidates with `saved_plans_90d` are the kind of dish the user asked for; choose among them first when they also fit what the user said this turn (a cuisine, a taste, a named dish kind: "做两个我爱吃的川菜" takes only Sichuan dishes among them) and the other conditions; skip those that do not fit and fill the rest from the other candidates; do not search for more favourites (the best ones are listed).
- **The low-rating rule yields to the request:** when the user asks for dishes they cook often (`often` or `both`), a dish they cook often is not avoided for a low rating (`both` included: my call, since `both` is the union and the user decided low-rated often-cooked dishes count). Put it into the existing line that the user's words come before memory.
- **Two carryover items (review 5.C):** the "avoid a dish rated 1 or 2" rule says plainly that an unrated dish that fits as well is preferred to it (carryover "The planner chose a dish rated 1 with an unrated equal beside it"); and the note's rule that it names no dish outside the plan is made firmer (carryover "The planner's note named a dish next to the chosen one by id").
- Everything else word for word. `docs/prompt-versions.md` gets `planner_v7` and the new `MAIN_TOOLS_VERSION`; `planner_v6` stays frozen and its frozen-prompt test gains `planner_v7` once a run has used it.

### Liked dishes left out, and the record

- A matching dish not among the shortlist search's hits is looked up once more with blocked reasons (as the main agent's search does with `show_blocked`). Each gets a reason that names the condition: an allergy or diet rule (with the diner's label), the time limit, fridge-only (missing ingredients), recency, an `all_use` ingredient it lacks, missing cookware (with the names). Missing cookware does not keep a dish out of the search hits: the hit carries `missing_cookware`, and `validate_plan` rejects the dish afterwards (H3). So a favourite among the hits that misses cookware is not put first (the planner could not choose it) and is reported as left out for cookware instead (my call). The ordinary candidates keep it as today. `show_blocked` brings back only the hard-rule and unknown-allergen dishes; the other reasons are worked out from the request's own conditions. The reason codes are the builder's; every one of tonight's conditions must map to one, and a dish that fits no known reason gets `other`.
- `make_plan`'s result gains `favourites_left_out: [{"title": ..., "reason": ...}]`, only when the switch is set and the list is not empty, so the main agent can tell the user why a favourite is missing.
- The plan run records an event `{"kind": "favourites", "value": ..., "added": [titles], "left_out": [{title, reason}]}` (labels only, no names); `left_out` also holds the `over_cap` dishes, which the result does not.

### Reuse, not repeat

The tools review plan (PR #28) removed duplicated tool code; this plan adds none back:

- **Saved plans.** The often count and the recency filter (`exclude_recent_days`, `planning/search.py`) read saved plans through one shared query or helper, with one meaning of a saved plan, its date (`confirmed_at`) and the thread's own plan left out.
- **Ratings.** The liked set reads the `Rating` table the way `planning/dish_memory.py` does. Ratings and saved plans are SQL tables in the recipes' own database, not Store memory, so `read_memory` does not wrap them: a database error fails the step as every other SQL read does today (the tools plan's Task 8 kept that line).
- **Left-out reasons.** Hard-rule and unknown-allergen reasons come from `search_recipes(show_blocked=True)` (`BlockedHit`), the search the main agent and the plan card already use. Time, fridge-only, recency, `all_use` and cookware reasons are worked out with the functions the search and the shortlist already use (the time check, `compute_missing`, `missing_cookware`, the shared saved-plan helper, the `all_use` filter), applied to the left-out dish against the request's conditions; no second copy of a rule check is written.
- The A0 snapshots stay the guard: with the switch off, every tool spec but `main_tools` and every result snapshot are unchanged.

### Evaluation

Decided with the user (2026-12-29):

- **Development set** `scenarios_favourites.yaml` (Claude writes it; agent engine only), about ten scenarios: each switch value (`often` with an unrated and a 2-rated often-cooked dish); a favourite left out by tonight's conditions (time, fridge-only, an allergy), with the reply giving the reason; requests that must not set the switch ("想吃点好吃的", "随便做两个") and plan as today; "plan again" keeps the switch, also after a diner change; favourites with a named ingredient; "做两个我爱吃的川菜" with a liked dish that is not Sichuan, which must not be chosen. `mem_favourites` (memory planning set) loses its `deferred_to` and counts.
- **A new scenario key** `saved_plans: [{days_ago: N, titles: [...]}]` seeds saved plans before the first message (both engines), so "cooked often" can be set up. `days_ago` counts back from the real current time, the clock the recency and often windows use, not from the scenario's `today` (my call). It is documented in the module docstring of `evaluation/planning.py` like the other memory keys.
- **Regression, before the held-out set:** agent engine only, the sets of round 5 (baseline, counts, plan2a, diners, parse, own_rules) and the memory planning development set. When a set falls below its latest record, a control run on `main` decides whether it is variation, as in round 5.
- **Held-out set, last, once:** 6–8 situations in the user's own words (the user writes them; Claude builds the yaml in the main session; subagents never open it). The user's own favourites only.
- **Bar:** development set at least 90%; held-out set all as expected, or one miss with a stated reason; no must-never-be-wrong failure anywhere; regression no set below its latest record or the `main` control, each differing scenario judged one by one.
- Every round goes into `docs/chat-agent-evaluation-history.md`; the cost is quoted before each paid run.

### Docs

`docs/planner-what-each-model-sees.md` (the switch, the summary line, `saved_plans_90d`, `favourites_left_out`, `planner_v7`), `docs/prompt-versions.md`, the evaluation docstring for `saved_plans`, `docs/phase-1-carryover.md` (close the ratings item and the two planner-prompt items when done; the new deferred section).

## Tests that stay green

The tools plan's safety net (`tests/test_tool_snapshots.py`): every result snapshot unchanged, every spec surface but `main_tools` unchanged, all versions but main pinned as they are. Plan 3's memory wiring tests. The whole backend suite at the end of every task, and once on a fresh empty test database at the end.

## Decided by the user

- Approach for the main agent (2026-12-29): the switch goes into the main agent's `make_plan` schema in this plan (option 甲), with an agent regression round; `main_v4` unchanged.
- One field with three values `liked` / `often` / `both` (2026-12-29).
- Liked = rating 4–5; cooked often = 2+ saved plans in 90 days, rating not considered (2026-12-29, and review 5.C).
- Favourites obey every condition of tonight's request (2026-12-29).
- Approach A (2026-12-29).
- Tonight's query does not narrow the favourites; the planner judges whether each fits (2026-12-29, after the builder check showed code cannot tell).
- The evaluation plan and bar above; another person's taste is not part of the held-out set (2026-12-29).

## Left to the builder

- How the field is attached to `make_plan` only, and its exact description within the points above.
- The queries of `planning/favourites.py`, the reason codes, and the summary line's place.
- The wording of `planner_v7`'s changes within the points above.
- The development scenarios, within the list above.

## My calls (for the user to check)

- The often window and `saved_plans` seeding use the real clock, as `exclude_recent_days` does (the earlier draft's `app_today` was wrong).
- The thread's own saved plan does not count toward "often".
- Favourites past the cap go to the run record as `over_cap`, not to the user; the prompt says the best ones are listed.
- Favourites of a dish type not needed tonight are skipped silently.
- A favourite that misses cookware is not put first and is reported as left out for cookware, since `validate_plan` would reject it.
- Under `both`, a low-rated often-cooked dish is not avoided for its rating.
