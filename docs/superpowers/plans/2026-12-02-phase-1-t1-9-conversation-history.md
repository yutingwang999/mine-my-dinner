# Phase 1 T1.9 Conversation History Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A ChatGPT-style chat page with a conversation list (open, rename, delete), a "方案和清单" view of every saved plan and its list, a note on how conversations are kept, the delete-friend hint, and a plan-card line that follows the diner card's answer.

**Architecture:** A new `conversations` table (one row per thread: title, created and updated times) is written when a thread's first message arrives and touched by every later user action. New endpoints list, rename and delete conversations (deletion removes checkpoints and list drafts, keeps saved plans, confirmed lists and planning records) and list and delete saved plans. The frontend gains a sidebar beside the existing chat and a plans view in the main area.

**Tech Stack:** FastAPI, SQLAlchemy 2, Alembic, LangGraph checkpointer (PostgreSQL), PostgreSQL; Next.js (App Router), next-intl, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-02-phase-1-t1-9-conversation-history-design.md`

## Global Constraints

- Product behaviour outside the spec does not change: planning, revision, saving and the list keep their rules. No prompt changes, no evaluation rounds, no paid model calls.
- Conversation deletion removes only: the thread's unconfirmed `shopping_lists` rows, its checkpoints (`delete_thread`), its `conversations` row. It keeps `meal_plans`, `meal_plan_items`, confirmed `shopping_lists`, `planning_runs`, `llm_calls`.
- Title: the first message with whitespace runs collapsed to one space and trimmed, cut to 20 characters with "…" appended when cut; empty → "新对话" (zh) / "New conversation" (other locales). Rename: trimmed, 1–60 characters.
- No compatibility branch for threads without a `conversations` row: such threads are simply not listed (the real database's old threads are backed up and cleared by the controller with the user, Task 7).
- Every new UI string has zh and en copies in `frontend/messages/zh.json` and `en.json`. The language switch stays on the right of the top navigation.
- Repository files in English, except Chinese UI copy and Chinese test text.
- Python: the interpreter at `python.defaultInterpreterPath` in `.vscode/settings.json` (read it each time); run pytest from `backend/`. No new Python or npm packages; if one seems needed, stop and ask.
- Frontend tests, lint and build run from PowerShell in `frontend/` (`npm test`, `npm run lint`, `npm run build`); Vitest fails collection under Git Bash.
- Tests use only the test database. Never read or touch `.env` files.
- Git: the user does every git command that changes the repository. Implementers never run `git add` or `git commit`; at a commit step the controller gives the user the commands. Commit messages are one short subject line.
- Subagents never open `scenarios_*heldout*.yaml`, `docs/private/heldout-requests.md` or anything under `docs/private/`, and never grep or glob `backend/eval_data` broadly.
- Deferred review findings go into `docs/phase-1-carryover.md`, section "Deferred from Phase 1 T1.9 (conversation history)", with status tags.

## Review Focus

1. **A conversation deleted while its run is streaming.** The delete must wait on the thread lock and refuse with 409 `thread_busy`, deleting nothing. Pinned in Task 2 (`test_delete_refuses_a_busy_thread`).
2. **A list confirmed, then edited, then the conversation deleted.** The edit made it unconfirmed, so it is deleted as a draft (spec 6.2). Pinned in Task 2 (`test_delete_removes_an_edited_confirmed_list_as_a_draft`).
3. **Activity on a thread that has no row** (a thread made before this change, or a button pressed on an empty thread). Touching must not create a row without a first message, and must not fail. Pinned in Task 1 (`test_touch_without_a_row_does_nothing`).
4. **Deleting the conversation that is open.** The page must not keep posting to the deleted thread: it opens a fresh conversation. Pinned in Task 4 (`deleting the open conversation starts a new one`).
5. **A saved plan whose list row is gone, or whose conversation was deleted before its list was confirmed.** The view shows the dishes and "清单没确认，已随对话删除", no copy or expand, and 🗑. Pinned in Task 5 (`a deleted conversation with no list shows only the dishes`).

---

### Task 1: The `conversations` table and activity recording

**Files:**
- Create: `backend/migrations/versions/0010_conversations.py` (revision `'0010'`, down_revision `'0009'`)
- Modify: `backend/minemydinner/models/agent.py` (add `Conversation`; export it from `minemydinner/models/__init__.py`)
- Create: `backend/minemydinner/agent/conversations.py`
- Modify: `backend/minemydinner/api/chat.py` (`post_message`, `resume`), `backend/minemydinner/api/plan_edits.py` (`_edit`), `backend/minemydinner/api/saved_plans.py` (`save_plan`, `_write_list`)
- Test: `backend/tests/test_conversations.py`

**Interfaces:**
- Produces:
  - `Conversation` model: `thread_id: str` (Text, primary key), `title: str` (Text, not null), `created_at`, `updated_at` (both `DateTime(timezone=True)`, server default `now()`, not null).
  - `conversation_title(text: str, locale: str) -> str` (rules in Global Constraints).
  - `record_activity(session: Session, thread_id: str, first_message: str | None = None, locale: str = "en") -> None`: with `first_message` given and no row yet, inserts a row (title from `conversation_title`); with a row, sets `updated_at` to now; with no row and no `first_message`, does nothing. Flushes; the caller commits.

- [ ] **Step 1: Write the failing tests**

```python
def test_title_collapses_whitespace_and_cuts_at_20():
    assert conversation_title("  周五  四个人\n吃饭 ", "zh") == "周五 四个人 吃饭"
    text = "周五四个人吃饭，一个人不吃羊肉，另一个人吃素"
    assert conversation_title(text, "zh") == text[:20] + "…"

