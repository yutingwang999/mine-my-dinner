# Phase 1 Plan 3b-3b: The Parse States What Code Used to Decide

Date: 2026-12-01. Branch: `feat/phase-1-plan-3b3b-parse`. Second of two plans for plan 3b-3 ("the model understands, code checks"); plan 3b-3a did the reader (`docs/superpowers/specs/2026-11-30-phase-1-plan-3b3a-reader-v10-design.md`).

## 1. Intent

Three places are left where code decides what the user's words mean (carryover, "Code interprets the user's words", plan 3b-2 (two) section). Plan 3b-3a moved the reader's two; the rest belong to the parse (`parse_v8`):

- **"At least" counts.** `apply_defaults` (`agent/request.py`) turns two exact sides that sum below the total into minimums. `parse_v8` is taught to give exact sides there ("三个菜，一荤一素" → 1 exact, 1 exact) and relies on code to reinterpret them.
- **Group words on a new plan.** `parsed_avoid_categories` maps the parse's `meal_avoid` words through `MEAL_GROUP_WORDS` (`agent/plan_card.py`, eight fixed words); any other wording of a whole kind of food ("荤腥", "鱼虾") is matched as one food.
- **Who an unnamed person is.** `build_follow_up_card` and `card_needed` (`_guests_covered`) (`agent/diners.py`) count an unnamed guest with no rule as already in the confirmed set while the set has unnamed room, and list one with a rule as new. The parse cannot say which, because it does not see who eats.

The principle: models understand the user's words; code checks against facts and falls back; every fact code states is true.

Two small carryover items join: the diner card shown again on a second plan-again after a no-parse card turn, and the count-not-met sentence that always blames locked dishes.

The user also wants the parse prompt shorter (`parse_v8` is 14,996 characters), so a rewritten, shorter version is built and evaluated beside the edited one.

## 2. Goals, non-goals, anti-goals

**Goals**

- `parse_v9`: `parse_v8` plus the three statements below, at most 16,500 characters (user, 2026-12-01).
- `parse_v10`: the same rules and the same schema, written from scratch, at most 10,000 characters (user, 2026-12-01).
- Code stops reinterpreting counts, stops mapping group words, and stops guessing who an unnamed person is; it checks what the parse states.
- The two small items fixed.
- Measure `parse_v8` first (baseline), evaluate both versions against the standard set from it (Section 6), and ship one or keep `parse_v8`.

**Non-goals**

- The reader (`follow_up_v12`), the route (`route_v6`), the planner (`planner_v5`), the picker (`pick_v6`): unchanged.
- The exact-text match of a typed message to a button (`ACTION_MESSAGES`): stays as recorded in `docs/planner-what-each-model-sees.md` Section 2.
- Other parse defects in the carryover (for example `split_no_longer_fixed`, `both_friends_cancel_only_me`, `english_add_another_person`) are not targeted; their scenarios are scored as part of the sets.

**Anti-goals**

- A held-out sentence in a prompt, a test, a doc or a development scenario.
- Editing any used prompt version (`parse_v1` to `parse_v8` stay byte for byte).
- Code reading the user's words to decide meaning. Code may only check what the parse states against facts (the counts, the dictionary, the confirmed set).
- A saved nickname or a guest's typed name reaching the parse through the new who-eats lines.

## 3. Constraints

- Ambiguous messages are acted on with their most likely meaning; the reply says how they were read where the reply already does so.
- No compatibility branches for threads saved by earlier versions. The new parse fields have defaults, so a stored parsed request reads as before; if any stored shape changes so that saved threads cannot be read, back up the real database to `docs/private/backups/` and clear those threads before merging, after the user confirms the delete.
- Paid runs: cost estimate first, the user's approval, the test database only. Every run is checked for `fallback_used`; a run with a fallback call in a judged turn does not count and is rerun. A round is appended to `docs/planning-evaluation-history.md` after every evaluation.
- Changing a regression-set expectation or scenario set-up needs the user's approval first.
- Docs under `docs/` that change get their Chinese copies in `docs/private/` changed too.

## 4. Approaches

| | A. Edit `parse_v8` (main line) | C. Rewrite from scratch (comparison) |
|---|---|---|
| Start | The shipped, best-measured parse | The settled rules only |
| Risk | Low: each change maps to one decision | Every reading must be re-proven; the parse covers counts, people and conditions on every first turn |
| Length | <= 16,500 | <= 10,000 |

**Chosen (user, 2026-12-01):** A as `parse_v9` and C as `parse_v10`, as in plan 3b-3a. The reader's rewrite (`follow_up_v13`/`v14`, rounds 19-20) fit the development sets but lost on the held-out sets, which is why A is the main line and the rewrite budget leaves room (a third shorter, not the reader's 40%).

