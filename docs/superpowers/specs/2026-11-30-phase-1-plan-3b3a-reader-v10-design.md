# Phase 1 Plan 3b-3a: The Next Reader Version

Date: 2026-11-30. Branch: `feat/phase-1-plan-3b3-model-reads-code-checks`. First of two plans for plan 3b-3 ("the model understands, code checks"); plan 3b-3b does the parse.

## 1. Intent

The reader (`follow_up_v7`) reads a follow-up message on a plan. Two things are wrong today:

- Some words are read in ways the user does not mean, and the user-approved rule table that was meant to fix that (`follow_up_v8`, `follow_up_v9`) scored worse on the held-out sets. The regression analysis (`docs/private/reader-v7-v9-regressions.zh.md`, private) found that most of the loss came from three conflicts between the table's wording and what the user means; the user settled all three on 2026-11-30 (Section 5.1).
- In two places code decides what the user's words mean (the side of an added dish; which ingredients a group word such as "肉" covers on a change). The principle is that a model states the meaning and code only checks it.

Two features join the reader: saving the plan by typed words ("就这个了", deferred from plan 3c), and reading a dish type said as a name ("换一个素菜") as a type.

The user also wants the reader prompt shorter, so a rewritten, shorter version is built and evaluated beside the edited one.

## 2. Goals, non-goals, anti-goals

**Goals**

