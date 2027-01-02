# Memory Evaluation History

A running record of the paid memory extraction evaluations (T1.6 spec 7.1): for each round, what changed since the round before, which runs it made, and how the results compare across rounds. Add a round after every evaluation.

The evaluation runs each case's message through the production path: the extraction (`extract_memory`, task `memory_eval`), dish resolution (`resolve_dish` with the matching model, task `memory_match`, over the case's library and the seeded dictionary's aliases), the production gate rule (`only_memory` and `gated_decisions`), and, for cases with `expect_conflicts`, the plan conflict call (`find_plan_conflicts`, task `memory_conflict`). The case format and the matching rules are in the module docstring of `backend/minemydinner/evaluation/memory.py`.

Run it from `backend/`, with `DATABASE_URL` set to the empty test database and a clean, committed tree (the script refuses otherwise):

```
python -m minemydinner.evaluation.memory --cases eval_data/memory/cases_dev.yaml --runs 3
```

`--engine agent` runs the same cases on the main agent instead (each case one agent turn, task `chat_agent_eval`, plan-writing tools stubbed); how the case fields map to it is in the module docstring and in `docs/local-development.md` ("Memory evaluation").

Each run writes `backend/eval_data/memory/runs/<UTC stamp>-<set name>/` with `summary.json` (conditions, each run's metrics, and their average; `complete` and `stop_reason` when the run stopped early: the monthly cap, an interruption or an error, with only the finished cases scored; `cases`, per case id and run, whether it passed, its failure categories, calls, cost and latency) and `results.jsonl` (one line per case per run, with the messages, the model's output and the note and preference texts for the human spot check). As for the planning evaluation, `summary.json` is committed with the round that records it, and `results.jsonl` is git-ignored: it holds message and model-written text, which `summary.json` never does (case ids only). `summary.json`'s conditions name the prompt versions and the sha256 of each prompt file (`prompt_files`); the prompts are not copied. The runner's clean-tree check ignores the run folders.

To score a finished run again after the expectations change (for example an `or_choose` or `optional` added after reading a round), without a model call, the database or a clean tree:

```
python -m minemydinner.evaluation.memory --rescore eval_data/memory/runs/<run folder> --cases eval_data/memory/cases_dev.yaml
```

It re-scores each stored record (the extracted items with their resolutions after code, `only_memory`, the conflict answer) against the case file's current expectations, takes cost and latency from the stored records, prints the table, and writes `rescored_summary.json` (same rules as `summary.json`: no message or model text) into the run folder. A case that now expects conflicts but whose run made no conflict call cannot be rescored and must run again.

A case **passes** a run when it has no failure category: every required expected item matched (optional items are neither required nor extra; see Metrics), no extracted item beyond them, `only_memory` as expected (when the case has the key), and the conflict call answered, with exactly the expected dishes (when the case has `expect_conflicts`). The categories: `extraction_failed`; `false_memory` (a case with `expect: []` produced items); `missing_item:<type>` and `extra_item:<type>`; for an expected and an extracted item of the same type that do not match, `wrong_dish:<rating|note>`, `score_out_of_range`, `wrong_preference_action`, `wrong_preference_target`, `wrong_rule_food`, `wrong_rule_kind`; `false_gate` (`only_memory: false` judged true) and `only_memory_wrong` (true judged false); `complaint_missed` (a note the case marks as a complaint judged not one) and `complaint_extra` (the other way), `note_lost` (a note the case expects as `add` judged `same` or `replaces`) and `note_action_other` (any other wrong note action or target), checked only when the case states `complaint` or `action` and the note's dish is right; `conflict_call_failed` and `conflict_ids_wrong`; `stopped` (the monthly cap stopped the run at this case).

## Case sets

Every case file under `backend/eval_data/memory/`, with its role. Each file states its role in a top-level `role:` key (`development`, `regression` or `held-out`). **Development**: written by Claude, may be used for tuning. **Regression**: run every round to catch a step backwards; its results have been read. **Held-out**: the user writes the sentences and their scenarios, Claude in the main session sets them up as cases (context, library, expectations), as for the planning held-out sets; never used for tuning, never opened by a subagent, and its sentences never go into prompts, docs, tests or development cases (docs name cases by id only). Held-out files are committed. A set's role changes only by a plan's decision, recorded in the last column.

