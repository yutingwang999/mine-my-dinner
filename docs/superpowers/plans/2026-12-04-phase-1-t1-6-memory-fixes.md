# T1.6 Memory Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix seven things the user sees in the chat after T1.6 memory part one: misleading replies, a chooser that hides dishes, notes written to the wrong dish, a swap question after a good note, an allergy asked about twice, a known note that looks new, and stale notes markers on plan cards.

**Architecture:** Every fix reads states code already has (memory line states, title matches, the turn's memory result) and decides in code; no model call is added and no prompt changes. Backend: `memory/apply.py`, `memory/conflict.py`, `memory/turns.py` and the `other` node in `agent/graph.py`, `agent/diners.py`. Frontend: `MemoryNote.tsx`, `DinerCard.tsx`, and one note-count map in `ChatPage.tsx` that `PlanCard.tsx` reads.

**Tech Stack:** FastAPI, LangGraph, SQLAlchemy, pytest; Next.js, React, next-intl, vitest.

**Spec:** `docs/superpowers/specs/2026-12-04-phase-1-t1-6-memory-fixes-design.md` (goals 1-7). It amends `docs/superpowers/specs/2026-12-03-phase-1-t1-6-memory-design.md` 6.3, 6.4, 6.5 (Task 5 writes those amendments).

## Global Constraints

- No prompt file changes and no new prompt versions (`memory_v1`, `memory_v2`, `match_v1`, `conflict_v1` and every planning prompt are frozen; `test_used_memory_prompts_are_frozen` must keep passing).
- No model call is added anywhere; the reply (goal 2) and the card (goal 6) read line states, never the user's words.
- The meal never loses an allergy it has today: goal 6 removes only the card's "存到档案" box for a rule the memory line owns; its "use for this meal" tick stays, ticked by default.
- Every new UI string has zh and en copies (Chinese quotes “”); T1.9b UI rules (tokens only, `Notice` for messages, one primary per area, inline lines for row-level messages).
- Backend tests: interpreter from `.vscode/settings.json` (`C:/Users/sunyu/.conda/envs/python31318/python.exe`), run from `backend/`, test database only. Frontend tests, lint and build: PowerShell from `frontend/` (vitest fails under Git Bash). No packages installed.
- Git: the user runs every repository-changing git command; implementers never `git add` / `git commit`. Commit messages are one short line.
- Subagents never open `docs/private/`, never open a file whose name contains `heldout`, never grep or glob `backend/eval_data` except `backend/eval_data/memory/cases_dev.yaml`, and never read `.env`.
- Code, comments and docs in English; Chinese only in UI translations and in test inputs and expected replies.

## Review Focus

1. A turn whose memory decisions mix states (one written note plus one dish waiting for a choice, or a written rating plus an allergy offer) gets the waiting reply, never "好的，记下了。" alone. (Task 2)
2. An allergy stated with no card, when the memory job failed or was late: the diner card is exactly as today, "存到档案" included. (Task 3)
3. A Chinese name that is a whole title inside a longer one ("鱼" with 鱼香肉丝 and 清蒸鱼 both in the library) is never written without the matcher being sure or the user choosing. (Task 1)
4. A long conversation with several cards holding the same dish: opening it makes one counts request, and one memory change updates every card holding that dish. (Task 4)
5. A recent-plans chooser where the same dish is in two recent plans lists it once, under its newest plan. (Task 1)

---

### Task 1: Which dish — no write on a containing match, every candidate shown with its plan

Goals 3 (backend part) and 4.

**Files:**
- Modify: `backend/minemydinner/memory/apply.py` (`library_titles`, `_dish_decision`, `_pick` ordering)
- Modify: `backend/minemydinner/api/recipe_match.py` only if a whole-word helper belongs there
- Test: `backend/tests/test_memory_apply.py`, `backend/tests/test_memory_matching.py`

**Interfaces:**
- Produces: a `choose` decision's `candidates` items are `{"recipe_id": int, "title": str, "saved_on": "YYYY-MM-DD" | None, "on_card": bool}`; card dishes first, then recent dishes newest plan first (the order `recent_dishes` already gives); every candidate kept (no cap) for name-less messages; fuzzy matches still at most `MATCH_TOP_K` = 5. Task 4's chooser reads these keys; an item stored before this change lacks `saved_on` / `on_card` and must still render.
- Produces: `TitleMatches.single` is set only for an exact title match (case folded). A containing match, even a single one, is in `candidates` and goes to the matcher.

- [ ] **Step 1: Write the failing tests**
  - `test_single_containing_title_goes_to_matcher`: library has only 鱼香肉丝 containing "鱼"; `resolve_dish("鱼", None, ...)` with a matcher answering unsure → kind `choose`, candidates `[鱼香肉丝]`; nothing written by `apply_extraction` for a note "鱼太咸了".
  - `test_single_containing_title_sure_match_is_written_with_said`: same library, matcher sure of 鱼香肉丝 → written, decision carries the "said" field the line uses for "你说的是…".
  - `test_exact_title_still_single`: "红烧肉" with titles 红烧肉 and 红烧肉炖土豆 → kind `one`, 红烧肉, no matcher call.
  - `test_latin_name_matches_whole_words`: "egg" with Garlic Eggplant, Scrambled Eggs, Egg Fried Rice → Garlic Eggplant is not a candidate; the builder states in the report how "Eggs" is treated and pins it in this test.
  - `test_chinese_name_inside_two_titles`: "鱼" with 鱼香肉丝 and 清蒸鱼 → `choose` (or matcher), never written without a sure match (Review Focus 3).
  - `test_nameless_candidates_all_kept_with_plan`: 8 recent dishes over 3 plans, no card → all 8 candidates, each with `saved_on` of its plan and `on_card` false.
  - `test_nameless_candidates_card_first`: a card with 2 dishes → candidates are the card's, `on_card` true (today's rule: the card's dishes when the conversation has a card).
  - `test_recent_dish_in_two_plans_listed_once`: a dish in two recent plans appears once, with the newer plan's `saved_on` (Review Focus 5).
- [ ] **Step 2: Run them**, `python -m pytest tests/test_memory_apply.py tests/test_memory_matching.py -q`; the new tests fail.
- [ ] **Step 3: Implement.** `library_titles.find`: exact (case folded) → `single`; otherwise containing matches (Latin-script names by whole word; Chinese by containment as today) ranked by `rank_dishes` into `candidates` (≤ `MATCH_TOP_K`), so `_by_name` sends them to the matcher. `_dish_decision`'s `choose` candidates carry `saved_on` (ISO date or None) and `on_card`.
- [ ] **Step 4: Run** the two files and `tests/test_memory_chat.py tests/test_memory_api.py`; all pass.
- [ ] **Step 5: Hand the change to the controller** (the user commits): `fix: memory dish matching and full chooser`.

### Task 2: The reply matches the line states; a note does not ask to swap

Goals 2 and 5.

**Files:**
- Modify: `backend/minemydinner/memory/turns.py` (reply texts and a chooser of reply), `backend/minemydinner/agent/graph.py` (`other` node), `backend/minemydinner/memory/conflict.py` (`plan_conflicts`)
- Test: `backend/tests/test_memory_gate.py`, `backend/tests/test_memory_chat.py`

**Interfaces:**
- Produces: `memory_turn_reply(decisions: list[dict], locale: str) -> str` in `memory/turns.py`, used by `other` in place of today's `not_found_reply` / `memory_reply` choice (the conflict question still wins when `conflict_question` returns text). Exact copy:
  - a line in state `choose` → zh "记给哪道菜？请在下面选。", en "Which dish is it for? Choose below."
  - a line in state `offered` → zh "要记为过敏吗？请在下面确认。", en "Save it as an allergy? Confirm below."
  - both waiting → one reply naming both (the builder writes it, zh and en, and lists it in the report).
  - nothing waiting, nothing written, every line `known`, preference `same`, or `hint` → zh "这些之前都记过了。", en "I already had that." (changed after the browser check, 2026-12-05: "好的，之前已经记过了。" / "Got it, I already had that.") (a `hint`-only turn: the builder may keep "好的，记下了。" if the line's hint reads better with it, and says so).
  - every line `not_found` → today's `NOT_FOUND_REPLY`.
  - otherwise → today's `MEMORY_REPLY`.
- Produces: `plan_conflicts` asks about a dish only for a rating at or below `SWAP_MAX_SCORE` = 2; notes never add a `"dish"` conflict. Preference conflicts unchanged.

- [ ] **Step 1: Write the failing tests**: one per reply rule above, including `test_written_note_and_waiting_choice_gets_waiting_reply` (Review Focus 1) and `test_rating_and_allergy_offer_gets_offer_reply`; `test_note_on_card_dish_asks_nothing` (a note on a card dish → no conflict, reply "好的，记下了。"); `test_low_rating_on_card_dish_still_asks` (score 2 → "要把“X”换掉吗？").
- [ ] **Step 2: Run** `python -m pytest tests/test_memory_gate.py tests/test_memory_chat.py -q`; the new tests fail.
- [ ] **Step 3: Implement** `memory_turn_reply` and use it in `other`; drop the note branch from `plan_conflicts`.
- [ ] **Step 4: Run** both files plus `tests/test_memory_extraction.py`; all pass.
- [ ] **Step 5: Hand to the controller**: `fix: memory replies follow the line states`.

### Task 3: The diner card leaves lasting storage of a memory rule to the memory line

Goal 6.

**Files:**
- Modify: `backend/minemydinner/agent/diners.py` (`ProposedRule`, a marking helper), `backend/minemydinner/agent/graph.py` (`select_diners`), `backend/minemydinner/memory/turns.py` or `memory/apply.py` (rule targets of a turn), `frontend/src/components/DinerCard.tsx`, `frontend/src/lib/api.ts` (the proposed-rule type)
- Test: `backend/tests/test_agent_diners.py`, `backend/tests/test_memory_chat.py`, `frontend/src/components/DinerCard.test.tsx` (create if absent, else the existing card test file)

**Interfaces:**
- Produces: `ProposedRule.memory_line: bool = False` — true when the same turn's memory line extracted a rule with the same target (`_target`: allergen, ingredient id, folded text), in any state (`offered`, `confirmed`, `applied`, `known`).
- Produces: `memory_rule_targets(decisions: list[dict]) -> set[tuple[str | None, int | None, str | None]]`, the targets of a turn's `rule` and `allergy` decisions in `_target`'s shape.
- Produces: `mark_memory_rules(card: dict, targets: set[tuple]) -> dict`, setting `memory_line` on the user's own row's proposed rules (never a friend's or guest's).
- Consumes: `MemoryTurns.wait(thread_id, 0)` in `select_diners` (no extra wait: the gate already waited; a running or failed job gives None and the card is as today).
- Frontend: a proposed rule with `memory_line` true shows its tick (default ticked, as today) and no "存到档案" box; its answer sends `save: false`.

- [ ] **Step 1: Write the failing tests**
  - backend `test_allergy_offered_by_memory_keeps_meal_tick_without_save`: "我对花生过敏", no card, memory turn with an `offered` peanut allergy → the card's own row proposes the peanut allergy with `memory_line` true.
  - backend `test_card_without_memory_result_unchanged` (Review Focus 2): same message, no memory turn → `memory_line` false.
  - backend `test_memory_line_mark_skips_friends`: a friend's stated rule with the same target stays unmarked.
  - frontend `hides save box for a memory-line rule`: tick shown and ticked, no "存到档案" checkbox; a rule without the flag still has it.
- [ ] **Step 2: Run** them (backend pytest from `backend/`; frontend `npx vitest run src/components/DinerCard.test.tsx` in PowerShell from `frontend/`); they fail.
- [ ] **Step 3: Implement** the field, the two helpers, the call in `select_diners` for both `build_card` and `build_follow_up_card`, and the card's rendering.
- [ ] **Step 4: Run** `tests/test_agent_diners.py tests/test_diners_api.py tests/test_memory_chat.py` and the frontend card tests; all pass.
- [ ] **Step 5: Hand to the controller**: `fix: allergy asked once between card and memory line`.

### Task 4: Frontend — known note wording, the full chooser, one note-count map

Goals 1, 3 (frontend part) and 7.

**Files:**
- Modify: `frontend/src/components/MemoryNote.tsx`, `frontend/src/components/ChatPage.tsx`, `frontend/src/components/MessageList.tsx`, `frontend/src/components/PlanCard.tsx`, `frontend/messages/zh.json`, `frontend/messages/en.json`
- Test: `frontend/src/components/MemoryNote.test.tsx`, `frontend/src/components/PlanCard.test.tsx`, `frontend/src/components/ChatPage.test.tsx`

**Interfaces:**
- Consumes: Task 1's candidate shape (`saved_on`, `on_card`, both optional on old items).
- Produces: `PlanCard` takes `noteCounts: Record<string, number>` as a prop and no longer fetches; `ChatPage` owns the map: one `api.noteCounts` call for every recipe id on the conversation's cards when the conversation loads, and one call for the recipe ids a memory item touches when it arrives or a line changes (new item, undo, choose, confirm), merged into the map.
- Copy: known note zh "这条笔记之前记过了：{title}——{text}", en "Already noted: {title} — {text}". Recent-plan group label: the builder writes it (zh and en, with the plan's date) and lists it in the report.

- [ ] **Step 1: Write the failing tests**
  - `MemoryNote`: a `known` note renders the known copy, not "已记下笔记"; a chooser with 8 candidates renders all 8 and "都不是"; card candidates come first; recent candidates are grouped under their plan's date label; an old item without `saved_on` renders as a flat list.
  - `PlanCard`: renders "笔记 N" from the `noteCounts` prop and makes no counts request.
  - `ChatPage` (Review Focus 4): a loaded conversation with three cards makes one counts request; a memory event touching recipe 36 makes one request for `[36]` and every card holding 36 shows the new count.
- [ ] **Step 2: Run** `npx vitest run src/components/MemoryNote.test.tsx src/components/PlanCard.test.tsx src/components/ChatPage.test.tsx` (PowerShell, `frontend/`); the new tests fail.
- [ ] **Step 3: Implement**; remove `MAX_CANDIDATES`.
- [ ] **Step 4: Run** `npx vitest run`, `npx eslint .` and `npx next build` (PowerShell, `frontend/`); tests pass, lint has no errors, build succeeds (if Next.js stops on its "run next upgrade" advisory, rerun once; never run the upgrade).
- [ ] **Step 5: Hand to the controller**: `fix: memory chooser, known notes, shared note counts`.

### Task 5: Docs, carryover, fresh-database suite (controller with the user)

- [ ] **Step 1: Amend the T1.6 spec** (`docs/superpowers/specs/2026-12-03-phase-1-t1-6-memory-design.md`) with "Changed 2026-12-04" notes: 6.3 (a note no longer asks to swap), 6.4 step 2 (only an exact title is a single match; containing matches go to the matcher; Latin by whole word) and step 4 (every candidate shown, card first, recent dishes with their plan's date), 6.5 (the reply rules of Task 2; the card's "存到档案" left to the memory line). Update `docs/design.md` 7.1 where it describes these.
- [ ] **Step 2: Carryover** (`docs/phase-1-carryover.md`): close with a status line naming the commit, moved under the section's "Closed items": "A note that was already saved looks newly saved", "The dish chooser's candidates are not capped in the data", "A dish name matches inside a longer word", "Any note on a card dish asks to swap it" (mark it done for now; the complaint marker stays open as its own line under the `memory_v3` item), "The plan card's notes marker goes stale"; mark two-flow items 4 and 9 as fixed in this branch for their small-fix part (the split itself stays open). Add any deferred review findings from Tasks 1-4. Recount the counts table.
- [ ] **Step 3: Fresh-database suite**: create a scratch database with the vector extension, run the full backend suite against it, drop it.
- [ ] **Step 4: Browser check** on the check database (light and dark) with the user: the seven behaviours, including the peanut card and a long conversation's markers.
- [ ] **Step 5: Development-set rerun** (paid, user agreed; cost estimate first, about $0.02): `python -m minemydinner.evaluation.memory --cases eval_data/memory/cases_dev.yaml --runs 3` from `backend/` on the test database. Before running, check how a `choose` expectation scores a matcher-sure written dish (dev case `alias_egg_by_name_en` expects `choose: [32, 34, 38]`); if Task 1 changes what a correct answer looks like for a dev case, stop and bring the expectation change to the user (development set only). Record the round in `docs/memory-evaluation-history.md` against round 1.
- [ ] **Step 6: Hand to the controller**: `docs: T1.6 memory fixes`.
