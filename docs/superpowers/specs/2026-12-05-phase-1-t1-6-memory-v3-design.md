# Phase 1 T1.6 memory_v3: design

Date: 2026-12-05. Branch: `feat/phase-1-t1-6-memory-v3` (from `main` at 2bd7ff1, after the T1.6 memory fixes merged as PR #21).

## Intent

The next memory extraction prompt, `memory_v3`, with the open memory-prompt items from `docs/phase-1-carryover.md`. It does two new things and fixes several smaller ones:

- It marks whether a note complains about a dish, so a complaint about a dish on the plan card can ask to swap it again. The T1.6 memory fixes turned this question off for every note.
- It stops notes that say the same thing from piling up on a dish ("太咸了", then "有点咸").

`memory_v2` is frozen (records used it), so every prompt change goes into `memory_v3`, measured on the development set and the held-out set against the thresholds in `docs/memory-evaluation-history.md`.

This is the step before T1.6 part two (the two-flow split, then memory in planning). It does not change how the memory job and the main flow share a message.

## Decisions (user, 2026-12-05)

- **"最近不吃X" is a rule** (a `restriction`), as `memory_v2` already returns it. No behaviour change; cases pin it.
- **A complaint note asks like a low rating.** When a note on a dish of the conversation's card is a complaint, the memory job offers to swap that dish, under the same conditions as a rating of 2 or lower: the turn only states memory, and the dish has a replacement under the meal's conditions (`with_replacements`). A note that is not a complaint ("刚刚好，下次照这样做") asks nothing.
- **Notes that say the same thing: approach A.** The extraction sees the existing notes of the listed dishes and says, for each note, whether it is new, the same as an existing note, or replaces one (as preferences already do). No extra model call and no periodic job: the judgement happens in the message's one extraction call.
- **New held-out sentences.** The user writes them; Claude sets them up as cases in the main session (as for the earlier held-out sets).

## Goals

1. **Complaint marker.** Each note item carries `complaint: true | false`: true when the note says something was wrong with the dish (too salty, too oily, overcooked, did not like it), false for neutral or positive advice ("下次照这样做", "可以多放点葱" said as a suggestion with no fault). The marker is stored with the note in the Store, for part two; the UI does not show it. Notes saved before this branch have no marker. `plan_conflicts` treats a complaint note on a card dish as a `dish` conflict, like a rating of 2 or lower.
   - As for ratings, only a note written in this turn counts: a stored complaint never asks again in a later turn or conversation (so there is no "don't ask again" state). A `same` note wrote nothing, so it does not ask; a `replaces` note that is a complaint does.
   - A complaint on a listed dish that is not on this conversation's card asks nothing; its marker is still stored.
   - When a note replaces another, the new item's marker replaces the old one; the undo restores both the old text and the old marker (or its absence).
2. **Notes that say the same thing.** The context block lists, under each listed dish (the card's dishes and the recent dishes), that dish's existing notes, each with a short label code assigns for this call (`n1`, `n2`, ...; code maps them back to the Store keys). At most the 5 newest notes per dish. Each note item carries `action`:
   - `add`: a new note (as today).
   - `same`, with `target` the label of the existing note it repeats: nothing is written; the memory line says the note was already there (the known-note line of the T1.6 memory fixes).
   - `replaces`, with `target` the label of the note it contradicts or updates ("盐刚好" after "减盐"): the old note's text becomes the new text, in place. The line says the note was updated, with undo restoring the old text (refused with `memory_changed` when the note changed since, as every undo).
   A `target` that is not a label of that dish's notes makes the item an `add` (as for preferences); so does a target whose note was deleted or changed between building the context and applying (controller's call). When several items of one message point at the same label, the first one acts on it and the later ones become `add` (controller's call: no note is lost). Notes added or edited by hand on the recipe page are listed like any other note; a note with no marker reads as "not marked". Notes older than the 5 newest of a dish are not shown, so a repeat of one of them is an `add` (accepted). The equal-text rule stays: an `add` equal to an existing note is `known`. A dish that is not listed (named, then found in the library by code) has no notes in the context, so its notes are always `add`; duplicates there are removed by hand on the recipe page.
3. **Today's date and one time zone.** The context block starts with today's date and weekday ("Today: 2026-12-05 (Saturday)") in the app's time zone, and the prompt says how relative days ("昨天的排骨", "上周那个鱼") pick among recent dishes by their saved date. A plan's `saved_on` (the date shown to the model and in the dish chooser's group labels) is the save time's date in the same time zone. The app's time zone is a setting (`app_time_zone` in `settings.py`, environment `APP_TIME_ZONE`, an IANA name), defaulting to the local time zone of the machine the backend runs on (the app is single-user and runs locally) (controller's call). `saved_on` is computed when read, from `confirmed_at`, so saved plans need no migration. Tests and the evaluation use a fixed zone and the case's `today`.
4. **A listed dish keeps its id.** The prompt says a dish that is one of the listed dishes always gets its `recipe_id`, also when the user names it by an ingredient or a short name ("鸡蛋" for 番茄炒蛋). In code, when a name comes without an id, listed dishes that match the name the way retrieval does (the dictionary's aliases, character overlap) are added to the candidates sent to the matcher, ahead of library titles. An exact library title is still the only match written at once; no new model call. When two listed dishes fit the name ("鸡蛋" with 番茄炒蛋 and 蛋炒饭 both listed), the prompt says to leave `recipe_id` null and give the name; code then sends both to the matcher, and an unsure answer lets the user choose (controller's call).
5. **Round 1's two readings.**
   - A listed preference restated with a short-lived reason ("最近感冒，还是想吃清淡的" with 清淡 listed) is `same`, and the message is memory-only unless it also asks for the meal.
   - A reaction to the plan card that fits one card dish ("这个太油了" with one fried dish on the card) names that dish instead of an empty dish.
6. **`memory_v2`'s example problems.** The "第一个菜很咸" example appears once; every example shows `only_memory`.

## Non-goals

- No merging of notes saved before this branch, and no periodic clean-up: only new notes are compared.
- No comparison for notes on dishes that are not listed (approach B, a second call after the dish is found, was not chosen).
- Not the two-flow split, the turn record, or memory in planning (T1.6 part two).
- No change to `match_v1` or `conflict_v1`, to any planning prompt, or to the reply text beyond the one new line copy (goal 2).
- The "below" wording of the memory replies and the "忌口" label for an allergy outside the allergen list stay in the carryover.

## Anti-goals

- Code never judges whether two notes mean the same or whether a note is a complaint: the model says so, code only follows the answer.
- A note is never deleted by the extraction; `replaces` changes its text in place and is undoable.
- An allergy is still never written by the extraction.
- The meal-only reply rules of the T1.6 memory fixes keep working for every new state (a `same` note is "already noted", a `replaces` note wrote something).

## Constraints

- The prompt-version rule (`memory_v2` frozen; `memory_v3` is new; records store version and sha256), the git rule (the user commits), the language rule, the secrets rule, the check-database rule.
- The schema change makes a new `MEMORY_SCHEMA_VERSION`; the evaluation records it.
- Every new UI string in zh and en; T1.9b UI rules.
- Evaluation: tune on the development set only; the held-out sets are run, never tuned on, and never opened by subagents. Paid runs get a cost estimate first.
- No database migration expected: notes and their markers live in the Store's JSON values, decisions in `memory_writes.decisions`.

## Evaluation

- **Case format.** Cases gain: existing notes per listed dish (with the labels the model sees), `today`, and on note expectations `complaint` and `action` / `target`. The runner sets the context's date from `today`. Every new key is optional: the existing development and held-out cases keep their format and are scored as before when a key is absent (a case with no `complaint` or `action` expectation does not check them) (controller's call).
- **Development set.** New development cases for every goal, with sentences written by Claude: complaint and not, same and replaces and add on a dish with notes, relative days with two dishes of the same name on different days, a listed dish named by an ingredient, the restatement with a reason, the card reaction fitting one dish, "最近不吃X" as a rule.
- **Held-out set.** A new held-out file from the user's sentences, covering the same goals (Claude lists the situations to cover; the user writes the sentences). The existing held-out set (27 cases) runs too, to catch a step back.
- **Rounds.** `memory_v3` on the development set until it meets the thresholds, then once on both held-out sets. Thresholds as agreed after round 1 (false memory 0, false gates 0, rule precision and recall 1.00, development >= 90% of cases passing all three runs, held-out >= 85%, every step back explained), plus: no note that is a complaint marked as not one when the case says it is clearly one, and no `same` on a note the case says is new (a missed duplicate is better than a lost note).
- **Browser check** on the check database: a complaint and a non-complaint note on a card dish, a repeated note, a replacing note with undo, "昨天的X" with two X dishes.

## Approaches

- **Chosen: the extraction judges duplicates (A).** One model sees the message, the dishes and their notes at once, with no extra call; it covers the notes said about listed dishes, which are most notes.
- Not chosen: **a second call after the dish is found (B).** It covers every dish but adds a call (cost and latency) for every note on a dish that already has notes, and another model judgement.
- Not chosen: **A plus B for unlisted dishes (C).** The most complete, but two mechanisms to build and evaluate for the rarer case.
- Not chosen: **code compares note texts** (similar characters). It would be code guessing what words mean, which the project avoids.

## Left to the builder

- The exact prompt wording and examples, within the goals; the label format for notes.
- How listed dishes are matched to a name in goal 4, within "as retrieval does, no new model call".
- The copy of the updated-note line (zh and en).
- Task order and size (the plan).