def test_empty_title_by_locale():
    assert conversation_title("   ", "zh") == "新对话"
    assert conversation_title("", "en") == "New conversation"

def test_first_message_creates_the_row(session): ...  # record_activity with first_message → one row, title set
def test_later_activity_moves_updated_at_only(session): ...  # title unchanged, updated_at later
def test_touch_without_a_row_does_nothing(session): ...  # no row created, no error

def test_posting_a_message_creates_the_conversation(chat_env, client): ...
    # POST /threads, POST /threads/{id}/messages {"text": "周五四个人吃饭"} → row with that title
def test_each_action_moves_updated_at(...): ...
    # one test per action, each asserting updated_at moved: resume, a plan edit (remove),
    # plan save, list PUT, list confirm. Reuse the fixtures of test_chat_api.py,
    # test_plan_edits_api.py and test_saved_plans_api.py (import them as those files do).
```

To compare times inside one test transaction (where `now()` does not move), set the row's `updated_at` to a fixed past time before the action and assert it is later afterwards.

- [ ] **Step 2: Run them to see them fail**

Run: `<python> -m pytest tests/test_conversations.py -q`
Expected: FAIL (import errors).

- [ ] **Step 3: Implement the migration, the model, `conversations.py`, and the calls**

- `post_message`: `record_activity(session, thread_id, body.text, body.locale)` and commit, before the stream starts (add a `SessionDep` parameter).
- `resume`, `_edit`, `save_plan`, `_write_list`: `record_activity(session, thread_id)` inside the work that already commits (after a successful write; a refused action does not count).
- Upgrade the test database by running the suite (the `engine` fixture runs `alembic upgrade head`).

- [ ] **Step 4: Run the tests**

Run: `<python> -m pytest tests/test_conversations.py tests/test_chat_api.py tests/test_plan_edits_api.py tests/test_saved_plans_api.py -q`
Expected: all pass.

- [ ] **Step 5: Full suite, then commit (the user runs it)**

Run: `<python> -m pytest -q` → all pass.
```bash
git add backend/
git commit -m "feat: conversations table and activity"
```

---

### Task 2: Conversation endpoints

**Files:**
- Create: `backend/minemydinner/api/conversations.py` (router registered in `main.py`)
- Test: `backend/tests/test_conversations_api.py`

**Interfaces:**
- Consumes: `Conversation`, `record_activity` (Task 1); `thread_lock` (`api/thread_locks.py`); `get_chat_runtime` (`api/chat.py`).
- Produces:
  - `GET /conversations` → `[{"thread_id": str, "title": str, "updated_at": iso str}]`, newest `updated_at` first.
  - `PATCH /conversations/{thread_id}` body `{"title": str}` → the row as above; 422 `invalid_title` outside 1–60 characters after trimming; 404 `not_found`.
  - `DELETE /conversations/{thread_id}` → 204; 409 `thread_busy`; 404 `not_found`.
  - `delete_conversation(session: Session, checkpointer, thread_id: str) -> None` in `agent/conversations.py`: the deletion order of spec 6.2 (drafts, then `checkpointer.delete_thread(thread_id)`, then the row); commits.

- [ ] **Step 1: Write the failing tests**

```python
def test_list_is_newest_first(client, session): ...
def test_rename_trims_and_keeps_updated_at(client, session): ...
def test_rename_refuses_an_empty_or_long_title(client, session): ...  # "  " and 61 chars → 422
def test_unknown_thread_is_404(client): ...  # PATCH and DELETE
def test_delete_keeps_plans_confirmed_lists_and_records(...):
    # a thread with two saved plans: one list confirmed, one draft; a planning_runs row and an
    # llm_calls row with its thread_id. After DELETE: both meal_plans rows, their items and the
    # confirmed list remain; the draft list row is gone; planning_runs and llm_calls rows remain;
    # the conversations row is gone; the checkpointer has no checkpoint for the thread.