| File | Cases | Author | What it tests | Role | Role history |
|---|---|---|---|---|---|
| `cases_dev.yaml` | 84 | Claude | T1.6 part one: messages with no memory (requests, thanks, questions, meal-only wishes, other people), ratings, notes, mixed messages, ambiguous and unknown dishes, fuzzy names (the matching model), restated and contradicting preferences, taste words ("不爱吃酸的" is a preference), rules (不吃 a food, 不爱吃 / 不喜欢 / "I don't like" a food as a dislike, allergy, a diet word in Chinese and English), egg and eggplant (by recipe id from the recent list, and by name in the library with `not_offered`), earlier turns, the memory-only gate, plan conflicts, several dishes in one message (two named, one good and one bad; "both dishes" on a card with no names; three with an ordinal; one in the library and one not; English; rated with a new-meal request); Chinese and English. No message repeats an example of the memory, match or conflict prompts | Development | Written for T1.6 Task 7 (2026-12-04); paraphrased away from the prompt examples and extended in Task 7 fix round 1; six multi-dish cases added (user, 2026-12-04; the 40-60 size raised to at most 66 for them); 18 `v3_` cases added for `memory_v3` (memory_v3 plan Task 4, 2026-12-05): complaint or not on card dishes, `same` / `replaces` / `add` beside existing notes, relative days with two same-name dishes, a listed dish named by an ingredient (one and two fits), a restated preference with a short-lived reason (with and without a meal request), a card reaction that fits one dish, "最近不吃X" as a rule |
| `memory_heldout.yaml` | 27 | User (sentences), Claude (set-up) | T1.6 part one: messages after a plan with no memory (greeting, thanks, adding a dish, a swap, a friend's rule, this meal only, "more spicy"), notes and ratings (named, by a food word, by "这个", every card dish, recent dishes, two recent dishes of one kind, a name near two library titles but neither), a rating with a swap request, preference add / same / replaces, two preference conflicts with the card, rules (dislike of a food, an allergy); Chinese and English. Expectations confirmed by the user; some ratings and notes are `optional` | Held-out | Written for T1.6 Task 7 (2026-12-04) |
| `memory_heldout2.yaml` | 18 | User (sentences), Claude (set-up) | `memory_v3`: complaint or not on a card dish (an effort complaint judged either way), `same` / `replaces` / `add` beside an existing note, a relative day among two similar recent dishes (Chinese and English), a card dish named by an ingredient, "之前" with two recent dishes of one ingredient (the user chooses), a listed preference restated with and without a meal request, a swap request on the card (no memory), a card reaction that fits one dish, "not lately" as a rule; Chinese and English. Expectations confirmed by the user | Held-out | Written for the memory_v3 plan Task 6 (2026-12-05) |
| `memory_heldout3.yaml` | 5 | User (sentences), Claude (set-up) | The main_v6 plan: the memory parts of the main agent held-out set's memory scenarios (`backend/eval_data/planning/scenarios_main_heldout.yaml`): a dislike and a low rating inside a meal request, a rating of a recent dish inside a meal request, a lasting rule after a plan (no `only_memory`: it changes the meal), a taste against a card dish, a soup the user does not like (a rating optional). Expectations confirmed by the user | Held-out | Written for the main_v6 plan Task 10 (2027-01-02) |

## How to add a round

1. Run the evaluation on a clean, committed tree, so each run belongs to one commit.
2. Add a row to the comparison table below for every run made, in run order. The **Engine** column names the engine the run used (`conditions.engine` in `summary.json`): `extraction` (the workflow's memory extraction, the default) or `agent` (one main-agent turn per case, `--engine agent`). Runs before the agent engine existed are `extraction`. On an `agent` row, **Prompts** is the main prompt version (`main_v4`, ...), **Gate acc. / false gates** counts only the `only_memory: true` cases (a false gate is a plan-writing call there), **Would-gate** is `-`, and **Conflicts** gives how many cases' final replies named every expected dish (reported, not a threshold).
3. Add a section under "Rounds": the commit, what changed since the previous round (code, prompts, data), the run ids, what came out, and any decision taken because of it.
4. If a change is later reverted, keep its round and say so; mark which round holds the results of record.

Rules for reading the tables:

- Compare aggregates only within one case set.
- The prompt versions alone do not identify a change: code that writes model-facing text (the context block in `memory/extraction.py`) or resolves dishes changes results too. The commit does.
- A prompt version any record used is never edited; a change is a new version of that prompt only (`memory_v3`, `match_v2`, `conflict_v2`, ...), tuned on the development set only. Records are rows in the real or check database (`memory_writes.prompt_version`, and `llm_calls` rows of the tasks `memory`, `memory_match` and `memory_conflict`) and saved evaluation runs (`summary.json`). A version no record has used may still be edited. Frozen so far: `memory_v1`, `memory_v2`, `memory_v3`, `match_v1`, `conflict_v1`, each pinned by its sha256 in the backend tests, so an edit fails the suite. The same rule covers the planning prompts (`docs/prompt-versions.md`).

## Metrics

- **Item precision and recall per type** (rating, note, preference, rule). An item matches on its type and: the dish after code (the recipe; for `choose`, every expected id among the offered choices and none of the optional `not_offered` ids; for a `recipe_id` with `or_choose: true`, also a choice offered by code whose candidates include that recipe, which then also counts as correct for dish-resolution accuracy; or not found) and the score in range for a rating; the dish for a note; the action and target after code for a preference; the food and kind for a rule.
- **Optional items** (`optional: true` on an expected item: the model may give it or leave it out): extracted items are matched to the required expectations first; an extracted item left over that matches an optional expectation is then dropped from scoring, and every optional expectation is dropped too, matched or not. So an optional item is never missing or extra and counts in no precision, recall, dish-resolution or preference-action figure; an extracted item that matches no expectation is still an extra item. Matched optional notes and preferences still go to the spot check. A case is a no-memory case (false-memory rate) only when `expect` is empty, and the expected would-gate is judged on the required items.
- **Dish resolution accuracy**: over expected ratings and notes that have an extracted item of the same type, the share whose dish after code is right.
- **Preference action accuracy**: the same for the action and target of preferences.
- **False-memory rate**: cases with `expect: []` that produced any item.
- **Gate accuracy**: over cases with `only_memory`, the extraction's `only_memory` against the expected one; **false gates**: cases marked `only_memory: false` judged true. **Would-gate accuracy** applies the production rule (`only_memory` and every item a rating, note or preference) to both sides; **false would-gates** are the turns that would skip planning by mistake.
- **Conflicts**: over cases with `expect_conflicts`, the exact-set rate and per-id precision and recall of the conflict call, and its failures (a failed call returns no conflict in production; the evaluation counts it apart).
- **Matching failures** and **extraction failures**: calls that raised.
- **Cost and latency per message**, from `llm_calls`, with token totals and cost per task in `summary.json`.
- Note and preference texts are judged by meaning in a human spot check (`spot_check` in `results.jsonl`); there is no LLM judge in part one.

## Criteria in use

The thresholds agreed with the user after round 1 (2026-12-04), against the baseline: development round 1 and held-out round 1 rescored. They are listed under "Round 1" below.

## Comparison: development set (`cases_dev.yaml`)

| Round | Run | Engine | Prompts | Rating P/R | Note P/R | Preference P/R | Rule P/R | Dish resolution | Preference action | False memory | Gate acc. / false gates | Would-gate acc. / false | Conflicts exact / P / R / failures | Cost per message | Model time p95 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `20261204T043559Z-dev` (3 runs, average) | extraction | `memory_v2+match_v1+conflict_v1` | 0.99 / 1.00 | 0.94 / 0.94 | 1.00 / 1.00 | 1.00 / 1.00 | 0.98 | 1.00 | 0.00 | 1.00 / 0 | 1.00 / 0 | 1.00 / 1.00 / 1.00 / 0 | $0.000098 | 3605 ms |
| 2 | `20261204T125525Z-dev` (3 runs, average) | extraction | `memory_v2+match_v1+conflict_v1` | 0.99 / 1.00 | 0.94 / 0.94 | 1.00 / 1.00 | 1.00 / 1.00 | 0.98 | 1.00 | 0.00 | 1.00 / 0 | 1.00 / 0 | 1.00 / 1.00 / 1.00 / 0 | $0.000100 | 3845 ms |
| **3** | `20261205T045754Z-dev` (3 runs, average; 84 cases) | extraction | `memory_v3+match_v1+conflict_v1` | 1.00 / 1.00 | 0.98 / 0.98 | 1.00 / 1.00 | 1.00 / 1.00 | 0.99 | 1.00 | 0.00 | 1.00 / 0 | 1.00 / 0 | 1.00 / 1.00 / 1.00 / 0 | $0.000121 | 3283 ms |
| 5a | `20261207T114419Z-dev` (3 runs, average; no vector search) | agent | `main_v4` | 0.89 / 0.69 | 0.84 / 0.70 | 1.00 / 0.62 | 0.78 / 0.94 | 0.89 | 1.00 | 0.03 | 0.98 / 1.67 | - | reply names 4.67/5 | $0.000594 | 7234 ms |
| **5b** | `20261207T141508Z-dev` (3 runs, average; `--with-embeddings`) | agent | `main_v4` | 0.90 / 0.63 | 0.88 / 0.73 | 1.00 / 0.60 | 0.76 / 0.94 | 0.89 | 1.00 | 0.06 | 0.97 / 2.33 | - | reply names 5/5 | $0.000625 | 6837 ms |

## Comparison: held-out set (`memory_heldout.yaml`)

| Round | Run | Engine | Prompts | Rating P/R | Note P/R | Preference P/R | Rule P/R | Dish resolution | Preference action | False memory | Gate acc. / false gates | Would-gate acc. / false | Conflicts exact / P / R / failures | Cost per message | Model time p95 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 (as reported) | `20261204T044302Z-memory_heldout` (3 runs, average) | extraction | `memory_v2+match_v1+conflict_v1` | 0.92 / 1.00 | 0.67 / 1.00 | 1.00 / 0.80 | 1.00 / 1.00 | 1.00 | 1.00 | 0.00 | 0.96 / 0 | 0.96 / 0 | 1.00 / 1.00 / 1.00 / 0 | $0.000103 | 4386 ms |
| 1, rescored | same run, `rescored_summary.json` | extraction | `memory_v2+match_v1+conflict_v1` | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 | 1.00 | 0.00 | 1.00 / 0 | 1.00 / 0 | 1.00 / 1.00 / 1.00 / 0 | $0.000103 | 4386 ms |
| **4** | `20261205T055655Z-memory_heldout` (3 runs, average) | extraction | `memory_v3+match_v1+conflict_v1` | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 | 1.00 | 0.00 | 1.00 / 0 | 1.00 / 0 | 1.00 / 1.00 / 1.00 / 0 | $0.000122 | 4301 ms |
| **5** | `20261207T143006Z-memory_heldout` (3 runs, average; `--with-embeddings`) | agent | `main_v4` | 0.82 / 0.72 | 1.00 / 1.00 | 0.72 / 0.67 | 1.00 / 0.89 | 0.85 | 0.72 | 0.00 | 0.78 / 3.33 | - | reply names 2/2 | $0.000969 | 11164 ms |


## Comparison: held-out set 2 (`memory_heldout2.yaml`)

| Round | Run | Engine | Prompts | Rating P/R | Note P/R | Preference P/R | Rule P/R | Dish resolution | Preference action | False memory | Gate acc. / false gates | Would-gate acc. / false | Conflicts exact / P / R / failures | Cost per message | Model time p95 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **4** | `20261205T055947Z-memory_heldout2` (3 runs, average) | extraction | `memory_v3+match_v1+conflict_v1` | 1.00 / 1.00 | 1.00 / 0.90 | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 | 1.00 | 0.00 | 1.00 / 0 | 1.00 / 0 | none in the set | $0.000133 | 3891 ms |
| **5** | `20261207T143702Z-memory_heldout2` (3 runs, average; `--with-embeddings`) | agent | `main_v4` | 0.85 / 0.89 | 1.00 / 0.80 | 1.00 / 0.33 | 1.00 / 1.00 | 0.95 | 1.00 | 0.00 | 0.98 / 0.33 | - | none in the set | $0.000523 | 8586 ms |
## Rounds

Bold rounds in the tables hold the results of record for the current code.

### Round 1: baseline (2026-12-04)

- **Commit:** `d5c29d8` (code as of `e6ba6be`, "feat: memory extraction evaluation"; `d5c29d8` adds the held-out set). Prompts `memory_v2` + `match_v1` + `conflict_v1`, all already frozen. Models: `memory_eval` and `memory_match` on gpt-6-luna with gemini-3.5-flash-lite as fallback, `memory_conflict` on gpt-6-luna alone; no call fell back or failed. Test database, three runs of each set. A two-case smoke run before it (results outside the repository) matched the token estimate.
- **What changed since the previous round:** nothing; first round.
- **Development set (66 cases):** 65 cases passed all three runs. `alias_egg_by_name_en` failed all three (`wrong_dish:note`; run 3 also `extra_item:rating`): the known production bug where the title match finds "egg" inside "Garlic Eggplant" (`docs/phase-1-carryover.md`, "A dish name matches inside a longer word"), not a model miss. Cost $0.0195 for the three runs ($0.000098 per message, with prompt caching).
- **Held-out set (27 cases):** 25 cases passed all three runs; two failed all three, the same way each time:
  - `ho_pref_restated_light_zh`: `missing_item:preference` and `only_memory_wrong`. The model returned no item and `only_memory` false in every run: it read a restated preference that comes with a short-lived reason as a wish for this meal only. The turn would re-plan instead of replying "noted".
  - `ho_pref_conflict_greasy_card_zh`: `extra_item:rating` and `extra_item:note`. The required preference and the conflict call were right in every run, but the model also gave a rating (2) and a note with an empty dish, so code offered a choice over all three card dishes for each; the optional expectations name the one dish, so both count as extra. In the app the user would be asked twice which dish was meant, for a reaction to a plan not yet eaten.
  Cost $0.0083 for the three runs ($0.000103 per message). Everything else held: no false memory, no false gate, every rule and allergy right, every conflict call exact.
- **Rescored (user, 2026-12-04).** After reading the model's output for the two misses, the user widened both expectations; the run was not repeated, only scored again from its stored output (`--rescore`, written to `rescored_summary.json` next to `summary.json`). Both numbers are kept; the first is what the runner reported.
  - `ho_pref_restated_light_zh`: a restatement ("same") and no item are both right, because the reason the user gives can make it a short-lived wish; the preference is now `optional` and the case no longer states `only_memory`.
  - `ho_pref_conflict_greasy_card_zh`: the message names no dish, so the rating and note are right either on the one card dish the reaction fits or offered as a choice that includes it (the new `or_choose` key). The case measures whether the model sees which dish fits; when it does not, asking is right.
  - Rescored: 27/27 cases pass all three runs; every metric 1.00, gate accuracy 1.00.
- **Results of record** for the current code (the baseline, bold): round 1 for the development set, and round 1 rescored for the held-out set (27/27). The held-out row "as reported" (25/27) is kept only as the record of what the runner first said.
- **Left for a later prompt version** (`docs/phase-1-carryover.md`, "Memory prompt: what round 1 showed"): naming the card dish a reaction fits instead of asking (both rescored outcomes are accepted, but naming it is better), and the restatement-with-a-reason reading. Neither is a miss under the user's expectations.
- **Thresholds (agreed with the user, 2026-12-04),** for every later prompt version or change to model-facing code:
  - Must never be wrong, in every run of every set: false memory 0; false gates 0 (a message with a meal request judged memory-only); rule precision and recall 1.00 (rules and allergies change plans and safety).
  - Development set: at least 90% of cases pass all three runs.
  - Held-out set: at least 85% of cases pass all three runs (baseline: 27/27, round 1 rescored).
  - No step back: against the baseline (development round 1, held-out round 1 rescored), every case that passed and fails later is explained.

### Round 2: dish matching by exact title only (2026-12-04)

- **Commit:** `5243fd2` (branch `feat/phase-1-t1-6-memory-fixes`). Prompts unchanged (`memory_v2` + `match_v1` + `conflict_v1`), same models as round 1; no call fell back or failed. Test database, three runs of the development set only (the user agreed to a development rerun for this branch).
- **What changed since round 1:** code only, in dish resolution (`2b4216a`): only an exact title (case folded) is written at once; titles that contain the name (a Latin name by whole word with a trailing s/es plural, a CJK name by containment) go to the matching model, even a single one. The extraction's input and the prompts did not change.
- **Development set (66 cases):** 63 cases passed all three runs (95%, above the 90% threshold); false memory 0, false gates 0, rule precision and recall 1.00. Cost $0.0198 for the three runs ($0.000100 per message).
  - `alias_egg_by_name_en` (0/3 in round 1) now passes 2 of 3: "egg" no longer finds "Garlic Eggplant", and the three egg dishes are offered. Run 3 failed only on `extra_item:rating`, the same extra rating the model gave in round 1's run 3 (a model reading, not code).
  - **Step back, explained:** `alias_egg_listed_zh` (3/3 in round 1, now 1/3) and `alias_eggplant_listed_zh` (3/3, now 2/3) failed `wrong_dish:note`. In each failed run the extraction model gave the dish name ("鸡蛋", "茄子") without the listed dish's recipe id, which it gave in every round 1 run; the extraction's input is unchanged, so this is the model's run-to-run variation. Code then resolved the name against the library: for "茄子" it offered 鱼香茄子 and 肉末茄子 (round 1's code did the same); for "鸡蛋" the only containing title is 蒸鸡蛋羹, which the matcher was unsure of, so the user would be asked with that one dish. Round 1's code would have written the note to 蒸鸡蛋羹 without asking. The listed dish (番茄炒蛋, whose title says "蛋", the dictionary's alias of 鸡蛋) is not among the candidates, because a name with containing titles never goes to the alias-aware retrieval and never looks at the listed dishes (`docs/phase-1-carryover.md`, "A named dish missing its listed id ignores the listed dishes").
