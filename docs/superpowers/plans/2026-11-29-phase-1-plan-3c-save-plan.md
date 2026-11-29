# Phase 1 Plan 3c Save the Plan and the Shopping List Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A "就这个了" button saves the newest plan card (one saved plan per meal, overwritten on a later save), builds a shopping list in code from the saved dishes and today's stock, lets the user edit and confirm it, and copies it as plain text. Two carryover fixes come first: card actions carry their reply id, and card actions and runs are serialised per thread.

**Architecture:**
- No model call anywhere in this plan. Saving and the list are REST endpoints beside the 3a edit endpoints (spec 4, approach A), not graph nodes.
- A per-thread lock (`api/thread_locks.py`) is held by every card action and by a whole run, so a card action never lands beside a run's checkpoints.
- `agent/saving.py` writes `meal_plans` and `meal_plan_items`; `planning/shopping.py` builds the list (pure code). The list draft and the confirmed list are one `shopping_lists` row each per saved plan (`confirmed` false or true), so list edits never touch the checkpointed state.
- The thread state gains `saved_plan_id` (the current meal's saved plan) and `saved_plans` (each saved plan's card: reply id and fingerprint), which `GET /threads/{id}` turns into each reply's saved status.
- Saved plans feed "recently cooked": `MealConstraints.own_plan_id` keeps the current meal's own plan out of the recent set; the feasibility check takes `exclude_recent_days` as search does.

**Tech Stack:**
- Backend: Python 3.13, FastAPI, LangGraph, SQLAlchemy, Alembic, pydantic, pytest.
- Frontend: Next.js and React with next-intl; vitest.

**Spec:** `docs/superpowers/specs/2026-11-29-phase-1-plan-3c-save-plan-design.md`, cited as "spec 6.x". Background: `docs/superpowers/specs/2026-11-19-phase-1-plan-3a-manual-edits-design.md` (edits, overrides, conflicts), design.md 5.3, 7.5.

## Global Constraints

- **No model call** in any path of this plan (spec 3, 8). No prompt, schema or model input changes; no paid evaluation, no held-out sentences.
- **Facts are true** (spec 1): no amount appears on a list that no recipe line states; a shortfall is shown only where amounts sum exactly (grams with grams, pieces with pieces).
- **No compatibility branches.** New state keys are read with `values.get(...)` because a thread that never saved has none, which is the current shape, not an old one. If a task finds that existing threads become unreadable, say so in the task report; do not add a fallback. The real database's threads are then backed up to `docs/private/backups/` and cleared only after the user confirms.
- **Privacy.** `meal_plans.constraints` and `edits` hold diner ids, `guest:<n>` keys and anonymous rules, never names. `client_card` keeps server-only fields from the client. Nothing in this plan sends text to a model.
- **Held-out files.** Never opened by implementers or reviewers: `scenarios_*heldout*.yaml` and `docs/private/heldout-requests.md`. No broad grep or glob over `backend/eval_data`.
- **Python.** Use the interpreter in `.vscode/settings.json` (`python.defaultInterpreterPath`), read from that file each time; below it is `$py`, run from `backend/`. Never install packages. Run one pytest process at a time. Never read or edit `.env`.
- **Frontend tests** run from PowerShell: `npx vitest run <file>` in `frontend/` (Git Bash fails collection).
- **Git.** The user makes every commit. A "Commit" step means: stop, report the files and a commit message, and wait for "已提交".
- **Real database.** Tests use the test fixtures. The browser check (Task 7) runs the app with `DATABASE_URL` overridden to `minemydinner_test`.
- **Docs.** Repository files in English; Chinese only in UI strings and dictionary names. A doc changed in `docs/` has its Chinese copy in `docs/private/` changed in the same task.
- **Carryover.** Every finding deferred in a task review goes into `docs/phase-1-carryover.md`, new section "Deferred from Phase 1 plan 3c", each with a status tag.

## Review Focus

1. **Two tabs:** tab A saves or edits a card while tab B has already produced a newer reply → `stale_card`, and the UI reloads the thread instead of showing an old card as saved. (Task 1 `test_stale_reply_id_refused`, Task 5 `test_save_stale_card_refused`.)
2. **A dish deleted from the library between save and re-save or list rebuild** → the saved item keeps its title with `recipe_id` null; the list leaves the deleted dish out and does not crash. (Task 4 `test_list_skips_deleted_recipe`, Task 2 `test_recipe_delete_keeps_saved_title`.)
3. **Same ingredient in two units across dishes** (200 g and 2 pieces of pork) → one line, both stated amounts, no shortfall, never a computed sum across units. (Task 4 `test_mixed_units_no_shortfall`.)
4. **Nothing to buy** → the save says so, the empty list can still take a hand-added line and be confirmed and copied; confirming an empty list is allowed. (Task 4 `test_nothing_missing_gives_empty_list`, Task 6 `ShoppingList` test "empty list can add and confirm".)
5. **The clipboard is refused by the browser** (permissions, non-secure context) → the list is still confirmed and the text is shown selected in a read-only box to copy by hand. (Task 6 test "copy falls back to a text box".)