**Choosing between them (user, 2026-12-01, the plan 3b-3a rule):** both meet the standard → ship `parse_v10` unless `parse_v9`'s average total is higher by at least 1.0; only one meets it → ship that one; neither → keep `parse_v8` and record why.

## 5. Design

### 5.1 "At least" counts

**What the parse states.** The schema already holds it (`meat_bound`, `vegetable_bound`: `exact`, `at_least`, `at_most`); no field changes. One new rule in the prompt: when the user names both sides and they sum below the stated total, the dishes left over are not given a side, so both sides are `at_least`. Everything else as `parse_v8` (the user confirmed that one side named alone is read as said: "四个菜，有一个荤菜" is meat 1 exact, 2026-12-01).

| The user says | dishes | meat | vegetable |
|---|---|---|---|
| 三个菜，一荤一素 | 3 | 1 at_least | 1 at_least |
| 三个菜，两荤一素 | 3 | 2 exact | 1 exact |
| 一荤一素 | null | 1 exact | 1 exact |
| 一荤一素一汤 | null | 1 exact | 1 exact (soups 1) |
| 四个菜，有一个荤菜 | 4 | 1 exact | null |
| 四个菜，至少一个荤菜 | 4 | 1 at_least | null |

`parse_v8`'s example "三个菜，一荤一素 → … exact" is replaced in `parse_v9` by the at-least reading.

**What code does.** The reinterpretation happens in two places: the branch in `apply_defaults` and the same rule inside `ranges_for` (`planning/composition.py`), which `request_problem`, validation, feasibility, the shortlist and the reader's change path all use through `side_ranges`. On the parse path, `request_problem` gains its own check: two exact sides summing below the stated total are a contradiction (`split_conflicts_total`), so the existing count question is asked (user, 2026-12-01: a parse that still states impossible counts gets a question, not a guess). The `apply_defaults` branch is removed; it can no longer be reached once `request_problem` stops such a request. Downstream already handles two `at_least` sides with a total, since that is what the removed branch produced.

