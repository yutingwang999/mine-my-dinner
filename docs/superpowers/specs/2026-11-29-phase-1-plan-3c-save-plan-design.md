# Phase 1 Plan 3c: Save the Plan and the Shopping List

Date: 2026-11-29. Branch: `feat/phase-1-plan-3c-save-plan`. Part of T1.5 (design.md Section 9).

## 1. Intent

The user takes the shopping list to the supermarket. Saving a plan exists mainly so that a list can be made from it, and so that "recently cooked" (`exclude_recent_days`, S4) finally has data. The user copies the confirmed list as plain text into a phone app (WeChat, notes); the app itself stays on the computer.

What success looks like: the user presses one button on the plan card, sees a list of what to buy grouped the way a supermarket is laid out, fixes any line by hand, confirms it, and copies it. Every fact on the list (what is missing, what the recipe states, how much is short) is true; nothing is estimated.

## 2. Goals, non-goals, anti-goals

**Goals**

- Two fixes the carryover requires before plans are saved: edits carry the card's reply id, and edits and messages are serialised per thread.
- A "就这个了" / "Use this plan" button on the newest plan card saves the plan; saving the same meal again overwrites it.
- When anything is missing, a shopping list draft built by code, editable on the card, confirmed and saved, then copied as plain text.
- The saved plan feeds `exclude_recent_days`, S4 and the feasibility check.

**Non-goals (this plan)**

- Saving by typed words ("就这个了" in the chat). It needs the reader to learn a new kind, so a new reader version and an evaluation round; it goes with the next reader version (plan 3b-3), which will call the same save function.
- Opening the app from a phone, checking items off in the app, sharing links.
- The saved-plans page (T1.9), the friend-deletion cleanup of saved plans (T1.6), ratings (T1.6).
- A measure-word field or any extraction change for household measures (Section 6.4 shows the source text instead).
- Scaling amounts to the headcount (Phase 1 spec 6.4).

**Anti-goals (a failure even if it works)**

- A model writes or changes anything on the list, or an amount the recipe does not state appears on it.
- A plan with an unresolved red conflict gets saved.
- Two tabs, or an edit racing a message, save a plan or list that differs from the card the user saw.
- Waiting on the list blocks the conversation.

## 3. Constraints and settled principles

- Models understand the user's words; code checks and falls back; every fact code states must be true. This plan calls no model.
- No compatibility branches for threads saved by earlier versions. If a change here makes old threads unreadable, back up the real database to `docs/private/backups/` and clear the old threads before merging, after the user confirms the delete.
- An ambiguous message is acted on with its most likely meaning (unchanged here; no reader change).
- All repository files in English; Chinese only for UI strings and dictionary names.
- No paid evaluation is needed: no prompt, schema or model input changes.

## 4. Approaches

| | A. REST endpoints, like the 3a edits (chosen) | B. A graph node with an interrupt (design 7.3 as written) |
|---|---|---|
| How | The button calls `.../plan/save`; code checks, writes the plan, builds the list draft; the list is edited on the card and confirmed with `.../shopping-list` | The button sends a fixed message; `route_intent` → `save_plan` → build list → interrupt to confirm → save |
| Chat history | No new messages | A "就这个了" message and a reply |
| A message while the list is unconfirmed | Works normally; the draft stays | The pending interrupt and a new run collide (known carryover item) |
| Editing the list | On the card, sent with the confirmation | Through resume, or on the card anyway |
| Design text | design 7.3 and 7.5 change | Matches design 7.3 |

**Chosen: A (user, 2026-11-29).** No model is involved, so "a model cannot skip the confirmation" holds more strongly than with a graph node; the list does not hold the conversation; the endpoints share the per-thread lock and reply-id check of the 3a edits. Design 7.3's "This one is good" line and 7.1's `make_shopping_list` tool are updated to say so (Section 9).

## 5. Prerequisites (from the carryover, done first)

### 5.1 Every card action carries its reply id

