# T1.6 memory_v3 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A new memory extraction prompt that marks complaint notes (which ask to swap a card dish again), stops repeated notes from piling up, knows today's date, keeps a listed dish's id, and fixes round 1's two readings and `memory_v2`'s example problems; measured on the development set and two held-out sets.

**Architecture:** The extraction schema gains note fields (`complaint`, `action`, `target`) and the context block gains today's date and the existing notes of the listed dishes, labelled `n1`, `n2`, ... per call. Code maps labels back to Store keys and follows the model's answer (`memory/apply.py`, `memory/store.py`, `memory/lines.py`, `memory/conflict.py`); one setting gives the app's time zone. The evaluation runner learns the new case keys; the prompt is tuned on the development set only.

**Tech Stack:** FastAPI, LangGraph Store, SQLAlchemy, pydantic, pytest; Next.js, next-intl, vitest.

**Spec:** `docs/superpowers/specs/2026-12-05-phase-1-t1-6-memory-v3-design.md` (goals 1-6, Evaluation). Background: `docs/superpowers/specs/2026-12-03-phase-1-t1-6-memory-design.md` 6-7 (as amended 2026-12-04), `docs/memory-evaluation-history.md` (thresholds).

## Global Constraints

- Prompt versions: `memory_v1`, `memory_v2`, `match_v1`, `conflict_v1` and every planning prompt are frozen (`test_used_memory_prompts_are_frozen`). The new prompt is `memory_v3.md`; once any evaluation run records `memory_v3`, it is frozen too and further tuning makes `memory_v4`, and so on. The shipped version is whichever the last met round used.
- The model judges duplicates and complaints; code never compares note texts beyond the existing equal-text rule, and never reads the user's words to decide either.
- A note is never deleted by the extraction: `replaces` rewrites text and marker in place, undoable. An allergy is never written by the extraction.
- No new model call. No database migration (markers live in the Store's JSON values, decisions in `memory_writes.decisions`).
- Time zone: setting `app_time_zone` (env `APP_TIME_ZONE`, IANA name), default the backend machine's local zone; `saved_on` and "today" both use it. Tests and the evaluation use a fixed zone.
- Every new UI string in zh and en; T1.9b UI rules.
- Backend tests: `C:/Users/sunyu/.conda/envs/python31318/python.exe`, from `backend/`, test database only; never two pytest processes at once. Frontend tests, lint, build: PowerShell from `frontend/`.
- Git: the user runs every repository-changing git command; implementers never `git add` / `git commit`. Commit messages are one short line.
- Subagents never open `docs/private/`, never open a file whose name contains `heldout`, never grep or glob `backend/eval_data` except `backend/eval_data/memory/cases_dev.yaml` and `backend/eval_data/memory/runs/`, never read `.env`, never run a paid evaluation.
- Code, comments and docs in English; Chinese only in UI translations, test inputs, prompt examples and case sentences.

## Review Focus

1. A note with `same` or `replaces` whose target label is unknown, belongs to another dish, or whose note was deleted or changed since the context was built becomes an `add`; no note is lost or overwritten wrongly. (Task 2)
2. Undo of a `replaces` restores the old text and the old marker, including "no marker" for a note saved before this branch; refused with `memory_changed` when the note changed since. (Task 2)
3. Only a note written in this turn asks to swap: a stored complaint never asks again; a `same` note asks nothing; a complaint on a recent dish not on the card asks nothing. (Task 2)
4. `saved_on` near midnight: a plan confirmed at 23:30 local time (15:30 UTC in UTC+8) shows the local date, both to the model and in the chooser. (Task 1)
5. The existing development and held-out cases keep scoring exactly as before under the new runner (no new key, no change in pass or fail from the format alone). (Task 4)

---

### Task 1: Schema, context and the memory_v3 draft

Goals 1-6 (the model-facing part).

**Files:**
- Modify: `backend/minemydinner/settings.py` (`app_time_zone`), `backend/minemydinner/memory/extraction.py` (schema, `MemoryContext`, `recent_dishes`, `load_memory_context`, `context_block`, `MEMORY_PROMPT_VERSION`)
- Modify: `backend/minemydinner/memory/store.py` (a helper listing the newest notes of a recipe, newest first)
- Create: `backend/minemydinner/memory/prompts/memory_v3.md`
- Test: `backend/tests/test_memory_extraction.py` (or the file that tests `context_block` today)

**Interfaces:**
- Produces: `NoteItem.complaint: bool`, `NoteItem.action: Literal["add", "same", "replaces"]`, `NoteItem.target: str | None` (a label such as `n2`); `MemoryContext.today: date`; `MemoryContext.dish_notes: dict[int, list[LabelledNote]]` where `LabelledNote = {label: str, key: str, text: str}` (key is the Store key, never shown to the model); `app_today(settings) -> date` and `local_date(dt, settings) -> date` in one small module or in `extraction.py`; `NOTES_PER_DISH = 5`.
- The context block's first line is `Today: YYYY-MM-DD (Weekday)`; under each listed dish (recent and card) its notes as `  - n1: 咸了，减盐`; labels are unique across the whole call.

- [ ] **Step 1: Write the failing tests**
  - `test_context_block_starts_with_today`: `today=date(2026,12,5)` → first line `Today: 2026-12-05 (Saturday)`.
  - `test_context_block_lists_dish_notes_with_labels`: two listed dishes with 2 and 1 notes → labels `n1`, `n2` under the first, `n3` under the second; Store keys absent from the text.
  - `test_dish_notes_newest_five`: a recipe with 7 notes → 5 listed, newest first.
  - `test_saved_on_uses_app_time_zone` (Review Focus 4): zone `Asia/Shanghai`; `confirmed_at` 2026-12-04T15:30Z (23:30 local) → `saved_on` 2026-12-04; `confirmed_at` 2026-12-04T16:30Z (00:30 local) → `saved_on` 2026-12-05.
  - `test_note_item_schema_fields`: `NoteItem` requires `complaint` and `action`; `target` defaults to null.
  - `test_memory_v3_is_the_version`: `MEMORY_PROMPT_VERSION == "memory_v3"` and `load_memory_prompt()` reads `memory_v3.md`.
- [ ] **Step 2: Run** them (fail).
- [ ] **Step 3: Implement.** Write `memory_v3.md` from `memory_v2.md`: the note fields and their rules (complaint: something was wrong with the dish; `same` / `replaces` with a label of that dish's notes, else `add`), relative days by saved date and today, a listed dish always gets its id unless two listed dishes fit (then name only), the restatement-with-a-reason rule (`same`, memory-only unless the meal is asked for), a card reaction that fits one dish names it, "最近不吃X" stays a `restriction` rule, the "第一个菜很咸" example once, `only_memory` on every example. Examples with Chinese text only where the prompt already uses it.
- [ ] **Step 4: Run** the tests and the full backend suite (alone); all pass.
- [ ] **Step 5: Hand to the controller:** `feat: memory_v3 schema, context and prompt`.

### Task 2: Applying notes — same, replaces, complaint, listed candidates, swap

Goals 1, 2 and 4 (code part).

**Files:**
- Modify: `backend/minemydinner/memory/apply.py` (`apply_note`, `_dish_decision`, `resolve_dish`), `backend/minemydinner/memory/store.py` (`add_note` takes `complaint`, a `replace_note` that returns the previous value), `backend/minemydinner/memory/lines.py` (`_undo_note`, `choose_line`), `backend/minemydinner/memory/conflict.py` (`plan_conflicts`)
- Test: `backend/tests/test_memory_apply.py`, `test_memory_api.py` (lines and undo), `test_memory_gate.py` (conflicts and replies), `test_memory_store.py`

**Interfaces:**
- Consumes: Task 1's `NoteItem` fields and `MemoryContext.dish_notes`.
- Produces: note decisions with `action` (`add` | `same` | `replaces`), `complaint`, and for `replaces` `replaced_text` and `replaced_complaint` (absent marker stored as `null` plus a flag that it was absent, e.g. `replaced_marked: false`); a `same` decision has state `known` and the target note's `note_key` and text; the Store note value gains `complaint` (only on notes written from this branch on).
- Label resolution: a label maps to a Store key only when it is one of the resolved dish's labels in this call's context; the first item of the message acting on a label wins, later ones become `add`; at apply time the note must still exist with the text the context showed, else `add`.
- `choose_line` (the user picked the dish) applies the note as an `add` with its `complaint`.
- `resolve_dish` (goal 4): a name without an id also checks the listed dishes (card and recent) the way retrieval scores titles (dictionary aliases, character overlap, `memory/matching.py`); listed hits go to the matcher ahead of library titles; an exact single library title is still written at once.
- `plan_conflicts`: a note decision of this turn with `complaint` true, state `applied`, on a card dish → `dish` conflict (as a rating ≤ `SWAP_MAX_SCORE`).

- [ ] **Step 1: Write the failing tests**
  - `test_note_same_known_no_write`: `same` with `n1` of that dish → state `known`, note count unchanged, reply "好的，之前已经记过了。".
  - `test_note_replaces_in_place_and_undo`: `replaces n1` → text and `complaint` replaced; undo restores both; undo after a page edit → 409 `memory_changed`.
  - `test_note_replaces_unmarked_old_note_undo`: an old note with no `complaint` key → after undo the key is absent again.
  - `test_note_target_other_dish_or_unknown_is_add`, `test_note_target_changed_since_context_is_add`, `test_two_items_same_label_first_wins`.
  - `test_complaint_note_on_card_dish_asks_swap`, `test_non_complaint_note_asks_nothing`, `test_same_note_asks_nothing`, `test_complaint_on_recent_not_card_asks_nothing` (Review Focus 3).
  - `test_listed_dish_by_ingredient_goes_to_matcher`: "鸡蛋" with 番茄炒蛋 listed and 蒸鸡蛋羹 in the library → the matcher's candidates include 番茄炒蛋 first.
  - `test_choose_line_note_is_add_with_marker`.
- [ ] **Step 2: Run** (fail). **Step 3: Implement.** **Step 4: Run** the files, then the full backend suite (alone).
- [ ] **Step 5: Hand to the controller:** `feat: memory notes same, replaces and complaints`.

### Task 3: Frontend — the updated-note line

Goal 2 (UI).

**Files:**
- Modify: `frontend/src/components/MemoryNote.tsx`, `frontend/src/lib/api.ts` (line fields), `frontend/messages/zh.json`, `frontend/messages/en.json`
- Test: `frontend/src/components/MemoryNote.test.tsx`

**Interfaces:**
- Consumes: Task 2's note decision (`action: "replaces"`, `text`, `replaced_text`).
- Copy (builder may adjust within this sense): zh `已更新笔记：{title}——{text}`, en `Note updated: {title} — {text}`; the line keeps undo. A `same` line uses the existing known-note copy.

- [ ] **Step 1:** failing tests: a `replaces` line shows the updated copy and an undo button; a `same` line shows the known copy without undo; an undo of a `replaces` line refreshes the note count map for that recipe (the T1.6 fixes mechanism).
- [ ] **Step 2-4:** run (fail), implement, run `npx vitest run`, `npx eslint .`, `npx next build` (PowerShell, `frontend/`).
- [ ] **Step 5: Hand to the controller:** `feat: updated note line`.

### Task 4: Evaluation — the case format and new development cases

Evaluation section of the spec.

**Files:**
- Modify: `backend/minemydinner/evaluation/memory.py` (case model, `case_context`, `_got_items`, scoring, the module docstring's case format)
- Modify: `backend/eval_data/memory/cases_dev.yaml` (new cases only; existing cases untouched)
- Test: `backend/tests/test_memory_eval.py`

**Interfaces:**
- Case keys (all optional): `today: YYYY-MM-DD`; `notes: {<recipe_id>: [{label, text}]}` for listed dishes; on note expectations `complaint: true|false` and `action: add|same|replaces` with `target` (a label).
- The runner builds `MemoryContext.today` and `dish_notes` from the case, computes the note's action after code the way `apply.py` does (a mirror like `preference_after_code`, unknown label → add, first wins), and scores `complaint` and `action`/`target` only when the expectation states them; new failure categories `wrong_complaint` and `wrong_note_action`.
- New development cases (sentences written by Claude, never from the held-out files), at least: 4 complaint vs not on card dishes (zh and en), 4 `same` / `replaces` / `add` on dishes with notes, 2 relative days with two same-name dishes saved on different days, 2 listed dish named by an ingredient (one with two listed fits → choose), 2 restatement with a short-lived reason, 2 card reaction fitting one dish, 1 "最近不吃X" as a restriction rule.

- [ ] **Step 1:** failing tests: the new keys parse; `test_old_cases_score_unchanged` re-scores a stored record of the round 2 run (`runs/20261204T125525Z-dev`) with the new code and gets the same pass/fail per case (Review Focus 5); `wrong_complaint` and `wrong_note_action` fire; the note action mirror matches `apply.py` on the unknown-label and first-wins cases.
- [ ] **Step 2-4:** run (fail), implement, run the file and the full backend suite (alone). Do not run the evaluation itself (paid).
- [ ] **Step 5: Hand to the controller:** `feat: memory evaluation for notes and dates`.

### Task 5: Development rounds (controller with the user; paid)

- [ ] **Step 1:** cost estimate (round 2 cost $0.0198 for 66 cases × 3 runs; scale by the new case count and the longer context) and the user's go.
- [ ] **Step 2:** run `memory_v3` on the development set, 3 runs, from `backend/` with `DATABASE_URL` on the empty test database and a clean committed tree. Read the misses; a prompt change makes the next version (`memory_v4`, ...), each run recorded. Stop when the thresholds are met (spec Evaluation) or after the user decides; each round goes into `docs/memory-evaluation-history.md`.

### Task 6: Held-out rounds (controller with the user; paid)

- [ ] **Step 1:** the user writes the new held-out sentences for the situations the controller listed; the controller (main session, never a subagent) sets them up as `backend/eval_data/memory/memory_heldout2.yaml` (role `held-out`), committed.
- [ ] **Step 2:** cost estimate; run the shipped version once on `memory_heldout.yaml` and `memory_heldout2.yaml` (3 runs each); record the rounds; misses are explained, never tuned on.

### Task 7: Docs, carryover, checks

- [ ] **Step 1:** amend the T1.6 spec 6.3-6.5 and `docs/design.md` 7.1 ("Changed 2026-12-..." notes: the note fields, labels, complaint swap, today and the time zone, listed candidates); `.env.example` gains `APP_TIME_ZONE` (commented, no value needed).
- [ ] **Step 2:** carryover: close "A note's complaint or not marker", "`memory_v2` repeats an example ...", "Memory prompt: what round 1 showed", "Notes that say nearly the same thing pile up" (part for listed dishes; the rest stays open), "The memory extraction does not know today's date", "A named dish missing its listed id ...", the UTC date note on "The chooser groups recent dishes by date"; mark "最近不吃X" as decided (rule). Copy every deferred review finding in. Recount the table.
- [ ] **Step 3:** fresh-database suite; browser check with the user on the check database (light and dark): complaint and non-complaint note on a card dish, a repeated note, a replacing note with undo, "昨天的X" with two X dishes.
- [ ] **Step 4: Hand to the controller:** `docs: T1.6 memory_v3`.