def test_delete_removes_an_edited_confirmed_list_as_a_draft(...): ...
def test_delete_refuses_a_busy_thread(...):
    # hold thread_lock(thread_id) in the test (patch LOCK_WAIT_SECONDS to a small value);
    # DELETE → 409 thread_busy and nothing deleted
```

Build saved plans the way `test_saved_plans_api.py` does (through the chat and the save endpoint), so the rows are real.

- [ ] **Step 2: Run them to see them fail**

Run: `<python> -m pytest tests/test_conversations_api.py -q` → FAIL (404 on the routes).

- [ ] **Step 3: Implement the router and `delete_conversation`**

The checkpointer is `runtime.graph.checkpointer`.

- [ ] **Step 4: Run the tests** → all pass.

- [ ] **Step 5: Full suite, then commit (the user runs it)**

```bash
git add backend/
git commit -m "feat: list, rename and delete conversations"
```

---

### Task 3: Saved-plan endpoints

**Files:**
- Create: `backend/minemydinner/api/plan_history.py` (router registered in `main.py`)
- Test: `backend/tests/test_plan_history_api.py`

**Interfaces:**
- Consumes: `list_view` (`agent/saving.py`), `Conversation` (Task 1).
- Produces:
  - `GET /saved-plans` → newest `confirmed_at` first: `[{"plan_id": int, "saved_at": iso str, "headcount": int | None, "titles": [str], "list_state": "confirmed" | "draft" | "none", "preview": [str], "item_count": int, "thread_id": str, "conversation_exists": bool}]`. `headcount` from `constraints["headcount"]`; `preview` the first three items as one display string each (names joined by "/", then the amounts of their parts as the list shows them; empty when `list_state` is `none`); `item_count` 0 when `none`.
  - `GET /saved-plans/{plan_id}/list` → `list_view(session, plan_id)`; 404 `not_found` when it is None. Works whether or not the conversation exists.
  - `DELETE /saved-plans/{plan_id}` → 204; 409 `conversation_exists` while a `conversations` row has its `thread_id`; 404 `not_found`.

- [ ] **Step 1: Write the failing tests**

```python
def test_saved_plans_are_newest_first_with_state_and_preview(...): ...
    # two saved plans in one conversation: one confirmed list, one draft →
    # list_state, titles in order, headcount, preview length <= 3, item_count, conversation_exists True
def test_a_deleted_conversation_shows_as_not_existing(...): ...  # after DELETE /conversations/{id}
def test_a_plan_whose_draft_was_deleted_has_no_list(...): ...  # list_state "none", preview [], 0
def test_list_endpoint_works_after_the_conversation_is_deleted(...): ...
def test_plan_delete_is_refused_while_the_conversation_exists(...): ...  # 409
def test_plan_delete_removes_items_and_list(...): ...
    # after the conversation is deleted: DELETE → 204; no meal_plans, meal_plan_items or
    # shopping_lists row for it
def test_a_deleted_plan_no_longer_counts_as_recently_cooked(...): ...
    # use the function planning uses for recently cooked dishes (find it from
    # `exclude_recent_days` in `planning/`); the deleted plan's recipe is no longer in it