Edits (`plan/remove`, `plan/add`, `plan/keep`, `plan/restore`, `plan/search`), save and the list endpoints take the `reply_id` of the card the user acted on. When it is not the newest card's (`newest_reply_id`), the request is refused with 409 `stale_card` and the UI reads the thread again. Closes the carryover item "Plan edit endpoints (Task 3 review)" for its reply-id part. Added by the final review: a card version (a hash of its dishes and overrides) travels with every card, and save and dish edits also send it (409 `stale_card` on mismatch), since a dish edit keeps the reply id; list writes send the list's `rev` (409 `stale_list`).

### 5.2 Edits and messages are serialised per thread

One lock per thread (process-local; one backend worker is assumed, as today) replaces the process-wide `_edit_lock`. It is taken by every card action for its read-check-write, and by `post_message` and `resume` while the run's input is written and the thread becomes busy, so no card action lands between a run's check and its first checkpoint. After that the thread is busy (`edit_refusal` → `thread_busy`) and card actions are refused as today. Closes the carryover item "Edits and messages are not serialised on the server". Exactly where the run's lock is released is left to the builder, with a test that an edit started during that window is refused or applied before the run, never beside it.

## 6. The design

### 6.1 Saving the plan

- The button "就这个了" / "Use this plan" is on the newest plan card only, when the card has dishes and the thread is not busy.
- **Blocked while a red conflict is unresolved** (plan 3a spec 5.2): the button is disabled and the card says why ("还有未处理的冲突：先确认保留或删除标红的菜"). The backend refuses with 409 `unresolved_conflicts` as well.
- **Save checks again against today's data (Claude's call).** A rule or an ingredient's allergens may have changed since the card was built. Save runs the same check an edit runs (the 3a path, with the card's overrides). When it finds a new H2 conflict, nothing is saved: the card is written back with the dish marked red (as 3a spec 5.2 does after an edit), and the response is 409 `unresolved_conflicts` with the updated card, so the user sees exactly what blocks it. With no new conflict the card is saved as it is and not rewritten (other findings that changed, such as stock, do not block; the list is built from today's stock anyway). Rewriting a card that passed would drop server-only fields a revised card carries (its unfinished parts for a button).
- Any plan with dishes can be saved otherwise: a passing plan, a closest attempt, an edited or revised version. H1, H3, H4, H6, H7 findings do not block (they are the user's choice; missing ingredients are what the list is for).
- Saving writes, in one transaction: `meal_plans` (`thread_id`, `constraints`, `confirmed_at` = now, `edits` = the card's edit log), and one `meal_plan_items` row per dish (`recipe_id`, `recipe_title` snapshot, `servings`).
  - `constraints`: total headcount, selected `diner_id` values, and temporary guests' anonymous rules, never guests' names (design 5.3). The meal's one-meal avoidance is included as rules, not as a person's.
  - `edits`: the card's edit log as 3a stores it (actions, recipe ids, times, overrides by diner id / `guest:<n>` and allergen or ingredient; never names).

### 6.2 One meal per save, overwritten (user, 2026-11-29)

- A thread's meal is saved at most once. The state keeps the saved plan's id for the current meal. Saving again in the same meal replaces that plan's items, `constraints`, `edits` and `confirmed_at`, and rebuilds its list draft (Section 6.6); the earlier shopping list row is replaced when the new one is confirmed.
- **What counts as the same meal (Claude's call):** a new meal starts when the route reads `plan` on a thread's message or the reader reads `new_meal`; change turns, people turns, buttons and "plan again" stay in the same meal. A new meal clears the saved id, so its save creates a new row.
- The card shows the saved state: "已保存" after a save; after any later change of the plan (edit, change turn, restore) the newest card says "已保存的是之前的版本" with the button "保存这一版" (overwrite).
- **Where the list lives (Claude's call).** The list belongs to the saved plan, not to a reply. It shows under the card that was last saved, and stays there when newer replies appear: that card keeps "已保存" and its list stays editable and copyable, while its dishes stay read-only like any older card. List actions carry the saved plan's id and are checked against the thread's saved plans, not against `newest_reply_id` (Section 5.1's reply-id check covers save and the dish edits). Saving a newer card of the same meal moves the list to that card (Section 6.6). A newest reply with no dishes changes nothing about the list.
- **A new meal keeps the old meal's list (Claude's call).** The state keeps each saved plan's draft or list by plan id, so the earlier meal's list stays under its card, reachable and copyable, after a new meal starts.

### 6.3 The shopping list draft (built by code, no model)

Built from the saved plan's dishes and today's inventory, the same data `compute_missing` and S1 use.

- **What is on it.**
  - Every missing line (`compute_missing`: not in stock, level none, unrecognized), with choice groups and optional lines as `compute_missing` treats them (an optional line is not listed).
  - "In stock but not enough" (carryover): reuse plan 2a's per-ingredient summing (S1). Where the plan's amounts and the stock sum exactly (same unit, grams or counts), list the shortfall ("还差 1 个"). Where they do not (vague, spoon, level-mode stock, mixed units), the line is listed only when S1 already warns, with each dish's stated amount, and the user judges.
  - Never an amount the recipe does not state (design 5.1, Phase 1 spec 6.4).
- **A choice group is one line (Claude's call).** When a dish's choice group is missing every option, the list shows one "either" line ("葱 或 洋葱"), never one line per option, which would say to buy both. Such a line is not merged with other lines; its group is the first option's category. The stored item has the options as a list.
- **One line per ingredient** across dishes (carryover "merge one ingredient across dishes"): keyed by `ingredient_id`, unrecognized lines by their normalised name. Each line lists the dishes that need it with each dish's stated amount, so the user sees which dish a missing item affects.
- **Household measures** (carryover item, scoped down): a `spoon` line shows the recipe line's source text (`raw`) as its amount ("面粉 1大碗"), not "1". No extraction change, no migration; the carryover item stays open for the measure-word field.
- **Grouped by dictionary category** (user, 2026-11-29), since a supermarket shelves by kind: in the fixed order of `CATEGORIES` (vegetable, fruit, mushroom, meat, seafood, egg and dairy, soy product, staple food, nut, seasoning, other), then a last group for unrecognized ingredients. Empty groups are not shown. A child entry groups under its own category.
- **Servings note** (Phase 1 spec 6.4): when a dish's `servings` differs from the meal's headcount, the list says so for that dish ("这道菜的菜谱是 2 人份，这顿 4 人").
- Missing cookware is not on the list (Claude's call; the card already shows it).
- **Nothing missing:** the save says so ("不用买东西") and no draft is made; the user can still open an empty list and add lines by hand (Claude's call).

### 6.4 Editing and confirming the list

- The draft opens under the card after saving. Each line can be removed, its amount text edited (free text; user, 2026-11-29), and its name edited; lines can be added by hand with a name, an amount text and a group. An added line is free text and need not be a dictionary entry (tissues, foil bags). **Its group comes from the dictionary (user, 2026-11-29):** code matches the name against dictionary names and aliases, personal aliases included (the same plain text match the card's search uses, no model); a match sets the group to that entry's category, and no match puts it in "other". The user can change the group either way. An added line never writes to the dictionary or the inventory. Order inside a group: as built, added lines last.
- **The draft lives in the database, not in the thread state (Claude's call, revised while planning).** A `shopping_lists` row with `confirmed` false is the draft; confirming sets it true. Writing the draft into the checkpointed state would race a run in progress or break a pending question, while a database row can be edited at any time, also while a message is being answered. A reload keeps it. Each committed change (a line removed, added, or an edit finished) is saved at once, so a reload loses at most the line being typed. Design 5.3's "saved only after the user confirms" now reads: only a confirmed row is a shopping list; a draft row is not shown anywhere but under its card.
- **One button, "确认并复制" (Claude's call):** it saves `shopping_lists` (`plan_id`, `items`: each line's group, name or options, amount text, dishes with stated amounts, and whether the user added or edited it) and copies the plain text of exactly what was saved. Confirming again replaces the row. Editing a confirmed list makes it unconfirmed again ("有未确认的修改"), and the button saves and copies the edited lines; so what is copied is always what is saved. The plain text:

  ```
  购物清单 · 11月29日（番茄炒蛋、葱爆羊肉）

  蔬菜
  - 番茄（番茄炒蛋：2 个）
  - 大葱（葱爆羊肉：1 根）
  肉
  - 羊肉片（葱爆羊肉：300 克）
  蛋奶
  - 鸡蛋 还差 1 个（番茄炒蛋：3 个，库存 2 个）
  ```

  English in the English UI. The text is built by the frontend from the confirmed items (Claude's call). The date is the save date.
- The draft and the confirmed list can be edited while the conversation goes on; a change turn does not touch them until the plan is saved again.

### 6.5 The conversation while saving

- Save and the list add no chat messages and call no model. They take the per-thread lock and the reply id (Section 5).
- A message may be sent while a draft is open; the draft stays.

### 6.6 Saving again after a change

Saving again rebuilds the draft from the new dishes (Claude's call on what carries over): lines the user added by hand carry over; a removal or an amount edit carries over when the same ingredient is on the new draft; everything else is rebuilt. The list is unconfirmed until the user confirms it again.

### 6.7 What saved plans change elsewhere

- `exclude_recent_days` and the feasibility check read saved plans; align the feasibility check with search (carryover "The feasibility check ignores exclude recently cooked"). Recent means `confirmed_at` (the last save). **The current meal's own saved plan never counts as recent (Claude's call):** otherwise "换一道" after saving would hide the meal's own dishes. Search, the shortlist, the picker's shortlist and the feasibility check leave the thread's current saved plan id out of the recent set.
- S4 is unchanged (it reads `ratings`, still empty until T1.6).
- Deleting a recipe already sets `meal_plan_items.recipe_id` to null and keeps the title (design 5.3); test it now that rows exist.
- **Deleting a conversation keeps its saved plans and confirmed lists (user, 2026-11-29).** Conversation deletion arrives in T1.9; the business tables are apart from the checkpointer, hold no names, and feed "recently cooked". An unconfirmed draft row is deleted with the conversation (T1.9). Until the T1.9 saved-plans page exists they are reachable only from the chat, which is why deletion and that page ship together (recorded in the carryover for T1.9).
- **The conversation history list goes to T1.9 (user, 2026-11-29),** with conversation deletion and the saved-plans page: deletion needs a list to pick from, and a saved plan can link back to its conversation. Until then, "new conversation" hides the old one, and its list with it; the copied text is what the user takes to the supermarket. This plan adds the list to design.md's T1.9 row and to the carryover.
- Deleting a friend: the cleanup of saved plans stays in T1.6; until then a saved plan's `constraints` keeps the deleted friend's `diner_id` (no name). Recorded in the carryover.

## 7. Backend and frontend outline (detail left to the builder)

- Endpoints under `/api/chat/threads/{id}/`: `plan/save`, `shopping-list` (read the draft or list, save the draft, confirm). Paths, payloads and error codes are the builder's, with at least `stale_card`, `unresolved_conflicts`, `no_plan`, `thread_busy`.
- A service module for saving and for building the list (pure code, testable without a graph), so the later typed save calls the same function.
- State fields: the current meal's saved plan id, the saved version marker on the card, the list draft. Server-only fields stay out of `client_card` as today.
- Frontend: the button and saved state on `PlanCard`, a `ShoppingList` editor under it, the copy action, zh and en strings. Phone-width layout is not required (the list leaves the app as text).

## 8. Success criteria

- An edit, save or list action with an old reply id is refused; an edit racing a message never lands beside the run (tests).
- A plan with an unresolved conflict cannot be saved (backend and UI tests).
- Saving writes the plan, items and edit log; saving again in the same meal overwrites the one row; a new meal makes a new row.
- The draft: missing lines, exact shortfalls, merged lines with each dish's stated amount, `raw` for household measures, grouped and ordered by category, servings notes; no amount appears that no recipe line states (tests per rule).
- Editing, confirming, reloading and copying work in the browser on the real app with the test database.
- `exclude_recent_days` and the feasibility check agree on a saved plan.
- No model call anywhere in this plan's paths.

## 9. Documents to update

`design.md` (7.1 `make_shopping_list`, 7.3 the "This one is good" line, 7.5 manual edits and the edit log, the T1.5 row), `planner-chat-flow.md`, `docs/private/architecture-overview.md`, and their Chinese copies in `docs/private/`; `docs/phase-1-carryover.md` (items closed, scoped down, or added, each with a status).

## 10. Left to the builder

Endpoint shapes and error codes beyond Section 7; the state field names; where the run's lock is released (Section 5.2); when draft edits reach the server (Section 6.4); the exact fixed wording of the card and list strings (keeping the meanings above); component structure.