---

### Task 1: Reply ids on card actions and a per-thread lock

Closes carryover "Plan edit endpoints (Task 3 review)" (reply-id part) and "Edits and messages are not serialised on the server" (spec 5).

**Files:**
- Create: `backend/minemydinner/api/thread_locks.py`
- Modify: `backend/minemydinner/api/plan_edits.py` (remove `_edit_lock`; bodies gain `reply_id`), `backend/minemydinner/api/chat.py` (`_stream` holds the lock)
- Modify: `frontend/src/lib/planEdits.ts`, `frontend/src/components/PlanCard.tsx`, `frontend/src/components/PlanEditor.tsx`, `frontend/src/components/MessageList.tsx`, `frontend/src/components/ChatPage.tsx`, `frontend/messages/zh.json`, `frontend/messages/en.json`
- Test: `backend/tests/test_thread_locks.py`, `backend/tests/test_plan_edits_api.py`, `backend/tests/test_chat_api.py`, `frontend/src/components/PlanEditor.test.tsx`, `frontend/src/components/ChatPage.test.tsx`

**Interfaces:**
- Produces: `thread_lock(thread_id: str, wait: float = LOCK_WAIT_SECONDS) -> ContextManager[None]` raising `ApiError(409, "thread_busy")` when not acquired within `wait`; `acquire_thread(thread_id: str, wait: float) -> bool` and `release_thread(thread_id: str) -> None` for the stream; `LOCK_WAIT_SECONDS = 5.0`. Each thread's lock is a `threading.Lock` (not `RLock`: Starlette steps the stream generator on different worker threads, and a `Lock` may be released by another thread).
- Produces: `check_reply(values: dict, reply_id: str) -> None` in `agent/edits.py`, raising `EditError("stale_card")` when `reply_id != newest_reply_id(values)`. `ERROR_STATUS["stale_card"] = 409`.
- Produces (frontend): every `planEdits.ts` call takes `replyId: string` and sends `reply_id`; `PlanCard` gets prop `replyId?: string | null` from `MessageList` (`item.id`).

- [ ] **Step 1: Write failing backend tests**
  - `test_thread_locks.py::test_second_holder_waits_then_busy`: holding `thread_lock("t")` in one thread, `thread_lock("t", wait=0.05)` in another raises `ApiError` with code `thread_busy`; `thread_lock("u", wait=0.05)` succeeds (locks are per thread).
  - `test_thread_locks.py::test_release_from_other_thread`: `acquire_thread("t", 0)` in thread 1, `release_thread("t")` in thread 2, then `acquire_thread("t", 0)` is True.
  - `test_plan_edits_api.py::test_stale_reply_id_refused`: plan once (reply id A), post a second message that plans again (reply id B); `POST .../plan/remove` with `reply_id` A → 409 `stale_card`, state unchanged; with B → 200.
  - `test_plan_edits_api.py::test_edit_waits_for_running_stream`: start `post_message` and, from inside the scripted model's first reply (a hook on `ScriptedChatModel` or a patched node), call `.../plan/remove` with `wait` patched to 0.05 → 409 `thread_busy`; after the stream ends, the thread's newest card is the run's, with no edit beside it.
  - `test_chat_api.py::test_message_while_locked_gives_busy_error`: with `acquire_thread(thread_id, 0)` held by the test, a message stream (wait patched to 0.05) yields `event: error` with `{"code": "thread_busy"}` then `done`, and the thread has no new message.
  - Update every existing call in `test_plan_edits_api.py` to send the newest reply id (a helper `newest(client, thread_id) -> str` from `GET /threads/{id}` items).

- [ ] **Step 2: Run them, expect failures.** Run: `& $py -m pytest tests/test_thread_locks.py tests/test_plan_edits_api.py tests/test_chat_api.py -q` → failures for missing module, `reply_id` and `stale_card`.

- [ ] **Step 3: Implement.**
  - `thread_locks.py`: a module dict `{thread_id: Lock}` guarded by one registry lock; locks are never removed (single user, few threads).
  - `plan_edits.py`: `RemoveBody`, `ConfirmBody`, `RestoreBody`, `SearchBody` gain `reply_id: str = Field(min_length=1, max_length=200)`. `_edit` and `search` run inside `thread_lock(thread_id)`, then `_editable`, then `check_reply`. `_edit_lock` is removed.
  - `chat.py::_stream(runtime, graph_input, config, thread_id)`: first `acquire_thread(thread_id, LOCK_WAIT_SECONDS)`; on failure yield `error` `thread_busy` and `done` and return; release in the existing `finally` (also when the client disconnects). `post_message` and `resume` pass the thread id. The lock is held for the whole run (spec 5.2 leaves where it is released to the builder; holding it to the end is the simplest rule that keeps card actions away from every checkpoint of the run).