**`ranges_for` keeps its rule (Claude's call after the builder check).** The reader's change path can still build exact sides below the plan's total (for example a message that changes both sides but keeps the total), and that path has no count question; removing the rule there would change the reader, a non-goal of this plan, and could make stored specs contradict themselves. The rule stays in `ranges_for` for the change path and is recorded in the carryover as the one remaining place where code reinterprets counts (→ the next reader plan). On the parse path it is never reached, because `request_problem` stops such a request first.

**Other paths that read the parse's counts** (`carry_unstated`, `on_plan_counts`): the builder checks that none of them relies on the removed branch; if one does, it gets the same check (a contradiction), not its own reinterpretation.

### 5.2 Group words on a new plan

**What the parse states.** A new field `avoid_groups` on `ParsedRequest`, the same shape and meaning as the reader's (`word`, `category`): for each `meal_avoid` word that means a whole kind of food, the dictionary category (one of `CATEGORIES`); nothing for a word that means one food. The schema description and the prompt line follow the reader's (`follow_up_v12`), adapted to the parse.

**What code does.** `parsed_avoid_categories` and `MEAL_GROUP_WORDS` are removed. The new-plan path (`load_context` in `agent/graph.py`) passes the parse's `avoid_groups` to `with_meal_avoid`, which already checks a category against `CATEGORIES` (anything else is ignored and the word is matched as one food) and ignores a category for a word that is itself one dictionary food (`_is_one_food`: 芹菜 stays one food however it is labelled). A button that plans anew keeps the categories its card's request carries, as today. Across turns the categories merge as plan 3b-3a set: a word that came from the parse keeps the category the parse gave it until the word is withdrawn.

`avoid_groups` entries whose word is not in `meal_avoid` are ignored.

**A group narrower than a category (user, 2026-12-01, after the held-out sentences were written).** The dictionary has whole categories (`meat`, `seafood`, ...) and single foods with children (猪肉, 牛肉, 鱼), but nothing between: "红肉" or "牛羊肉" is neither a category nor one dictionary food. Forced into the two shapes above, the parse would either widen it to `meat` (chicken left out too) or keep it as one word that matches no dictionary entry (nothing left out at all). So the parse may express a group as the foods it covers: `meal_avoid` lists those foods instead of the group word, with no category ("不要红肉" → the foods the model judges red meat to cover). Which foods a group covers is the model's reading; code does not hold a list of groups or decide membership. Code checks each listed food against the dictionary as for any `meal_avoid` word. The words stored and shown are then the foods, so the user sees how the group was read. The same holds on the change path in principle; the reader is not changed in this plan (non-goal), and this is recorded in the carryover for the next reader version.

**A word that matches nothing (user, 2026-12-01: approach 2 of three).** The parse cannot look the dictionary up (it is one structured call; a lookup tool was weighed and not taken: the model does not know which words it should check, the parse would become an agent on every first turn, and code's check would still be needed). Instead code checks the facts and tells the model:

- After the parse, a `meal_avoid` word that gets no category in `CATEGORIES` and matches no dictionary entry (`match_ingredient`, personal aliases included) is unmatched. When any word is unmatched, the parse is asked again once, with a fixed problem text naming the unmatched words as said: they match no food in the dictionary; write each as the foods it covers or as a category, or keep it if it is meant as written. The second answer is used whatever it says (as the reader's re-ask). Only on the turns whose parse `meal_avoid` becomes the meal's rules (the new-plan path).
- A word still unmatched after the re-ask stays a text rule as today (it leaves out dishes whose ingredient names contain it), and the new-plan reply adds a fixed sentence that states that fact for each such word ("“X”不在食材字典里，只排除了配料名里含“X”的菜。" / "“X” is not in the ingredient dictionary, so only dishes with “X” in an ingredient name were left out."), so the reply never implies more was left out than was.
- The re-ask is recorded (an event with the unmatched words before and after), and the evaluation summary counts re-asks per run, so later rounds show how often it happens; a lookup tool is reconsidered only if that count is high.

### 5.3 Who an unnamed person is

**What the parse sees (new).** On every turn where the parse runs while the thread has a confirmed set (Claude's call after the builder check), the parse gets the who-eats lines the reader already gets (`confirmed_set_lines` in `agent/follow_up.py`): the user, other diners and guests by label, the number of people not named, the headcount. Labels only, never a saved nickname or a guest's typed name. This covers a `people` turn, a `new_meal` reading, a routed plan turn and a message after an early stop (revise or plan intent) in a thread whose set outlives its plan. The new field matters most on the turns that are not `people`: a `people` turn always shows the card (`after_parse`), but the others decide through `card_needed` whether to show it, and today `unnamed_room` absorbs a restated unnamed guest there; without the lines the field would default to "new" and show the card more often than today. On a turn that already gets `current_plan_line`, the who-eats lines join that app note; on the others they are a separate app-note line of the same `[App note, not written by the user]` form. With no confirmed set (a first turn) nothing is added.

**What the parse states (new).** A field on each `StatedGuest`, `already_eating` (boolean, default false; the name is the builder's): true when the words are about someone the who-eats lines already include ("那个朋友不吃辣"), false when the person joins now ("又来了个朋友"). It is only read for unnamed guests on a turn with a confirmed set; a named guest is still matched by name (`guest_key`, a fact check), and on a first turn every guest is new.

**What code does** (in `build_follow_up_card` and `_guests_covered`, which must agree):

| The parse states | The set has | Code |
|---|---|---|
| unnamed, `already_eating`, no rule | an unnamed person (a guest row with no name, or `others` > 0) | Covered: not listed as new, no card needed for it |
| unnamed, `already_eating`, a rule | an unnamed guest row | The rule is proposed on that row; with several, on the first by guest number (user, 2026-12-01: any one of them is fine) |
| unnamed, `already_eating`, a rule | only `others` (no unnamed row) | One of the `others` becomes an unnamed guest row carrying the proposed rule; the total does not change (Claude's call, 2026-12-01) |
| unnamed, `already_eating` | no unnamed person at all | The statement contradicts the set: listed as a new guest, as today (the user unticks) |
| unnamed, not `already_eating` | — | Listed as a new guest |

**The evaluation check (user, 2026-12-01).** The must-never-be-wrong check `_set_lost_failures` (`evaluation/revise_eval.py`) fails a card confirmed as shown when `others` goes down with no stated total, so the `others` row above would score as a lost person. The check is changed: on a card confirmed as shown, `others` going down by k is not a loss when exactly k new unnamed guest rows appear in the set after it; any other drop still fails. Tests pin both. The change lands before the baseline round, so every round of this plan scores with the same check (`parse_v8` never produces the case, so its scores are not affected).

Several unnamed guests stated as already eating take distinct unnamed people, in order, while any are left; the rest fall to the "no unnamed person" row. The unnamed-room counting (`unnamed_room`) is removed as a reading of the words; what remains of it is the fact check above. The carryover `Note` "Unnamed guests restated on a follow-up card" is superseded.

### 5.4 The diner card shown again after a no-parse card turn

Carryover item (plan 3b-2 (two), "A card shown on a plan-again or button turn stores `stated_headcount` None"). On a turn with no parse that shows the card (a confirmed friend deleted since), `select_diners` keeps the earlier set's `stated_headcount` instead of storing None. **The symptom, corrected after the builder check:** a plan-again never calls `card_needed` (`after_parse` checks only `friend_deleted_since`), so two plan-agains do not show it. The extra card comes from a later typed message that restates the same headcount: `card_needed` compares it with the stored None and asks again. The graph test is: a card on a plan-again after a deleted friend, then a typed message that repeats the earlier headcount, which must not show the card (the test fails before the fix).

### 5.5 The count-not-met sentence

Carryover item (`locked_count_kept`). On a people turn whose result still has more dishes than the moved counts, the reply says the dishes stayed because they were added or kept by hand only when that is true: every dish of that type above the moved count is locked. Otherwise no cause sentence is added (the who-eats sentence already states the counts the result reached). Tests cover both cases.

## 6. Evaluation

### 6.1 Baseline first

`parse_v8` with everything else as shipped, at a commit that already has the changed set-lost check (5.3) and no other runner change, test database, deepseek-flash, with embeddings:

- **Gate sets, 3 runs each:** `scenarios_baseline.yaml`, `scenarios_plan2a.yaml`, `scenarios_counts.yaml`, `scenarios_diners.yaml`, `scenarios_heldout.yaml`, `scenarios_heldout_core.yaml`, `scenarios_diner_heldout.yaml`.
- **Revise regression sets, 1 run each:** `scenarios_revise_heldout.yaml`, `scenarios_revise_heldout2.yaml`, `scenarios_revise_heldout3.yaml` (their first turns go through the parse; their scores are mostly the reader's, so they are reported, with must-never-be-wrong 0 as the only gate).
- Development: `scenarios_diner_changes.yaml` once.

Recorded as a round in the history, with the averages per set and the misses by scenario name.

### 6.2 The standard for `parse_v9` and `parse_v10`

- The average total over the seven gate sets at least the baseline's.
- No gate set's average more than 1 below its baseline average.
- Must-never-be-wrong 0 in every run of every set (`must_failures`), the revise sets included.
- Development (`scenarios_diner_changes.yaml` plus the new development scenarios of 6.3) at least 90%.
- The new held-out set (6.4): must-never-be-wrong 0 and at least 80%.
- A run with a fallback call in a judged turn does not count.

### 6.3 New development scenarios (written by Claude)

In a new development file (name the builder's), never from held-out sentences: both sides below a total in several wordings; one side alone with a total; group words outside the old map and a single food that must not become a category; an unnamed person joining, restated with no rule, restated with a rule, with one and with several unnamed people in the set, and with only `others`; two plan-agains after a deleted friend; a people turn whose missed count is not caused by locks.

### 6.4 New held-out sentences (user, 2026-12-01)

After this design and the plan are approved and before any development of the parse, Claude tells the user how many and which cases are needed (the cases of 6.3); the user writes them into a new held-out set (Claude adds the set-up and expectations). It is run once per version. `parse_v8` is not compared on it.

### 6.5 Order and cost

Design and plan approved → the user writes the held-out sentences → the set-lost check changed (5.3) → baseline round → code changes and `parse_v9` development → `parse_v9` round → `parse_v10` → `parse_v10` round → choose.

**Rough cost:** the baseline about $0.3 (21 gate runs plus four single runs), each version about $0.4, development runs about $0.2: about $1.3 in all. An exact estimate is given before each paid step, and each waits for the user's approval.

## 7. Documents to update

`docs/planner-what-each-model-sees.md` (the parse's input on a people turn, the new fields, "Who decides what": the three places leave the "Code interprets here" list), `docs/planner-request-and-counts.md` (the at-least rule and the new contradiction), `docs/planner-chat-flow.md` where it names the removed code, `docs/prompt-versions.md` (the new versions), `design.md` where it states the at-least rule or the group words, `docs/private/architecture-overview.md`, the Chinese copies in `docs/private/`, `docs/phase-1-carryover.md` (the code-interprets item closed; the two small items closed; the unnamed-guest note superseded; deferred findings of this plan in a new section), `docs/planning-evaluation-history.md` (each round).

## 8. Left to the builder

The prompt wording of both versions (within the rules, budgets and anti-goals); the exact names and descriptions of the new fields; where the who-eats lines sit in the app note; how one of the `others` becomes an unnamed guest row on the card; the new development file's name and scenarios; the order of tasks within Section 6.5.
