# Phase 1 T1.9: conversation history, plans and lists, conversation deletion

Branch: `feat/phase-1-t1-9-conversation-history`. Roadmap row: T1.9 in `docs/design.md`. Carryover items: "T1.9: the conversation history list", "T1.9: conversation deletion keeps saved plans and confirmed lists, and deletes drafts" (both in "Deferred from Phase 1 plan 3c"), and "The plan card says the people not named have unknown limits…" (in "Deferred from Phase 1 plan 3b-3b").

## 1. Why

Starting a new conversation today hides the old one, and its shopping list with it: the browser remembers only the current thread id (`mmd.chat.thread` in `localStorage`, `frontend/src/lib/chat.ts`), and "新对话" replaces it. The old thread still exists in the checkpointer, but nothing leads back to it. The copied shopping list is what the user takes to the supermarket, so losing the way back to it is the main pain.

The user wants to (2026-12-02):

- look back at earlier conversations;
- delete conversations;
- switch to another conversation to talk about something else, then come back to a conversation to look at its plan or change it;
- see earlier plans and their lists after starting a new conversation.

## 2. Goals

1. A chat page laid out like ChatGPT or Gemini: a left sidebar with "新对话", "方案和清单", and the list of conversations; the current conversation on the right.
2. Reopen any conversation from the list and keep working in it as today (messages, plan card, edits, buttons, saving, the list under the card).
3. Rename and delete conversations.
4. A "方案和清单" view listing every saved plan with its list, reachable from any conversation.
5. A note explaining how conversations are kept and what is sent to the model provider.
6. The delete-friend dialog points to conversation deletion.
7. The plan card's line about people not named follows the diner card's answer.

## 3. Non-goals

- Titles written by a model (deferred; carryover "Conversation titles written by a model").
- Search in the conversation list, pagination, folders, pinning.
- Editing a list from the "方案和清单" view, or confirming it there (the user chose to confirm only in the conversation).
- Changing what planning, saving or the shopping list do.
- T1.9b polish items in the carryover, except the ones named here.

## 4. Anti-goals