- [ ] **Step 4: Run backend tests.** Run: `& $py -m pytest tests/test_thread_locks.py tests/test_plan_edits_api.py tests/test_chat_api.py -q` → pass. Then `& $py -m pytest -q` → pass.

- [ ] **Step 5: Frontend failing tests.**
  - `PlanEditor.test.tsx`: "sends the card's reply id": removing a dish posts `{ recipe_id, reply_id: "r1", locale }`.
  - `ChatPage.test.tsx`: "a stale card reloads the thread": an edit answered 409 `stale_card` calls `GET /threads/{id}` and replaces the items with the newer card.
  - "a busy stream error is shown": a stream with `error` `thread_busy` shows `errors.thread_busy` text.

- [ ] **Step 6: Implement frontend.** `PlanCard` passes `replyId` to `usePlanEdit` and the calls; `usePlanEdit.fail` treats `stale_card` like `thread_busy` (`onRefused`); `ChatPage.editRefused` reloads the full thread (items, pending, editable), not only `editable`. Strings `errors.stale_card` ("这张方案卡已经不是最新的了，已刷新。" / "This plan card is no longer the newest; the chat was refreshed.") and `errors.thread_busy` if missing.

- [ ] **Step 7: Run frontend.** Run: `npx tsc --noEmit; if ($?) { npx vitest run src/components/PlanEditor.test.tsx src/components/ChatPage.test.tsx src/components/PlanCard.test.tsx }` → pass.

- [ ] **Step 8: Commit (user).** Message: `feat: card actions carry the reply id; card actions and runs share a per-thread lock`

---

### Task 2: Saving a plan (service, migration, state)

Spec 6.1, 6.2, 6.7 (recipe deletion).

**Files:**
- Create: `backend/minemydinner/agent/saving.py`, `backend/migrations/versions/0008_shopping_list_drafts.py`
- Modify: `backend/minemydinner/models/planning.py` (`ShoppingList.confirmed`, `updated_at`), `backend/minemydinner/agent/state.py`, `backend/minemydinner/agent/graph.py` (`route_intent`, `read_follow_up` clear `saved_plan_id`)
- Test: `backend/tests/test_saving.py`, `backend/tests/test_agent_graph.py`, `backend/tests/test_schema.py`

