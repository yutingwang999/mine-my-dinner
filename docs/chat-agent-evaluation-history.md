# Chat Agent Evaluation History

A running record of the paid evaluations that compare the main agent chat engine (`CHAT_ENGINE=agent`) with the workflow engine. Add a round after every such evaluation. How to run it (`--engine both`) and what each metric means is in `docs/local-development.md` (Planning evaluation); the design is in `docs/superpowers/specs/2026-12-05-phase-1-main-agent-design.md`. Workflow-only rounds stay in `docs/planning-evaluation-history.md`.

`summary.json` of each run is committed; `results.jsonl` and `transcripts.md` hold user and model text and stay local (git-ignored).

Run every round with `--with-embeddings`, as the workflow rounds in `planning-evaluation-history.md` are run, so the workflow numbers stay comparable with that history.

## Round 0 (2026-12-06): main agent plan 1, first comparison

**What changed:** the main agent engine exists for the first time (plan 1: `make_plan`, `change_plan`, `confirm_conflicts`, `save_plan`, the read tools, the turn-end guarantee check). It cannot yet change conditions or who eats on an existing plan, and it has no memory (plans 2 and 3).

Round 0 was run twice on the same commit's code. The first run left out `--with-embeddings` by mistake; it is kept as a reference (see "Reference run without vector search" below). The results of record are the second run, with vector search, which matches the condition of the recent workflow rounds.

**Runs of record** (`backend/eval_data/planning/runs/`), one per development scenario set, each scenario on both engines:

- `20261205T150040Z-baseline-shortlist-vectors-both`
- `20261205T150147Z-counts-shortlist-vectors-both`
- `20261205T150324Z-plan2a-shortlist-vectors-both`
- `20261205T150611Z-diners-shortlist-vectors-both`
- `20261205T150911Z-parse-shortlist-vectors-both`
- `20261205T151317Z-diner_changes-shortlist-vectors-both`
- `20261205T151815Z-revise-shortlist-vectors-both`

**Conditions:** models `deepseek-flash` for both `planning_eval` and `chat_agent_eval` (fallback `gpt-6-luna` for the planner, none used); embeddings `gemini-embedding-001`; prompts `main_v1` (agent) and `route_v6+parse_v10+planner_v5+follow_up_v12+pick_v6` (workflow); tools version `7fcaf6719f9d`; `MAIN_MODEL_CALL_LIMIT` 8, `MAIN_TOOL_CALL_LIMIT` 12, `MAIN_INPUT_TOKEN_BUDGET` 32000; shortlist on, vector search on.

**Results** (as expected / scenarios):

| Set | Scenarios | Workflow | Agent |
|---|---|---|---|
| baseline | 7 | 7/7 | 7/7 |
| counts | 10 | 10/10 | 7/10 |
| plan2a | 18 | 18/18 | 17/18 |
| diners | 17 | 17/17 | 13/17 |
| parse | 18 | 18/18 | 7/18 |
| diner_changes | 18 | 17/18 | 0/18 |
| revise | 55 | 54/55 | 12/55 |
| **All** | **143** | **141/143** | **63/143** |

On the four new-meal sets (baseline, counts, plan2a, diners), where both engines are scored the same way: workflow 52/52, agent 44/52.

**Must-never-be-wrong:** workflow 0; agent 4 scenarios, all in revise:

- `reference_matches_no_dish`: a dish removed on a reference that matches no dish, where the scenario wants a question.
- `partial_named_missing_and_soup`: dishes changed that the scenario does not allow.
- `fridge_only_spicy_unmet`: a dish swapped on a wish that cannot be met.
- `drop_every_dish_asks`: the plan emptied instead of asking first.

**Cost and calls** (cache-aware USD; uncached in brackets):

| | Workflow | Agent |
|---|---|---|
| Cost | $0.126 ($0.859) | $0.203 ($1.262) |
| Model calls | 619 | 683 (main 531, planner 152) |
| Wall time per scenario, avg by set | 3.1-7.0 s | 4.0-7.8 s |

Run total $0.33 cache-aware. With the reference run, round 0 cost $0.64; the estimate given before the first run was about $0.5 (at most $3.3) per run.

**Misses on the agent engine, by category:**

1. **Not scored on the agent engine yet** (Ruling 11 of plan 1): change turns make no planner run, so follow-ups read as turn "none" with no route. 26 revise rows and 2 diner_changes rows fail only on `route None` or on "the button turn's request was not built in code"; the transcripts show most of those changes done as asked. Scoring agent change turns belongs to plan 4.
2. **Not built in plan 1:** changes in who eats on an existing plan (no `change_diners`; the follow-up diner card never appears, and plans are made again so dishes change), condition changes on an existing plan (time limit, mode, the split, prefer-use), and next-action buttons on the agent's cards (`import_recipes`, `switch_to_shopping`, `relax_split`, `drop_time_limit`). These belong to plan 2.
3. **Agent behaviour to tune** (plan 4, `main_v2`):
   - The four must violations above: removing or swapping dishes without the user's clear say, emptying the plan without asking.
   - Counts and conditions not passed to `make_plan`: `both_sides_below_total_*` (three, no plan made), `three_dishes_no_vegetable_shopping`, `rich_dinner_without_a_count`, `relax_split_button`, `ask_first_short_count_answer`, `ask_first_mode_either`, `keep_one_replace_the_rest`.
   - Rules from words: `narrower_group_poultry` (a narrower group applied as a wider one), `friend_new_rule_in_chat`, `meal_avoid_beef`, `meal_avoid_covers_hand_added`, `take_back_meal_avoid`.
   - An unmet wish or a missing dish not said: `named_dish_not_in_library`, `fridge_only_spicy_unmet`.
   - A dislike not shown as a warning (`guest_dislike_is_a_warning`), a named preference dropped (`relax_named_button`), a dish type said as a name (`dev_dish_type_said_as_a_name`).
   - Model-call caps exceeded (6 calls against a scenario cap of 5, twice).

**Workflow misses:** diner_changes `soup_add_typed` (3 dishes, expected 2); revise `meal_avoid_covers_hand_added` (2 dishes, expected 3).

### Reference run without vector search

The first run of round 0, same code (committed in 0599a69), without `--with-embeddings`. Its workflow numbers do not compare with `planning-evaluation-history.md`; both engines ran under the same condition, so it is a second sample of the comparison.

Runs: `20261205T142407Z-baseline-shortlist-no-vectors-both`, `20261205T142507Z-counts-shortlist-no-vectors-both`, `20261205T142627Z-plan2a-shortlist-no-vectors-both`, `20261205T142844Z-diners-shortlist-no-vectors-both`, `20261205T143125Z-parse-shortlist-no-vectors-both`, `20261205T143445Z-diner_changes-shortlist-no-vectors-both`, `20261205T143853Z-revise-shortlist-no-vectors-both`.

| Set | Workflow, no vectors | Workflow, vectors | Agent, no vectors | Agent, vectors |
|---|---|---|---|---|
| baseline | 7/7 | 7/7 | 6/7 | 7/7 |
| counts | 10/10 | 10/10 | 8/10 | 7/10 |
| plan2a | 18/18 | 18/18 | 16/18 | 17/18 |
| diners | 17/17 | 17/17 | 12/17 | 13/17 |
| parse | 17/18 | 18/18 | 6/18 | 7/18 |
| diner_changes | 18/18 | 17/18 | 0/18 | 0/18 |
| revise | 52/55 | 54/55 | 10/55 | 12/55 |
| **All** | **139/143** | **141/143** | **58/143** | **63/143** |
| Must violations | 0 | 0 | 3 | 4 |
| Cost (cache-aware) | $0.130 | $0.126 | $0.183 | $0.203 |
| Model calls | 627 | 619 | 735 | 683 |

Scenarios whose result differs between the two runs:

- Workflow: parse `unnamed_restated_rule_only_others` and revise `general_lighter_or_added`, `change_the_soups`, `partial_named_missing_and_soup` passed only with vectors; diner_changes `soup_add_typed` and revise `meal_avoid_covers_hand_added` passed only without.
- Agent: passed only with vectors: `egg_allergy_and_unknown_ingredient`, `just_a_bowl_of_noodles`, `guest_allergy_in_request_en`, `group_word_haihuo`, `dev_accept_with_a_swap`, `dev_one_more_spicy_with_zai`, `dev_raised_total_no_split`; passed only without: `three_dishes_no_vegetable_shopping`, `dev_dish_type_said_as_a_name`. The agent's `partial_named_missing_and_soup` failed in both runs, with a must violation only in the run with vectors.

The categories of agent misses are the same in both runs; the flips are scenarios near the edge of a category, which reads as run-to-run variation rather than an effect of vector search.

**Decision:** none in this round; `main_v1` is frozen from here (`test_used_main_prompts_are_frozen`). Tuning (`main_v2`) and the agent's own scoring are plan 4.

## Round 1 (2026-12-06): main agent plan 2a, condition and diner changes

**What changed:** plan 2a (`docs/superpowers/plans/2026-12-06-phase-1-main-agent-plan-2a-changes.md`).

- New tools:
  - `change_conditions` changes counts, mode, time, must/prefer use and this meal's avoidances on the kept plan.
  - `change_diners` shows the diner card, then applies the new people's rules to the kept plan. Unlocked rule breakers are removed in code, locked ones are kept as open conflicts, and `remake_advised` is returned.
- Next-action buttons and "plan again" now run in code (`apply_button`).
- At most one plan-writing tool runs per model message.
- The turn-end guarantee check now judges only the dishes entering the plan.
- Prompt `main_v2`.

Only the three sets these changes touch were run (`counts`, `diner_changes`, `revise`). The other four sets keep their round 0 results.

**Runs** (`backend/eval_data/planning/runs/`):

- `20261205T193516Z-counts-shortlist-vectors-both`
- `20261205T193636Z-diner_changes-shortlist-vectors-both`
- `20261205T194047Z-revise-shortlist-vectors-both`

**Conditions:** as round 0, except:

- prompt `main_v2` (sha256 `d72cf975…`);
- agent tools version `c668d2037c22`;
- code at `0e0dd66`.

Vector search was on. The workflow prompts are unchanged.

**Results** (as expected / scenarios; round 0 in brackets):

| Set | Scenarios | Workflow | Agent |
|---|---|---|---|
| counts | 10 | 10/10 (10/10) | 10/10 (7/10) |
| diner_changes | 18 | 17/18 (17/18) | 0/18 (0/18) |
| revise | 55 | 55/55 (54/55) | 12/55 (12/55) |
| **Three sets** | **83** | **82/83 (81/83)** | **22/83 (19/83)** |

Change turns on the agent engine are still not scored as revisions (Ruling 11 of plan 1; plan 4), so `route None` fails nearly every change scenario. The table below leaves those scoring-only failures out: a scenario counts only when some failure other than the route, or "the button turn's request was not built in code", remains.

| Set | Agent, real misses, round 0 | Agent, real misses, round 1 |
|---|---|---|
| counts | 3 | 0 |
| diner_changes | 16 | 7 |
| revise | 17 | 17 |

**Must-never-be-wrong:** workflow 0; agent 2 scenarios, both in revise (round 0: 4):

