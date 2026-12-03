# Phase 1 T1.9b UI Polish Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One set of design rules (type, spacing, buttons, cards, notices, colours) used by every page and readable in light and dark mode, a development-only style overview page, and the wrong-state and notice fixes of the spec.

**Architecture:** CSS custom properties (tokens) and shared component classes in split style files; a shared `Notice` component with inline SVG icons; pages moved onto the rules in five batches with a browser check after each. Two backend changes (saved-card fingerprint match; `shopping_lists.ever_confirmed`, migration 0011) support the state fixes.

**Tech Stack:** Next.js App Router, next-intl, plain CSS, Vitest; FastAPI, SQLAlchemy 2, Alembic, PostgreSQL.

**Spec:** `docs/superpowers/specs/2026-12-02-phase-1-t1-9b-ui-polish-design.md`

## Global Constraints

- Tokens exactly as spec 6.1: `--fs-xs` 0.75rem, `--fs-sm` 0.875rem, `--fs-md` 1rem, `--fs-lg` 1.125rem, `--fs-xl` 1.5rem; `--sp-1` 0.25rem, `--sp-2` 0.5rem, `--sp-3` 0.75rem, `--sp-4` 1rem, `--sp-5` 1.5rem; radius controls 6px, notices 8px, cards 10px; control height 2.25rem, small 1.75rem; notice colours light info `#2563eb`, warning `#b45309`, danger `#b42323`, success `#2f6f4f`, dark info `#7aa7f7`, warning `#f5b547`, danger `#f17b7b`, success `#6cc497` (adjust only if a contrast check fails; body text ≥ 4.5:1).
- After the batch that moves a file, that file uses no raw font size, padding/margin/gap value or colour outside the tokens (except `0`, borders of 1px, and layout widths).
- Dark mode follows the system (`prefers-color-scheme`); no switch. The language switch stays in place.
- Notices per spec 6.2: neutral box, 1px border, 4px left bar, drawn icon; error and warning start with "出错"/"警告" ("Error"/"Warning"); info and success show icon and text only; inside a card a notice uses the page background. Inline lines (field- or person-level) use icon, colour and leading word without the box.
- Restyling never changes what a control does. Existing tests keep passing; a test that pins a class name may change with it; a test pinning behaviour keeps its meaning.
- Only `frontend/` changes, except Task 3 (backend and migration 0011).
- Every new string has zh and en copies; Chinese uses “”.
- No new packages (npm or Python). If one seems needed, stop and ask.
- Frontend tests, lint and build run through the PowerShell tool from `frontend/` (`npm test`, `npm run lint`, `npm run build`); vitest fails under Git Bash. `npm run build` may stop once on the known Next.js advisory; rerun once; never run `next upgrade`.
- Backend: interpreter at `python.defaultInterpreterPath` in `.vscode/settings.json`, pytest from `backend/`; tests use only the test database. Never touch `.env`.
- Implementers never start, stop or use servers on 3000, 3400, 8000 or 8100; browser checks are run by the controller with the user on a separate check database.
- Git: the user does every repository-changing git command; implementers never run `git add`/`git commit`; commit messages are one short line.
- Subagents never open `docs/private/`, `scenarios_*heldout*.yaml`, or grep/glob `backend/eval_data`.
- Deferred review findings go into `docs/phase-1-carryover.md`, section "Deferred from Phase 1 T1.9b (UI polish)", with status tags.

## Copy for the user to check (before Task 6)

| Key / place | zh | en |
|---|---|---|
| `errors.network` (changed) | 网络连接出了问题，请重试。 | The connection failed. Please try again. |
| Plan delete refused (`errors.conversation_exists`, new) | 这个对话还在，方案不能删除。 | This conversation still exists, so the plan can't be deleted. |
| Notice leading words | 出错 / 警告 | Error / Warning |
| English unit plurals | — | piece/pieces, stalk/stalks, spoon/spoons; tbsp, tsp, g, ml unchanged |

