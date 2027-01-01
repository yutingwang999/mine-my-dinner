# `main_v5` investigations (2026-12-31)

Task 1 of the main agent tools decoupling plan. No code was changed.

## 1. `partial_named_missing_and_soup`: refused `change_plan` calls

Run: `backend/eval_data/planning/runs/20261230T114244Z-revise-shortlist-vectors-agent/`
(`main_v4`).

The plan was 2 青椒肉丝 (meat) and 6 蒜蓉西兰花 (vegetable). The user wrote
"西兰花换成糖醋里脊，顺便添一道汤" (swap the broccoli for sweet and sour pork, and add a soup).
糖醋里脊 is not in the library.

### The turn

It used all 8 model calls (`MAIN_MODEL_CALL_LIMIT`):

- Calls 1-2: four `search_recipes` (糖醋里脊, soups, 里脊 酸甜 炸肉, 糖醋).
- Call 3: `change_counts`, add 1 soup. Target: 2 dishes, 1 soup.
- Calls 4-8: five `change_plan`, listed below.

| # | Arguments | Status | `refused` | Dishes after |
|---|---|---|---|---|
| 1 | `replace: [{out: 6, in: 11}]` | changed | none | 2, 11 |
| 2 | `replace: [{out: 6, in: 11}]` | unchanged | 6 `not_in_plan` | 2, 11 |
| 3 | `remove: [11]` | changed | none | 2 |
| 4 | `add: [13, 11]` | changed | 11 `past_target` | 2, 13 |
| 5 | `add: [3]` | changed | none | 2, 13, 3 |

(11 番茄蛋花汤 and 13 紫菜豆腐汤 are soups, 3 宫保鸡丁 is a meat dish.)

So only two of the five calls refused anything. The design's "refused four times" does not
match the saved turn.

### Why each was refused (`agent/main/changes.py`)

- Call 2: `removable` refuses a dish that is not in the plan. Call 1 had already replaced 6,
  and the model sent the same call again. A pair applies whole or not at all, and `addable`
  is not reached once `out` is refused, so the result does not say that 11 is already in.
- Call 4: `_past_target`. The target is 1 soup, 13 filled it, and 11 would be a second one.

### Cause

- The refusals: a model reading (a repeated call, then two soups asked for a target of one).
  Both refusals are correct. No tool defect.
- The fixed reply "这次没处理完，请换个说法再试一次。": a limit. After call 5 the plan met its
  target with no problems, but no model call was left to write the reply.
- The scenario failure (蒜蓉西兰花 removed, 糖醋里脊 never reported missing): a model reading.
  Call 1 put a soup in the vegetable dish's place. The code allows that: only a stated
  meat/vegetable split and going past the target are refused, and the gap was reported in
  `problems` and `count_gaps`. Call 5 then filled the gap with a meat dish instead of
  restoring 6, although the user's swap could not be done.

Also seen: when a limit ends a turn, the changed plan is kept and its card is attached, while
the reply says the request was not finished. The user gets a different plan with no
explanation.

### Recommended fix

No defect in the refusal rules; no extra task. Two notes for planned tasks:

- Task 2 (refusals with titles): a `not_in_plan` id may be neither in the current plan nor
  among the added ids (id 6 in call 2), so its title needs its own lookup, and the id may
  not exist at all. Cover this case in `test_every_refusal_names_the_dish`.
- Re-check this scenario in the paid rounds (Task 11). The planned changes do not directly
  stop a repeated call or a cross-category replace, so it may still fail.

User decision (2026-12-31): no extra fix. The title lookup for a `not_in_plan` id goes into Task 2. The turn a limit ends with a changed plan kept is a carryover item ("Deferred from the main agent tools decoupling plan").

## 2. Text written beside a tool call

### Finding

It never reaches the chat reply, neither live nor after a reload.

### Code path

1. The model returns an `AIMessage` with both `content` and `tool_calls`. It is stored in the
   thread's messages.
2. Live stream (`backend/minemydinner/api/chat.py`): the run streams only `updates` and
   `custom` (no token stream). For an agent thread, `agent_events_for_update` emits only a
   progress step for the `model` node, and emits messages only from
   `FinishTurnMiddleware.after_agent`.
3. `FinishTurnMiddleware.after_agent` (`agent/main/turn.py`) takes `state["messages"][-1]` as
   the reply. `_events_for_update` also skips any message with `tool_calls`.
4. Reload: `_items` and `_visible_messages` skip any `AIMessage` with `tool_calls`.
5. Frontend (`components/ChatPage.tsx`): it shows `message` events and the thread's items. It
   handles `token` events, but the backend never sends one.

When a limit ends the turn on a message with tool calls, its text is replaced by the fixed
limit reply.

The text stays in the history sent to the model, so the model may treat it as already said
and leave it out of the final reply.

### Evidence from saved runs

In the `main_v4` agent runs dated 2026-12-30, 4 of 666 main-model responses with tool calls
also had text. None of the 419 responses without tool calls was empty.

- `both_sides_below_total_with_soup`: the question to the user was written beside
  `change_counts`, then repeated word for word as the final reply.
- `own_allergy_sesame_en`, `both_sides_below_total_en`,
  `too_many_tomatoes_but_the_plan_has_potatoes`: a short "I will do X" line, not shown; the
  final reply stands on its own.

No user-visible loss was seen in these four.

### Reproducing test (idea, not run)

In `backend/tests/test_chat_api_engine.py`, script the model with
`tool_call("get_inventory", {}, content="Your milk expires today.")` and then
`AIMessage("Done.")`. Post a message and read both the stream and `GET /threads/{id}`. Today
the only `message` event and the only assistant item are "Done.". A test that expects the
first sentence in the reply would fail.

### Recommended fix

No code defect: showing only the last message is consistent live and on reload, and the
prompt says "Your last message without tool calls is the reply the user reads". The remaining
risk is small. If it is to be reduced, add to `main_v5.md` (Task 9, or with Task 2's "Changes"
line): "Text written beside a tool call is not shown; put everything the user needs in the
final reply." Joining the intermediate text into the reply in code is not recommended: it
would have duplicated the question in the first case above and added filler in the others.

User decision (2026-12-31): no code change; `main_v5.md` gets the line, in Task 2.
