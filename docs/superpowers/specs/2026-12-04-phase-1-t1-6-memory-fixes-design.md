# Phase 1 T1.6 memory fixes: design (short)

Date: 2026-12-04. Branch: `feat/phase-1-t1-6-memory-fixes` (from `main` at 9c6d32c, after T1.6 part one merged as PR #20).

## Intent

Seven small fixes found in the T1.6 part one browser check and final review, taken before the next memory prompt version and before part two. They fix what the user sees in the chat today: replies that say something was saved when it was not, a dish chooser that hides dishes, a note written to the wrong dish, a swap question after a good note, an allergy asked about twice, and a stale notes marker. All seven are in `docs/phase-1-carryover.md`, section "Deferred from Phase 1 T1.6 (memory, part one)".

## Goals

1. A note that was already saved says so: "这条笔记之前记过了：{title}——{text}" / "Already noted: {title} — {text}" (controller's call on the wording).
2. The reply to a feedback-only message matches what actually happened (user agreed 2026-12-04, spec 6.5 wording changes):
   - a line waits for a dish choice → "记给哪道菜？请在下面选。" / "Which dish is it for? Choose below.";
   - a line waits for an allergy confirmation → "要记为过敏吗？请在下面确认。" / "Save it as an allergy? Confirm below.";
   - both wait → one reply naming both (wording left to the builder);
   - nothing written and nothing waits, every line already known (`known`, preference `same`) → "好的，之前已经记过了。" / "Got it, I already had that.";
   - anything else that wrote something → "好的，记下了。" / "Got it." as today; all `not_found` keeps its reply.
   The reply is chosen by code from the line states; no model call.
3. The dish chooser shows every candidate (changed from "cap in the backend", controller's call 2026-12-04, agreed): a name-less message's candidates come from the conversation's card or the last 3 saved plans within 14 days, so they are already bounded; fuzzy matches stay at most 5 (`MATCH_TOP_K`). Card dishes come first; recent dishes are grouped by plan and labelled with the plan's date (the candidates carry `saved_on`). `MAX_CANDIDATES` in `MemoryNote.tsx` goes.
4. A name contained in a longer title is never written at once (spec 6.4 step 2 changes): only an exact title (case folded) is a single match. A containing match, even one, goes to the matching model (sure → written with the "你说的是…" hint; unsure → the user chooses; failure → the user chooses). For Latin-script names the containing match is by whole word ("egg" does not match "Eggplant"); the builder settles plurals ("egg" / "Eggs") and says how. After this, the development set is rerun once (user agreed; cost estimate first, about $0.02).
5. A note on a card dish no longer asks "要把“X”换掉吗？" (user agreed 2026-12-04, spec 6.3 wording changes). A rating of 2 or lower and a preference conflict still ask. This is temporary: the next memory prompt version marks a note as a complaint or not, and complaints may ask again then.
6. An allergy is asked about once (user agreed 2026-12-04): when the same turn's memory line extracted a rule of the user's own (offered, confirmed, applied or known), the diner card keeps that rule for this meal, checked by default as today, but without its "存到档案" box; lasting storage is decided only on the memory line. So the meal avoids the allergen before the user confirms, and the "save" question is asked once. Rules the memory line already wrote (restrictions, dislikes) are filtered by the card as today. The card reads the turn's memory result after the gate's wait (the job has finished or timed out by then); with no memory result the card behaves as today.
7. The plan cards' notes markers refresh when a memory line changes a note (a new memory item, undo, choose, confirm), without a reload (user 2026-12-04). Notes belong to the recipe, not to a card, so every card of the open conversation that holds that recipe refreshes, earlier cards included; cards without it do not, so a long conversation sends no burst of requests. Other conversations are not touched: they load fresh counts when opened. A note changed on the recipe page in another tab still shows only after a reload, as elsewhere in the app. Mechanism (user 2026-12-04): the chat page keeps one note-count map for the open conversation and the cards only read it; opening a conversation makes one counts request for every recipe on its cards (today each card makes its own), and each memory line change makes one request for the recipe ids it touched. So a conversation of any length costs one request to open and one per change. Frontend only: the counts endpoint already takes several ids, and memory items and line-action answers already carry the recipe ids.

## Non-goals

- No prompt changes (`memory_v2`, `match_v1`, `conflict_v1` and all planning prompts are frozen); no new prompt versions.
- Not the two-flow split, the turn record, notes for planning, or `memory_v3` (later steps, in the carryover).
- No other carryover items, unless one is a one-line change in a file this plan already edits and the plan lists it.

## Anti-goals

- No code that guesses what the user meant beyond today's rules: the reply in goal 2 and the card in goal 6 read the line states, never the words.
- The meal must never lose an allergy it has today: goal 6 removes only the "save" box, never the "use for this meal" check.

## Constraints

- The prompt-version rule, the git rule (the user commits), the language rule, the secrets rule, and the check-database rule as in earlier plans.
- Every new UI string in zh and en; T1.9b UI rules.
- Frontend tests, lint and build through PowerShell from `frontend/`; backend tests with the interpreter in `.vscode/settings.json`; the suite also on a fresh empty database.
- Spec `docs/superpowers/specs/2026-12-03-phase-1-t1-6-memory-design.md` 6.3, 6.4 and 6.5 are amended in this branch ("Changed 2026-12-04" notes), and design.md 7.1 where it describes these behaviours.
- Each fixed carryover item is closed with a status line naming the commit; the counts table is recounted.

## Approaches

- **Chosen: fix each item in code, where it lives today.** The fixes read states code already has (line states, the turn's memory result, title matches), so code decides them exactly and cheaply.
- Not chosen: let a model write the reply or judge the card's duplicates. It would add uncertainty and an evaluation round to things code can decide from known states.
- Not chosen: wait for part two for goal 4. It writes notes to the wrong dish today and does not depend on the two-flow split.

## Left to the builder

- Task order and size (the plan).
- The reply when several states mix (goal 2, "both wait"), within the rules above.
- Plural handling for Latin whole-word matching (goal 4).
- How the chooser groups and labels recent dishes (goal 3), within the T1.9b rules.
- How the card learns which rules the memory line extracted (goal 6), as long as it needs no model call and no extra wait.

## Checks

- Unit and API tests for each goal, including: an allergy said with no card keeps "use for this meal" on the card and has no "存到档案"; "鱼太咸了" with only 鱼香肉丝 containing "鱼" writes nothing before a choice or a sure match; a good note on a card dish asks nothing.
- Browser check on the check database (light and dark): the seven behaviours.
- Development-set rerun after goal 4, recorded as a round in `docs/memory-evaluation-history.md`.
