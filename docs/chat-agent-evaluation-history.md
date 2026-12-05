# Chat Agent Evaluation History

A running record of the paid evaluations that compare the main agent chat engine (`CHAT_ENGINE=agent`) with the workflow engine. Add a round after every such evaluation. How to run it (`--engine both`) and what each metric means is in `docs/local-development.md` (Planning evaluation); the design is in `docs/superpowers/specs/2026-12-05-phase-1-main-agent-design.md`. Workflow-only rounds stay in `docs/planning-evaluation-history.md`.

`summary.json` of each run is committed; `results.jsonl` and `transcripts.md` hold user and model text and stay local (git-ignored).

## Round 0 (2026-12-06): main agent plan 1, first comparison

**What changed:** the main agent engine exists for the first time (plan 1: `make_plan`, `change_plan`, `confirm_conflicts`, `save_plan`, the read tools, the turn-end guarantee check). It cannot yet change conditions or who eats on an existing plan, and it has no memory (plans 2 and 3).

**Runs** (`backend/eval_data/planning/runs/`), one per development scenario set, each scenario on both engines:

- `20261205T142407Z-baseline-shortlist-no-vectors-both`
- `20261205T142507Z-counts-shortlist-no-vectors-both`
- `20261205T142627Z-plan2a-shortlist-no-vectors-both`
- `20261205T142844Z-diners-shortlist-no-vectors-both`
- `20261205T143125Z-parse-shortlist-no-vectors-both`
- `20261205T143445Z-diner_changes-shortlist-no-vectors-both`
- `20261205T143853Z-revise-shortlist-no-vectors-both`

**Conditions:** models `deepseek-flash` for both `planning_eval` and `chat_agent_eval` (fallback `gpt-6-luna` for the planner, none used); prompts `main_v1` (agent) and `route_v6+parse_v10+planner_v5+follow_up_v12+pick_v6` (workflow); tools version `7fcaf6719f9d`; `MAIN_MODEL_CALL_LIMIT` 8, `MAIN_TOOL_CALL_LIMIT` 12, `MAIN_INPUT_TOKEN_BUDGET` 32000. Run without `--with-embeddings` (no vector search), unlike the recent workflow rounds, so the workflow numbers here do not compare with `planning-evaluation-history.md`; both engines ran under the same condition.

**Results** (as expected / scenarios):

| Set | Scenarios | Workflow | Agent |
|---|---|---|---|
| baseline | 7 | 7/7 | 6/7 |
| counts | 10 | 10/10 | 8/10 |
| plan2a | 18 | 18/18 | 16/18 |
| diners | 17 | 17/17 | 12/17 |
| parse | 18 | 17/18 | 6/18 |
| diner_changes | 18 | 18/18 | 0/18 |
| revise | 55 | 52/55 | 10/55 |
| **All** | **143** | **139/143** | **58/143** |

On the four new-meal sets (baseline, counts, plan2a, diners), where both engines are scored the same way: workflow 52/52, agent 42/52.

**Must-never-be-wrong:** workflow 0; agent 3 scenarios (revise: `reference_matches_no_dish`, `fridge_only_spicy_unmet`, `drop_every_dish_asks` — dishes removed that the scenario did not allow, the last one emptying the plan instead of asking).

**Cost and calls** (cache-aware USD; uncached in brackets):

| | Workflow | Agent |
|---|---|---|
| Cost | $0.130 ($0.868) | $0.183 ($1.323) |
| Model calls | 627 | 735 (main 570, planner 165) |
| Wall time per scenario, avg by set | 2.8-6.3 s | 4.5-7.8 s |

Round total $0.31 cache-aware; the estimate given before the run was about $0.5 (at most $3.3).

**Misses on the agent engine, by category:**

1. **Not scored on the agent engine yet** (Ruling 11 of plan 1): change turns make no planner run, so follow-ups read as turn "none" with no route; most revise and diner_changes rows fail only on `route None` or on "the button turn's request was not built in code". 28 revise rows have no other failure. Scoring agent change turns belongs to plan 4.
2. **Not built in plan 1:** changes in who eats on an existing plan (no `change_diners`; the follow-up diner card never appears, plans are made again so dishes change), condition changes on an existing plan (time limit, mode, the split, prefer-use), and next-action buttons on the agent's cards. These belong to plan 2.
3. **Agent behaviour to tune** (plan 4, `main_v2`):
   - The three must violations above: removing dishes on an unclear reference, swapping on an unmeetable wish, emptying the plan without asking.
   - Counts not passed to `make_plan`: `both_sides_below_total_*` (three, no plan made), `rich_dinner_without_a_count`, `just_a_bowl_of_noodles`, `relax_split_button`, `ask_first_short_count_answer`, `ask_first_mode_either`.
   - Group words and narrower groups as rules: `group_word_haihuo`, `narrower_group_poultry`, `friend_new_rule_in_chat`, `meal_avoid_beef`.
   - A dislike not shown as a warning (`guest_dislike_is_a_warning`), an English request answered in Chinese (`guest_allergy_in_request_en`), a named preference dropped (`relax_named_button`).
   - Model-call caps exceeded (6, 8 and 9 calls against a scenario cap of 5).

**Workflow misses:** parse `unnamed_restated_rule_only_others`; revise `general_lighter_or_added`, `change_the_soups`, `partial_named_missing_and_soup`.

**Decision:** none in this round; `main_v1` is frozen from here (`test_used_main_prompts_are_frozen`). Tuning (`main_v2`) and the agent's own scoring are plan 4.
