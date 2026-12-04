# Memory Evaluation History

A running record of the paid memory extraction evaluations (T1.6 spec 7.1): for each round, what changed since the round before, which runs it made, and how the results compare across rounds. Add a round after every evaluation.

The evaluation runs each case's message through the production path: the extraction (`extract_memory`, task `memory_eval`), dish resolution (`resolve_dish` with the matching model, task `memory_match`, over the case's library and the seeded dictionary's aliases), the production gate rule (`only_memory` and `gated_decisions`), and, for cases with `expect_conflicts`, the plan conflict call (`find_plan_conflicts`, task `memory_conflict`). The case format and the matching rules are in the module docstring of `backend/minemydinner/evaluation/memory.py`.

Run it from `backend/`, with `DATABASE_URL` set to the empty test database and a clean, committed tree (the script refuses otherwise):

```
python -m minemydinner.evaluation.memory --cases eval_data/memory/cases_dev.yaml --runs 3
```

Each run writes `backend/eval_data/memory/runs/<UTC stamp>-<set name>/` with `summary.json` (conditions, each run's metrics, and their average; `complete` and `stop_reason` when the run stopped early: the monthly cap, an interruption or an error, with only the finished cases scored; `cases`, per case id and run, whether it passed, its failure categories, calls, cost and latency) and `results.jsonl` (one line per case per run, with the messages, the model's output and the note and preference texts for the human spot check). As for the planning evaluation, `summary.json` is committed with the round that records it, and `results.jsonl` is git-ignored: it holds message and model-written text, which `summary.json` never does (case ids only). `summary.json`'s conditions name the prompt versions and the sha256 of each prompt file (`prompt_files`); the prompts are not copied. The runner's clean-tree check ignores the run folders.

A case **passes** a run when it has no failure category: every required expected item matched (optional items are neither required nor extra; see Metrics), no extracted item beyond them, `only_memory` as expected (when the case has the key), and the conflict call answered, with exactly the expected dishes (when the case has `expect_conflicts`). The categories: `extraction_failed`; `false_memory` (a case with `expect: []` produced items); `missing_item:<type>` and `extra_item:<type>`; for an expected and an extracted item of the same type that do not match, `wrong_dish:<rating|note>`, `score_out_of_range`, `wrong_preference_action`, `wrong_preference_target`, `wrong_rule_food`, `wrong_rule_kind`; `false_gate` (`only_memory: false` judged true) and `only_memory_wrong` (true judged false); `conflict_call_failed` and `conflict_ids_wrong`; `stopped` (the monthly cap stopped the run at this case).

## Case sets

Every case file under `backend/eval_data/memory/`, with its role. Each file states its role in a top-level `role:` key (`development`, `regression` or `held-out`). **Development**: written by Claude, may be used for tuning. **Regression**: run every round to catch a step backwards; its results have been read. **Held-out**: the user writes the sentences and their scenarios, Claude in the main session sets them up as cases (context, library, expectations), as for the planning held-out sets; never used for tuning, never opened by a subagent, and its sentences never go into prompts, docs, tests or development cases (docs name cases by id only). Held-out files are committed. A set's role changes only by a plan's decision, recorded in the last column.

| File | Cases | Author | What it tests | Role | Role history |
|---|---|---|---|---|---|
| `cases_dev.yaml` | 66 | Claude | T1.6 part one: messages with no memory (requests, thanks, questions, meal-only wishes, other people), ratings, notes, mixed messages, ambiguous and unknown dishes, fuzzy names (the matching model), restated and contradicting preferences, taste words ("不爱吃酸的" is a preference), rules (不吃 a food, 不爱吃 / 不喜欢 / "I don't like" a food as a dislike, allergy, a diet word in Chinese and English), egg and eggplant (by recipe id from the recent list, and by name in the library with `not_offered`), earlier turns, the memory-only gate, plan conflicts, several dishes in one message (two named, one good and one bad; "both dishes" on a card with no names; three with an ordinal; one in the library and one not; English; rated with a new-meal request); Chinese and English. No message repeats an example of the memory, match or conflict prompts | Development | Written for T1.6 Task 7 (2026-12-04); paraphrased away from the prompt examples and extended in Task 7 fix round 1; six multi-dish cases added (user, 2026-12-04; the 40-60 size raised to at most 66 for them) |
| `memory_heldout.yaml` | 27 | User (sentences), Claude (set-up) | T1.6 part one: messages after a plan with no memory (greeting, thanks, adding a dish, a swap, a friend's rule, this meal only, "more spicy"), notes and ratings (named, by a food word, by "这个", every card dish, recent dishes, two recent dishes of one kind, a name near two library titles but neither), a rating with a swap request, preference add / same / replaces, two preference conflicts with the card, rules (dislike of a food, an allergy); Chinese and English. Expectations confirmed by the user; some ratings and notes are `optional` | Held-out | Written for T1.6 Task 7 (2026-12-04) |

## How to add a round

1. Run the evaluation on a clean, committed tree, so each run belongs to one commit.
2. Add a row to the comparison table below for every run made, in run order.
3. Add a section under "Rounds": the commit, what changed since the previous round (code, prompts, data), the run ids, what came out, and any decision taken because of it.
4. If a change is later reverted, keep its round and say so; mark which round holds the results of record.

Rules for reading the tables:

- Compare aggregates only within one case set.
- The prompt versions alone do not identify a change: code that writes model-facing text (the context block in `memory/extraction.py`) or resolves dishes changes results too. The commit does.
- A prompt version any record used is never edited; a change is a new version of that prompt only (`memory_v3`, `match_v2`, `conflict_v2`, ...), tuned on the development set only. Records are rows in the real or check database (`memory_writes.prompt_version`, and `llm_calls` rows of the tasks `memory`, `memory_match` and `memory_conflict`) and saved evaluation runs (`summary.json`). A version no record has used may still be edited. Frozen so far: `memory_v1`, `memory_v2`, `match_v1`, `conflict_v1`, each pinned by its sha256 in the backend tests, so an edit fails the suite. The same rule covers the planning prompts (`docs/prompt-versions.md`).

## Metrics

- **Item precision and recall per type** (rating, note, preference, rule). An item matches on its type and: the dish after code (the recipe; for `choose`, every expected id among the offered choices and none of the optional `not_offered` ids; or not found) and the score in range for a rating; the dish for a note; the action and target after code for a preference; the food and kind for a rule.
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

None yet: thresholds are set with the user after the first baseline round.

## Comparison: development set (`cases_dev.yaml`)

| Round | Run | Prompts | Rating P/R | Note P/R | Preference P/R | Rule P/R | Dish resolution | Preference action | False memory | Gate acc. / false gates | Would-gate acc. / false | Conflicts exact / P / R / failures | Cost per message | Model time p95 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|

## Comparison: held-out set (`memory_heldout.yaml`)

| Round | Run | Prompts | Rating P/R | Note P/R | Preference P/R | Rule P/R | Dish resolution | Preference action | False memory | Gate acc. / false gates | Would-gate acc. / false | Conflicts exact / P / R / failures | Cost per message | Model time p95 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|

## Rounds

Bold rounds in the tables hold the results of record for the current code.