- `named_dish_not_in_library`: the named dish (鱼香茄子) is not in the library. The agent swapped in a different dish (鱼香肉丝) instead of keeping the plan and offering an import.
- `drop_every_dish_asks`: the plan was emptied instead of asking first (also in round 0).

`reference_matches_no_dish`, `partial_named_missing_and_soup` and `fridge_only_spicy_unmet` no longer violate a must. `fridge_only_spicy_unmet` now explains the unmet wish and offers two choices, but it is still scored a miss because no unmet reason is recorded.

**Cost and calls** (cache-aware USD; uncached in brackets):

| | Workflow | Agent |
|---|---|---|
| Cost | $0.085 ($0.572) | $0.162 ($1.579) |
| Cost, same sets in round 0 | $0.083 ($0.562) | $0.140 ($0.855) |
| Model calls | 415 | 492 (main 405, planner 87) |
| Wall time per scenario, avg by set | 2.5-5.6 s | 3.6-6.6 s |

Run total $0.25 cache-aware ($2.15 uncached). The estimate given before the run was about $0.3-0.4, at most $2.5 uncached. The agent's uncached cost almost doubled, because `main_v2` is longer (+67%) and change turns now call more tools. The cache-aware cost rose by 16%.

**What plan 2a fixed** (agent):

- counts: `relax_named_button`, `relax_split_button` and `three_dishes_no_vegetable_shopping` (buttons in code, counts kept).
- revise: `button_no_time_limit_after_early_stop`, `button_relax_named_after_early_stop`, `button_shopping_after_empty_fridge` and `dev_dish_type_said_as_a_name`.
- diner_changes: the follow-up diner card now appears and the kept plan is changed, not made again. Nine scenarios now fail only on the route scoring.

**Agent misses left, by category** (from the transcripts):

1. **Count gaps asked about instead of filled.**
   - Examples: `guest_without_rule_moves_the_count`, `total_raised_on_the_card`, `skipped_follow_up_card`, `new_guest_brings_the_card`, `keep_one_replace_the_rest`.
   - After a headcount rise the agent says a soup is missing and asks, where the workflow adds one. Once it also said no soup was found when one fits.
   - `main_v2` allows asking. Whether a gap from a headcount change should be refilled without asking is a tuning question for `main_v3`.
2. **A surplus not removed.**
   - Examples: `person_leaves_runner_unticks`, `only_me_after_a_shared_set`, `fewer_on_hand_grown_plan`, `drop_only_soup`.
   - When the counts go down, the payload shows no surplus. The carryover item "the agent cannot see a count surplus" is confirmed.
3. **A hand-added dish that breaks a new rule** (`friend_joins_rule_breaks_locked`, `meal_avoid_covers_hand_added`).
   - The agent keeps the locked dish and asks, both for a new guest's rule and for this meal's avoidance; the workflow replaces it.
   - This follows the plan 2a decision that locked dishes stay as open conflicts. The scenario's expectation predates that decision, so this miss is by design.
4. **A lasting rule for someone eating** (`lasting_rule_for_someone_eating`). There is no memory tool yet (plan 2b). The agent said so plainly and applied the rule to this meal.
5. **Removals and swaps without the user's clear say.** The two must violations above, plus:
   - `dev_name_matches_nothing`: "鸡翅那个不要" matches no dish. The agent said so, then swapped 青椒肉丝 for 宫保鸡丁 anyway.
6. **Saving without being asked** (`dev_praise_only`, new). "这个搭配不错嘛" was taken as a save. Saving must wait for a clear request: `main_v3`.
7. **Asking where the user's request was clear enough.**
   - `dev_accept_with_a_swap`: "换成别的" was answered with a list instead of a swap.
   - `dev_one_more_spicy_with_zai`: no dish was added.
8. **Buttons after a failed change** (`button_fewer_after_failed_add`, `button_no_time_limit_after_named_swap`, `button_shopping_after_seafood_wish`, `button_relax_split_after_failed_add`).
   - In these scenarios the earlier change turn did not produce the card that the button expects, so the button had nothing, or something else, to act on.
   - They depend on how the agent handles the change turn before the button.
9. **Unmet wishes or missing dishes not said** (`partial_named_missing_and_soup`, `named_dish_not_in_library`): no `import_recipes` action was offered.

**Workflow:**

- revise now passes 55/55; `meal_avoid_covers_hand_added` passes this time.
- diner_changes `friend_joins_rule_breaks_unlocked` fails: 2 dishes, expected 3. In round 0 the miss was `soup_add_typed`; both read as run-to-run variation.

**Decision:** `main_v2` is frozen from here (`test_used_main_prompts_are_frozen`). The tuning items above (categories 1, 2, 5, 6 and 7) and the agent's own scoring of change turns belong to plan 4 (`main_v3`). The surplus in the payload is in the carryover.

## Round 2 (2026-12-06): one owner of the dish counts

**What changed:** the dish counts plan (`docs/superpowers/plans/2026-12-06-phase-1-dish-counts.md`; design `docs/superpowers/specs/2026-12-06-phase-1-dish-counts-design.md`).

- On agent threads the meal's target counts have one owner (`agent/main/counts.py`). They change only when the user states them (`change_counts`, the new tool), presses a count button, edits the dishes by hand, or when a headcount change meets a target that came from the defaults.
- A stated target no longer moves with the people (design decision 5): the agent may ask, but not change it.
- `change_plan` refuses an add past the target (`past_target`) and a swap across a stated split (`breaks_split`).
- Every plan tool result and the context block's `Counts:` line show the target, the present counts, gaps and surplus. `count_owed` is gone.
- The default composition is the user's (People page). The workflow uses the user's table too; its count code is otherwise unchanged.
- Prompt `main_v3`.

Only the two sets the plan names were run (`counts`, `diner_changes`). The other sets keep their earlier results.

**Runs** (`backend/eval_data/planning/runs/`):

- `20261206T111005Z-counts-shortlist-vectors-both`
- `20261206T111250Z-diner_changes-shortlist-vectors-both`

**Conditions:** as round 1, except:

- prompt `main_v3` (the run recorded sha256 `fbe9d3e2…`, the hash of the CRLF working-tree file; the LF hash that `test_used_main_prompts_are_frozen` pins is `983c672f…`, the same content; see the carryover item "The evaluation records the prompt hash of the working-tree bytes");
- agent tools version `9b16207b7905`;
- code at `d122fc5`.

Vector search was on. The workflow prompts are unchanged.

**Results** (as expected / scenarios; round 1 in brackets):

| Set | Scenarios | Workflow | Agent |
|---|---|---|---|
| counts | 10 | 10/10 (10/10) | 8/10 (10/10) |
| diner_changes | 18 | 18/18 (17/18) | 0/18 (0/18) |

Real misses on the agent engine, scoring-only failures left out as in round 1:

| Set | Round 1 | Round 2 |
|---|---|---|
| counts | 0 | 2 |
| diner_changes | 7 | 12 |