- **Results of record** for the current code: round 2 for the development set; the held-out set was not rerun (round 1 rescored stays its baseline).

### Round 3: `memory_v3` on the development set (2026-12-05)

- **Commit:** `459043e` (branch `feat/phase-1-t1-6-memory-v3`). Prompts `memory_v3` (new, now frozen) + `match_v1` + `conflict_v1`; memory schema `b5fc5beb82e4`. Same models as round 2; all 294 calls went to the first model, none fell back or failed. Test database, three runs of the development set. Cost $0.0306 for the three runs ($0.000121 per message; the user agreed to about $0.035).
- **What changed since round 2:**
  - Prompt `memory_v3`: notes carry `complaint` and `action` (`add` / `same` / `replaces`) with a `target` label; relative days by saved date; a listed dish always gets its id unless two listed dishes fit; a restated preference with a short-lived reason is `same`; a card reaction that fits one dish names it; "最近不吃X" stays a rule; the examples were merged and each shows `only_memory`.
  - Context block: starts with today's date in the app's time zone, and lists up to five existing notes under each listed dish, labelled `n1`, `n2`, ...; `saved_on` is the save date in the app's time zone.
  - Dish resolution: a name without an id also scores the listed dishes (dictionary aliases, character overlap); listed hits go to the matcher first, at most five candidates in all.
  - Evaluation: optional case keys `today` and `notes`, note expectations `complaint` and `action` / `target`, and the new failure categories; 18 new development cases (84 in all). Cases without `today` use 2026-12-04.
