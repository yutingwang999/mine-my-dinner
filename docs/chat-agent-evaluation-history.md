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