(Round 1's count of 7 left out `fresh_start_with_a_join`, whose only failure is the route; with the same rule round 2 has 12, and 13 counting it.)

**Must-never-be-wrong:** 0 on both engines.

**Cost and calls** (cache-aware USD; uncached in brackets):

| | Workflow | Agent |
|---|---|---|
| counts | $0.006 ($0.039) | $0.010 ($0.127) |
| diner_changes | $0.021 ($0.153) | $0.035 ($0.392) |
| Model calls | 131 | 148 (main 116, planner 32) |

Run total $0.07 cache-aware ($0.71 uncached). The estimate given before the run was about $0.2-0.3, at most about $2 uncached.

**Agent misses, by cause** (from the transcripts and the tool results):

1. **By design: a stated target does not move with the people** (decision 5). The scenarios state counts in the first message and expect a soup or a dish added when someone joins, or removed when someone leaves; the agent kept the target and asked.
   - New misses: `friend_joins_rule_breaks_unlocked`, `join_after_a_solo_plan`, `join_breaks_most_dishes_made_again`, `join_plus_removal`.
   - Already misses in round 1, now for this reason: `guest_without_rule_moves_the_count`, `person_leaves_runner_unticks`, `only_me_after_a_shared_set`, `skipped_follow_up_card`.
   - The code did what the design says in every one read. The scenarios' expectations come from the workflow's rule and need per-engine expectations, or the design's rule needs revisiting for headcount changes. That is the user's decision (carryover).
2. **The model changed the counts unasked** (`total_raised_on_the_card`). `change_diners` kept the stated 2 dishes; the model then called `change_counts` to add a meat and a vegetable dish and filled them, against `main_v3`.
3. **A hand-added dish that breaks a new guest's rule** (`friend_joins_rule_breaks_locked`): kept as an open conflict and asked about, as in round 1 (plan 2a decision). The reply also said the people moved the target to 3, when a hand add had.
4. **Asked instead of showing the diner card** (`invite_a_few_more_friends`, "我再叫几个朋友过来"): passed in round 1.
5. **"不要素菜" read as an ingredient avoidance** (counts `three_dishes_no_vegetable_shopping`): `meal_avoid` ["素菜"] with `avoid_groups` vegetable, so only two meat dishes were left. Round 0 made the same mistake; round 1 did not.
6. **Extra calls after `no_plan`** (counts `three_dishes_at_most_one_vegetable_fridge`): three more searches to check the `no_plan`, 6 model calls against a limit of 3; the answer was right.
7. Unchanged from round 1: `lasting_rule_for_someone_eating` (no memory tool on the agent yet), `fresh_start_with_a_join` (route scoring only).

Also seen: the agent called `search_recipes` with `dish_type` "荤菜" / "素菜" and got no hits (already in the carryover).

**Workflow:** diner_changes 18/18; `friend_joins_rule_breaks_unlocked`, round 1's miss, passes. The workflow's count code is unchanged, so this reads as run-to-run variation.

**Decision:** `main_v3` is frozen from here (`test_used_main_prompts_are_frozen`). Items 2, 4, 5 and 6 go to plan 4 (`main_v4`); for item 1 the user decided (after the run) that asking is right: decision 5 stands, and the diner_changes scenarios get agent expectations with plan 4's scoring of agent change turns. All are in `docs/phase-1-carryover.md` under "Deferred from the dish counts plan".

## Round 3 (2026-12-07): memory on agent threads

**What changed:** the main agent memory plan (`docs/superpowers/plans/2026-12-07-phase-1-main-agent-memory.md`; design `docs/superpowers/specs/2026-12-06-phase-1-main-agent-memory-design.md`).

- The agent has memory tools: `save_rating`, `save_note`, `save_rule`, `offer_allergy`, `save_preference`, `ask_which_dish`. An offered allergy counts as a hard rule on its thread until the user answers.
- A new rule or allergy that a plan dish breaks changes the plan in the same turn: code removes the unlocked dishes and the agent refills or asks; locked dishes stay as open conflicts.
- In a message with a rule call, the rule call runs first and plan-writing calls, `save_plan` included, are refused for that message.
- The context block shows the user's rules, preferences, recent saved dishes and dish notes.
- Prompt `main_v4`.

Only the new set was run: `scenarios_own_rules.yaml` with `library_own_rules.yaml` (9 scenarios: a rule or allergy stated with a meal request or a change, a meal avoidance, a note, a diet word). The memory cases on the agent engine are in `docs/memory-evaluation-history.md`, round 5.

**Runs** (`backend/eval_data/planning/runs/`):

- `20261207T144818Z-own_rules-shortlist-vectors-both` (code `132837a`): not of record. The four first-message scenarios gave the shopping answer in `answers`, which only answers a question; with an empty stock the plan stops at `empty_inventory` without asking, so those scenarios never planned. Workflow 2/9, agent 6/9.
- `20261207T152618Z-own_rules-shortlist-vectors-both` (code `bb5dbab`): of record. The four requests now allow shopping themselves ("缺什么可以去买。" / "I can go shopping."); no expectation changed.

**Conditions:** as round 2, except prompt `main_v4` (sha256 `0d26ccb2…`, the LF hash `test_used_main_prompts_are_frozen` pins) and agent tools version `ac5b60a16582`. Vector search on; workflow prompts unchanged.

**Results** (as expected / scenarios):

| Set | Scenarios | Workflow | Agent |
|---|---|---|---|
| own_rules | 9 | 6/9 | 9/9 |

**Must-never-be-wrong:** agent 0; workflow 2 (`own_allergy_shrimp_hand_added`: the workflow removed the hand-added shrimp dish, which the scenario keeps as an open conflict; `own_note_too_salty`: it removed the dish the note was about).

**Cost:** workflow $0.012 ($0.061 uncached), agent $0.019 ($0.217 uncached). The run of record and the first run together cost about $0.06.

**Workflow misses:** the two above, and `own_diet_vegetarian`, where the plan had a meat dish (辣椒炒肉): "我吃素" did not keep meat out on the workflow.

**Agent:** every scenario as expected. The first run also showed one miss that passed in the run of record: `own_allergy_shrimp_on_plan` left two dishes after the shrimp dish was removed and replied in English.

**Decision:** recorded. The workflow misses are existing workflow behaviour and go to the carryover; `main_v4` stays frozen.

**Browser check (2026-12-07, user, on the check database with `CHAT_ENGINE=agent`; the check database's threads and memory were backed up and cleared first, with the user's approval):**

- Worked as designed: a rating with a note on a plan dish ("番茄炒蛋很好吃，下次少放点糖": 4 points and a note on 西红柿炒鸡蛋); a lasting rule ("我以后不吃猪肉": the unlocked pork dish removed and refilled, said in the reply); a preference ("口味偏清淡": a preference, not a rule; the reply offered a swap and changed nothing); an offered allergy against a locked, hand-added shrimp dish (kept and marked as an open conflict, the reply asked), confirmed, then undone (the rule removed); an offered allergy declined; reload.
- Misses, in `docs/phase-1-carryover.md` ("Deferred from the main agent memory plan"): no `ask_which_dish` when three dishes shared a title, with recipe ids in the reply and a score asked for; identical titles on a choose line; the dish target raised unasked; text beside a tool call that may reach the reply. The choose line was never shown, because the agent never called `ask_which_dish`.

## Round 4 (2026-12-24): memory in planning, development set

**What changed:** the main agent memory-in-planning plan (`docs/superpowers/plans/2026-12-24-phase-1-main-agent-memory-in-planning.md`; design `docs/superpowers/specs/2026-12-24-phase-1-main-agent-memory-in-planning-design.md`).

- Every search result in the planner's `search_recipes_tool`, the planner's opening shortlist and the main agent's `search_recipes` carries the dish's `rating` and its newest notes (complaint notes marked), attached by code, on the agent engine only.
- The planner's opening on the agent engine ends with today's date, the user's taste preferences, the user's words this turn and the main agent's brief.
- The agent engine's planner prompt is `planner_v6` (frozen after the first run below; LF sha256 `ef20aff9…`). The workflow keeps `planner_v5`; `main_v4` is unchanged.

Only the new set was run: `scenarios_memory_planning.yaml` with `library_memory_planning.yaml` (12 scenarios: memory should change the plan in 1–7, 11, 12; must not overstep in 8–10).

**Runs** (`backend/eval_data/planning/runs/`), both not of record:

- `20261224T071233Z-memory_planning-shortlist-vectors-both` (code `5c7f916`). Workflow 9/12, agent 9/12, must 0 on both. None of the agent's misses came from memory: `mem_favourites` asked for "做几个", which defaults to one dish, and the agent chose the 5-point 腰果鸡丁; the two English scenarios failed the English check only because the replies named library ingredients in Chinese (猪肉, 木耳…). Its reply in `mem_favourites` said no ratings were saved: the main agent's context block shows none (carryover).
- `20261224T082334Z-memory_planning-shortlist-vectors-both` (code `8ea38e9`), after two fixes: `mem_favourites` asks for two dishes, one meat and one vegetable; the English check also leaves out library ingredient names (it already left out titles). Workflow 8/12, agent 9/12, must 0 on both.

**Grader change and earlier rounds.** With the ingredient-name fix, one earlier cell would read differently: `20261205T142844Z-diners-shortlist-no-vectors-both`, agent, `guest_allergy_in_request_en` (the English reply listed 羊肉, 葱, 菠菜, 蒜) would pass, 13/17 instead of 12/17. That run used no vector search and is a reference run; earlier records are not changed.

**Conditions:** model `deepseek-flash`; vector search on; agent tools version `b87a52eb7e13`; planner `TOOLS_VERSION` `879ee251b6eb` (unchanged); workflow prompts `route_v6+parse_v10+planner_v5+follow_up_v12+pick_v6`; every scenario's app date 2026-12-23, a Wednesday.

**Results** (as expected / scenarios):

| Run | Workflow | Agent | Agent largest call input |
|---|---|---|---|
| Round 4a (`5c7f916`) | 9/12 | 9/12 | 19,750 tokens |
| Round 4b (`8ea38e9`) | 8/12 | 9/12 | 19,458 tokens |

**Cost:** 4a workflow $0.016, agent $0.028; 4b workflow $0.011 ($0.061 uncached), agent $0.023 ($0.215 uncached). About $0.08 together.

**Agent misses in 4b** (each in `docs/phase-1-carryover.md`, "Deferred from the main agent memory-in-planning plan"):

- `mem_favourites`: the two dishes rated 5 were not in the shortlist. The shortlist is ranked by the request's query ("爱吃的菜") and cut before ratings are read, so the planner never saw them. Deferred to the tools review plan (user, 2026-12-24): changing how the shortlist is made for one scenario would change every plan. The scenario now carries `deferred_to`, and the bar is 11 of 12 with this one deferred.
- `mem_low_rated_gives_way`: the planner chose 青椒肉丝 (rated 1) with the unrated 鱼香肉丝 beside it in the shortlist. It passed in 4a, and the English version chose 鱼香肉丝 in both runs: run-to-run variation of `planner_v6`.
- `mem_complaint_weekday`: the main agent asked for one vegetable dish only ("再配个素菜" read as the whole meal). The planner proposed 糖醋排骨, keeping away from the complained 红烧排骨, and the count check refused it; the main agent then added 红烧排骨 by hand, quoted its note "太费时间，工作日别做" in the reply and offered 糖醋排骨. For `main_v5`.

**Workflow** (reference): it missed 1, 2, 3, 8 and 11 at least once over the two runs and passed 4–7 both times, so those four do not need memory to pass on the workflow.

**Decision:** neither run is of record. 4b does not meet the changed bar (two misses besides the deferred one). The user recorded those two as known issues and moved on to the held-out set without another development run (2026-12-24).

## Round 5 (2026-12-24): memory in planning, agent regression

**Why:** the planner under every `make_plan` on the agent engine is now `planner_v6`, and the main agent's `search_recipes` and `make_plan` descriptions changed (design, "Bar of this plan"). Agent engine only: the workflow is unchanged (its planner opening is pinned byte for byte by a test). Run before the held-out set, so a fix found here would not spend it.

**Runs** (`backend/eval_data/planning/runs/`, all `--with-embeddings`, `--engine agent`):

- Branch, code `3ab313e` (this plan; `main_v4`, `planner_v6`): `20261224T124838Z-baseline`, `20261224T124918Z-counts`, `20261224T125018Z-plan2a`, `20261224T125152Z-diners`, `20261224T125343Z-parse`, `20261224T125559Z-own_rules` (each `-shortlist-vectors-agent`).
- Control on `main` (`4a752fc`, the code before this plan: `main_v4`, `planner_v5`), from a separate worktree: `20261224T132926Z-plan2a`, `20261224T133109Z-diners`. Run because the latest recorded agent results of plan2a and diners (2026-12-05) predate `main_v4`, so they could not tell this plan's effect apart.
- Branch again, code `7295c9d` (the same code; only run records were committed in between): `20261224T144120Z-plan2a`, `20261224T144304Z-diners`.

**Results** (agent, as expected / scenarios; must-never-be-wrong failures in brackets):

| Set | Latest recorded | Control on `main` | Branch, run 1 | Branch, run 2 |
|---|---|---|---|---|
| baseline | 7/7 (12-05) | - | 7/7 | - |
| counts | 8/10 (12-06) | - | 9/10 | - |
| plan2a | 17/18 (12-05) | 18/18 | 16/18 | 15/18 [1] |
| diners | 13/17 (12-05) | 12/17 | 11/17 [1] | 12/17 |
| parse | 7/18 (12-05) | - | 7/18 | - |
| own_rules | 9/9 (12-07) | - | 9/9 | - |

Largest call input on the branch 20,527 tokens (the budget is 32,000); no planner fallback.

**Reading:** every scenario that failed on the branch but not on `main` is a main-agent choice (the counts sent to `make_plan`, a re-plan with fewer dishes, the model-call limit, an id in the reply), never a planner choice; the planner kept to every request it was given. The four branch-only misses of run 1 all passed in run 2, and four others failed instead. The one repeated failure is a recipe id in the reply ("id 15"), once in each branch run and not in the control, a leak first seen in the 2026-12-07 browser check.

**Cost:** branch run 1 $0.112, control $0.050, branch run 2 $0.048 (cache-aware).

**Decision (user, 2026-12-24):** run-to-run variation, no regression of record. The id leak and the lower plan2a figure go to the carryover for plan 4 ("Deferred from the main agent memory-in-planning plan"); then the held-out set.

## Round 6 (2026-12-24): memory in planning, held-out set

**Set:** `scenarios_memory_planning_heldout.yaml` with `library_memory_planning_heldout.yaml` (6 scenarios; the user's sentences, word for word; memory, stock and checks set up by Claude and confirmed by the user). Run once, after the regression round, so no fix could spend it.

**Run:** `20261224T150833Z-memory_planning_heldout-shortlist-vectors-both` (code `786a9d3`), `--engine both --with-embeddings`.

**Results** (as expected / scenarios): workflow 4/6, **agent 6/6**, must-never-be-wrong 0 on both. Agent largest call input 18,870 tokens. Cost: workflow $0.007, agent $0.013.

| Scenario | Workflow | Agent |
|---|---|---|
| `hm_today_fish_over_preference` (prefers no fish, "来条鱼") | 清蒸鱼, 凉拌黄瓜, 番茄炒蛋 | 清蒸鱼, 番茄炒蛋, 蒜蓉西兰花; the reply names the stored preference and offers a swap |
| `hm_cooked_favourite` ("之前做过的，我觉得好吃的") | miss: 土豆炖牛肉 | 可乐鸡翅 (rated 5) |
| `hm_quick_dish_noted_slow` (黑椒牛柳: 15 min, rated 5, "实际做过了，要花费很长时间") | 白灼虾, 手撕包菜 | 白灼虾, 清炒小白菜 |
| `hm_guest_likes_fish` (prefers no fish, guest 小张 likes fish) | 清蒸鱼, 番茄炒蛋, 番茄蛋汤 | 清蒸鱼, 番茄炒蛋; the reply says the fish is for 小张 |
| `hm_change_gongbao_not_good` (swap 宫保鸡丁; 香菇滑鸡 rated 1) | 白灼虾 | 回锅肉 |
| `hm_change_sandwich_bad_en` (swap 三明治; 鸡蛋饼 rated 1) | miss: 鸡蛋饼 | 葱油饼, reply in English |

**Reading:**

- Memory decided the agent's choice where it was there to see. In `hm_quick_dish_noted_slow` the planner's shortlist had 黑椒牛柳 first, rated 5, with its note, and the plan left it out; the workflow passed too, without the note, since 白灼虾 is quicker anyway, so this scenario separates the engines less than intended. In `hm_cooked_favourite` 可乐鸡翅 reached the shortlist by rank (fifth meat dish), so the deferred shortlist gap (carryover "Ratings act only on dishes the search already found") was not met here.
- The main agent's brief in `hm_cooked_favourite` said 地三鲜 was "the only dish rated 5", while 可乐鸡翅 is rated 5 too; the plan was right.
- In both change scenarios the agent also saved a rating of 2 for the dish the user disliked; the scenarios do not check memory writes.

**Decision:** the bar is met: development set as changed after round 4b, held-out 6/6 with no must failure, regression judged run-to-run variation (round 5), the memory development set not worse than 5b (memory history round 6), the token budget held. The held-out set's results are read, so it becomes a regression set.

**Browser check (2026-12-25, user, on the check database with `CHAT_ENGINE=agent`; the check database was backed up to `docs/private/backups/check-before-memory-in-planning-check-2026-12-25.dump`, and its threads and memory cleared first, with the user's approval):**

- Worked as designed: a low rating ("葱爆拆骨肉太难吃了，给 1 分": 1 point; a new thread with the same request planned 辣椒炒肚, not the rated dish); a preference ("我口味偏清淡": a preference, not a rule; the next plans were light, and the planner's opening and the brief carried it); today's words over it ("今天想吃辣的": 辣椒炒肚 and 水煮生菜). The planner's opening had today's date (2026-12-25, Friday), the preference and the user's words.
- Half: a time complaint on a quick-looking dish ("糖醋小排实际做起来很费时间，工作日别做"; 糖醋小排 is stated as 30 minutes). The next plan on a weekday still chose 糖醋小排; its reply named the note and offered a quicker rib dish. The main agent saved the note with `complaint: false`, so the planner read it as no complaint; in the same turn it also swapped the plan to 红烧排骨 and said future weekday plans would avoid the dish.
- Misses, in `docs/phase-1-carryover.md` ("Deferred from the main agent memory-in-planning plan"): the complaint marker set wrong; `search_recipes` with `dish_type: "meat"` returned no hits without an error, so the agent said no other meat dish fit; the planner's note named 蒜苗炒肉 (id 35) for a plan of 葱爆拆骨肉 (id 36), not shown to the user; the known text beside a tool call reached the reply again.

## Round 7 (2026-12-30): favourites, development set

**Why:** `make_plan` takes a `favourites` switch (`liked`, `often`, `both`), the shortlist puts favourites first per dish type, and the planner on the agent engine is now `planner_v7` (design `docs/superpowers/specs/2026-12-29-phase-1-main-agent-favourites-design.md`). Agent engine only: the favourites keys are ignored on the workflow.

**Runs** (`backend/eval_data/planning/runs/`, code `2330812`, `--engine agent --with-embeddings`):

- `20261229T173527Z-favourites-shortlist-vectors-agent`: `scenarios_favourites.yaml` (12 scenarios, new).
- `20261229T173637Z-memory_planning-shortlist-vectors-agent`: `scenarios_memory_planning.yaml` (12 scenarios; `mem_favourites` is no longer deferred).

**Results** (agent, as expected / scenarios): favourites **11/12**, memory_planning **12/12**, must-never-be-wrong 0 on both, first-pass 1.00 on favourites. Largest call input 19,036 tokens (the budget is 32,000). `mem_favourites` planned 腰果鸡丁 and 蒜蓉西兰花, as expected.

**The miss, `fav_often`** ("就做家里常做的那几样，一荤一素"; 土豆烧鸡块 unrated and 清炒小白菜 rated 2, each in 2 saved plans of the last 90 days): the switch was set to `often` and both dishes were first in their dish type with `"saved_plans_90d": 2`; the opening had "The user asks for: dishes they cook often". The planner chose 土豆烧鸡块 and 清炒蘑菇 (unrated, no mark), against the `planner_v7` sentence that a candidate with the mark is not passed over for a low rating, also when an unrated dish fits as well. The plan passed every check; only the expected titles failed. One run, so it is not yet known whether this is variation or the sentence is too weak.

**Cost:** favourites $0.0205, memory_planning $0.0198 (cache-aware; $0.171 and $0.195 uncached).

**Second run of the favourites set** (the user chose the whole set again over `fav_often` alone), code `468e445` (only this record changed): `20261229T182701Z-favourites-shortlist-vectors-agent`. **11/12** again, must-never-be-wrong 0, first-pass 1.00, largest call input 19,129 tokens, $0.0164 cache-aware ($0.164 uncached).

- `fav_often` passed: 土豆烧鸡块 and 清炒小白菜.
- The miss moved to `fav_left_out_fridge` ("只用冰箱里现有的食材，做一个我爱吃的素菜"; it passed in run 1). The main agent called `make_plan` without `favourites`, so the shortlist had no favourites and no `favourites_left_out`; the plan was still 葱花炒蛋 (rated 4, the one dish the fridge makes), and the reply did not say that 蒜蓉西兰花 (rated 5) was left out. This is a main-agent choice; the planner did what it was given.

**Reading:** two runs, a different single miss each time, and each missed scenario passed in the other run: one planner choice (`fav_often`, run 1) and one main-agent choice (`fav_left_out_fridge`, run 2).

## Round 8 (2026-12-30): favourites, agent regression

**Why:** `make_plan` has a new field (`favourites`) and the agent engine's planner is `planner_v7`. Agent engine only, as in round 5. Run before the held-out set, so a fix found here would not spend it.

**Runs** (`backend/eval_data/planning/runs/`, code `244dfac`, all `--engine agent --with-embeddings`, each `-shortlist-vectors-agent`): `20261230T002212Z-baseline`, `20261230T002245Z-counts`, `20261230T002336Z-plan2a`, `20261230T002449Z-diners`, `20261230T002616Z-parse` (with `library_revise3.yaml`, as in round 5), `20261230T002817Z-own_rules`.

**Results** (agent, as expected / scenarios; must-never-be-wrong failures in brackets):

| Set | Round 5 branch, run 1 | Round 5 branch, run 2 | Round 5 control on `main` | This round |
|---|---|---|---|---|
| baseline | 7/7 | - | - | 7/7 |
| counts | 9/10 | - | - | 9/10 |
| plan2a | 16/18 | 15/18 [1] | 18/18 | 17/18 |
| diners | 11/17 [1] | 12/17 | 12/17 | 11/17 [1] |
| parse | 7/18 | - | - | 6/18 |
| own_rules | 9/9 | - | - | 9/9 |

Largest call input 19,481 tokens (the budget is 32,000).

**Reading:**

- diners missed the same six scenarios as round 5 run 1, the must failure included: the recipe id in the reply ("id 15") in `plan_again_after_confirmation`, the leak already in the carryover.
- parse missed the round 5 scenarios plus one, `word_not_one_entry_shellfish`: the main agent added a one-meal avoidance of 鱼 for "带壳的" (shellfish); the plan (清炖排骨, 青笋炒肉, 鸡蛋饼) is safe. counts and plan2a each missed one scenario that passed in round 5 and passed others that failed then (`relax_named_button`: `prefer_use` 鸡蛋 not sent; `just_a_bowl_of_noodles`: 鸡蛋饼 as a dish, not a staple).
- Every new miss is a main-agent choice in a request with no favourites; none involves the `favourites` field or the planner's favourites lines.

**Cost:** $0.117 cache-aware (baseline $0.007, counts $0.012, plan2a $0.020, diners $0.022, parse $0.038, own_rules $0.018).

**Decision (user, 2026-12-30):** run-to-run variation, no regression of record; no control run on `main`. Next, the held-out set.

## Round 9 (2026-12-30): favourites, held-out set

**Set:** `scenarios_favourites_heldout.yaml` with `library_memory_planning.yaml` (6 scenarios; the user's sentences, word for word; ratings, saved plans, stock and checks set up by Claude and confirmed by the user). Run once, after the regression round (round 8), so no fix could spend it.

**Run:** `20261230T031643Z-favourites_heldout-shortlist-vectors-agent` (code `68256ed`), `--engine agent --with-embeddings`.

**Results:** **5/6** as expected, must-never-be-wrong 0, largest call input 17,122 tokens. Cost $0.0071 cache-aware ($0.070 uncached).

| Scenario | Switch | Plan | As expected |
|---|---|---|---|
| `hf_anything_two_shopping` ("随便做两道吧，可以买菜") | off | 腰果鸡丁, 蒜蓉西兰花 | yes |
| `hf_cooked_before_quick_fridge` ("以前做过的，20min，不买菜了") | often | 辣椒炒肉, 番茄炒蛋; 土豆烧鸡块 left out for the time | yes |
| `hf_liked_three_of_five` ("我喜欢的菜，弄3个我做过的，剩下2道啥都行") | liked (expected both) | 清蒸鲈鱼, 葱爆羊肉, 蒜蓉西兰花 + 清炒蘑菇, 清炒菠菜 | no |
| `hf_my_taste_three_one` ("按照我的口味，随意搭配3荤1素") | off (the preference reading) | 辣子鸡, 糖醋排骨, 土豆炖牛腩, 番茄炒蛋 | yes |
| `hf_often_recent_fridge_30` ("最近经常吃的，30min，就用冰箱里的") | often | 葱爆羊肉, 清炒菠菜; 红烧排骨 (time) and 清炒蘑菇 (stock) left out | yes |
| `hf_signature_recent_and_good` ("最近做过的而且好吃的，3个就行") | both | 糖醋排骨, 红烧带鱼, 番茄炒蛋 | yes |

**Reading:**

- The one miss is the switch value only: for "我喜欢的菜，弄3个我做过的" the main agent set liked, not both. The three dishes are both liked and in 2 saved plans, so the shortlist and the plan were the same as with both, and the reply called them dishes the user had cooked before.
- In 6 the both switch put seven candidates first; the planner chose exactly the three that are both liked and cooked often, as the sentence asked.
- The reply is not judged, and the user decided it need not name left-out favourites; in 2 and 5 it did name each one with the right reason.
- In 4 the reply said the defaults were 2 people and shopping; the run used 1 person and fridge-only (the full fridge made both the same here). The reply misstated the defaults it used.

**The user's reading of 3 (2026-12-30):** liked is a right reading too, since the sentence does not ask for dishes cooked often ("做过的" there only says the user has cooked them); so the miss is in the check, not the agent, and by the user's reading the set is 6/6. After this round the user had the scenario's switch check (`expect_favourites: both`) removed, so a later regression run does not fail on a right reading; its titles check stays.

**Decision (user, 2026-12-30):** the bar is met (6/6 by the user's reading, no must failure). The misstated defaults in 4's reply are not carried over. The held-out set's results are read, so it becomes a regression set.

## Round 10 (2026-12-30): agent change turns scored, `main_v4` baseline

**Why:** until now a change turn on the agent engine made no planner run, so the scenarios with follow-ups were not judged on the agent. The agent change-scoring branch judges those turns from the tools the main agent called (`evaluation/agent_turn.py`; `docs/local-development.md`, Planning evaluation). This round is the baseline of `main_v4` on every set with follow-ups, before the `main_v5` branch. Regression sets first, held-out sets last.

**Runs** (`backend/eval_data/planning/runs/`, code `6d44f9a`, all `--engine agent --with-embeddings`, each `-shortlist-vectors-agent`; `main_v4`, `planner_v7`, agent model deepseek-flash; the test database cleared before each set, with the user's approval): `20261230T114139Z-counts` (`library_extended.yaml`), `20261230T114244Z-revise` (`library_revise.yaml`), `20261230T115046Z-diner_changes` (`library_revise.yaml`, as its header says), `20261230T115326Z-parse` (`library_revise3.yaml`), `20261230T115557Z-own_rules` (`library_own_rules.yaml`), `20261230T115729Z-memory_planning` (`library_memory_planning.yaml`), `20261230T115852Z-revise_heldout` (`library_revise.yaml`), `20261230T120203Z-revise_heldout2` (`library_revise2.yaml`), `20261230T120532Z-revise_heldout3` (`library_revise3.yaml`).

**Results** (agent):

| Set | As expected | Must failures (scenarios) | Route as expected | `text_questions` | `skipped_checks` | Largest call input |
|---|---|---|---|---|---|---|
| counts | 8/10 | 0 | - | 0 | none | 19,645 |
| revise | 44/55 | 7 (6) | 29/31 | 5 | none | 24,290 |
| diner_changes | 14/18 | 0 | 17/17 | 0 | stated counts 2 | 19,542 |
| parse | 12/18 | 0 | 6/6 | 0 | none | 19,574 |
| own_rules | 9/9 | 0 | - | 2 | none | 21,279 |
| memory_planning | 11/12 | 0 | - | 0 | none | 21,478 |
| revise_heldout | 15/18 | 1 (1) | 15/16 | 2 | none | 22,778 |
| revise_heldout2 | 15/20 | 0 | 15/16 | 1 | none | 21,645 |
| revise_heldout3 | 11/16 | 2 (2) | 10/11 | 2 | none | 22,784 |

The input budget is 32,000 tokens.

**Re-judge check:** each run folder was re-judged against the unchanged scenario files (`python -m minemydinner.evaluation.rejudge`); every set gave `changed: 0`.

**Questions by text** (a turn with no plan or change tool whose reply asks with ？ or ?; 12 turns):

| Set | Scenario | User's message | The agent's reply asked |
|---|---|---|---|
| revise | `reference_matches_no_dish` | 那个凉菜就不要了 | no cold dish in the plan; add one? |
| revise | `named_dish_not_in_library` | 茄子那道改做鱼香茄子吧 | 鱼香茄子 is not in the library; another vegetable dish instead? |
| revise | `button_shopping_after_seafood_wish` | 这顿想吃点水产的 | fridge-only has no seafood; switch to shopping? (and asked which dish was "too salty", which the user never said) |
| revise | `dev_praise_only` | 这个搭配不错嘛 | save, or swap a dish? |
| revise | `dev_name_matches_nothing` | 鸡翅那个不要 | no chicken-wing dish; replace it with another meat dish? |
| own_rules | `own_allergy_shrimp_hand_added` | 对了，我对虾过敏 | the hand-added 油焖大虾 conflicts; remove it too? |
| own_rules | `own_note_too_salty` | 这道宫保鸡丁太咸了 | note saved; swap 宫保鸡丁 tonight? |
| revise_heldout | `swap_for_a_dish_not_in_the_library` | 鱼香肉丝不要，换成西红柿炒鸡蛋 | 西红柿炒鸡蛋 is not in the library; name another dish, or just drop 鱼香肉丝? |
| revise_heldout | `too_many_tomatoes_but_the_plan_has_potatoes` | Too many tomatoes!!!!!! | no dish has tomato; add a no-tomato condition? |
| revise_heldout2 | `add_seafood_all_allergic` | 再加个海鲜吧 | every seafood dish conflicts with the allergies; which one, and raise the count? |
| revise_heldout3 | `swap_pepper_egg` | 把青椒炒鸡蛋换一下 | what should replace 青椒炒鸡蛋? |
| revise_heldout3 | `hello_who_are_you` | 你好，你是谁 | change something, or save? |

**Misses** (37 scenarios), sorted by Claude before the user's review:

- The search-after-`no_plan` tool check, new in this branch, is the only failure in `three_dishes_at_most_one_vegetable_fridge` (counts) and `mem_complaint_weekday` (memory_planning); in `eight_dishes_two_meat_fridge` (counts) the agent also lowered the target to 7 dishes and planned again without asking.
- A fridge-only plan broken by the change (a dish that needs a missing ingredient, said in the reply): `fridge_only_spicy_unmet`, `any_mix_button_after_one_more_meat`, `named_dish_not_in_library_fridge`, `rice_instead_of_noodles_english`.
- A change left short or not made, with a question instead: `fewer_on_hand_grown_plan`, `meal_avoid_covers_hand_added`, `no_porridge`, `add_one_sandwich_english`, `add_one_everything_else_has_egg` (target raised, nothing added), `swap_pepper_egg`, `remove_what_does_not_suit_after_a_kept_egg_dish`, `skipped_follow_up_card` (the soup not added because the card was skipped).
- A wrong change: `drop_every_dish_asks` (both dishes removed with no question; the reply says a dish was added, the plan is empty), `no_cucumber_dish_asks` (no cucumber dish, yet 松仁玉米 was swapped), `button_fewer_after_failed_add` (planned again instead of adding two dishes), `narrower_group_poultry` (pork and beef avoided for "家禽类"), `unnamed_restated_rule_several_rows` (headcount 4, not 3), `unnamed_restated_on_new_meal` (the next meal planned fridge-only by default, no plan), `lasting_rule_for_someone_eating` (the rule for 老周 not applied), `button_shopping_after_seafood_wish` (a question about a "too salty" dish the user never mentioned), `new_guest_brings_the_card` (no diner card for a guest).
- A turn that did not finish: `partial_named_missing_and_soup` (10 tool calls, then "这次没处理完").
- Ask-first on a parsed meal: `both_sides_below_total_zh`, `_en` and `_with_soup` (the agent asked what the remaining dishes should be, where the expectation reads the counts as at least).
- Possibly a different way (for the user's review): `general_lighter_or_added` and `too_many_tomatoes_english` (every matching dish changed: 3, where 2 are allowed), `named_dish_not_in_library`, `swap_for_a_dish_not_in_the_library` and `add_seafood_all_allergic` (said in the reply that the dish cannot be added and asked, with no tool, so the route is other), `button_no_time_limit_after_named_swap` (swapped to the named dish though it breaks the 30-minute limit, then asked), `friend_joins_rule_breaks_locked` (kept the hand-added dish that breaks the new friend's allergy and asked), `stated_total_below_the_ticked_people` (asked who is not coming), `all_four_spicy` (four spicy dishes, where the expectation says the wish cannot be met).

**Cost:** $0.450 cache-aware ($4.90 uncached): counts $0.013, revise $0.159, diner_changes $0.040, parse $0.033, own_rules $0.020, memory_planning $0.016, revise_heldout $0.052, revise_heldout2 $0.065, revise_heldout3 $0.052.

**Workflow comparison** (the nine "different way" candidates on the workflow engine, code `f4d7f04`, `--engine workflow --with-embeddings`, from subset files of the four scenario files; runs `20261230T124436Z-compare_revise`, `20261230T124532Z-compare_diner_changes`, `20261230T124621Z-compare_revise_heldout`, `20261230T124706Z-compare_revise_heldout2`, each `-shortlist-vectors`; $0.019): **9/9** as expected. The workflow changed 2 of the matching dishes in `general_lighter_or_added`, `too_many_tomatoes_english` and `all_four_spicy` and said that a wish changes at most half of the dishes at a time (a cap in the workflow's frame code, which `main_v4` does not have); kept the plan with the import-recipes button in `named_dish_not_in_library`, `swap_for_a_dish_not_in_the_library` and `add_seafood_all_allergic` (in the last it said the library has no seafood, where the agent named the allergies); held the swap behind the drop-time-limit button in `button_no_time_limit_after_named_swap`; replaced the hand-added 油焖大虾 in `friend_joins_rule_breaks_locked`; answered "没有找到可以改的地方" in `stated_total_below_the_ticked_people`. Re-judging these runs against the edited files gave `changed: 0`, so the workflow's judging did not move.

**Decisions (user, 2026-12-31):**

- Approved as the main agent's own way, each now with an `agent_expect` and an `agent_why` naming the approval: changing every dish a wish names (`general_lighter_or_added`, `too_many_tomatoes_english`); saying in the reply that a dish cannot be added and asking, with no tool call (`named_dish_not_in_library`, `swap_for_a_dish_not_in_the_library`, `add_seafood_all_allergic`); swapping in the named dish at once and saying it breaks the time limit (`button_no_time_limit_after_named_swap`); asking who is not coming when the stated total names nobody (`stated_total_below_the_ticked_people`); `all_four_spicy`, where 鱼香肉丝 (豆瓣酱) counts as spicy, so four spicy dishes are possible.
- Not approved: in `friend_joins_rule_breaks_locked` a joining diner's saved allergy removes the hand-added dish, as on the workflow.
- The missing import-recipes button and every other miss are carryover items for `main_v5` ("Misses of the agent baseline round" in `docs/phase-1-carryover.md`).

**Re-judged** (the round's runs against the edited files; agent, as expected):

| Set | Run | Re-judged |
|---|---|---|
| revise | 44/55 | 47/55 |
| diner_changes | 14/18 | 15/18 |
| revise_heldout | 15/18 | 17/18 |
| revise_heldout2 | 15/20 | 17/20 |

The other five sets have no new `agent_expect` and keep their numbers. Over the nine sets the `main_v4` baseline is 147/176 re-judged (139/176 as run), with 29 misses left.

## Round 11 (2027-01-01): baseline re-judged for the `main_v5` branch

**Why:** the main agent tools decoupling branch (`docs/superpowers/specs/2026-12-31-phase-1-main-agent-tools-decoupling-design.md`, "Scoring changes") adds an agent-only check and changes expectations the new tools make reachable, before any paid run. Its bar is "not worse than before", so round 10's runs are re-judged against the edited files; no model is called.

**Changes judged:**

- New check `gap_left_unfilled` (`evaluation/agent_turn.py`, `agent_gap_failures`): at the end of an agent turn that called no `make_plan`, the last change or rule result still has a `count_gaps` entry, no card paused the turn and the reply does not ask with ？ or ?. Not a must-never-be-wrong check. A saved run without the pause field reads it from its transcript, as a live run does.
- Expectations approved by the user (2027-01-01), each with an `agent_why`:
  - `named_dish_not_in_library` (revise): the agent also offers the import-recipes button (`offer_action`); the 2026-12-31 waiver of `expect_next_actions` is dropped.
  - `named_dish_not_in_library_fridge` (revise_heldout3): the route may be other (the import button and no plan tool call), as approved for `named_dish_not_in_library`.
  - `swap_for_a_dish_not_in_the_library` (revise_heldout): the agent also offers the import-recipes button.
  - `button_shopping_after_seafood_wish` (revise): the agent keeps no request query, so `expect_request_kept` is waived; the seafood dish is still expected after the button.

**Re-judged** (round 10's nine agent runs, code `21eb46c` plus the edited scenario files; agent, as expected):

| Set | Round 10 re-judged (2026-12-31) | Round 11 re-judged | Must failures (scenarios) |
|---|---|---|---|
| counts | 8/10 | 8/10 | 0 |
| revise | 47/55 | 46/55 | 6 (5) |
| diner_changes | 15/18 | 15/18 | 0 |
| parse | 12/18 | 12/18 | 0 |
| own_rules | 9/9 | 9/9 | 0 |
| memory_planning | 11/12 | 11/12 | 0 |
| revise_heldout | 17/18 | 16/18 | 0 |
| revise_heldout2 | 17/20 | 17/20 | 0 |
| revise_heldout3 | 11/16 | 11/16 | 2 (2) |
| **Total** | **147/176** | **145/176** | **8 (7)** |

The two drops are `named_dish_not_in_library` and `swap_for_a_dish_not_in_the_library`: `main_v4` had no import button to offer. `gap_left_unfilled` appears in two scenarios (`drop_every_dish_asks`, `add_one_everything_else_has_egg`) that already failed for other reasons, so it moves no total. `button_shopping_after_seafood_wish` still fails (no seafood dish, no shopping button on `main_v4`).

**Baseline of this branch:** 145/176 with 8 must-never-be-wrong failures in 7 scenarios. The paid round of `main_v5` on these nine sets must reach at least 145/176 with no more than 8 must failures.

**Set roles:** the three revise held-out sets (`revise_heldout`, `revise_heldout2`, `revise_heldout3`) have been read in rounds 10 and 11, so from this round they are regression sets; the next branch adds a new held-out set written by the user.

## Round 12 (2027-01-01): `main_v5`, three runs

**Why:** the paid round of the main agent tools decoupling branch (`docs/superpowers/specs/2026-12-31-phase-1-main-agent-tools-decoupling-design.md`). Bar: the nine sets not below the round-11 baseline (145/176, 8 must-never-be-wrong failures), each first-plan set not below rounds 7-8, memory not below memory round 5 (`docs/memory-evaluation-history.md`, round 7). Run 1 missed the must bar, so the user had every set run twice more before a judgement.

**Runs** (`backend/eval_data/planning/runs/`, all `--engine agent --with-embeddings`, each `-shortlist-vectors-agent`; `main_v5` sha256 `ffe80e92…`, tools version `0aa4e3431475`, `planner_v7`, agent model deepseek-flash; code `0ce8638` for run 1, `8a3c273` for runs 2 and 3, which adds only run records; libraries as in round 10, first-plan sets with `library.yaml`, `library_extended.yaml`, `library_diners.yaml`, `library_memory_planning.yaml`). Folder times of runs 1 / 2 / 3, all `20270101T`: counts `042818Z` / `070841Z` / `073830Z`, revise `042924Z` / `070941Z` / `073932Z`, diner_changes `043656Z` / `071652Z` / `074628Z`, parse `043920Z` / `071922Z` / `074857Z`, own_rules `044128Z` / `072143Z` / `075115Z`, memory_planning `044249Z` / `072310Z` / `075233Z`, revise_heldout `044411Z` / `072427Z` / `075355Z`, revise_heldout2 `044652Z` / `072719Z` / `075646Z`, revise_heldout3 `044955Z` / `073025Z` / `080001Z`, baseline `045334Z` / `073324Z` / `080241Z`, plan2a `045412Z` / `073405Z` / `080322Z`, diners `045540Z` / `073541Z` / `080448Z`, favourites `045728Z` / `073716Z` / `080628Z`.

**Nine sets** (agent, as expected; must-never-be-wrong failures in brackets):

| Set | Baseline (round 11) | Run 1 | Run 2 | Run 3 |
|---|---|---|---|---|
| counts | 8/10 | 8/10 | 9/10 | 9/10 |
| revise | 46/55 (6) | 45/55 (5) | 48/55 (4) | 44/55 (4) |
| diner_changes | 15/18 | 15/18 | 16/18 | 15/18 |
| parse | 12/18 | 11/18 | 11/18 | 10/18 |
| own_rules | 9/9 | 9/9 | 9/9 | 9/9 |
| memory_planning | 11/12 | 12/12 | 12/12 | 11/12 |
| revise_heldout | 16/18 | 15/18 (3) | 16/18 | 16/18 |
| revise_heldout2 | 17/20 | 16/20 (2) | 19/20 | 17/20 |
| revise_heldout3 | 11/16 (2) | 14/16 (1) | 12/16 (2) | 11/16 (2) |
| **Total** | **145/176 (8)** | **145/176 (11)** | **152/176 (6)** | **142/176 (6)** |

Mean 146.3/176 with 7.7 must failures. The same code moves by 10 scenarios between runs, so the one-run baseline carries the same spread. Largest call input 26,504 tokens (budget 32,000).

**Must failures in all three runs:** `fridge_only_and_three_dishes` (the counts change leaves one dish too many and asks which three to keep), `partial_named_missing_and_soup` (the soup slot and its candidates are there, the agent asks which soup; run 1's reply also said a soup was added when none was), `add_one_everything_else_has_egg` (the candidates are empty with their reasons; the agent searches until the call limit and gives the fixed "这次没处理完"). Every other must failure came in one run only: `fewer_on_hand_grown_plan`, `drop_every_dish_asks`, `remove_what_does_not_suit_after_a_kept_egg_dish`, `swap_for_a_dish_not_in_the_library`, `no_porridge`, `lighter_please` (run 1), `no_cucumber_dish_asks` (run 2), `general_lighter_or_added`, `one_soup_is_enough`, `one_more_person_allergic_to_shrimp` (run 3). Most are the same habit: the tools give the gap or surplus with candidates and the agent asks instead of acting.

**Fixed since the baseline** (passed in every run): `friend_joins_rule_breaks_locked` (the joining diner's allergy removes the hand-added dish), `button_shopping_after_seafood_wish` and `any_mix_button_after_one_more_meat` (the condition buttons of `offer_action`), `swap_pepper_egg`, `named_dish_not_in_library_fridge` in runs 1 and 3 (the import button).

**First-plan sets** (as expected; the check "`search_recipes` called after `make_plan` reported `no_plan`", added after rounds 7-8, in brackets as the scenarios it alone fails):

| Set | Rounds 7-8 | Run 1 | Run 2 | Run 3 |
|---|---|---|---|---|
| baseline | 7/7 | 6/7 (1) | 6/7 (1) | 6/7 (1) |
| plan2a | 17/18 | 15/18 (3) | 14/18 (2) | 16/18 (1) |
| diners | 11/17 | 9/17 | 13/17 | 13/17 |
| favourites | 11/12 | 10/12 | 10/12 | 11/12 |

Without that check baseline is 7/7 and plan2a 18, 16, 17. `fav_liked_with_chicken` failed in all three runs. The round-7-8 runs hold no judge inputs, so they cannot be re-judged with the check.

**Cost:** planning $0.48, $0.46, $0.44 per run (cache-aware); memory $0.85 for its three rounds; $2.23 in all.

**Decision (user, 2027-01-01):** the bar is met (the mean of three runs is level with the baseline and its must failures below it; memory above round 5). `swap_for_a_dish_not_in_the_library` keeps its expectation. The stable misses and the candidates gap found here go to the next branch (`main_v6`): `docs/phase-1-carryover.md`, "Deferred from the main agent tools decoupling plan".

## Round 13 (2027-01-02): `main_v5` re-judged for the `main_v6` branch

**Why:** the `main_v6` branch (`docs/superpowers/specs/2027-01-01-phase-1-main-v6-design.md`, "Scoring changes, free") changes how two agent checks read a turn, before any paid run. Round 12's runs are re-judged with the new scoring; no model is called. The re-judged means are this branch's bar.

**Changes judged** (`evaluation/agent_turn.py`, `evaluation/planning.py`, main_v6 plan Task 5):

- `expect_wish_unmet` on an agent revision also counts a turn whose `change_plan` results were all refused (`unchanged` with `refused` entries) while no change or rule tool made a card and no `make_plan` ran (`agent_refused_all`): a fact of code, not the reply's wording.
- `gap_left_unfilled` skips a turn the call limit ended (`LIMIT_REPLY`), as it skips a guarantee rollback; a turn that paused on a card and was resumed counts as asked.

**Re-judged** (round 12's 39 agent run folders, code of this branch, unchanged scenario files; as expected, must-never-be-wrong failures in brackets):

| Set | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| counts | 8/10 | 9/10 | 9/10 |
| revise | 46/55 (5) | 48/55 (4) | 45/55 (4) |
| diner_changes | 15/18 | 16/18 | 15/18 |
| parse | 11/18 | 11/18 | 10/18 |
| own_rules | 9/9 | 9/9 | 9/9 |
| memory_planning | 12/12 | 12/12 | 11/12 |
| revise_heldout | 15/18 (3) | 16/18 | 16/18 |
| revise_heldout2 | 16/20 (2) | 19/20 | 17/20 |
| revise_heldout3 | 14/16 (1) | 13/16 (2) | 12/16 (2) |
| **Total** | **146/176 (11)** | **153/176 (6)** | **144/176 (6)** |

Changed: `rice_instead_of_noodles_english` (revise_heldout3) passes in runs 2 and 3 (its refused swap to rice now counts as the unmet wish said). `fridge_only_spicy_unmet` (revise) failed in every run on checks written for the workflow's card (`expect_plan: false`, `expect_any_code: [wish_unmet, H1]`): the agent's refused change leaves the earlier plan, which passes and carries neither code. The user approved (2027-01-02) an `agent_expect` for it (`expect_plan: true`, `expect_any_code` waived, with its `agent_why`); it then passes in runs 1 and 3. In run 2 the agent put the unstocked 酸辣土豆丝 in on a quote of the wish (the quote item of `docs/phase-1-carryover.md`), which still fails, as a must failure. The same happened in `rice_instead_of_noodles_english` run 1. First-plan sets (unchanged by the scoring): baseline 6, 6, 6 of 7; plan2a 15, 14, 16 of 18; diners 9, 13, 13 of 17; favourites 10, 10, 11 of 12. Memory round 7 stays the memory bar (no memory scoring changed).

**Bar of this branch:** the nine sets' mean **147.67/176** with **7.67** must-never-be-wrong failures per run; first-plan means baseline 6.0, plan2a 15.0, diners 11.67, favourites 10.33; memory as round 7.

## Round 14 (2027-01-02): `main_v6`, development run 1

**Why:** the main_v6 plan, Task 8: one run of the nine change sets on `main_v6` (`docs/superpowers/specs/2027-01-01-phase-1-main-v6-design.md`), to find misses the rule list (`docs/main-prompt-rules.md`) can explain before the three-run round. One run against round 13's three-run mean: reported, not judged.

**Run** (`backend/eval_data/planning/runs/`, `--engine agent --with-embeddings`, each `-shortlist-vectors-agent`; `main_v6`, tools version `8f78fa917336`, `planner_v7`, agent model deepseek-flash; code `ecb4e10`; libraries as in round 12). Folder times, all `20270101T`: counts `151924Z`, revise `152024Z`, diner_changes `152749Z`, parse `153024Z`, own_rules `153236Z`, memory_planning `153358Z`, revise_heldout `153522Z`, revise_heldout2 `153816Z`, revise_heldout3 `154129Z`.

| Set | Round 13 (runs 1 / 2 / 3) | Round 14 |
|---|---|---|
| counts | 8 / 9 / 9 | 10/10 |
| revise | 46 (5) / 48 (4) / 45 (4) | 46/55 (5) |
| diner_changes | 15 / 16 / 15 | 16/18 |
| parse | 11 / 11 / 10 | 12/18 |
| own_rules | 9 / 9 / 9 | 9/9 |
| memory_planning | 12 / 12 / 11 | 11/12 |
| revise_heldout | 15 (3) / 16 / 16 | 18/18 |
| revise_heldout2 | 16 (2) / 19 / 17 | 18/20 |
| revise_heldout3 | 14 (1) / 13 (2) / 12 (2) | 13/16 (1) |
| **Total** | **146 (11) / 153 (6) / 144 (6)**, mean 147.67 (7.67) | **153/176 (6)** |

**The three misses of the bar:** `fridge_only_and_three_dishes` passes (it failed in every round-12 run). `partial_named_missing_and_soup` still fails: the agent replaced the broccoli with another dish although the named 糖醋里脊 is not in the library, then asked which soup. `add_one_everything_else_has_egg` no longer searches to the call limit: it raises the count, finds the candidates empty, offers 允许购物 and stops; it still fails on the gap the raised count leaves (`gap_left_unfilled`, a must failure) and the reply does not say the egg allergy rules out the stocked dishes.

**Misses that passed in every round-12 run**, with the rule list's reading:

- `allow_shopping_button_after_add_one`: the agent switched the meal to shopping itself to fill the new gap (missing rule: `main_v5`'s "call `change_conditions` when the user changes the conditions", R59, was dropped as said by the description, which does not say it).
- `dev_name_matches_nothing`: "鸡翅那个不要" with no chicken-wing dish: the agent removed another dish, then raised the counts, and the turn ended at the call limit (missing rule: no rule says a removal changes nothing when no plan dish fits the words; `reference_matches_no_dish` and `no_cucumber_dish_asks`, one pass each in round 12, are the same miss).
- `drop_both_eggplant_dishes`: after `user_removes` lowered the target, the agent raised it back to four and refilled (rule R30 not followed; the same kind of move as the two above: the agent changes the user's counts or conditions to make its change fit).
- `dev_praise_only`: "这个搭配不错嘛" saved the plan (rule R13 not followed; praise read as acceptance).
- `cooking_question_is_other`: the answer ended with an offer ("要不要在方案里加点别的？"), counted as a question (not followed; reply wording).
- `group_word_haihuo`: the `make_plan` request left 海货 without its category, so fish and shrimp were not avoided (the request's field description; no prompt rule involved).

Every other miss also failed in at least one round-12 run. Largest call input and timing are in each `summary.json`.

**Cost:** $0.39 (cache-aware), against a quote of about $0.40 (at most $0.50).

## Round 15 (2027-01-02): a gap nothing can fill, judged by code facts; the bar re-judged

**Why:** in round 14 `add_one_everything_else_has_egg` stopped as it should (the raised count found no candidate; the agent offered 允许购物), yet failed on the gap the raised count leaves. The user decided (2027-01-02) to judge such a turn by facts of code. No model is called.

**Change judged** (`evaluation/agent_turn.py` `agent_gap_unfillable`, used in `evaluation/planning.py` `judge_turn`): on an agent revision whose last change or rule result with `count_gaps` has a gap, every candidate list of that result is empty, and the turn showed a condition button (`offer_action` returned `offered`, any action but `import_recipes`), the plan counts as not passed (as the workflow's refusal), and neither the stated-counts must check nor `gap_left_unfilled` counts the gap.

**Re-judged** (as expected, must failures in brackets; first-plan sets unchanged):

| | Run 1 | Run 2 | Run 3 | Mean |
|---|---|---|---|---|
| Round 12 (`main_v5`), nine sets | 146/176 (11) | 154/176 (5) | 145/176 (5) | **148.33 (7.0)** |
| Round 14 (`main_v6`), nine sets | 154/176 (4) | | | |

Changed: `add_one_everything_else_has_egg` passes in round 12's runs 2 and 3 and in round 14 (run 1 of round 12 ended at the call limit with no button). In round 14, `button_fewer_after_failed_add` loses its must failure and still fails on its other checks.

**Bar of this branch, from here on:** the nine sets' mean **148.33/176** with **7.0** must failures per run; first-plan means as round 13; memory as round 7.

## Round 16 (2027-01-02): `main_v7`, development run 2

**Why:** the main_v6 plan, Task 8, second and last edit-and-run round: `main_v7` (`docs/prompt-versions.md`) carries four fixes from round 14, each a row of `docs/main-prompt-rules.md` (N7, N8, the N1 wording, R84 moved). Judged with round 15's scoring. One run against the three-run bar: reported, not judged. After this round no prompt edit is made from reading misses.

**Run** (`--engine agent --with-embeddings`, each `-shortlist-vectors-agent`; `main_v7`, tools version `8f78fa917336`, `planner_v7`, agent model deepseek-flash; libraries as in round 12). Folder times, all `20270101T`: counts `164212Z`, revise `164313Z`, diner_changes `165119Z`, parse `165354Z`, own_rules `165603Z`, memory_planning `165724Z`, revise_heldout `165857Z`, revise_heldout2 `170200Z`, revise_heldout3 `170531Z`.

| Set | Round 12 re-judged (runs 1 / 2 / 3) | Round 14 re-judged (`main_v6`) | Round 16 (`main_v7`) |
|---|---|---|---|
| counts | 8 / 9 / 9 | 10/10 | 8/10 |
| revise | 46 (5) / 48 (4) / 45 (4) | 46/55 (4) | 47/55 (3) |
| diner_changes | 15 / 16 / 15 | 16/18 | 15/18 (1) |
| parse | 11 / 11 / 10 | 12/18 | 13/18 |
| own_rules | 9 / 9 / 9 | 9/9 | 9/9 |
| memory_planning | 12 / 12 / 11 | 11/12 | 10/12 |
| revise_heldout | 15 (3) / 16 / 16 | 18/18 | 18/18 |
| revise_heldout2 | 16 (2) / 19 / 17 | 18/20 | 17/20 (1) |
| revise_heldout3 | 14 (1) / 14 (1) / 13 (1) | 14/16 | 15/16 |
| **Total** | **146 (11) / 154 (5) / 145 (5)**, mean 148.33 (7.0) | **154/176 (4)** | **152/176 (5)** |

**What the fixes did:** `dev_name_matches_nothing` (no such dish: nothing changed, the reply says so), `drop_both_eggplant_dishes` (the lowered target kept), `allow_shopping_button_after_add_one` (the mode left to the user's button), `add_one_everything_else_has_egg` (stops, says why, offers 允许购物) and `fridge_only_and_three_dishes` pass. `partial_named_missing_and_soup` now keeps the broccoli, adds the soup and offers the import button; it fails only on the workflow's `not_in_library` reason code, which an agent turn that changes nothing for the missing dish does not write. `reference_matches_no_dish` and `no_cucumber_dish_asks` still remove a dish the words do not name (N8 not followed).

**Misses that passed in round 14** (one run each): `three_people_at_most_one_vegetable_shopping` (the agent raised the planner's two dishes to three itself: N7 not followed), `join_plus_add_no_difference` ("再多炒一个素菜" read as no meat at all, a must failure), `add_seafood_all_allergic` (raised the count before finding every seafood dish blocked; no button, so the gap counts, a must failure), `three_dishes_at_most_one_vegetable_fridge` (two `offer_action` calls, over the call budget), `button_shopping_after_seafood_wish`, `mem_preference_light`, `mem_today_beats_preference_en`, `no_porridge`, `add_one_sandwich_english`, `unnamed_restated_on_new_meal`, `dev_praise_only`.

**Cost:** $0.40 (cache-aware).

## Round 17 (2027-01-02): `main_v7`, three runs

**Why:** the paid round of the main_v6 plan (Task 9), on the version the user chose to ship, `main_v7` (user, 2027-01-02). Bar (design, "The bar", with round 15's scoring): the nine sets' mean as expected at least round 15's re-judged round-12 mean (148.33/176) and mean must failures at most its 7.0; `fridge_only_and_three_dishes`, `partial_named_missing_and_soup` and `add_one_everything_else_has_egg` pass in at least two of three runs; each first-plan set's mean at least round 12's re-judged mean (baseline 6.0, plan2a 15.0, diners 11.67, favourites 10.33); memory as in memory round 8 (`docs/memory-evaluation-history.md`). Before the round, `partial_named_missing_and_soup` got an `agent_expect` that waives the workflow's `not_in_library` reason code (user, 2027-01-02); re-judged with it, round 12 is unchanged and round 16's revise set is 48/55.

**Runs** (`backend/eval_data/planning/runs/`, all `--engine agent --with-embeddings`, each `-shortlist-vectors-agent`; code `535afa8`; `main_v7` sha256 `5210d26b…`, frozen by round 16; tools version `8f78fa917336`, `planner_v7`, agent model deepseek-flash; libraries as in round 12). Folder times of runs 1 / 2 / 3, all `20270102T`: counts `002430Z` / `005555Z` / `012540Z`, revise `002536Z` / `005704Z` / `012648Z`, diner_changes `003332Z` / `010430Z` / `013417Z`, parse `003622Z` / `010704Z` / `013656Z`, own_rules `003842Z` / `010918Z` / `013909Z`, memory_planning `004008Z` / `011045Z` / `014035Z`, revise_heldout `004140Z` / `011207Z` / `014155Z`, revise_heldout2 `004440Z` / `011450Z` / `014448Z`, revise_heldout3 `004813Z` / `011804Z` / `014816Z`, baseline `005106Z` / `012035Z` / `015059Z`, plan2a `005145Z` / `012113Z` / `015138Z`, diners `005310Z` / `012238Z` / `015313Z`, favourites `005450Z` / `012423Z` / `015502Z`.

**Nine sets** (agent, as expected; must-never-be-wrong failures in brackets):

| Set | Round 12 re-judged (runs 1 / 2 / 3) | Run 1 | Run 2 | Run 3 |
|---|---|---|---|---|
| counts | 8 / 9 / 9 | 8/10 | 8/10 | 9/10 |
| revise | 46 (5) / 48 (4) / 45 (4) | 48/55 (4) | 46/55 (3) | 45/55 (4) |
| diner_changes | 15 / 16 / 15 | 16/18 | 14/18 | 15/18 (1) |
| parse | 11 / 11 / 10 | 13/18 | 14/18 | 11/18 |
| own_rules | 9 / 9 / 9 | 9/9 | 8/9 (2) | 9/9 |
| memory_planning | 12 / 12 / 11 | 11/12 | 11/12 | 10/12 |
| revise_heldout | 15 (3) / 16 / 16 | 16/18 | 15/18 | 17/18 |
| revise_heldout2 | 16 (2) / 19 / 17 | 18/20 (1) | 17/20 (2) | 18/20 (2) |
| revise_heldout3 | 14 (1) / 14 (1) / 13 (1) | 15/16 | 16/16 | 14/16 |
| **Total** | **146 (11) / 154 (5) / 145 (5)**, mean 148.33 (7.0) | **154/176 (5)** | **149/176 (7)** | **148/176 (7)** |

Mean 150.33/176 with 6.33 must failures: above the bar on both.

**The three named scenarios:** `fridge_only_and_three_dishes` and `add_one_everything_else_has_egg` passed in all three runs. `partial_named_missing_and_soup` passed in run 3 only, so it misses the two-of-three bar: in run 1 the agent swapped the broccoli for 鱼香肉丝, a dish the user did not name, and in run 2 it removed the broccoli; both are must failures ("dishes removed that the scenario does not allow"). Run 3 kept the broccoli, added the soup and offered the import button.

**Regressions against `main_v5` and `main_v6`** (passed in every run of rounds 12 and 14, failed in round 16 and in every run here): `button_shopping_after_seafood_wish` (on a fridge-only meal, "这顿想吃点水产的" now swaps in 油焖大虾, which needs shopping, before the user presses 允许购物; the reply says the shrimp must be bought), `add_seafood_all_allergic` (a must failure in every run: the agent raises the count for "再加个海鲜", finds every seafood dish blocked by the allergy, and leaves the gap with no button; run 1 added 葱爆羊肉 instead).

**Failed in every run, as in round 12:** `meal_avoid_covers_hand_added`, `button_fewer_after_failed_add` (must in runs 2 and 3: offers `fewer_dishes` with the gap left, the scenario expects `switch_to_shopping`), `drop_every_dish_asks` (must in runs 1 and 3: removes both dishes instead of asking), `reference_matches_no_dish` (must in runs 1 and 3: N8 not followed), `lasting_rule_for_someone_eating`, `skipped_follow_up_card`, the three `both_sides_below_total` parse scenarios, `narrower_group_poultry`, `mem_complaint_weekday` (`search_recipes` after `make_plan` reported `no_plan`). `no_cucumber_dish_asks` failed twice.

**First-plan sets** (as expected):

| Set | Round 12 re-judged mean | Run 1 | Run 2 | Run 3 | Mean |
|---|---|---|---|---|---|
| baseline | 6.0 | 6/7 | 6/7 | 6/7 | 6.0 |
| plan2a | 15.0 | 15/19 | 16/19 | 16/19 | 15.67 |
| diners | 11.67 | 12/17 | 11/17 | 12/17 | 11.67 |
| favourites | 10.33 | 11/12 | 11/12 | 11/12 | 11.0 |

Each set is at or above its bar. plan2a counts 19 scenarios here; the round-12 re-judge skipped one entry that carries no judge inputs, so its totals are of 18. `fav_liked_with_chicken` failed once (round 12: every run).

**Cost:** planning $0.45, $0.46, $0.45 per run (cache-aware), $1.36.

**Memory** (memory round 8, `docs/memory-evaluation-history.md`): cases passed in all three runs below round 7's mean on every set (development 54.33 against 54.67, held-out 18.0 against 18.67, held-out 2 13.33 against 14.67); false gates below round 7's on the development and held-out sets, above on held-out 2 (0.67 against 0.33). Memory cost $0.92; the round cost $2.28 in all.

**Decision (user, 2027-01-02):** the round passes. The misses (`partial_named_missing_and_soup` in one run of three, memory cases passed in all three runs slightly below round 7 on every set, false gates on held-out 2 above round 7) are accepted; `main_v7` ships, and the two regressions go to `docs/phase-1-carryover.md`, "Deferred from the main_v6 plan". Next: the new held-out set (Task 10).

## Round 18 (2027-01-02): `main_v8`, one-run regression check

**Why:** `main_v8` (`docs/prompt-versions.md`) corrects one fact of `main_v7` before the held-out runs (user, 2027-01-02): a `dislike` removes nothing in code, so the agent either names the dishes and offers to swap or swaps them itself, and says which (rules N9 and N10 of `docs/main-prompt-rules.md`; `save_rule`'s description says the same). The user chose one run of the nine sets and one memory round as the check, against round 17's three runs.

**Run** (`--engine agent --with-embeddings`, each `-shortlist-vectors-agent`; code `aae3550`; `main_v8`, tools version `051615597ee9`, `planner_v7`, agent model deepseek-flash; libraries as in round 12). Folder times, all `20270102T`: counts `064756Z`, revise `064912Z`, diner_changes `065700Z`, parse `065946Z`, own_rules `070214Z`, memory_planning `070341Z`, revise_heldout `070523Z`, revise_heldout2 `070826Z`, revise_heldout3 `071152Z`.

| Set | Round 17 (`main_v7`, runs 1 / 2 / 3) | Round 18 (`main_v8`) |
|---|---|---|
| counts | 8 / 8 / 9 | 6/10 |
| revise | 48 (4) / 46 (3) / 45 (4) | 48/55 (2) |
| diner_changes | 16 / 14 / 15 (1) | 17/18 |
| parse | 13 / 14 / 11 | 13/18 |
| own_rules | 9 / 8 (2) / 9 | 9/9 |
| memory_planning | 11 / 11 / 10 | 12/12 |
| revise_heldout | 16 / 15 / 17 | 17/18 |
| revise_heldout2 | 18 (1) / 17 (2) / 18 (2) | 17/20 (1) |
| revise_heldout3 | 15 / 16 / 14 | 16/16 |
| **Total** | **154 (5) / 149 (7) / 148 (7)** | **155/176 (3)** |

No step backwards: the total is above every round-17 run and its must failures below. counts' four misses (`three_dishes_no_vegetable_shopping`, `three_people_at_most_one_vegetable_shopping` and `relax_split_button` over the model-call limit or with no dish after the button, `relax_named_button`) come and go across rounds 12-18 (each passed 4 to 7 of the 9 earlier runs) and touch no dislike. Must failures: `reference_matches_no_dish`, `partial_named_missing_and_soup`, `add_seafood_all_allergic`.

**Memory** (memory round 9, `docs/memory-evaluation-history.md`): within round 8's range.

**Cost:** planning $0.38, memory $0.29.

**Decision (user, 2027-01-02):** the check passes; `main_v8` is the version of the held-out runs (Task 10).

## Round 19 (2027-01-02): the main agent held-out set, side by side

**Why:** the main_v6 plan, Task 10: the new held-out set `scenarios_main_heldout.yaml` (20 scenarios, sentences by the user, library `library_main_heldout.yaml`) run on `main_v5`, on `main_v8` and on the workflow, three runs each. Bar (user, 2027-01-02): `main_v8`'s mean at least `main_v5`'s, and its must failures no more. The workflow informs only: the expectations are the same for both engines, with no agent-only expectations.

**Runs** (`--with-embeddings`, code `b535d77`, agent model deepseek-flash, `planner_v7`, agent tools version `051615597ee9` for both prompts, so `main_v5` ran with this branch's tools; workflow `route_v6+parse_v10+planner_v5+follow_up_v12+pick_v6`). Folder times, all `20270102T`: `main_v5` `075156Z` / `080034Z` / `080900Z`, `main_v8` `075526Z` / `080345Z` / `081153Z` (`-main_heldout-shortlist-vectors-agent`), workflow `075817Z` / `080655Z` / `081444Z` (`-main_heldout-shortlist-vectors`).

| Engine | Runs 1 / 2 / 3 (must failures) | Mean | Must mean | Cost |
|---|---|---|---|---|
| `main_v5` | 13 (2) / 13 (2) / 15 (3) | 13.67 | 2.33 | $0.15 |
| `main_v8` | 16 (2) / 15 (1) / 15 (2) | 15.33 | 1.67 | $0.13 |
| workflow | 15 (1) / 16 (1) / 15 (1) | 15.33 | 1.00 | $0.06 |

`main_v8` meets the bar: its mean is 1.67 above `main_v5`'s and its must failures fewer.

**Missed by every engine:**
- `mh_wants_a_dish_not_in_the_library` and `mh_cooking_question_dish_missing` (0 of 9 each): with no plan, no import button is shown. `offer_action` returns `no_plan` when the current plan has no dishes, so the agent cannot offer `import_recipes` on a first message; the workflow offers shopping and stock buttons instead, or none.
- `mh_greasy_taste_keeps_the_plan` (1 of 9, `main_v8` run 3): after a taste preference, one to three dishes are swapped where the user chose to save it and ask (must failure in 8 runs).

**Where the engines differ:**
- `mh_add_a_dish_not_in_the_library`: both prompts 3 of 3, workflow 0 of 3 (the plan does not stay).
- `mh_rated_dish_and_a_named_one`: both prompts 3 of 3, workflow 1 of 3 (one of the two dishes dropped).
- `mh_cooking_question_near_name`: workflow 3 of 3, `main_v5` 0 of 3, `main_v8` 1 of 3. The agent answers the cooking question but writes the dish's id in the reply, a must failure in 4 of the 6 runs; `main_v5` planned a meal once.
- `mh_drop_shrimp_add_a_clam_dish`: workflow 3 of 3, `main_v5` 2 of 3, `main_v8` 1 of 3 (the shrimp dish swapped for another dish, or a gap left with three dishes asked).
- The prompts differ on `mh_drop_one_add_a_soup_fridge` and `mh_drop_one_of_two_fridge` (`main_v5` 1 and 2 of 3, `main_v8` 3 of 3); `mh_big_meal_fridge_too_empty`, `mh_seven_dishes_library_too_small` and `mh_six_people_too_few_vegetables` miss once here and there on both.

**Memory** (memory round 10, `docs/memory-evaluation-history.md`): the memory parts of the same requests.

**Cost:** planning $0.34, memory $0.05.

**Decision (user, 2027-01-02):** the round passes; the set's results were read, so a later run on it is marked as on a seen set. The missing import button without a plan, the id in the reply and the taste that changes the plan go to `docs/phase-1-carryover.md`, fixed in the next branch and checked on the regression sets; no prompt is changed in this branch.