```

- [ ] **Step 2: Run them to see them fail** → FAIL.
- [ ] **Step 3: Implement the router.**
- [ ] **Step 4: Run the tests** → all pass.
- [ ] **Step 5: Full suite, then commit (the user runs it)**

```bash
git add backend/
git commit -m "feat: saved plans list and delete"
```

---

### Task 4: Chat page sidebar

**Files:**
- Create: `frontend/src/components/ConversationSidebar.tsx`, `frontend/src/components/ConversationSidebar.test.tsx`, `frontend/src/components/KeepingNote.tsx`
- Create: `frontend/src/lib/history.ts` (API helpers and the grouping function), `frontend/src/lib/history.test.ts`
- Modify: `frontend/src/components/ChatPage.tsx` (layout; picking, new conversation, deletion of the open one), its CSS, `frontend/messages/zh.json`, `frontend/messages/en.json`

**Interfaces:**
- Consumes: the endpoints of Tasks 2 and 3.
- Produces (in `lib/history.ts`):
  - `type Conversation = { thread_id: string; title: string; updated_at: string }`
  - `listConversations(): Promise<Conversation[]>`, `renameConversation(id: string, title: string): Promise<Conversation>`, `deleteConversation(id: string): Promise<void>` (throws `ApiError` as `lib/chat.ts` helpers do)
  - `groupConversations(items: Conversation[], now: Date): { key: "today" | "yesterday" | "week" | "older"; items: Conversation[] }[]`: by the browser's local date; "week" is 2–7 days before today; empty groups left out; order kept.
  - `ChatPage` exposes a way for the plans view (Task 5) to open a conversation by id (a callback prop of the view).

- [ ] **Step 1: Write the failing tests**

```ts
// history.test.ts
it("groups by local day", () => { /* today, yesterday, 3 days ago, 10 days ago → four groups */ });
it("leaves out empty groups", ...);