- Deleting a conversation removes a saved plan or a confirmed list.
- A conversation list that is slow or depends on LangGraph's internal tables.
- A compatibility branch for threads saved before this change (the real database's threads are backed up and cleared instead, section 9).
- Text in the app that claims more is deleted than really is.

## 5. Approaches

### Where the conversation list lives

- **A. A `conversations` table (chosen).** One row per conversation: thread id, title, created and updated times. The list, renaming and deletion read and write only this table. This is the usual design: ChatGPT-style apps (Open WebUI, LibreChat) keep a conversations table with the messages elsewhere, and LangGraph's own server keeps a threads table for thread metadata beside the checkpoints.
- **B. Derive the list from the LangGraph checkpoints.** No migration, but listing means reading every thread's latest state, renaming writes a checkpoint, and it depends on LangGraph's internal tables. Rejected.
- **C. Keep the list in the browser's `localStorage`.** Lost when browser data is cleared or on another browser; deletion still needs the backend. Rejected.

### Conversation titles

- **A. The start of the first message (chosen, user 2026-12-02).** Free, no extra model call; the user can rename.
- **B. A short title written by a model after the first turn.** Reads better, costs one call and a prompt per conversation. Deferred to the carryover.

### What deleting a conversation removes

- **Keep the planning records (chosen, user 2026-12-02).** Deletion removes the conversation's checkpoints, its row in `conversations`, and its unconfirmed list drafts. It keeps `meal_plans`, `meal_plan_items`, confirmed `shopping_lists`, `planning_runs` and `llm_calls`. The note in the app says plainly that planning records (what was sent to the model) are kept to check and improve planning.
- **Delete the planning records too.** Cleaner for privacy, but loses those records. Not chosen.

### Confirming a list that is not confirmed yet

- **Only in the conversation (chosen, user 2026-12-02).** The "方案和清单" view shows it; its link reads "回到对话确认 →".
- **A "确认并复制" button in the view too.** Two places that confirm, with the stale-write cases that brings. Not chosen.

### Deleting a saved plan

- **Delete it completely (chosen, user 2026-12-02).** The plan, its items and its list go, and it no longer counts as recently cooked.
- **Hide it from the view only.** Not chosen.

## 6. Design

### 6.1 Data

New table `conversations` (one Alembic migration):

| Column | Notes |
|---|---|
| `thread_id` | Text, primary key; the LangGraph thread id |
| `title` | Text, not null, at most 60 characters |
| `created_at` | Timestamp with time zone, set on insert |
| `updated_at` | Timestamp with time zone; the last activity, used for ordering and grouping |

- A row is created when the thread's first user message is posted (`POST /threads/{id}/messages` on a thread with no row). `POST /threads` still creates only the empty checkpoint, so an unused "新对话" never appears in the list.
- Title: the first message with whitespace runs collapsed to one space, cut to 20 characters (an ellipsis "…" added when cut). If that is empty, "新对话" / "New conversation" by locale.
- `updated_at` moves on every user action that changes the thread: a message, a resume (the diner card and questions), a plan edit, a plan save, a list write or confirm. Renaming does not move it.
- `docs/design.md`'s data-model table gets a `conversations` row; its `meal_plans` row notes that `thread_id` may name a deleted conversation.

### 6.2 Backend

- `GET /conversations`: every row, newest `updated_at` first: `thread_id`, `title`, `updated_at`. No paging.
- `PATCH /conversations/{thread_id}`: body `{title}`; trimmed, 1–60 characters, else 422. 404 for an unknown thread.
- `DELETE /conversations/{thread_id}`: refused with 409 `thread_busy` while a run holds the thread's lock (`api/thread_locks.py`), as the edit endpoints are. Otherwise, in this order: delete the thread's unconfirmed `shopping_lists` rows (those of its `meal_plans` with `confirmed` false), delete the checkpoints with the checkpointer's `delete_thread`, delete the `conversations` row. Keeps `meal_plans`, `meal_plan_items`, confirmed lists, `planning_runs`, `llm_calls`. 404 for an unknown thread. A list that was confirmed and then edited is unconfirmed again (`docs/design.md`, `shopping_lists`), so it counts as a draft and is deleted.
- `GET /saved-plans`: every `meal_plans` row, newest `confirmed_at` first: `id`, `confirmed_at`, the headcount from `constraints`, dish titles in order (`meal_plan_items.recipe_title`), the list's state (`confirmed`, `draft`, or `none` when the row is gone), a preview (the first three item names with their amounts, and the item count), `thread_id`, and `conversation_exists` (a `conversations` row with that `thread_id` exists).
- `GET /saved-plans/{plan_id}/list`: the list view the chat already uses (`list_view` in `agent/saving_flow.py` or its current home), whether or not the conversation exists.
- `DELETE /saved-plans/{plan_id}`: only when `conversation_exists` is false, else 409 `conversation_exists`. Deletes the plan; its items and list go with it by cascade.
- The copied text of a list is the same text the chat's "确认并复制" copies today; the view reuses that code.

### 6.3 Chat page layout

```
┌ top navigation (unchanged; 中文/English stays on the right) ───────────────┐
├ sidebar ─────────────┬ main ──────────────────────────────────────────────┤
│ ✏️ 新对话             │ the open conversation, as today                    │
│ 🧾 方案和清单         │   (or the plans-and-lists view)                    │
│ 今天                 │                                                    │
│   周五四个人吃饭  ⋯   │                                                    │
│ 昨天                 │                                                    │
│   周三清淡一点        │                                                    │
│ 过去 7 天 / 更早      │                                                    │
│ ⓘ 对话怎么保存        │                                                    │
└──────────────────────┴────────────────────────────────────────────────────┘
```

- Groups by `updated_at` in the browser's time zone: 今天, 昨天, 过去 7 天, 更早 (English: Today, Yesterday, Previous 7 days, Older). The open conversation is highlighted.
- Opening the page opens the conversation in `localStorage` as today. Picking a conversation opens it and stores its id. A conversation sent to the list moves to the top after its next activity.
- "⋯" per row: 重命名 (an inline text box; Enter saves, Escape cancels) and 删除.
- Delete confirmation:
  > **删除对话"{title}"？**
  > 对话内容会删除。这个对话里保存的方案和已确认的清单会留在"方案和清单"里，没确认的清单草稿会一起删除。〔ⓘ 对话怎么保存〕
  > 〔取消〕〔删除〕
  Deleting the open conversation opens a new empty one. A `thread_busy` refusal shows a short notice and deletes nothing.
- Phone width: the sidebar folds into a ☰ button at the top left and opens over the page.

### 6.4 The plans-and-lists view

Shown in the main area when "🧾 方案和清单" is picked. One card per saved plan, newest first, all cards the same shape:

```
12月2日 · 4 人                                   ✓ 已确认
土豆炖肉 · 清炒白菜 · 蛋花汤
要买：猪肉 500g、鸡蛋 4 个、小白菜 1 把…（共 6 样）
〔展开清单〕〔复制清单〕 回到对话 →
```

- Status at the top right: "✓ 已确认" or "未确认".
- "复制清单" only when the list is confirmed.
- "回到对话 →" only when the conversation exists; it reads "回到对话确认 →" when the list is not confirmed.
- When the conversation is deleted, the link's place shows "对话已删除" in small grey text, and a 🗑 appears at the top right.
- A deleted conversation whose list was never confirmed: the card shows the dishes and "清单没确认，已随对话删除", no buttons except 🗑.
- "展开清单" shows the list in the card, read only, grouped by category, each line with the dishes that use it, as the chat shows it.
- 🗑 asks:
  > **删除这个方案？**
  > {date} · {n} 人：{dishes}
  > 方案和它的清单都会删除，这顿饭也不再算进"最近吃过"，之后规划时可能会再推荐这几道菜。
  > 〔取消〕〔删除〕
- No plans yet: a short line saying saved plans appear here.

### 6.5 "对话怎么保存"

A link at the bottom of the sidebar and in the delete confirmation opens a short note:

> **对话怎么保存**
> - 对话保存在你自己电脑上的数据库里。
> - 你发的消息会发给你设置的模型服务商，用来理解你的要求、规划和修改方案。
> - 删除对话会删掉聊天内容和没确认的清单草稿。保存的方案、已确认的清单，以及规划记录（发给模型的内容，用来检查和改进规划）会保留。
> - 朋友的名字和忌口只用于这顿饭，除非你选择保存这位朋友。

English copy says the same.

### 6.6 Delete-friend dialog

`deleteFriendNotice` becomes (zh): "朋友的饮食规则会一起删除，已保存的方案不受影响；提到这位朋友的对话要在〔对话列表〕里另外删除。" The bracketed words link to the chat page. English says the same.

### 6.7 The plan card's line for people not named

`dinersLineOthers` / `dinersOthersOnly` (`PlanCard.tsx`, `frontend/messages/*.json`) follow the set's `others_answer`: `none` → "另外 {count} 人没有忌口" (with names: "按{names}排除，另外 {count} 人没有忌口"); `unsure` or absent → the current "忌口未知" text. The builder checks that the card's data carries `others_answer` and adds it to the client card if not.

### 6.8 Languages

Every new string has zh and en copies in `frontend/messages/`. The language switch stays where it is.

## 7. Constraints

- Product behaviour outside this design does not change: planning, revision, saving and the list keep their rules.
- No prompt changes, so no evaluation rounds.
- Tests: backend tests for every endpoint (including `thread_busy`, 404, 409 and the keep/delete sets on conversation deletion), and for `updated_at` moving on each listed action; frontend tests for the sidebar, renaming, deletion, the view's card states and the note. Frontend tests run from PowerShell.
- Checks with the real app use the test database.
- The full backend suite also runs once on a fresh empty database before the final review, as CI does.
- Repository files in English, except Chinese UI copy.

## 8. Left to the builder

- Endpoint module names, response field names beyond those listed, and component structure.
- How `updated_at` is touched (a helper called from each endpoint, or one place in the stream code), as long as every listed action moves it.
- Where the headcount is read from in `constraints`, and the exact preview format.
- How the view and the conversation share the main area (route or state).
- Task order.

## 9. Before merge: the real database's threads

Threads in the real database have no `conversations` row. Following the user's rule (no compatibility branches for old threads), before merge their checkpoints are backed up to `docs/private/backups/` and cleared, with the user's approval of each delete. Their saved plans stay and show in the view as "对话已删除".

## 10. Docs

- `docs/design.md`: the T1.9 row notes what this branch delivers; the data-model table gains `conversations`.
- Carryover: the three items named at the top close with status lines; deferred review findings go into "Deferred from Phase 1 T1.9 (conversation history)" with status tags.
- A doc under `docs/` with a Chinese copy in `docs/private/` changes with its copy.