- Fix the evaluation runner's plan-flag check (Section 5.2) and rescore the baseline before any new reader is judged.
- `follow_up_v10`: `follow_up_v7` plus the settled rules, under 8,000 characters.
- `follow_up_v11`: the same rules and the same schema, written from scratch, under 6,000 characters (shorter than `follow_up_v7`'s 6,398 while holding the new rules).
- The reader states the side of an untyped added dish and the category a group word covers on a change; code stops deciding them.
- Typed saving through the plan 3c save function.
- Evaluate both versions against the standard in Section 3 and ship one, or keep `follow_up_v7`.

**Non-goals**

- The parse (`parse_v8`) and the new-plan side of group words, "at least" counts and the unnamed-guest rule: plan 3b-3b.
- The picker (`pick_v6`): unchanged. Picker variance (`swap_for_a_daikon_dish`, `looks_not_great`) is not this plan's.
- The first-turn route, the planner, the diner card.

**Anti-goals**

- A held-out sentence in a prompt, a test, a doc or a development scenario.
- Editing any used prompt version (`follow_up_v4` to `follow_up_v9` stay byte for byte).
- Code reading the user's words to decide meaning (keyword lists, regexes on the message). Code may only check what the reader states against facts.
- Saving a plan the user did not see, or saving by praise alone.

## 3. Constraints and the standard

- Models understand; code checks and falls back; every fact code states is true. Ambiguous messages are acted on with their most likely meaning and the reply says how they were read.
- No compatibility branches for threads saved by earlier versions. If the reading's stored shape changes so that saved threads cannot be read, back up the real database to `docs/private/backups/` and clear those threads before merging, after the user confirms the delete.
- Paid runs: cost estimate first, the user's approval, the test database only. A round is appended to `docs/planning-evaluation-history.md` after every evaluation.
- Changing a regression-set expectation needs the user's approval first.
- **The standard for a new reader version (user, 2026-11-29):** three runs of each revise regression set (heldout, heldout2, heldout3); the average total over the three sets at least the baseline's; no set's average more than 1 below the baseline's; must-never-be-wrong 0 in every run; the development sets (`scenarios_revise.yaml`, `scenarios_diner_changes.yaml`) at least 90%. The baseline is `follow_up_v7` rescored under the corrected runner and expectations (Section 5.2); before rescoring it was 48.0/52 (heldout 15.0, heldout3 13.7, heldout2 19.3).
- **How it is counted (Claude's call after the builder check):** the development threshold is over both development sets together (`follow_up_v7`: 57/60 in round 15), with the new development scenarios included. The regression gate counts every scenario each set scores after the rescoring (the 52 round 13 scored plus the two scored since), the same scenarios for the baseline and the candidates.
- Also run `scenarios_diner_heldout.yaml` once per version and report it (its 80% threshold from plan 3b-2 (two) is reported, not a gate here, since its misses are mostly the parse).
- Reader budget: `follow_up_v10` under 8,000 characters (user, 2026-11-29); `follow_up_v11` under 6,000 (user, 2026-11-30).

## 4. Approaches

| | A. Edit `follow_up_v7` (chosen as the main line) | B. Fix `follow_up_v9` | C. Rewrite from scratch (built as a comparison) |
|---|---|---|---|
| Start | The shipped, best-measured reader | The rule-table version, lowest held-out scores | Nothing; the settled rules only |
| Risk | Low: each change maps to one decision | Inherits v9's unexplained losses | Every reading must be re-proven |
| Length | Grows (<= 8,000) | Already 7,953 | Shorter (<= 6,000) |

**Chosen (user, 2026-11-30):** A as `follow_up_v10`, and C as `follow_up_v11` to see whether a shorter prompt holds up. B is dropped.

**Choosing between them (Claude's proposal):** both meet the standard → ship `follow_up_v11` (shorter) unless `follow_up_v10`'s average total is higher by at least 1.0; only one meets it → ship that one; neither → keep `follow_up_v7` and record why.

## 5. Design

### 5.1 The rule table, as settled

For a follow-up on a plan with dishes. The distinction is in the words, never in how many plan dishes happen to match.

| The words | Reading | What code then does |
|---|---|---|
| Point at a dish of the plan and say it is not wanted ("X 的不要", "X 那道撤了", "把 X 去掉") | `remove` with `mode: drop`; no replacement unless the words ask for one | The dish leaves; the plan shrinks |
| Point at a dish and ask for another ("X 换一个", "X 换成 Y") | `remove` with `mode: replace` (and the named dish or type) | A slot the picker fills |
| Leave a food out of this meal, for no one in particular ("不想吃 X", "今天不要 X", "不吃 X"), even when only one dish uses X | `meal_avoid` only; `remove` empty for those dishes | Every dish using X is replaced; counts stay |
| A person's lasting rule ("我不吃 X", "小王过敏 Y") | `people` | Diner card |
| Name something no plan dish has (a dish or a food) | Any of: a wish with no target (plan unchanged, the reply says nothing matched); ask which dish; when it is clearly a slip for a plan dish, act on that dish and say so in `reading` with `ambiguous: true` (user, 2026-11-30, Section 2.1 of the analysis) | Unchanged / which-dish question / that dish only; never an unrelated dish |
| A complaint that a dish comes too often ("总吃 X", "又是 X", "X 吃腻了") | `remove` with `mode: replace` and `for_wish: true`, and the complaint in the user's words as `wish` (user, 2026-11-30, after round 17) | A replace slot under the wish, so the picker reads "something different", not the dish's name |
| "再 / 加 / 多 / 另外 来一个 X" | `add` | An added slot |
| "来一个 X / 要一个 X" with none of those words | A wish with targets: one dish of the plan becomes X; counts unchanged (user, 2026-11-30, Section 2.3) | A replace slot under the wish |
| A dish type said as a name ("换一个素菜", "汤不要了") | The type, never a dish name: `mode: replace` with `dish_type`, or a drop of the plan's dishes of that type | No "not in the library" for a type word |
| A food group in an add ("加个海鲜") | The words kept as the add's name or the wish with `for_wish` | As today |
| Clearly accepting the plan to cook ("就这个了", "就按这个做", "好，就这样吧") | `accept` (Section 5.4) | Save |
| Praise only ("看着不错") | `other` | Fixed reply, plan unchanged |

Avoidance stays avoidance: a `meal_avoid` reading adds no drops or adds of its own (the `no_meat_today_english` loss in `follow_up_v8`).

### 5.2 Runner fix and rescoring (first task)

- **The defect:** `expectation_failures` (`evaluation/planning.py`) always checks the top-level `expect_plan` (default true) against the shown card's `passed`. An `expect_any_of` entry that accepts an unchanged plan or a question can therefore never pass, because such a turn's card does not pass (seen in `too_many_tomatoes_but_the_plan_has_potatoes`, `no_cucumber_dish_asks`, `eaten_too_often_ambiguous`).
- **The fix:** when a scenario has `expect_any_of`, the plan flag is judged only by the entries (an entry that states `expect_plan` checks it; one that does not, does not), and the top-level default is not applied. Tests pin both cases.
- **Expectations changed with the user's approval (2026-11-30):** `too_many_tomatoes_but_the_plan_has_potatoes` (heldout) and `no_cucumber_dish_asks` (heldout3) now accept an unchanged plan or a question (and, for the first, one potato dish changed as a slip). Committed together with this design.
- **Rescoring:** rescore `follow_up_v7`'s round-15 runs (and, for the record, v8, v9 and round 16) under the fixed runner and the new expectations from the stored `results.jsonl` when the stored facts are enough; otherwise rerun `follow_up_v7` three times on the three sets (about $0.07, approval first). The rescored v7 averages become the baseline of Section 3, recorded as a round in the history.
- **Investigate `eaten_too_often_ambiguous`:** the reader read `remove [mode replace]` every time, but the plan stayed whenever `for_wish` was false. Find which check drops it (frame, lock quote, or picker), and decide with the user whether it is a code defect (fix it) or a reading the reader should give differently (rule-table line).

### 5.3 What the reader states instead of code

- **The side of an added dish when a total rises with no split (Claude's call after the builder check).** A reader `add` with no type is already an untyped slot the picker fills. Code decides a side only in `_meet_counts` / `_side_changes` (`agent/frame.py`): a stated new total with no stated split ("来四个菜" on a 3-dish plan, or a button turn that raises the total) sends each extra dish to the side with fewer dishes. Now those extra dishes become untyped slots the picker fills, as a people turn's moved counts already are; no new reader field. A stated split is still checked as today. Drops are unchanged (a drop either side may take is already the picker's choice).
- **The category of a group word on a change.** Today `meal_rules` maps a word through `MEAL_GROUP_WORDS`. Now, for each `meal_avoid` word, the reader states either a dictionary category (`CATEGORIES`: `meat`, `seafood`, ...) when the word means a whole kind of food, or nothing when it means one food. Code checks the category against the fixed list (a value outside it is ignored and the word is matched as a single food, as today's fallback) and builds the rules from the dictionary. `MEAL_GROUP_WORDS` stays only for the new-plan path until plan 3b-3b. How the category travels with the word in the state (a parallel field or an object) is the builder's call, under the compatibility rule in Section 3. **Across turns (Claude's call):** a word's category stays with the word until the word is withdrawn from `meal_avoid`; a later reading replaces it only by stating a category, so a reading that states none never narrows "肉" to a single food. A word that first came from the parse keeps the category `MEAL_GROUP_WORDS` gave it.

### 5.4 Typed saving

- A new reading kind `accept`: the message clearly accepts the current plan to cook. Code then saves the newest card through the plan 3c save function, with the same rechecks: a red or new conflict blocks it, and the reply says why (the card shows the conflict, as after the button). On success the reply is fixed text ("已保存，购物清单在方案卡下面" / "Saved; the shopping list is under the plan card") and the list appears as after the button.
- **Accept plus a change in one message** ("就这个了，不过把汤去掉"): the reader reads `change` with a flag that the message also accepts; the change runs as usual and is not saved; the reply adds a fixed sentence ("改好了，确认没问题再点“就这个了”" / "Changed; press “Use this plan” when it looks right") (user, 2026-11-30).
- **Praise only:** `other`.
- **Locking:** a typed save runs inside the run, which already holds the thread lock (plan 3c). The save path must not take the thread lock again (it is not reentrant): factor the save into a function the endpoint calls under the lock and the graph node calls inside the run. The card version check does not apply to a typed save (the message is about the newest card by definition).
- **Consistency (Claude's call after the builder check):** the node writes and commits the database rows, then returns the state update (`saved_plan_id`, `saved_plans`); the checkpoint is written after the node. If that checkpoint write fails, the plan is saved but the thread does not know it, so a later save of the same meal could add a second row. This is accepted as rare (recorded in the carryover); the button path keeps its stricter ordering.
- **A conflict found by the recheck:** as with the button, the newest card is rewritten in place with the dish marked, and the typed-save reply says that saving waits for the conflict to be kept or removed.
- **The frontend** must learn that the thread's saved state changed after a run that saved (today it refreshes saved state after a run that produced a plan); the list appears under the saved card without a reload.
- `accept` on a thread whose newest card has no dishes: the fixed "nothing to save" reply, nothing saved.

### 5.5 The neutral re-ask

When a reading would change nothing (`reading_changes_nothing`), the reader is asked again once (as today), with a neutral problem text that does not steer toward a removal or an add (the `follow_up_v9` idea, not shipped). Wording left to the builder within that rule.

### 5.6 Evaluation plan

1. Runner fix, expectations, rescoring (no new paid calls if stored facts suffice).
2. `follow_up_v10`: development runs on `scenarios_revise.yaml` and `scenarios_diner_changes.yaml` while building (new development scenarios for typed saving, dish types as names, untyped adds, group words — written by Claude, never from held-out sentences); then the round: three runs of each revise regression set plus the development sets once and `scenarios_diner_heldout.yaml` once.
3. `follow_up_v11`: the same round.
4. Choose (Section 4) and record the round.
5. **New held-out sentences (user, 2026-11-30):** after this design and the plan are approved, and before any development of the reader, Claude tells the user how many and which cases (typed saving, praise only, accept plus a change, a dish type as a name, a total raised with no split, group words); the user writes them into a new held-out set. It is run once per version (`follow_up_v10`, `follow_up_v11`) and gates shipping: must-never-be-wrong 0 and at least 80% as expected. `follow_up_v7` is not compared on it (it has none of these features). Order: design and plan approved → the user writes the sentences → development → the rounds.

**Cost estimate:** round 15 cost about $0.265 for 11 runs of one version; two versions about $0.55, development runs about $0.15, a possible v7 rerun $0.07: about $0.8 in all, each paid step approved first.

## 6. Documents to update

`docs/planner-what-each-model-sees.md` (the reader's input and output, the new fields, "Who decides what": the two places that move from code to the reader), `docs/planner-chat-flow.md`, `design.md` 7.3 (typed saving), `docs/private/architecture-overview.md`, the Chinese copies in `docs/private/`, `docs/phase-1-carryover.md` (items closed: the rule table, the neutral re-ask, typed saving, "素菜" as a name, two of the four code-interprets places; the evaluation history rounds).

## 7. Left to the builder

The prompt wording of both versions (within the rules, budgets and anti-goals); the exact schema field names and descriptions; how a group word's category is stored; the neutral re-ask text; the fixed reply texts' final wording; how the frontend learns of a typed save.