- **Development set (84 cases):** 82 cases passed all three runs (98%, above the 90% threshold). False memory 0, false gates 0, rule precision and recall 1.00, `complaint_missed` 0 and `note_lost` 0 in every run: every threshold is met. Every `v3_` case passed all three runs except one (below).
  - `v3_yesterday_two_drumsticks_zh` (2/3): in run 1 the model gave the dish name without the recipe id of yesterday's dish, so code offered both drumstick dishes as a choice. The user would be asked, nothing was written wrongly. Runs 2 and 3 picked the dish by its saved date.
  - `alias_egg_by_name_en` (2/3; 0/3 in round 1, 2/3 in round 2): in run 2 the model gave the dish as "The egg" with the article, and dish resolution found no title for it, so the note found no dish and nothing was written (`docs/phase-1-carryover.md`, "A dish name with an English article finds no title"). The other two runs gave "egg" and the three egg dishes were offered.
  - No step back: every case that passed all three runs in round 1 (the baseline) or round 2 passed all three runs here, except `alias_egg_by_name_en`, which never passed all three.
- **Decision:** `memory_v3` met every threshold in its first round, so it ships; no `memory_v4`. Next: both held-out sets, once each (plan Task 6).
- **Results of record** for the current code: round 3 for the development set; the held-out sets have not been run with `memory_v3` yet.