## Review Focus

1. **Dark mode on every element a page uses**, not just the overview page: a page-specific rule left with a raw colour shows light-on-light or dark-on-dark. Pinned by the Task 1 colour-literal check and each batch's browser check.
2. **A restyle that changes behaviour** (a button losing `type="button"`, a disabled state lost, a hidden element shown). Covered by the existing behaviour tests run in every batch.
3. **A backend 500 shown as a network problem.** Only a request that never reached the backend may show the network text. Pinned in Task 6 (`a backend 500 keeps the generic message`).
4. **`saved` marking a reply saved whose card differs only in fields the fingerprint ignores.** The fingerprint is the one saving already uses, so "same fingerprint" means "saving again would change nothing". Pinned in Task 3.
5. **A queued write dropped silently.** After `stale_list` the stale notice must show. Pinned in Task 5.

---

### Task 1: Split the styles, add tokens, notice component and the overview page

**Files:**
- Create: `frontend/src/app/styles/tokens.css`, `base.css`, `components.css`, and one file per area (`chat.css`, `import-review.css`, `library.css`, `inventory.css`, `people.css`, `dictionary.css`); `frontend/src/app/globals.css` becomes imports only (or the root layout imports the files).
- Create: `frontend/src/components/Notice.tsx` (+ test), `frontend/src/app/[locale]/dev/styles/page.tsx` (+ test).
- Test: `frontend/src/app/styles/styles.test.ts` (a source scan).

**Interfaces:**
- Produces: `Notice({ kind: "info" | "warning" | "error" | "success", inline?: boolean, role?: "alert" | "status", children })` — renders the box (or the inline line) with the icon and, for error/warning, the leading word from `messages` (`notice.error`, `notice.warning`); class names `notice notice-{kind}` (+ `notice-inline`).
- Produces: component classes for buttons (`btn` default = secondary, `btn-primary`, `btn-text`, `btn-danger`, `btn-danger-text`, modifier `btn-small`), `card`, `field` — exact names the implementer's, recorded in the report for later tasks.

- [ ] **Step 1: Move rules into the area files without changing any rule** (a pure move; the built CSS is the same set of rules). Run `npm test` and `npm run build`: unchanged.
- [ ] **Step 2: Write failing tests:** `Notice` renders each kind with its icon (an `svg` with an accessible name or `aria-hidden` plus text), the leading word only for error/warning, `notice-inline` without the box; the overview page renders every token sample and returns `notFound()` when `process.env.NODE_ENV === "production"`; `styles.test.ts` fails on any hex/rgb colour literal outside `tokens.css` (allow-list per file shrinks as batches land; Task 1 lists every current offender).
- [ ] **Step 3: Implement `tokens.css` (spec 6.1, light and dark), the component classes (spec 6.2), `Notice`, the overview page.** Existing pages keep their look in this task.
- [ ] **Step 4: `npm test`, `npm run lint`, `npm run build`** → all pass.
- [ ] **Step 5: Commit (the user runs it)** — `git commit -m "style: tokens, notice component, style overview page"`

---

### Task 2: Batch 1 — base elements and the shared frame

**Files:** `base.css`, `components.css`, the root layout, `MainNav.tsx`, `LanguageSwitcher.tsx`, the home page shell, their tests.

- [ ] **Step 1:** Base elements (`body`, headings, links, `button`, `input`, `select`, `textarea`) take the tokens; the global `button` becomes the secondary button; existing variant classes map onto the component classes. Top nav and language switch use tokens (place unchanged; the phone rule from T1.9 stays).
- [ ] **Step 2:** Shrink the colour-literal allow-list for these files to empty; `npm test`, lint, build pass.
- [ ] **Step 3 (controller with the user):** browser check of the frame and the overview page, light and dark.
- [ ] **Step 4: Commit** — `git commit -m "style: base elements and frame on tokens"`

---

### Task 3: Backend — saved-card match and `ever_confirmed`