**Interfaces:**
- Produces (state, `ChatState`): `saved_plan_id: int | None` (the current meal's saved plan; cleared to None by a new meal); `saved_plans: dict[str, dict]` keyed by `str(plan_id)`: `{"reply_id": str, "fingerprint": str}`.
- Produces: `card_fingerprint(card: dict) -> str`: JSON of `[[recipe ids in order], sorted override dumps]` (`sort_keys=True`). Two cards with the same dishes and overrides have the same fingerprint.
- Produces: `saved_constraints(values: dict) -> dict`: `{"headcount", "diner_ids", "guest_rules", "unconfirmed_diners", "meal_avoid"}` from `values["constraints"]` (guest rules as stored: anonymous `RuleRef` dicts; no `guest_names`).
- Produces: `write_saved_plan(session: Session, values: dict, card: dict, plan_id: int | None) -> int`: inserts a `MealPlan` (when `plan_id` is None, or the row is gone) or replaces that row's `constraints`, `edits`, `confirmed_at = now()` and all its `MealPlanItem` rows; returns the id. Items: one per card recipe in card order, `recipe_title` the card title, `servings` the recipe's `servings`. `edits` = `card["edit"]["log"]` when present, else `[]`. Does not commit (the caller's session does).
- Produces (migration 0008): `shopping_lists.confirmed boolean not null default false`, `shopping_lists.updated_at timestamptz not null default now()`, unique index on `shopping_lists.plan_id`.

- [ ] **Step 1: Write failing tests** in `test_saving.py` (use `planningfakes` recipes and a hand-built `values` dict with `constraints`, a card with `recipes` and `edit`):
  - `test_first_save_inserts_plan_and_items`: returns an id; one `meal_plans` row with `thread_id`, `constraints` equal to `saved_constraints(values)`, `edits` the card's log; items in card order with titles and servings.
  - `test_save_again_overwrites_same_row`: second call with the id and a different card → same id, one row, items replaced, `confirmed_at` later.
  - `test_saved_constraints_have_no_names`: values with `settled_diners.guest_names = {"guest:1": "阿强"}` → `"阿强"` appears nowhere in the saved row's JSON.
  - `test_fingerprint_changes_with_dishes_and_overrides`: same card → same; one dish removed → differs; one override added → differs; dish order matters.
  - `test_recipe_delete_keeps_saved_title`: save, delete the recipe through `recipes/service.py` → item `recipe_id` None, title kept.
  - `test_schema.py`: `shopping_lists` has `confirmed`, `updated_at`, and a unique index on `plan_id`.
  - `test_agent_graph.py::test_new_meal_clears_saved_plan_id`: a thread with `saved_plan_id` 7 → a message the reader reads `new_meal` leaves `saved_plan_id` None; a `change` reading keeps 7; on a thread whose current plan has no dishes, a route `plan` clears it and a route `revise` keeps it; a next-action button and "plan again" keep it.

- [ ] **Step 2: Run, expect failures.** Run: `& $py -m pytest tests/test_saving.py tests/test_schema.py tests/test_agent_graph.py -k "save or saved or fingerprint or shopping or new_meal_clears" -q`.

- [ ] **Step 3: Implement** `agent/saving.py`, the model columns, migration `0008` (revision after `0007`), the two state keys, and the clearing: in `route_intent`'s model branch return `saved_plan_id: None` when the final intent is `plan`; in `read_follow_up` when `reading.kind == "new_meal"`. Nothing else in the graph touches either key.

- [ ] **Step 4: Run.** Same command → pass. Then `alembic upgrade head` against the test database only (`DATABASE_URL` set to the test URL for the command), and `& $py -m pytest -q` → pass.

- [ ] **Step 5: Commit (user).** Message: `feat: save a plan to meal_plans (one row per meal, overwritten); shopping_lists drafts`

---

### Task 3: "Recently cooked" reads saved plans, without the meal's own plan

Spec 6.7; closes carryover "The feasibility check ignores exclude recently cooked".

**Files:**
- Modify: `backend/minemydinner/planning/context.py` (`MealConstraints.own_plan_id`), `backend/minemydinner/planning/search.py`, `backend/minemydinner/planning/feasibility.py`, `backend/minemydinner/agent/plan_card.py` (`meal_constraints`), `backend/minemydinner/agent/graph.py` (the `check_feasibility` call and every `meal_constraints({"constraints": ...})` call site passes `saved_plan_id`)
- Test: `backend/tests/test_planning_search.py`, `backend/tests/test_planning_feasibility.py`, `backend/tests/test_agent_graph.py`

**Interfaces:**
- Consumes: `saved_plan_id` (Task 2).
- Produces: `MealConstraints.own_plan_id: int | None = None`; `meal_constraints(values)` sets it from `values.get("saved_plan_id")`. `search_recipes` leaves `MealPlan.id == ctx.constraints.own_plan_id` out of the recent set. `check_feasibility(session, ctx, spec, exclude_recent_days: int | None = None)` passes it to `search_recipes`.

- [ ] **Step 1: Failing tests.**
  - `test_planning_search.py::test_exclude_recent_skips_own_plan`: two saved plans today, A (dish X) and B (dish Y); `exclude_recent_days=3` with `own_plan_id=A` → X found, Y left out; with `own_plan_id=None` → both left out.
  - `test_planning_feasibility.py::test_feasibility_honours_exclude_recent`: a library of exactly two vegetable dishes, one in a plan saved today, request of 2 dishes with `exclude_recent_days=3` → a `not_enough_dishes` shortfall; without it → none.
  - `test_agent_graph.py::test_change_after_save_keeps_own_dishes_searchable`: a thread planned with `exclude_recent_days`, saved (Task 2 writer, `saved_plan_id` in state), then a change "换一个" → the picker's shortlist may contain dishes of the saved plan other than the one replaced (no recent exclusion of the meal's own plan).

- [ ] **Step 2: Run, expect failures.** Run: `& $py -m pytest tests/test_planning_search.py tests/test_planning_feasibility.py tests/test_agent_graph.py -k "recent or own_plan" -q`.

- [ ] **Step 3: Implement** as in Interfaces. The graph's feasibility call passes `state["request"].get("exclude_recent_days")`.

- [ ] **Step 4: Run.** Same command, then `& $py -m pytest -q` → pass.

- [ ] **Step 5: Commit (user).** Message: `feat: recently cooked reads saved plans, never the meal's own; feasibility honours it`

---

### Task 4: The shopping list builder (pure code)

Spec 6.3, 6.4 (group of an added line), 6.6.

**Files:**
- Create: `backend/minemydinner/planning/shopping.py`
- Test: `backend/tests/test_shopping.py`

**Interfaces:**
- Produces (pydantic, `planning/shopping.py`):
  - `ListPart`: `recipe_id: int`, `title: str`, `amount: float | None`, `unit: str | None`, `text: str | None` (the line's `raw` for `spoon` and `vague` lines; for `exact` and `count` lines `amount` and `unit`; all None for `missing`).
  - `Shortfall`: `amount: float`, `unit: Literal["g", "piece"]`, `have: float`.
  - `ListItem`: `key: str`, `group: str` (a `CATEGORIES` value or `"unrecognized"`), `names: list[str]` (one name, or a choice group's options in line order), `parts: list[ListPart]`, `shortfall: Shortfall | None`, `note: str | None` (the user's own amount text, which the UI shows instead of the parts), `added: bool = False`, `edited: bool = False`.
  - `ServingsNote`: `recipe_id: int`, `title: str`, `servings: int`, `headcount: int`.
  - `ShoppingDraft`: `items: list[ListItem]`, `removed_keys: list[str]`, `servings_notes: list[ServingsNote]`.
  - `GROUP_ORDER = (*CATEGORIES, "unrecognized")`.
- Produces: `build_list(session: Session, ctx: PlanningContext, recipe_ids: list[int], headcount: int) -> ShoppingDraft`; `carry_over(old: ShoppingDraft, new: ShoppingDraft) -> ShoppingDraft`; `group_of(session: Session, name: str) -> str` (via `extraction/normalize.match_ingredient`: the entry's category, else `"other"`).
- Keys: `i:<ingredient_id>` for a recognised ingredient; `n:<casefolded stripped name>` for an unrecognised one; `c:<recipe_id>:<choice_group>` for a choice group; `u:<uuid4 hex>` for a hand-added line (made by the API, Task 5).

- [ ] **Step 1: Failing tests** in `test_shopping.py` (fixtures from `planningfakes`; Chinese recipe text allowed):
  - `test_missing_line_listed_with_stated_amount`: 葱爆羊肉 needs 羊肉片 300 g, not in stock → one item, group `meat`, `parts[0]` amount 300 unit g, no shortfall.
  - `test_same_ingredient_merged_across_dishes`: two dishes each need 大葱 (1 stalk, vague "少许") → one item `i:<id>`, two parts in dish order, the vague part's `text` is its `raw`.
  - `test_in_stock_not_enough_exact`: 鸡蛋 count stock 2, dishes need 2 and 1 pieces → item with `shortfall` amount 1 unit piece have 2; parts both listed.
  - `test_in_stock_enough_not_listed`: stock 5 eggs for 3 needed → no item.
  - `test_mixed_units_no_shortfall`: 五花肉 in stock 100 g; one dish 200 g, one dish 2 pieces → the grams sum gives a shortfall of 100 g; the piece line is a part with no sum across units (assert `shortfall.unit == "g"` and both parts present); with 0 g and no count stock (not in stock) → listed as missing, shortfall None.
  - `test_vague_amount_in_stock_not_listed`: level-mode stock "low" and a vague line → not on the list (only S1-exact shortfalls are listed, spec 6.3).
  - `test_spoon_line_shows_raw`: 面粉 line `amount_type` spoon, `raw` "面粉 1大碗", missing → part `text` "面粉 1大碗", `amount` None.
  - `test_choice_group_is_one_either_line`: 葱 or 洋葱 in one group, neither in stock → one item, key `c:...`, `names == ["葱", "洋葱"]`, group = 葱's category; one of them in stock → no item.
  - `test_optional_line_not_listed`.
  - `test_unrecognized_grouped_last`: an unmatched line → group `unrecognized`, key `n:...`, sorted after `seasoning` and `other`.
  - `test_groups_follow_category_order`: items from meat, vegetable and seasoning come out ordered vegetable, meat, seasoning; inside a group by first appearance (dish order, then line order).
  - `test_servings_notes`: a recipe with servings 2 for headcount 4 → one note; servings None or equal → none.
  - `test_nothing_missing_gives_empty_list`: every line in stock → `items == []`.
  - `test_list_skips_deleted_recipe`: an id no longer in `recipes` → ignored, no error.
  - `test_no_amount_invented`: for every item of a mixed fixture, every part's `amount` equals a stated `RecipeIngredient.amount` of that dish and line (or is None).
  - `test_carry_over_keeps_user_work`: old draft with a hand-added line, a removed key that is on the new draft, a note on a key that is on the new draft, and a note on a key that is not → new draft keeps the added line (last in its group), drops the removed key's item and keeps it in `removed_keys`, keeps the note (with `edited` True), forgets the note of the vanished key.
  - `test_group_of_uses_dictionary`: `group_of(session, "香菜")` with a seed or fixture entry of category vegetable → `"vegetable"`; a personal alias resolves too; `"纸巾"` → `"other"`.

- [ ] **Step 2: Run, expect failures.** Run: `& $py -m pytest tests/test_shopping.py -q`.

- [ ] **Step 3: Implement** `build_list` from `compute_missing` (the missing lines and choice groups, its rules for optional lines and satisfied groups) and `sum_exact_amounts` (the exact shortfalls: an ingredient with `needed > have` becomes an item with `shortfall`; when it is also missing, the missing item gets no shortfall). Parts come from the recipe lines of the listed ingredient (all non-optional lines of that `ingredient_id`, or that name for an unrecognised one) in the plan's dishes. A child entry groups under its own category. `removed_keys` empty.

- [ ] **Step 4: Run.** Same command → pass.

- [ ] **Step 5: Commit (user).** Message: `feat: shopping list builder in code - missing lines, exact shortfalls, merged by ingredient, grouped by category`

---

### Task 5: Save and list endpoints

Spec 6.1 (checks, recheck), 6.2 (one meal, overwrite, where the list lives), 6.4, 6.5, 6.6.

**Files:**
- Create: `backend/minemydinner/api/saved_plans.py` (router included in `main.py` beside `plan_edits`)
- Modify: `backend/minemydinner/agent/edits.py` (`recheck`), `backend/minemydinner/api/chat.py` (`read_thread` and `_items` report saved status), `backend/minemydinner/main.py`
- Test: `backend/tests/test_saved_plans_api.py`, `backend/tests/test_agent_edits.py`

**Interfaces:**
- Consumes: `thread_lock`, `check_reply` (Task 1); `write_saved_plan`, `card_fingerprint`, `saved_plans`, `saved_plan_id` (Task 2); `build_list`, `carry_over`, `group_of`, `ShoppingDraft`, `ListItem` (Task 4).
- Produces: `recheck(session, ctx, values: dict, locale: str) -> tuple[list[Conflict], dict]` in `agent/edits.py`: runs `validate_plan` on the newest card's dishes with its overrides; returns the H2 conflicts no override covers and, when there are any, the state update that writes the card back with them marked (the edited-card path for an edited card, `_restored_card` of the card itself for a model card), else `{}`.
- Produces (HTTP, all under `/api/chat/threads/{thread_id}`; save runs inside `thread_lock`, the list endpoints use a row lock instead, see below):
  - `POST /plan/save` body `{reply_id, locale}` → 200 `{"plan_id": int, "list": ListView}`. Refusals: `thread_busy`, `no_plan` (no dishes), `stale_card`, 409 `unresolved_conflicts` with `{"plan": client card}` (open conflicts on the card, or new ones from `recheck`, whose update is written first).
  - `GET /shopping-lists/{plan_id}` → `ListView`.
  - `PUT /shopping-lists/{plan_id}` body `{items, removed_keys}` → `ListView` with `confirmed` false (a draft save).
  - `POST /shopping-lists/{plan_id}/confirm` body `{items, removed_keys}` → `ListView` with `confirmed` true.
  - `POST /shopping-lists/group` body `{name}` → `{"group": str}` (`group_of`).
  - `ListView`: `{plan_id, confirmed, saved_at (meal_plans.confirmed_at), titles: [recipe_title in order], items, removed_keys, servings_notes}`. List endpoints refuse a plan id not in this thread's `saved_plans` with 404 `not_found`; they do not check `newest_reply_id` and are not refused while a run is in progress. They read the thread's `saved_plans` without writing the state, and touch only the `shopping_lists` row under `SELECT ... FOR UPDATE`, not the thread lock, so a list edit never waits for a run.
  - Items sent by the client are validated as `ListItem`; a hand-added item without a key gets `u:<uuid4 hex>`; at most 200 items, names 1-100 characters, `note` at most 200.
- Produces (`GET /threads/{id}`): each assistant item gains `saved: {"plan_id": int, "current": bool} | null` (the reply that `saved_plans` names, `current` = fingerprint of its card equals the stored one) and the thread gains `saved_plan_id` and `lists: {str(plan_id): ListView}` for every saved plan of the thread.
- Save flow (spec 6.1, 6.2, 6.6), in order: lock; `_editable`; `check_reply`; refuse when the card has no recipes or has open `edit.conflicts`; `recheck`; `write_saved_plan(session, values, card, values.get("saved_plan_id"))`; build the list with `build_list` and, when a draft or list row exists for that plan, `carry_over(old, new)`; upsert the row with `confirmed` false; `update_state(config, {"saved_plan_id": id, "saved_plans": {...old, str(id): {"reply_id", "fingerprint"}}}, as_node="present_plan")`; commit.

- [ ] **Step 1: Failing tests** in `test_saved_plans_api.py` (reuse the `env` fixture shape of `test_plan_edits_api.py`):
  - `test_save_writes_plan_and_draft`: plan, save → 200, one `meal_plans` row, a `shopping_lists` row `confirmed` false whose items match `build_list`; `GET /threads/{id}` shows the reply `saved.current` true and `lists[plan_id]`.
  - `test_save_again_same_meal_overwrites`: save, remove a dish, save → same `plan_id`, one row, items updated; the reply's `saved.current` false after the remove and true after the second save.
  - `test_save_after_change_turn_moves_list`: save, a change turn that produces a new reply, save the new reply → same `plan_id`; `saved_plans[plan_id].reply_id` is the new reply; the old reply's `saved` is null.
  - `test_new_meal_saves_new_row`: save, a `new_meal` turn, save → two rows; both lists in `lists`.
  - `test_save_blocked_by_open_conflict`: a card with an open conflict (a rule added after planning, then an edit so the card marks it) → 409 `unresolved_conflicts`, nothing written.
  - `test_save_rechecks_new_conflict`: plan, then add a dietary rule for the user that the plan's dish breaks (no edit) → save is 409 with `plan.edit.conflicts` non-empty and the dish marked; the thread's newest card is that marked card; no `meal_plans` row.
  - `test_save_passing_card_not_rewritten`: a revised card with `unfinished` → save → the stored reply card still has `unfinished` (compared to before).
  - `test_save_stale_card_refused`: as Task 1's stale test, for save.
  - `test_save_no_dishes_refused`: an early-stop reply → 409 `no_plan`.
  - `test_draft_put_and_confirm`: PUT an edited list (one note, one removed key, one added line without a key) → `confirmed` false, the added line got a `u:` key; confirm → `confirmed` true; a further PUT → `confirmed` false again (spec 6.4).
  - `test_list_editable_during_run`: while the thread lock is held by the test, PUT returns 200 (the list does not take the thread lock).
  - `test_list_of_other_thread_404`.
  - `test_resave_carries_user_work`: confirm a list with an added line and a removed key, change the plan, save again → the new draft (`confirmed` false) keeps the added line and the removal.
  - `test_group_endpoint`: `{"name": "香菜"}` → `vegetable`; `{"name": "纸巾"}` → `other`.
  - `test_save_makes_no_model_call`: the scripted model's call count is unchanged by save, PUT and confirm.
  - `test_agent_edits.py::test_recheck_marks_only_uncovered`: an override covering one conflict and a new rule → `recheck` returns only the new conflict.

- [ ] **Step 2: Run, expect failures.** Run: `& $py -m pytest tests/test_saved_plans_api.py tests/test_agent_edits.py -k "save or list or recheck or group" -q`.

- [ ] **Step 3: Implement** per Interfaces. The row lock: `select(ShoppingList).where(plan_id == ...).with_for_update()`.

- [ ] **Step 4: Run.** Same command, then `& $py -m pytest -q` → pass.

- [ ] **Step 5: Commit (user).** Message: `feat: save and shopping-list endpoints - recheck before saving, one row per meal, drafts carried over`

---

### Task 6: Frontend: the save button, saved state, list editor and copy

Spec 6.1-6.6.

**Files:**
- Create: `frontend/src/lib/shopping.ts`, `frontend/src/components/ShoppingList.tsx`
- Modify: `frontend/src/lib/chat.ts` (types: `ThreadItem.saved`, `ThreadState.savedPlanId`, `lists`), `frontend/src/components/PlanCard.tsx`, `frontend/src/components/MessageList.tsx`, `frontend/src/components/ChatPage.tsx`, `frontend/src/app/globals.css`, `frontend/messages/zh.json`, `frontend/messages/en.json`
- Test: `frontend/src/lib/shopping.test.ts`, `frontend/src/components/ShoppingList.test.tsx`, `frontend/src/components/PlanCard.test.tsx`, `frontend/src/components/ChatPage.test.tsx`

**Interfaces:**
- Consumes: Task 5's endpoints and `ListView`, `ListItem` shapes.
- Produces: `savePlan(threadId, replyId, locale) -> Promise<{plan_id: number; list: ListView}>`, `putList(threadId, planId, draft) -> Promise<ListView>`, `confirmList(...)`, `groupOf(threadId, name) -> Promise<string>` in `lib/shopping.ts`; `shoppingText(list: ListView, t: (key: string, values?) => string, locale: Locale) -> string`.
- Copy text format (spec 6.4), built by `shoppingText` from the confirmed items: a title line `购物清单 · {M月D日}（{titles joined by "、"}）` / `Shopping list · {Mon D} ({titles joined by ", "})`; a blank line; per non-empty group in `GROUP_ORDER`, the group name, then `- {name or "A 或 B" / "A or B"}{ amount}{（parts）}`. Amount: the item's `note` when set, else `还差 {n} {unit}` / `{n} {unit} more` for a shortfall; parts `{title}：{amount}` joined by "，" (`{title}: {amount}` with ", "), where a part's amount is `text`, else `{amount} {unit name}`, else nothing; a shortfall adds `库存 {have} {unit}` / `have {have} {unit}` to the parts. Servings notes go last, one line each.

- [ ] **Step 1: Failing tests.**
  - `shopping.test.ts`: "builds the example text": the spec 6.4 example (番茄炒蛋, 葱爆羊肉; 番茄, 大葱, 羊肉片, 鸡蛋 short by 1 with 2 in stock) gives exactly the spec's text in zh; an English version; an either line reads "葱 或 洋葱"; a note replaces the computed amount; empty groups are left out.
  - `PlanCard.test.tsx`: "shows 就这个了 on the newest card with dishes"; "disabled with the reason when a conflict is open"; "shows 已保存 when the card is saved and current"; "shows 已保存的是之前的版本 and 保存这一版 when the meal's saved card is another or changed"; "no save button on an older card"; "no save button on a card without dishes".
  - `ShoppingList.test.tsx`: renders groups in order with parts; remove a line → PUT without it and its key in `removed_keys`; edit an amount → PUT with `note` and `edited`; add a line "香菜" → calls `groupOf`, the line appears under 蔬菜; "empty list can add and confirm"; "确认并复制" → POST confirm then `navigator.clipboard.writeText(shoppingText(...))`; "copy falls back to a text box" when `writeText` rejects; editing after confirming shows 有未确认的修改.
  - `ChatPage.test.tsx`: "saving shows the list under the saved card" and "a 409 unresolved_conflicts replaces the card with the marked one".

- [ ] **Step 2: Run, expect failures.** Run: `npx vitest run src/lib/shopping.test.ts src/components/ShoppingList.test.tsx src/components/PlanCard.test.tsx src/components/ChatPage.test.tsx`.

- [ ] **Step 3: Implement.**
  - `PlanCard`: the save area under the dishes, only when `actionable` and the card has recipes; the button is disabled while `busy` or when `edit.conflicts` is non-empty (then the reason line). Saved state from `item.saved` and the thread's `savedPlanId`.
  - `MessageList` renders `ShoppingList` under the card whose `item.saved` names a plan in `lists` (older cards included; their dishes stay read-only).
  - `ShoppingList`: groups and lines; per line × remove, an amount text field (saved on blur or Enter), the name editable the same way; "+ 加一行" with a name and an amount, group from `groupOf` and a group select; "确认并复制"; status "有未确认的修改" when `confirmed` false after a confirm; "不用买东西" when there are no items; servings notes. Every committed change PUTs the whole draft. List edits stay enabled while a run streams.
  - Strings (zh / en) for the button, the saved states, the reason, the list's group names (`shopping.group.<category>`, `unrecognized` "未识别" / "Unrecognised"), and the list actions.

- [ ] **Step 4: Run.** Run: `npx tsc --noEmit; if ($?) { npx vitest run }` → pass.

- [ ] **Step 5: Commit (user).** Message: `feat(frontend): save the plan, the shopping list editor, and copy as text`

---

### Task 7: Docs, carryover, and the browser check

Spec 9; spec 8's browser criterion.

**Files:**
- Modify: `docs/design.md` (5.3 `shopping_lists` row: `confirmed`, drafts; 7.1 `make_shopping_list` is code behind the save endpoint, not a model tool; 7.3 the "This one is good" line: the card's button saves through an endpoint, typed words in plan 3b-3; 7.5 "Edits live in the conversation state until the plan is saved" and the edit log copied on save; T1.5 row; T1.9 row adds the conversation history list and that deleting a conversation keeps its saved plans and confirmed lists and deletes its drafts), `docs/planner-chat-flow.md` (saving after a plan; what a new meal clears), `docs/private/architecture-overview.md` (sections 2, 4, 6.2, 6.3, 6.11, 8, 12), and the Chinese copies `docs/private/planner-chat-flow.zh.md`, `docs/private/architecture-overview.zh.md`; `docs/phase-1-carryover.md`.
- No test files.

- [ ] **Step 1: Update the docs** above. The architecture overview's "Next" line names plan 3b-3 after 3c.

- [ ] **Step 2: Carryover.** Close with status lines: the reply-id part of "Plan edit endpoints (Task 3 review)", "Edits and messages are not serialised on the server", "Merge one ingredient across dishes", "In stock but not enough", "The feasibility check ignores exclude recently cooked". Scope down "Household measures on the list" (the list shows `raw`; the measure-word field stays open, → later extraction work). Add, each with a status tag: T1.9 conversation history list, conversation deletion keeping saved plans and confirmed lists and deleting drafts; T1.6 friend deletion leaves the deleted friend's `diner_id` in saved `constraints` until the cleanup; plan 3b-3 saving by typed words through the same save function. Update the section counts table.

- [ ] **Step 3: Browser check on the test database.** Start the backend with `DATABASE_URL` set to the `minemydinner_test` URL for that process (the user sets nothing in `.env`), and the frontend. Check, at desktop width: plan a meal in shopping mode with a missing ingredient; 就这个了; the list shows groups in order with each dish's amount; remove a line, edit an amount, add "纸巾" (goes to 其他) and "香菜" (goes to 蔬菜); reload: the draft is kept; 确认并复制 and paste the text into the Composer to read it (do not send); change a dish by message, see 已保存的是之前的版本, save again, the added lines are kept; a card with a red conflict cannot be saved. Report what was seen; any problem goes to the user before a fix.

- [ ] **Step 4: Commit (user).** Message: `docs: plan 3c - saving plans and the shopping list in design, flow, architecture overview and carryover`