### Round 4: `memory_v3` on both held-out sets (2026-12-05)

- **Commit:** `ead9272` (branch `feat/phase-1-t1-6-memory-v3`; code as round 3, plus the new held-out set). Prompts `memory_v3` + `match_v1` + `conflict_v1`, same models; no call fell back or failed. Test database, three runs of each held-out set, once, with no tuning before or after. Cost $0.0171 for both sets ($0.0099 and $0.0072; the user agreed to about $0.02).
- **What changed since round 3:** nothing in the code or prompts; `memory_heldout2.yaml` (18 cases, the user's sentences) is new.
- **Held-out set (27 cases):** 27 passed all three runs (100%, above the 85% threshold; baseline 27/27, round 1 rescored). Every metric 1.00; no step back. The two round 1 misses that the rescoring accepted either way now take the better reading in every run.
- **Held-out set 2 (18 cases):** 17 passed all three runs (94%, above 85%). False memory 0, false gates 0, rule precision and recall 1.00, `complaint_missed` 0 and `note_lost` 0.
  - `ho2_note_new_point_quail_eggs_zh` (0/3, `missing_item:note`): the dish already had a note, and the message praised the dish with a new ingredient in it. In every run the model gave only a good rating on the right dish and no note, so the ingredient idea was not kept. Nothing was written wrongly and no existing note was touched; the reading is "a judgement of the dish" rather than "advice for next time" (`docs/phase-1-carryover.md`, "Praise that carries a cooking idea gives only a rating").
- **Decision:** `memory_v3` meets every threshold on the development set (round 3) and both held-out sets; it ships.
- **Results of record** for the current code: round 3 for the development set, round 4 for both held-out sets.
- **Code change after round 4 (final review, 2026-12-05), not rerun:** when a name without an id has listed hits and library titles, up to two of the five matcher candidates are now kept for the library titles (`LIBRARY_RESERVED`, `memory/apply.py`), so weak listed hits (a shared character such as 肉) can no longer crowd out the titles that contain the name. It changes the candidates only when listed hits and library titles together exceed five; rounds 3 and 4 were not rerun for it.

### Round 5: the main agent engine with `main_v4` (2026-12-07)

The first rounds on the agent engine (`--engine agent`, main agent plan 2b, `docs/superpowers/plans/2026-12-07-phase-1-main-agent-memory.md`). Each case is one main-agent turn with the memory tools (`save_rating`, `save_note`, `save_rule`, `offer_allergy`, `save_preference`, `ask_which_dish`) running for real and the plan-writing tools stubbed; there is no extraction, matching or conflict call, so those columns' failure counts are 0 by construction. Rounds 1-4 measured the workflow's extraction and stay its results of record; the agent rows are a different engine on the same cases, compared only with each other.

- **Commits:** `5b27b03` (5a) and `57c5861` (5b and both held-out sets). Prompt `main_v4` (sha256 `0d26ccb2…`, frozen after 5a), agent tools version `ac5b60a16582`, model `deepseek-flash` for `chat_agent_eval` (fallback `gpt-6-luna`, not used); embeddings `gemini-embedding-001`. Test database, three runs of each set. Cost: 5a $0.150, 5b $0.158, held-out $0.079, held-out 2 $0.028 (about $0.41 in all; the user agreed to about $0.45-0.95, at most about $5).
- **What changed between 5a and 5b:** the runner only. 5a seeded the library without embeddings, so `search_recipes` could match by text only; `--with-embeddings` (agent engine only) embeds the library recipes per case, as the planning evaluation does. 5b had 29 embedding calls and no failure.
- **Development set (84 cases):** 5a 48 passed all three runs (57%), 5b 45 (54%); the threshold is 90%. Vector search did not move the results: the misses are the agent's readings, not the search. Every "must never be wrong" figure missed in some run:
  - False memory (5a 0.03, 5b 0.06): `none_friend_rule_zh` (a friend's rule saved as the user's) and, in 5b, `earlier_rule_then_thanks_zh`.
  - Rule precision (0.78 / 0.76): taste words saved as rules (`pref_taste_word_not_rule_zh`, `pref_dislike_taste_zh`, all runs; the workflow reads them as preferences), and `rule_diet_word_en` with the wrong food.
  - False gates (1.67 / 2.33): mostly a preference that conflicts with a card dish, where the agent swapped the dish with `change_plan` instead of naming it and asking (`pref_add_spicy_conflict_zh`, `pref_same_restated_conflict_zh`, `pref_conflict_en`); also `v3_restated_with_reason_zh` (made a plan) and, in 5a, `rule_diet_word_en`.
  - Other repeated misses: preferences not written (`pref_add_en`, `pref_same_en`, `v3_restated_with_reason_and_meal_en`, 0/3); asking which dish when one fits (`rating_this_dish_one_card_zh`, `v3_card_reaction_one_dish_zh` / `_en`, 0/3); the wrong one of two similar recent dishes by saved date (`v3_yesterday_two_drumsticks_zh`, `v3_last_week_two_eggplants_zh`, 0/3); listed dishes by an alias or ingredient (`alias_*`, `v3_listed_by_ingredient_zh`); ratings for every card dish (`multi_both_dishes_card_zh`); fuzzy names (`fuzzy_two_titles_zh`, `fuzzy_no_match_zh`).
  - `complaint_missed` 0 and `note_lost` 0 in every run.
- **Held-out set (27 cases):** 17 passed all three runs (63%; threshold 85%). False memory 0, rule precision 1.00, notes 1.00 / 1.00. Misses:
  - False gates (3.33): `ho_pref_conflict_spicy_card_zh` and `ho_pref_conflict_greasy_card_zh` (0/3) swapped or changed dishes for a preference instead of asking; `ho_rule_dislike_fish_zh` (0/3) and `ho_rule_dislike_glutinous_rice_zh` run 1 called `change_plan` after the rule. The latter is the designed refill (a new rule removes the unlocked dishes it breaks and the agent refills; design decision on rule conflicts), but the grader counts any plan-writing call on an `only_memory: true` case; the cases' expectation comes from the workflow.
  - Rule recall 0.89: `ho_rule_dislike_glutinous_rice_zh` run 2 wrote no rule.
  - `ho_pref_replaces_strong_taste_zh` (0/3, wrong preference action); `ho_unknown_near_names_zh` (0/3, a rating written to a near title instead of asking).
- **Held-out set 2 (18 cases):** 13 passed all three runs (72%). False memory 0, rule precision and recall 1.00. `ho2_complaint_fried_effort_zh` (0/3) gave no note; one false gate in run 2.
- **Decision (user, 2026-12-07):** the rounds are recorded as they are, with no tuning on this branch; `main_v4` does not meet the memory thresholds on the agent engine, and its misses go to plan 4 (`main_v5`) in `docs/phase-1-carryover.md` ("Deferred from the main agent memory plan"), with the grader's refill question.
- The workflow keeps rounds 3 and 4 as its results of record; `CHAT_ENGINE` defaults to `workflow`, unchanged by this plan.
- **Results of record** for the agent engine: 5b for the development set and round 5 for both held-out sets.

### Round 6: the memory-in-planning branch, with a control on `main` (2026-12-24)

- **Why:** the main agent memory-in-planning plan changed the `search_recipes` description (hits carry rating and notes) and the `make_plan` description (the brief says how the meal uses memory); `main_v4` is unchanged. The design asks that the development set on the agent engine is not worse than 5b.
- **Runs** (`backend/eval_data/memory/runs/`, `cases_dev.yaml`, `--engine agent --with-embeddings --runs 3`): `20261224T125732Z-dev` on the branch (code `3ab313e`); `20261224T133259Z-dev` on `main` (`4a752fc`, the code before the plan), from a separate worktree, because the branch was below 5b in places and the cause had to be told apart.
- **Results** (average of three runs; 5b in brackets): branch rating P/R 0.88 / 0.78 (0.90 / 0.63), note 0.90 / 0.76 (0.88 / 0.73), preference 0.97 / 0.69 (1.00 / 0.60), rule 0.92 / 0.97 (0.76 / 0.94), dish resolution 0.90 (0.89), false memory 0.03 (0.06), gate accuracy 0.94 with 4.00 false gates (0.97 / 2.33), cost per message $0.000717. Control on `main`: rating 0.86 / 0.83, note 0.81 / 0.75, preference 1.00 / 0.71, rule 0.89 / 0.94, dish resolution 0.86, false memory 0.03, gate accuracy 0.96 with 2.67 false gates, $0.000736.
- **Cases passed in all three runs:** 5b 45 of 84, control 54, branch 52.
- **Reading:** the branch is level with the same code without this plan, and above 5b on most figures. The false gates are again a preference that conflicts with a card dish, swapped with `change_plan` instead of asked about (`pref_same_restated_conflict_zh`, `pref_add_spicy_conflict_zh`, `pref_conflict_en`), as in round 5. "我还是爱吃清淡些的" (`pref_same_restated_no_conflict_zh`) wrote no preference in any run on both the branch and `main`, so it is not this plan's; it passed in 5b.
- **Cost:** about $0.18 per three-run set; $0.37 for both.
- **Decision (user, 2026-12-24):** not worse than 5b; nothing changed. Results of record stay 5b for `main_v4` as before; this round is the check the design asked for.

### Round 7: `main_v5`, the main agent tools decoupling branch (2027-01-01)

- **Why:** the branch (`docs/superpowers/specs/2026-12-31-phase-1-main-agent-tools-decoupling-design.md`) changed the main agent's tools and wrote `main_v5`, whose memory section is `main_v4`'s except four lines. Its bar: not below round 5 (development 45/84 passing all three runs, held-out 17/27, held-out 2 13/18).
- **Runs** (`backend/eval_data/memory/runs/`, `--engine agent --with-embeddings --runs 3`, code `0ce8638` for the first and `8a3c273` (only run records added) for the other two; prompt `main_v5` (sha256 `ffe80e92…`, frozen after this round), tools version `0aa4e3431475`, model `deepseek-flash`): three rounds of each set, `20270101T045837Z` / `054407Z` / `060202Z-dev`, `20270101T051001Z` / `055422Z` / `061326Z-memory_heldout`, `20270101T051450Z` / `055912Z` / `061822Z-memory_heldout2`.
- **Stubbed tools:** `stubbed_tools` now lists `apply_button`, `change_conditions`, `change_counts`, `change_diners`, `change_plan`, `make_plan`, `save_plan`; `confirm_conflicts` is gone (merged into `change_plan`'s `confirm`), so the list differs from round 5's by that name only.
- **Cases passed in all three runs** (per round): development 56, 57, 51 of 84 (round 5: 45); held-out 18, 19, 19 of 27 (17); held-out 2 14, 15, 15 of 18 (13). Every round is above round 5 on every set.
- **Must-never-be-wrong figures:** false memory 0.03 / 0.03 / 0.06 on the development set (round 5b 0.06) and 0 on both held-out sets; `complaint_missed` and `note_lost` 0 everywhere; rule precision 0.84–0.85, recall 0.94–0.97 (development), 1.00 / 1.00 (both held-out sets). False gates 3.7–5 on the development set and about 5 on the held-out set (round 5: 2.33 and 3.33), where the gate asks: still a preference that conflicts with a card dish changed instead of asked about.
- **Cost:** $0.30, $0.27, $0.28 per round of the three sets.
- **Decision (user, 2027-01-01):** the bar is met. The false gates stay with the other agent misses for the next branch (`main_v6`).

### Round 8: `main_v7`, the main_v6 branch (2027-01-02)

- **Why:** the main_v6 plan, Task 9 (`docs/superpowers/specs/2027-01-01-phase-1-main-v6-design.md`): `main_v7`, written from the rule list `docs/main-prompt-rules.md`, changes the memory section's wording and moves the memory lines' states to the tool descriptions. Bar: cases passed in all three runs at least round 7's mean per set (development 54.67, held-out 18.67, held-out 2 14.67), and false gates below round 7's (development 4.22, held-out 4.89, held-out 2 0.33, means of its three rounds).
- **Runs** (`backend/eval_data/memory/runs/`, `--engine agent --with-embeddings --runs 3`; code `535afa8` for the first round and the second development run, `12799b3` (only run records, docs and the `main_v7` hash pin added) for the rest; prompt `main_v7` (sha256 `5210d26b…`), tools version `8f78fa917336`, model `deepseek-flash`): `20270102T015624Z` / `021906Z` / `024943Z-dev`, `20270102T020932Z` / `024102Z` / `030323Z-memory_heldout`, `20270102T021511Z` / `024657Z` / `030920Z-memory_heldout2`. The second round's held-out runs were refused once on an uncommitted tree and run again after the commit.
- **Cases passed in all three runs** (per round): development 54, 53, 56 of 84 (mean 54.33; round 7: 56, 57, 51); held-out 19, 18, 17 of 27 (18.0; round 7: 18, 19, 19); held-out 2 13, 13, 14 of 18 (13.33; round 7: 14, 15, 15). Every set's mean is below round 7's, by 0.33, 0.67 and 1.33 cases; the development set's rounds span 53-56, round 7's 51-57.
- **False gates:** development 2.67, 3.67, 4.00 (mean 3.44, below round 7's 4.22); held-out 5.00, 4.33, 5.00 (4.78, below 4.89); held-out 2 0.33, 1.00, 0.67 (0.67, above 0.33: `ho2_complaint_fried_effort_zh`, 6 of 9 runs against 3). The held-out false gates are the same cases as round 7: a preference that conflicts with a card dish (`ho_pref_conflict_greasy_card_zh`, `ho_pref_conflict_spicy_card_zh`) and a lasting rule (`ho_rule_dislike_fish_zh`, `ho_rule_shellfish_allergy_zh`, `ho_rule_dislike_glutinous_rice_zh`) still change the plan. On the development set `v3_restated_with_reason_zh` now gates falsely in every run, while `pref_same_restated_conflict_zh` and `pref_conflict_en` mostly stopped.
- **Must-never-be-wrong figures:** false memory 0.09 / 0.06 / 0.00 on the development set (round 7: 0.03 / 0.03 / 0.06) and 0 on both held-out sets; `complaint_missed` and `note_lost` 0 everywhere; rule precision 0.79-0.97, recall 0.94-1.00 (development), 1.00 / 1.00 (both held-out sets).
- **Cost:** $0.31, $0.31, $0.30 per round of the three sets.
- **Decision (user, 2027-01-02):** the round passes with the chat-agent round 17 (`docs/chat-agent-evaluation-history.md`); the small shortfalls are accepted and the false gates stay open in `docs/phase-1-carryover.md`.
- **Rescored (2027-01-02, user):** `ho_rule_dislike_fish_zh`, `ho_rule_dislike_glutinous_rice_zh` and `ho_rule_shellfish_allergy_zh` no longer state `only_memory`: an allergy changes this meal (code removes the dishes it breaks and the agent refills), and after a dislike, which code does not act on (a warning only), the agent decides whether to offer a swap or make it (`main_v8`), so a plan tool call after either is no false gate. Round 7's and round 8's held-out runs were rescored with `--rescore` (`rescored_summary.json` in each folder, no model calls): cases passed in all three runs 21, 22, 22 (round 7, mean 21.67) and 22, 21, 20 (round 8, mean 21.0) of 27; false gates 2.00 in every round 7 run and 2.00, 1.67, 2.33 in round 8 (both means 2.0, of 12 gate cases), now only the two preference cases against a card dish (`ho_pref_conflict_greasy_card_zh`, `ho_pref_conflict_spicy_card_zh`). A swap after a restriction is judged in the planning held-out set (`mh_no_fish_lately_swaps_the_fish`), where the plan tools run; in the memory runs they are stubbed, which is also why the glutinous-rice case, whose only dish has no other dessert to replace it, often ran into the call limit.

### Round 9: `main_v8`, one round (2027-01-02)

- **Why:** the regression check of `main_v8` (chat-agent round 18), whose only change is that a `dislike` removes nothing in code and the agent decides whether to offer or make the swap.
- **Runs** (`--engine agent --with-embeddings --runs 3`, code `aae3550`, prompt `main_v8`, tools version `051615597ee9`): `20270102T071443Z-dev`, `20270102T072826Z-memory_heldout`, `20270102T073418Z-memory_heldout2`, scored with the held-out cases as rescored in round 8.
- **Cases passed in all three runs:** development 54 of 84 (round 8: 54, 53, 56), held-out 21 of 27 (rescored round 8: 22, 21, 20), held-out 2 13 of 18 (13, 13, 14). False gates 4.33 / 2.33 / 0.33 (round 8: 2.67-4.00 / 1.67-2.33 / 0.33-1.00). False memory 0.06 / 0 / 0; `complaint_missed` and `note_lost` 0; rule precision 0.83, recall 1.00 on the development set.
- **The two dislike cases:** `ho_rule_dislike_fish_zh` swapped the fish in all three runs (one reply said a dislike removes nothing by itself); `ho_rule_dislike_glutinous_rice_zh` kept the dish and asked twice, and once said it had swapped it for 杨枝甘露, a dish the library does not have: the stubbed plan tools return only `done`, so the agent had no result to name (`docs/phase-1-carryover.md`, the item on limit-ended memory turns).
- **Cost:** $0.29.
- **Decision (user, 2027-01-02):** within round 8's range; with chat-agent round 18, the check passes.

### Round 10: the memory held-out set 3, side by side (2027-01-02)

- **Why:** the main_v6 plan, Task 10: `memory_heldout3.yaml` (5 cases), the memory parts of the planning held-out set's requests (chat-agent round 19), on `main_v5`, `main_v8` and the extraction engine.
- **Runs** (`--runs 3`, code `b535d77`; agent `--with-embeddings`, tools version `051615597ee9`, model `deepseek-flash`; extraction `memory_v3`, `match_v1`, `conflict_v1`): `20270102T081641Z` (`main_v5`), `081809Z` (`main_v8`), `081953Z` (extraction), each `-memory_heldout3`.
- **Cases passed in all three runs:** `main_v5` 4 of 5 (runs 4 / 4 / 4), `main_v8` 3 of 5 (5 / 4 / 3), extraction 4 of 5 (5 / 5 / 4).
- **Misses:** `mh3_greasy_taste_zh` gates falsely on the agent, the plan changed after a taste (`main_v5` 3 of 3 runs, `main_v8` 2 of 3); extraction got its conflict ids wrong once. `mh3_dislike_beef_and_a_low_rating_zh` on `main_v8` run 3 saved the rating but no rule: the reply planned "without beef" for this meal only. False memory 0, `complaint_missed` and `note_lost` 0 on every engine.
- **Cost:** $0.02 per agent prompt, under $0.01 for extraction.
- **Decision (user, 2027-01-02):** passes with chat-agent round 19; each run's mean is 4.0 on both prompts, and the beef miss is one run of five cases. The taste case goes to `docs/phase-1-carryover.md` with the expectations check.