**Files:** `backend/minemydinner/api/chat.py` (`_saved_replies`), `backend/minemydinner/agent/saving.py` (`list_view`), `backend/minemydinner/api/saved_plans.py` (confirm), `backend/minemydinner/models/planning.py`, `backend/migrations/versions/0011_shopping_list_ever_confirmed.py`, tests in `backend/tests/test_saved_plans_api.py` / `test_chat_api.py`.

**Interfaces:**
- Produces: `GET /api/chat/threads/{id}` `saved` also has an entry `{plan_id, current: true}` for every reply whose card fingerprint (`card_fingerprint`) equals a saved plan's current card fingerprint (shape unchanged).
- Produces: `shopping_lists.ever_confirmed` (bool, not null, default false; confirm sets true; never reset); migration 0011 backfills `ever_confirmed = confirmed`; `list_view` returns `ever_confirmed`.

- [ ] **Step 1: Failing tests:** a change turn that keeps the plan → the new reply is in `saved` with `current: true`; a reply whose card differs → not marked; confirm sets `ever_confirmed`, an edit after it keeps it true while `confirmed` turns false; `list_view` returns it.
- [ ] **Step 2: Implement; run the touched files, then the full backend suite.**
- [ ] **Step 3: Commit** — `git commit -m "feat: saved-card match and ever_confirmed"`

---

### Task 4: Batch 2a — the chat page on the rules

**Files:** `chat.css`, `ChatPage.tsx`, `ConversationSidebar.tsx`, `MessageList.tsx`, `Composer.tsx`, `PlanCard.tsx`, `PlanEditor.tsx`, `DinerCard.tsx`, `ShoppingList.tsx`, `PlansView.tsx`, `AllergenNotice.tsx`, `AllergenResolvePanels.tsx`, `KeepingNote.tsx`, their tests.

- [ ] **Step 1:** Move every chat-area rule onto tokens and component classes; replace hard-coded reds (conflict edge, confirmation boxes) with variables; replace notice markup with `Notice`.
- [ ] **Step 2:** Allow-list for `chat.css` empty; `npm test`, lint, build pass.
- [ ] **Step 3 (controller with the user):** browser check of the chat page, light and dark.
- [ ] **Step 4: Commit** — `git commit -m "style: chat page on tokens"`

---

### Task 5: Wrong states in the chat page (spec 6.6 items 1-5, 7)

**Files:** `PlanCard.tsx`, `ShoppingList.tsx`, `lib/shopping.ts`, `lib/chat.ts` (types), `DinerCard.tsx`, `messages/en.json` (unit plurals), tests.

- [ ] **Step 1: Failing tests:**
  - a card marked `saved.current` by fingerprint shows no "已保存的是之前的版本" line and no "保存这一版";
  - after reload, a list with `ever_confirmed` true and `confirmed` false reads "有未确认的修改";
  - a `stale_list` refusal drops the queued confirm (no confirm request is sent), shows the stale notice and reloads the list;
  - clearing a line's amount restores the generated amount and the line is not `edited`;
  - English amounts read "1 piece", "2 pieces", "2 stalks", "1 tbsp";
  - the diner card's Confirm follows the typed total; a typed negative becomes 0.
- [ ] **Step 2: Implement.** Use ICU plural forms in `en.json` `unit.*` for piece, stalk, spoon.
- [ ] **Step 3: `npm test`, lint, build.**
- [ ] **Step 4: Commit** — `git commit -m "fix: saved line, list status, stale confirm, amounts, plurals, diner total"`

---

### Task 6: Notices (spec 6.7)

Before dispatch, the controller confirms the "Copy for the user to check" table with the user.

**Files:** `lib/errors.ts`, `lib/chat.ts`, `lib/api.ts` (`call`), `ChatPage.tsx`, `PlanCard.tsx`, `PlansView.tsx`, `PeopleManager.tsx` / `RuleFields.tsx` (rule editor), `messages/*.json`, tests.