// ConversationSidebar.test.tsx
it("lists conversations under their group with the open one highlighted", ...);
it("renames inline: Enter saves, Escape cancels", ...);
it("asks before deleting and names what is kept", ...);  // dialog text from messages
it("shows thread_busy as a notice and keeps the row", ...);
it("opens the keeping note from the sidebar and from the delete dialog", ...);
// ChatPage.test.tsx (extend)
it("picking a conversation loads it and stores its id", ...);
it("deleting the open conversation starts a new one", ...);
it("a new conversation appears in the list after its first message", ...);
```

- [ ] **Step 2: Run them to see them fail**

Run (PowerShell, `frontend/`): `npm test -- history ConversationSidebar ChatPage` → FAIL.

- [ ] **Step 3: Implement**

Layout per spec 6.3 (sidebar: ✏️ 新对话, 🧾 方案和清单, groups, ⓘ 对话怎么保存). The existing "新对话" button in the composer moves to the sidebar. Delete dialog and the note's text are spec 6.3 and 6.5 verbatim (zh), with matching en copy. At phone width (≤ 768 px) the sidebar folds into a ☰ button and opens over the page. Reuse `ConfirmDelete` or the app's dialog pattern if it fits.

- [ ] **Step 4: Run the tests, lint and build**

`npm test`, `npm run lint`, `npm run build` → all pass.

- [ ] **Step 5: Commit (the user runs it)**

```bash
git add frontend/
git commit -m "feat: conversation sidebar"
```

---

### Task 5: The plans-and-lists view

**Files:**
- Create: `frontend/src/components/PlansView.tsx`, `frontend/src/components/PlansView.test.tsx`
- Modify: `frontend/src/lib/history.ts` (saved-plan helpers), `frontend/src/components/ChatPage.tsx` (show the view when "方案和清单" is picked), `frontend/src/components/ShoppingList.tsx` only to export what the read-only list and the copy need (for example `shoppingText`), messages files

**Interfaces:**
- Consumes: `GET /saved-plans`, `GET /saved-plans/{id}/list`, `DELETE /saved-plans/{id}` (Task 3); the open-conversation callback (Task 4).
- Produces in `lib/history.ts`: `type SavedPlan` (the Task 3 entry), `listSavedPlans()`, `savedPlanList(planId: number): Promise<ListView>`, `deleteSavedPlan(planId: number): Promise<void>`.

- [ ] **Step 1: Write the failing tests**

```ts
it("a confirmed plan with its conversation has expand, copy and back to the conversation", ...);
it("an unconfirmed plan has expand and '回到对话确认 →', no copy", ...);
it("a deleted conversation shows '对话已删除' in the link's place and a delete button", ...);
it("a deleted conversation with no list shows only the dishes", ...);  // "清单没确认，已随对话删除", only 🗑
it("expand shows the list read only, grouped by category", ...);
it("copy writes the same text the chat's confirm copies", ...);  // compare with shoppingText
it("delete asks with the recently-cooked warning, then removes the card", ...);
it("shows the empty line when there are no plans", ...);
it("back to the conversation opens it", ...);
```

- [ ] **Step 2: Run them to see them fail** → FAIL.
- [ ] **Step 3: Implement per spec 6.4** (card shape, status "✓ 已确认" / "未确认", preview line "要买：…（共 N 样）", texts verbatim in zh with en copies).
- [ ] **Step 4: Run the tests, lint and build** → all pass.
- [ ] **Step 5: Commit (the user runs it)**

```bash
git add frontend/
git commit -m "feat: plans and lists view"
```

---

### Task 6: The plan card's others line and the delete-friend hint

**Files:**
- Modify: `backend/minemydinner/agent/plan_card.py` (the card carries `others_answer` next to `others`), its test file (`backend/tests/test_plan_card.py`)
- Modify: `frontend/src/components/PlanCard.tsx` (line near 200-211), `frontend/src/components/PlanCard.test.tsx`, `frontend/src/lib/chat.ts` (card type), `frontend/src/components/PeopleManager.tsx`, messages files

**Interfaces:**
- Produces: plan card field `others_answer: "none" | "unsure" | null`; messages `dinersLineOthersNone` ("按{names}排除，另外 {count} 人没有忌口") and `dinersOthersOnlyNone` ("另外 {count} 人没有忌口"), en copies.

- [ ] **Step 1: Write the failing tests**

```python
def test_card_carries_the_others_answer(...): ...  # settled others_answer "none" → card "none"
```
```ts
it("others answered 'none' read as no limits", ...);   // both with and without names
it("others answered 'unsure' or not answered read as unknown", ...);
// PeopleManager
it("the delete notice links to the conversation list", ...);  // link to "/" (the chat lives at the home page)
```

- [ ] **Step 2: Run them to see them fail** → FAIL.
- [ ] **Step 3: Implement.** `deleteFriendNotice` zh: "朋友的饮食规则会一起删除，已保存的方案不受影响；提到这位朋友的对话要在〔对话列表〕里另外删除。" with the bracketed words as a link (rich text in next-intl), en copy to match.
- [ ] **Step 4: Run backend tests for the card, and `npm test`, `npm run lint`, `npm run build`** → all pass.
- [ ] **Step 5: Commit (the user runs it)**

```bash
git add backend/ frontend/
git commit -m "fix: others line follows the diner card; friend delete hint"
```

---

### Task 7: Docs, a fresh-database run, and the real database's old threads

**Files:**
- Modify: `docs/design.md` (T1.9 row: what this branch delivers; data-model table: a `conversations` row; `meal_plans` row: `thread_id` may name a deleted conversation), `docs/phase-1-carryover.md`
- Modify: any doc under `docs/` that describes the chat page or deletion and has a Chinese copy in `docs/private/` — the controller updates the `docs/private/` copy (subagents do not open `docs/private/`)

- [ ] **Step 1: Update `docs/design.md`.**
- [ ] **Step 2: Close the three carryover items named in the spec's header with status lines** (`Done`, folded under "Closed items" of their sections), and record deferred review findings in "Deferred from Phase 1 T1.9 (conversation history)".
- [ ] **Step 3: Run the full backend suite on a fresh empty database** (create a scratch database, `CREATE EXTENSION vector`, set `TEST_DATABASE_URL` for the run only, drop it afterwards; never print the URL). Expected: all pass.
- [ ] **Step 4: Browser check on the test database** (controller with the user): new conversation, list, switch, rename, delete, plans view states, copy, plan delete, phone width.
- [ ] **Step 5: The real database's old threads (controller with the user, before merge).** Back up the real database's checkpoint tables to `docs/private/backups/`, then, after the user approves, delete the threads that have no `conversations` row. Saved plans stay.
- [ ] **Step 6: Commit (the user runs it)**

```bash
git add docs/design.md docs/phase-1-carryover.md
git commit -m "docs: T1.9 conversation history"
```