- [ ] **Step 1: Find out what the Next.js rewrite proxy returns when the backend is unreachable** (status and body; for example by unit-testing `call` against the shapes Next documents, or by reading Next's proxy code in `node_modules/next`). Record it in the report. Rule (spec 6.7.2): `fetch` throws, or a 5xx whose body is not JSON with an API `code` and that matches the proxy's failure shape → `ApiError(…, "network")`; a backend 500 (FastAPI's own body) keeps `unknown`. If the proxy's failure cannot be told apart from a backend 500, stop and report.
- [ ] **Step 2: Failing tests:** fetch failure → network text; the proxy failure shape → network text; a backend 500 keeps the generic message; a stale card refusal and a save refused `thread_busy` show one notice, in the card; plans view 409 `conversation_exists` → its own text; 404 → reload, no notice; a refused diet word shows in the person's warning line; every notice uses `Notice`.
- [ ] **Step 3: Implement; `npm test`, lint, build.**
- [ ] **Step 4: Commit** — `git commit -m "fix: one notice per refusal, network and plan-delete notices"`

---

### Task 7: Reproduce spec 6.6 item 6 (report only)

**Files:** none changed (a scratch test may be written and removed).

- [ ] **Step 1:** Reproduce "an older card with `saved.current` false shows the earlier version's text" (carryover, plan 3c Task 6) on the current code, after Tasks 3 and 5. Report: the steps, what is shown, what the card's data holds, and the candidate fixes.
- [ ] **Step 2:** The controller brings the report to the user; a fix becomes a task only if the user decides one, else the item stays open.

---

### Task 8: Batch 3 — import and review

**Files:** `import-review.css`, `ImportForm.tsx`, `ReviewQueue.tsx`, `ReviewForm.tsx`, `IngredientReviewRow.tsx`, `CookwareReviewRow.tsx`, `SourcePanel.tsx`, `ScreenshotPreview.tsx`, `EntryTypeFields.tsx`, their tests.

- [ ] Same steps as Task 4 (tokens, `Notice`, empty allow-list, tests/lint/build, browser check, commit `style: import and review on tokens`). Warn the user before the browser check: a reload loses unsaved review drafts.

---

### Task 9: Batch 4 — library and recipe page

**Files:** `library.css`, `RecipeLibrary.tsx`, `RecipePage.tsx`, `RecipeDetail.tsx`, `RecipeToggles.tsx`, `PagedList.tsx`, `Pager.tsx`, `ListSearch.tsx`, their tests.

- [ ] Same steps as Task 4; commit `style: library on tokens`.

---

### Task 10: Batch 5 — inventory, people, dictionary

**Files:** `inventory.css`, `people.css`, `dictionary.css`, `InventoryManager.tsx`, `PeopleManager.tsx`, `RuleFields.tsx`, `AllergenPicker.tsx`, `DictionaryManager.tsx`, `DictionaryBrowser.tsx`, `DictionarySearch.tsx`, `EditIngredient.tsx`, `Tabs.tsx`, `ConfirmDelete.tsx`, their tests.

- [ ] Same steps as Task 4; afterwards the colour-literal allow-list is empty for every style file; commit `style: inventory, people and dictionary on tokens`.

---

### Task 11: Docs and checks

**Files:** `docs/phase-1-carryover.md`, `docs/design.md`.

- [ ] **Step 1:** Close the carryover items the spec names (status lines); record deferred findings in "Deferred from Phase 1 T1.9b (UI polish)"; add to the T1.9 row of `docs/design.md` what T1.9b delivered.
- [ ] **Step 2 (controller):** the full backend suite on a fresh empty database; a final light-and-dark browser pass over every page with the user.
- [ ] **Step 3 (controller, with the user's approval):** migrate the real database to 0011 (back it up first).
- [ ] **Step 4: Commit** — `git commit -m "docs: T1.9b UI polish"`
