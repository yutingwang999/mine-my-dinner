# The Planning Conversation: Route, Reader, New Plan, Change

This document follows one user message through the planning conversation: which node reads it, which model is called, what code decides, and what the user gets back. It is written from `backend/minemydinner/agent/graph.py` (`build_graph`) and the modules it calls. Related: `docs/planner-what-each-model-sees.md` (each model's full input), `docs/planner-request-and-counts.md` (the request and the counts), `docs/planner-shortlist-and-ranking.md`, `docs/planner-feasibility-check.md`, and `docs/planner-stock-rules.md`. The design is in `docs/superpowers/specs/2026-11-22-phase-1-plan-3b2-revise-simplification-design.md`.

**Whenever the conversation's flow changes, this document is updated in the same change.**

## How to read this document

The document describes the code **as of Phase 1 plan 3b-3b** (the parse: "at least" counts, group-word categories, the who-eats lines; after plan 3b-3a's reader: its rule table, avoid categories, typed saving). Prompt versions: `route_v6`, `parse_v10`, `planner_v5`, `follow_up_v12`, `pick_v6` (`PROMPT_VERSIONS` in `backend/minemydinner/agent/request.py`).

Three labels separate what the code does now from what it did before:

| Label | Meaning |
|---|---|
| (no label) | **Current.** The code does this today, for every new conversation. |
| **[Compatibility]** | Current code that exists only for a thread, card or record saved by an earlier version. A new conversation never takes this path. Plan 3b-2 (two) removed every such branch (its design 5.9), so nothing in this document carries this label now. |
| **[Earlier]** | No longer in the code. Kept only to explain where a current rule came from. All of these are collected in Section 5. |

A plan name in brackets, such as "(since 3b-1b)", says when a current rule arrived. It does not mean the rule is old.

The route, parse, planner, reader and picker all call models under one task: `planning` in the app, `planning_eval` in evaluation. Each task's configuration decides which model.

In the diagrams, boxes are LangGraph nodes (code names in brackets), diamonds are decisions, and a node marked ⏸ interrupts the conversation until the user answers a card (`interrupt`).

**The main idea of the current design:** a follow-up on a plan with dishes does not go through the route. The reader (`read_follow_up`) reads it once and answers what the message wants. On a change, code works out which dishes change (the frame, `build_change`), and the picker (`pick_dishes`) only chooses dishes for the slots the frame leaves. Code checks every answer. A change turn makes at most seven model calls.

---

## 1. The whole flow

```mermaid
flowchart TD
    S([The user sends a message]) --> RF{"_reads_follow_up:<br/>the current plan has dishes,<br/>and the message is not the fixed<br/>plan-again or button text?"}
    RF -->|"yes"| RD["Reader read_follow_up<br/>(model call 1: follow_up_v12,<br/>answers FollowUpReading;<br/>read again when a wish changes nothing)"]
    RF -->|"no"| R["Route route_intent"]

    RD -->|"kind = change"| BC["Change branch build_change<br/>(Section 3)"]
    RD -->|"kind = new_meal<br/>(intent = plan)"| PR
    RD -->|"kind = people<br/>(intent = revise)"| PR
    RD -->|"kind = other"| O
    RD -->|"kind = accept"| SW["save_by_words: the save button's steps<br/>(save_newest, no model call) → fixed reply"] --> E1

    R -->|"the message is the fixed plan-again text<br/>and the thread has a parsed request"| RP["no route, no parse<br/>intent = plan, the last parse reused"]
    R -->|"the message is a next-action button's fixed text<br/>(any mix, no time limit, ...)<br/>and the thread has a parsed request"| AB{"Is there a card to change?<br/>(_button_card: the newest card, which keeps its own request)"}
    AB -->|"yes: code changes the card's request (apply_action)<br/>no route, reader or parse call, no question"| BK{"Was the card's plan kept (plan_kept),<br/>or its change done only in part (unfinished)?"}
    BK -->|"yes"| BC
    BK -->|"no (no plan, early stop, failed new plan)"| LC
    AB -->|"no card"| U0["unclear: the fixed did-not-understand reply"] --> E2
    R -->|"otherwise: call the route model<br/>(model call 1: route_v6)"| RM{"Route answer"}
    RM -->|"other"| O["other: the fixed reply<br/>(no planning, no record)"] --> E1([End])
    RM -->|"unsure (always),<br/>revise with no plan yet"| P0["treated as plan"]
    RM -->|"plan / revise (after an early stop)"| PR
    P0 --> PR
    RP --> AP

    PR["Parse parse_request<br/>(model call 2: parse_v10)<br/>with intent revise, one line is added at the end:<br/>[App note] Current plan: ...<br/>with a confirmed set, the who-eats lines by label<br/>(in that note, or as their own app note)"] --> AP{"after_parse<br/>(code only)"}

    AP -->|"the request contradicts itself (request_problem)<br/>and this message has not been asked about"| Q["⏸ Question ask_question<br/>(one node: the contradiction if any,<br/>otherwise the mode / dish count)"] --> PR
    AP -->|"contradiction, already asked"| U["unclear: the fixed did-not-understand reply"] --> E2([End])
    AP -->|"intent = revise, read as people"| DP["⏸ Diner card select_diners, follow-up shape<br/>(starts from the confirmed set; with none,<br/>from the plan's own facts: the user + headcount − 1 others)"]
    DP -->|"after_diners: a people turn<br/>(confirmed, or skipped: the set stays):<br/>adjust, or make it again when<br/>more than half must change"| BC
    AP -->|"intent = revise, the plan has no dishes<br/>(after an early stop)"| DC{"Diner card needed?"}
    DC -->|"yes"| D
    DC -->|"no"| LC
    AP -->|"new plan: no request style set yet"| ST["⏸ Request style card ask_style<br/>ask first / plan first"] --> AP
    AP -->|"new plan: style ask-first,<br/>no mode or no dish count, not asked for this message"| Q
    AP -->|"new plan: card_needed is true"| D["⏸ Diner card select_diners<br/>(follow-up shape when a set is confirmed)"]
    AP -->|"plan again with the reused parse:<br/>a friend in the settled set was deleted"| D
    AP -->|"otherwise"| LC

    D --> LC["load_context:<br/>defaults, the spec, a new planning_runs record<br/>(intent set to plan)"]
    LC --> PLAN["New-plan branch (Section 2)"]
```


### What each decision rests on

| Decision | Condition (code) | Why |
|---|---|---|
| Reader, not route | `_reads_follow_up`: the current plan has dishes (`_has_dishes`), the last message is a typed user message, and it is neither the plan-again text nor a button's text | Spec 5.1: a follow-up is read once, by a reader that sees the plan, the conditions, the diners' rules and the whole conversation together |
| Read again | `reading_changes_nothing`: a `change` reading with a wish, but no `remove`, `add`, `wish_targets`, stated count or condition, and a `meal_avoid` equal to the plan's | Code checks the structure, not the words. The re-ask text is neutral (plan 3b-3a): the reading changes nothing, read the message again as it is and give the whole reading; leaving the plan, asking which dish, or stating the change are all acceptable, and it never says to remove or add a dish. The second reading is used whatever it says. A reading with no wish is never read again, so the which-dish question is untouched. The re-read takes one call from the picker's turn budget |
| The reading's path | `after_reading`: `change` → `build_change` (with `also_accepts`, a change that made a new version ends its reply with the fixed sentence "改好了，确认没问题再点“就这个了”。" and is not saved); `new_meal`, `people` → the parse; `accept` → `save_by_words` (typed saving, below); `other` → the fixed reply | `READING_INTENTS`: change and people are recorded as intent revise, new_meal as plan, accept and other as other |
| No route (plan again) | `_reuses_parse`: the last message is exactly the fixed plan-again text and `state.request` is set | Plan again reuses the newest parse and saves two model calls |
| No route (next-action button) | `_is_action_message`: the last message is exactly one of the five buttons' fixed texts (`ACTION_MESSAGES`, both languages; a test keeps them equal to the frontend's) and `state.request` is set | Code knows what a button changes |
| No parse for a button either (since 3b-1b) | `_button_card`: the newest reply's card keeps the `request` it was built from. Code changes one field (`apply_action` in `agent/actions.py`: allow shopping → shopping; fewer dishes → the total down by one, never below one; no time limit → the limit cleared; any mix → the sides cleared, the total kept (`relax_split`; a typed `any_mix` starts from the same request, `any_mix_request` in `agent/change_step.py`); named ingredients optional → `must_use` and `all_use` moved into `prefer_use`). A card with `plan_kept` (the plan stayed) or `unfinished` (the change was done only in part) goes to the change branch; any other card plans from scratch. A button pressed with no card to change gets the fixed unclear reply, with no model call | The button keeps that turn's other conditions. On a card whose plan was kept or changed in part, it keeps the hand edits and re-runs only the parts not done. The record carries `request["button"]` |
| unsure becomes plan | The route answers `unsure` | A message on a plan with dishes never reaches the route, so when the route runs there is no dish to change. (**[Earlier]** an unsure answer showed a revise-or-plan choice card, Section 5) |
| revise becomes plan | `current_plan` is empty | There is no plan to change. A no-plan or early-stop reply counts as "a plan with no dishes": a route answer revise parses the message as a follow-up and plans from scratch |
| Contradiction question | `request_problem`: the meat and vegetable ranges do not fit the total, or the total is over the limit | Asked in every style, at most once per new message. On the change branch, contradicting stated counts get the did-not-understand reply (no question) |
| No ask-first question with intent revise | `_revises(state)` is true | Unstated fields come from the current plan (`carry_unstated`), not from the defaults |
| Diner card | New plan: `card_needed` (table below). A `people` reading always shows it. Plan again with the reused parse ignores `card_needed` and checks only whether a friend in the settled set was deleted (`friend_deleted_since`). With a confirmed set, or on a `people` turn, the card takes its follow-up shape (`build_follow_up_card`): it starts from the confirmed set (on a thread with none, from the plan's facts, `settled_from_plan`), and its total from the headcount the parse states (`parsed_headcount`, before `carry_unstated`) | A change in who eats must be confirmed by the user, never made quietly; plan again reuses the people already confirmed; nobody leaves the set without the user's own act |
| After the card | `after_diners`: a `people` reading on a plan with dishes → `build_change` (the plan is adjusted, never planned anew); anything else → `load_context` | Plan 3b-2 (two) spec 5.1: hand edits and locked dishes survive a change in who eats |
| Order of the checks | contradiction → intent revise (people shows the card / the card check when there are no dishes) → request style → ask-first question → diner card → `load_context` | Intent revise comes before the request style, so a follow-up never shows the request-style card |
| Request-style card | No `request_style` in the database yet | Asked once; skipped means plan first |
| Ask-first question | Style `ask_first`, and `mode` is empty or no dish count was stated; not yet asked for this request | design 6.2 |

### When the diner card shows (`agent/diners.py: card_needed`)

| Situation | The card shows when |
|---|---|
| Any time | The user states a new rule of their own |
| No settled diner set yet | The user states a diet word about themselves ("吃素"); or the headcount is 2 or more, someone else is mentioned, the parse finds a guest, a saved friend is recognised, or someone else's rule is stated |
| A settled set exists | A friend in the set was deleted; a friend or guest outside the set appears; a rule the set lacks is stated; the set has others but this parse says the user eats alone; the parsed headcount differs from the confirmed one |
| A follow-up on a plan with dishes | The reader reads `people` (a change in who eats, or a lasting rule about someone): the card shows in its follow-up shape, then the current plan is adjusted on the change branch (Section 3, "A people turn"). A skipped card keeps the confirmed set; the reading's other changes still run |

### The follow-up diner card (since 3b-2 (two))

`build_follow_up_card` (`agent/diners.py`); the frontend is `DinerCard.tsx`.
- **Start**: the confirmed set. Every diner of the set who still exists is selected, plus the friends the message names. The set's meal-only rules are proposed for this meal (ticked, "save" off). The set's guests come first and keep their keys; confirming (`apply_answer(settled=)`) keeps their keys and labels, and never trusts a key the set did not issue.
- **No confirmed set**: it starts from the plan's own facts (`settled_from_plan`): the user, the plan's headcount minus one as unmatched people (`unsure` when the plan had unconfirmed diners, otherwise `none`), no meal-only rules, no guests.
- **The total**:
  - when the message states a headcount (`parsed_headcount`), that number, never below the people preselected. When the stated number is below, the card shows a notice (`stated_total`) and code unticks nobody;
  - otherwise the set's headcount plus the people the message adds (new guests and newly matched friends). A turn with no parse (a button, or plan again) states no number: `parsed_headcount` is reset by every new message.
- **Unnamed people in the message** (plan 3b-3b): the parse, which sees who eats by label whenever a set is confirmed, states for each unnamed guest whether that person already eats (`already_eating`). Code only matches the statement against the set (`match_unnamed`, shared with `card_needed`), in the parse's order:
  - joining now (or a first turn, with no set): a new guest;
  - already eating, no rule: takes one of the set's unnamed people (unnamed guest rows first, then unmatched people) and is not listed;
  - already eating, with a rule (allergy, avoid item or diet word): the rule is proposed on the first unused unnamed guest row by guest number; with no such row, one of the unmatched people becomes an unnamed guest row with the rule (`others` one lower, the total unchanged); a diet word, which never becomes a rule, always shows the card (`card_needed`), so its hint on that row reaches the user;
  - already eating, with no unnamed person left: the set contradicts the statement, so a new guest (the user unticks).
- **Frontend, follow-up card only** (the card carries `others_answer`, even when null):
  - unticking a person or removing a guest lowers the total by one; ticking back or adding one guest raises it by one;
  - "fill in" on the unmatched people turns them into named guests and keeps the total.
  - The first-turn card is unchanged: its total only rises to fit the people ticked and added.
- **Invariant**: confirming the card untouched gives back the set plus exactly what the message added.

**One-meal avoidance**: words about this meal only ("今天不想吃土豆") are nobody's lasting rule and show no card.
- First turn: the parse puts it in `meal_avoid` (`parse_v10`).
- Follow-up: the reader gives this meal's **whole** `meal_avoid` list after the message, so "香菜其实放点也行" takes 香菜 off the list and the avoidance is withdrawn.
- It is this meal's own rule (diner key `meal`, `with_meal_avoid`) and goes into no profile. A word that means a whole kind of food covers the dictionary's whole category: on a follow-up the reader states the category (`avoid_groups`, plan 3b-3a; a value outside `CATEGORIES` is ignored and the word is one food, and so is a category for a word that is itself one dictionary food, such as 芹菜); on a new plan the parse states it the same way (`avoid_groups` on `ParsedRequest`, read by `parsed_categories`; plan 3b-3b; no map of group words remains, so a word with no stated or kept category is one food, and a group narrower than a category is stated as the foods it covers in `meal_avoid`). A word that gets no category and matches no dictionary entry makes the parse be asked again once; a word still unmatched stays a text rule and the reply says only dishes with it in an ingredient name were left out. The categories are kept with the words (`constraints["meal_avoid_categories"]`, on the card, and in the turn's request, so a button on a card that kept its plan, or one that plans anew, still has them): a stated category replaces the kept one, a word restated with none keeps its own, a withdrawn word loses it.
- Taste words ("这顿不要辣的", "豆腐有点多") are a wish (`wish` / `query`), not an avoidance; a lasting rule ("我先生以后都不吃羊肉") is read as `people`.
- Code replaces a dish that breaks the avoidance, so the reader leaves `remove` empty for the dishes it touches, even when only one dish uses the food (since `follow_up_v7`; `drop` is only for words that point at a dish and say it is not wanted).

The plan card keeps `meal_avoid` and `meal_avoid_categories` for later turns (server only). "Plan again" reuses the stored request, so it keeps that request's `meal_avoid_categories` too (a word the reader added on a change turn keeps its category).

---

## 2. The new-plan branch (planning from scratch)

```mermaid
flowchart TD
    LC["load_context<br/>apply_defaults → spec<br/>the planning_runs record starts<br/>(with the route / reader and parse calls)"] --> F{"check_feasibility<br/>(code only: enough stock / recipes?)"}
    F -->|"not enough (shortfalls)"| PP
    F -->|"enough"| PL["planner<br/>(model call 3+: planner_v5,<br/>a create_agent loop with the search tools;<br/>at most 6 model calls and 10 tool calls per attempt)"]
    PL --> V{"validate_plan<br/>(code only, hard checks H1–H7)"}
    V -->|"failed, fewer than 2 retries"| F
    V -->|"passed, or 2 retries done"| PP["present_plan<br/>the plan card and the reply<br/>a new model version, the record ends"]
    PP --> E([End])
```

- First attempt: the opening message is the shortlist plus the request summary ("Plan this meal.").
- Retry: one more message lists every violation of the last attempt and its dishes.
- At most 1 attempt plus 2 retries, so 3 attempts.
- When an attempt gives no answer (a call limit or the token budget): code fills the counts with usable dishes in shortlist order (`fallback_ids`) and checks them as usual; a fallback that passes does not count as a first pass.
- A taste wish that cannot be met (`planner_v5`): the planner plans by the other conditions and answers `wish_met: false`; the reply starts with the fixed sentence "菜谱库里没有符合“…”的菜，先按其他要求给你配了这份。", and the card adds "import more recipes" ("allow shopping" too in fridge-only mode).
- When every attempt fails: the closest attempt without H2 or H5 is shown (an empty one never counts) under a fixed opening. When every attempt has H2 or H5, no dishes are shown, only the reason and the next-action buttons (blocked only by a one-meal avoidance, the reason says the library has too few dishes without it). When every attempt was empty, the reply says no dishes could be put together for this request, never "0 dishes".
- When the feasibility check falls short: no model call; the reason and the next-action buttons ("allow shopping", "any mix", "named ingredients optional").

### Hard checks (`planning/validate.py`)

| Code | Meaning | New plan | Change |
|---|---|---|---|
| H1 | Missing ingredients in fridge-only mode | Fails | Frame: an unlocked dish that breaks it becomes a replace slot. Picker: a new dish that breaks it is sent back |
| H2 | Breaks a diner's avoidance or allergy, or this meal's one-meal avoidance (not covered by a confirmed keep) | Fails, and such a plan is not shown | Frame: the dish (locked ones too) becomes a replace slot and is removed when nothing replaces it. Picker: a new dish that breaks it is sent back. Final check: such a dish never stays in the result (Section 3) |
| H3 | Missing cookware | Fails | As H1 |
| H4 | Wrong dish count or meat/vegetable split | Fails | Not the model's job: with no stated count the change list sets the counts (the result card is checked with `result_spec`); with a stated count the frame adds slots or drops dishes to meet it |
| H5 | A dish that does not exist, or a duplicate | Fails, and is not shown | Picker: an id not in the library, already in the plan, or chosen twice is sent back (`apply_picks`) |
| H6 | Over the time limit | Fails | As H1 |
| H7 | A named ingredient not used | Fails | Frame: a new must-use ingredient no dish uses gets a "replace 1" choice for the picker (an add slot carries it when there is one). Picker: a new dish that does not use it is sent back; when it still does not, the original dish stays (or the add is not made) and the reply says once that it was not used |

---

## 3. The change branch

```mermaid
flowchart TD
    RR["A change reading<br/>(or a button: the card's unfinished parts, button_reading)"] --> RA["request_after (code only)<br/>the plan's request + stated counts / conditions<br/>+ the whole meal_avoid + a stated wish"]
    RA --> BC["build_change (code only)<br/>revision_spec: the counts are the current plan's own<br/>validate_plan finds the dishes that break the new request (breaking)<br/>build_frame builds the frame; a frame event<br/>a new planning_runs record (from_version)"]
    BC -->|"the stated counts contradict each other"| UN["unclear: did not understand"]
    BC -->|"the frame has a slot or a choice,<br/>and some dish is left"| PK["pick_dishes<br/>(model call 2+: pick_v6,<br/>search tool only, at most 2 searches and 3 model calls per attempt,<br/>answers PickerAnswer)"]
    BC -->|"nothing to choose, or no dish would be left"| PC
    PK -->|"no answer, or an answer cut short<br/>(a cut answer whose slots closed is salvaged)"| RE["asked again at once<br/>(uses no attempt; bounded by the turn budget)"] --> PK
    PK --> CK{"check_pick (code only)<br/>1. apply_picks: against the frame<br/>2. validate_plan: H1/H2/H3/H6 of the new dishes<br/>3. must-use choices and adds use their ingredient (must_use_misses)"}
    CK -->|"problems, one attempt so far,<br/>and the budget still holds an attempt"| PK
    CK -->|"passed, two attempts, or the budget is spent"| AD["Code adjusts the answer<br/>(drops new dishes that broke a check, a hidden named dish,<br/>withheld count drops; a wish-only slot when wish_result is no)"]
    AD --> RC{"apply_picks again:<br/>does the adjusted answer still hold?"}
    RC -->|"yes"| PC{"present_change<br/>(final check: no dish that breaks a rule<br/>or this meal's avoidance stays)"}
    RC -->|"no (for example a stated count broke)"| FB["code's fallback<br/>(only the drops and rule removals; no slot filled)"] --> PC
    PC -->|"no dish would be left"| EP["the plan stays, no card<br/>asks whether to plan a new meal"]
    PC -->|"ambiguous, and nothing can be done<br/>(the dish meant is not in the plan)"| WH["the plan stays, no card<br/>asks which dish was meant"]
    PC -->|"dishes or conditions changed"| OK["a new model version becomes the current plan<br/>reply = code's change sentences + the reading sentence when ambiguous<br/>+ the picker's note + what could not be done + an unmet wish<br/>the card offers next actions for the parts not done only"]
    PC -->|"nothing could be done"| KP["the plan stays (plan_kept)<br/>the reason + next-action buttons"]
    EP --> E([End])
    WH --> E
    OK --> E
    KP --> E
    UN --> E
```

### How it differs from the new-plan branch

**Shared:**
- the same model loop (`create_agent`) and search tool (the picker has only `search_recipes`);
- the same shortlist builder (the picker gets only its slots' dish types, without the plan's dishes);
- the same hard checks (`validate_plan`).

| | New plan | Change |
|---|---|---|
| Who reads the user's words | Route + parse | The reader, once (at most once more when nothing changes) |
| Where the counts come from | The parse + defaults | The current plan's own counts, moved by the change list's drops, replacements and adds; a stated count wins |
| Who decides what changes | The planner chooses the whole menu | Code (the frame); the picker only fills slots and picks within bounded choices |
| The model's answer | The whole menu (`PlanProposal`, with `wish_met`) | A dish or 0 per slot, the dishes per choice, `note`, `wish_result` (`PickerAnswer`, no nullable field) |
| Retries | At most 2 | At most 1; an empty or cut reply is asked again apart, at most 6 picker calls a turn |
| The reply | The model's note (code speaks first when a wish is unmet) | Code writes "去掉了… / 把A换成了B / 加了…" (one more sentence when a locked dish changes), the reader's sentence when ambiguous, then the picker's note |
| On failure | The closest attempt, or only the reason | What can be done is done; when nothing can, the plan stays |

### What the reader sees

One user message, in up to six parts:
- `Current plan:` one line per dish, `id title (type; main ingredients)`, then the marks `LOCKED` / `LOCKED KEPT CONFLICT` / `OPEN CONFLICT`, and `BREAKS THIS MEAL'S WISH` for a dish that breaks this meal's current avoidance;
- only when the user changed the plan by hand after it was proposed: one line, `The user changed this plan by hand after it was proposed: added ...; removed ....` (by title, in order; hand edits add no message, so the reader is told);
- `Diners:` who eats, from the confirmed set by label only (since `follow_up_v5`: `Diner 1 (the user)`, each other diner, each guest "for this meal only", the people not named, then `Headcount: N`), then the diners' anonymous rules;
- `Current conditions:` headcount, the counts the user stated, mode, time limit, must use, prefer using, leave out of this meal, taste wish;
- `Conversation:` the whole thread, one `User:` / `Assistant:` line per message;
- `Reply locale:`.

No recipe library, no shortlist, no tools. A full example is in `docs/planner-what-each-model-sees.md`.

When it is asked again, the same messages get one more user message with the problem: `Your reading says "...", but as given it changes nothing in the plan. Read the latest message again as it is and answer with the whole reading. Leaving the plan as it is, asking which dish is meant, or stating the change the message asks for are all acceptable.`

### The reader's answer (`FollowUpReading`)

| Field | Meaning |
|---|---|
| `kind` | `change` (change this plan) / `new_meal` (a different meal) / `people` (a change in who eats, or a lasting rule about someone) / `accept` (clearly accepts the plan to cook, no change) / `other` (not about this meal's plan; praise alone is `other`) |
| `also_accepts` | Only for `change`: the message also accepts the plan to cook |
| `ambiguous` / `reading` | Whether the message is ambiguous; one sentence on how it was read, shown only when ambiguous |
| `remove` | Dishes to remove: each an id, a `mode` (`drop`: just not wanted, the plan gets smaller; `replace`: another dish in its place), the `quote` of the user's words that point at it, and for a replace the dish the user named, `with_name`; `for_wish` when it is replaced only to meet the wish |
| `add` | Dishes to add: a dish type (one of the six types, or null: any type) and a count, or a dish the user named, `name`; `for_wish` when it is added only to meet the wish |
| `wish` / `wish_targets` | The taste wish in the user's words; `wish_targets` lists only the plan's dishes the wish is about, most touched first, and is empty when the wish only guides a dish the message removes or adds; a wish for something the plan lacks ("想吃点水产") becomes an add or a replace, never a wish alone |
| `meal_avoid` | This meal's **whole** list of things to leave out after the message |
| `avoid_groups` | The words of `meal_avoid` that mean a whole kind of food, each with its dictionary `category` |
| `counts` | Only the counts the message states, absolute for the whole plan ("少一个菜" is written as the number it gives on the plan shown) |
| `conditions` | The stated mode, time limit (or its clearing), must use, prefer use; `any_mix` (meat and vegetable dishes in any mix) and `no_longer_must_use` (must-use names taken back) |

The reading never holds new dishes (the picker's job) or the final counts (code's job). Each request is applied once: a dish in `remove` is never also in `wish_targets`.

### How code builds the frame (`agent/frame.py: build_frame`)

In order. The last column names the **[Earlier]** after-the-fact check of the 3b-1 / 3b-1b revise step that the step took over (Section 5); it is history, not current behaviour.

| Step | What it does now | [Earlier] check it took over |
|---|---|---|
| 1. Named removals | `drop` removes the dish; `replace` makes a replace slot with no dish type; a named replacement that equals a library title and is usable is placed directly, any other name makes a named slot for the picker. A locked dish needs a quote, and the quote need only be in this message (whether it points at the dish is the reader's judgement), otherwise it is refused (`locked_without_quote`) | R1, R2, R3 |
| 2. Dishes that break the new request | A diner rule, this meal's avoidance, stock in fridge-only mode, cookware, the time limit: each becomes a replace slot with no dish type. A locked dish is replaced only for a rule or the avoidance; stock, cookware and time never move a locked dish. A dish the reading itself drops gets no slot and just goes | "A dish with a red conflict or breaking the one-meal avoidance must be replaced" |
| 3. The wish's targets | Each of the reader's `wish_targets` becomes a replace slot for the wish, unlocked dishes only, at most half of them (rounded up, at least 1), in the reader's order; a removal the reader marked `for_wish` (a dish replaced only for the wish) counts toward that limit first and is itself never capped; a locked target, an id not in the plan and one over the limit go to `ignored`, and the locked and over-the-limit ones also to `locked_wish_targets` and `capped_wish_targets`. A wish that touches no dish and guides no new dish changes nothing, and the reply says so; when every target is locked the reply says they stay, and when some targets are over the limit it says once that a wish changes at most half of the dishes at a time and the user can ask again (it states the cap's effect, it does not judge the wish) | R4 |
| 4. Adds | A named dish: placed when it equals a library title and is usable, recorded missing when a hard condition hides it (over the time limit, breaks a rule); any other name makes a named add slot the picker searches for, and only when it finds nothing is the dish said to be not in the library. A typed add: one add slot per dish. An add with no type ("再添两道"): one slot per dish, a meat or a vegetable dish the picker chooses (it counts toward a stated total, not toward either side; code rejects any other type) | R8 |
| 5. Counts | No stated count: the change list sets them (a replace slot counts as its dish's type). Stated counts: only the stated fields bind; they are recorded in `count_ranges` and checked on the picker's result; above the plan code adds slots (typed only where the side ranges force it: with a total and no split, or a button that raises the total, an add either side may take is an untyped slot the picker fills, plan 3b-3a), below it drops first new dishes not yet chosen, then unlocked dishes (a "drop exactly N" choice for the picker when there are more candidates than needed) | R7, `attempt_spec` |
| 6. A new must-use ingredient no dish uses | The picker replaces 1 of the unlocked dishes, the choice naming the ingredient; an add slot carries it instead when there is one (the first add for a stated count, else the first add) | — |
| 7. Is any dish left | If not, it asks whether to plan a new meal, with no picker call | R9 |

Finding a named dish (`lookup_named`): only a title equal to the name (case and spaces ignored). Anything else (one character off, part of a title) is the picker's judgement of which dish the words mean; when the dish it finds is hidden by a hard condition, the reply gives the real reason, never "not in the library".

### What the picker sees

One user message:
- The shortlist: an add gets its own dish type; a replace slot, a replace choice and an add of any type take any type, so they get the replaced dishes' types plus meat and vegetable dishes. Each candidate also lists its main ingredients (`main`, right after `title`; the planner's shortlist has none). It is built from the new request, and the plan's dishes and the dishes placed by name are left out (the picker may not choose them). With only a drop choice: "Shortlist: none given...".
- `Current plan:` with its marks (computed against the new avoidance).
- `Diner and meal rules:` the diners' anonymous rules, plus "This meal only, not a diner's rule: leave out ...".
- `Meal conditions:` one line with the mode, the time limit and the must-use ingredients (on every call).
- `Stated counts (code checks the result):` only when counts were stated: each stated field with the plan's number after what code already decided, and the stated number; the total is written "dishes (meat and vegetable dishes, soups not included)", so a soup never counts as a dish.
- `The user's wish:` the reading's wish. On a button turn it is the wish of the structured reading kept on the offering card, never that turn's words, which could contradict the button.
- `Already decided:` dishes leaving, dishes placed by name.
- `Choices (which current dishes go):` one line each (drop exactly N / replace 1 to N; a must-use choice says "the new dish must use ...").
- `Slots (new dishes to choose):` one line each (a replace slot names its dish and says the user's words are why it goes, not a guide to its replacement (a named slot keeps the name instead), with "for the wish" when it is; an add says "one more <type> the user asked for", "one more meat or vegetable dish the user asked for, either kind" for an add with no type, or "one more dish ..., of any type" for a named add; a named slot gives the user's name, asks for the library dish these words mean "by its title or by its main ingredients", and "or 0 when none is"; an add carrying a must-use ingredient says "it must use ...").
- `Reply locale:`.

It never sees the conversation, the reading, or the rest of the request summary (unstated counts, prefer use, all use).

The retry message: `Your previous answer had these problems. Answer again with each one fixed:` and one line per problem (a choice answered wrongly, a typed add of the wrong type, an add with no type filled with a dish that is no meat or vegetable dish ("Slot <n> must be a meat or vegetable dish."), a stated count broken, a dish already in the plan, a new dish that breaks a rule / misses stock / misses cookware / is over time, a dish chosen for a must-use ingredient that does not use it).

Asked again with no answer: `You gave no answer. Answer with the PickerAnswer tool.`; with an answer cut short: `Your answer was cut short before it ended. Answer again in full with the PickerAnswer tool.`. This uses no attempt but counts toward the turn budget (`PICK_TURN_MODEL_CALLS` = 6, one less when the reader was asked again and less the turn's model calls that are not the reader's (`earlier_calls`: the parse on a people turn, none on a change turn)); an attempt or re-ask starts only when a whole attempt (3 calls) still fits, otherwise the last answer stands, and with none code's fallback takes over.

### The picker's answer (`PickerAnswer`, `pick_v6`)

No nullable field, in this order:

| Field | Meaning |
|---|---|
| `choices` | The ids chosen per choice (exactly N for a drop choice; 1 to N for a replace choice, each chosen dish getting a slot for its replacement after the listed ones) |
| `slots` | A recipe id per slot, 0 when nothing fits, with a short reason |
| `note` | One or two sentences, in the reply locale, on why the new dishes fit |
| `wish_result` | `"yes"` / `"no"` / `"no_wish"`: whether the new dishes chosen meet the wish (since `pick_v5`, "yes" even when not every dish the wish touches could change; "no" when the dishes chosen for the wish do not meet it or nothing could be chosen for it); `"no_wish"` when there is none |

Code converts it at the boundary (`PickerAnswer.picks()`): 0 becomes None, and `wish_result` becomes the internal `wish_met` (true / false / None), which the records and the reply use. Why: DeepSeek cut some answers right after the key of a nullable field (server-side, HTTP 200); with no nullable field and this order, no answer was cut in the latest runs. An answer cut after its `choices` and `slots` closed is salvaged (`salvaged_picks`; `salvaged` true on the event) and checked as usual; when its `wish_met` is unknown but it chose a dish for a slot made only for the wish, it is set aside as no answer and asked again.

### How code adjusts and re-checks the picker's answer

After the last attempt, code may change the picker's answer before using it:
- a new dish that broke a check is left out (its slot is unfilled);
- a named dish that a hard condition hides is left out;
- an add made for a stated count that found nothing withholds the drops made with it (the plan never shrinks unasked);
- when the picker says the wish is not met (`wish_result` `"no"`), a slot made only for the wish stays unfilled (`without_unmet_wish_picks`).

When any of these happened, code applies the adjusted answer to the frame again (`apply_picks`). If that second result has a problem (for example, two crossed-type picks of which one was left out break a stated count), code drops the adjusted answer and uses its fallback instead (`fallback_pick`): the drops and the rule removals are made, no slot is filled, and the reply speaks as for any fallback ("this time").

Then `present_change` makes one final check: a dish that breaks a diner rule or this meal's avoidance (`RULE_BREAKS`) is taken out of the result, unless the turn asks the empty-plan question. So such a dish can never stay, whatever happened before. A dish counts as replaced only when its new dish is really in the result.

Known gap (in `docs/phase-1-carryover.md`): when only this final check removes a dish, the `change_outcome` record's `slots` may still name it; the reply and the card are right.

### When the change cannot all be done

- An unfilled replace slot keeps its dish; but a slot made because the dish breaks a diner rule or the one-meal avoidance (`breaks_rule`) **removes** the dish when nothing replaces it, and the reply says no replacement was found.
- When the picker says the wish is not met, a slot made only for the wish (a wish target, or an add or replace the reader marked `for_wish`) stays unfilled: the dish stays, the add adds nothing, and the reply says the wish was not met. Every other slot keeps the picker's dish (user decision, 2026-11-23).
- Code's fallback (no usable picker answer, or an adjusted answer that failed its re-check): a dish that breaks a rule still leaves, and the reply says no replacement could be chosen this time; an unfilled add or replace says it could not be done this time ("这次没能…，可以再试一次"), never "nothing found"; nothing is said about the wish, since nothing was tried.
- A dish the reading itself drops leaves, and the reply says it was removed ("去掉了…"), never that nothing could replace it.
- An add made for a stated count that finds nothing: the drops made with it are withheld.
- A named dish not in the library (the picker answered 0), or hidden by the time limit or another condition: not added, and the reply gives the reason (over time says how long it takes).
- A new must-use ingredient no dish uses: the original dish stays (or the add is not made); only when the result really misses it does the reply say so once ("没找到用豆腐做的菜来换红烧茄子，这次没用上豆腐，红烧茄子先留着。"). The name leaves the new version's spec and `plan_request` (so the card shows no second H7), but this turn's `request` keeps it, so a button tries again.
- The reply lists what could not be done, and the card offers next actions for those parts only (import recipes, no time limit, allow shopping, ...). A typed meat or vegetable add left unfilled also offers "any mix", whether or not the turn stated a count: pressed, it keeps the total that turn asked for and re-runs those adds as dishes of any type. When the turn stated no count, the total is the plan shown plus the typed meat and vegetable adds it could not make; when it stated counts, the stated total plus the adds on a stated side (`side_adds_left`). The card's `unfinished` keeps the parts not done and this turn's structured reading; a button on that card re-runs only those parts.
- Wish targets over the limit (half of the unlocked dishes, rounded up) stay, and the reply says so once, after the change sentences and before the picker's note: "一次最多为愿望换一半的菜，其余的先留着；还想换的话可以再说。" ("A wish changes at most half of the dishes at a time, so the rest stay; ask again to change more.").
- Nothing could be done: the plan stays (`plan_kept`).

### Counts after a change (`revision_spec` + the frame)

- The baseline is the current plan's own dish count and split, hand edits included, all exact.
- The reading states counts (`request_after` sets `counts_stated_now` true, "stated this turn"): the stated counts replace the whole count group of the old request, and bind even when they equal the earlier request.
- No stated count: the message changes no count; the plan's counts move with the change list: a drop shrinks it, a replace keeps it, an add grows it.
- A change that leaves no dish ("全都不要了"): nothing changes, and the reply asks whether to plan a new meal.
- Mode, time and named ingredients change only when the reading states them; an unmentioned one is never cleared (taking one back is explicit: `clear_time_limit` for the time limit, `no_longer_must_use` for a must-use ingredient, `any_mix` for the meat and vegetable split). The one-meal avoidance is the reading's whole list, so it can be withdrawn.

### A people turn: adjust, or make it again (since 3b-2 (two))

After the diner card of a `people` reading, `build_change` runs on the current plan:
- **Constraints:** from the newly confirmed set (`people_constraints`), with this meal's avoidance as usual; after a skipped card, the old ones. `old` is the plan's headcount, `new` the set's.
- **Counts the headcount moves** (`moved_counts`): the plan's dishes move by the change in the default composition's dishes (1 → 1+0, 2 → 2+0, 3–4 → 2+1, 5+ → 3+1), never below 1 (or 0 for a plan with no meat or vegetable dish, so such a plan never gains one when people leave), and its soups by the change in soups, never below 0. They are put on the reading as its stated counts before `request_after`, so they bind like counts the message states; a rise in the dishes is also put on the reading as untyped adds (a meat or a vegetable dish of the picker's choice), which the frame takes out of the side total, so no typed side add is made. When the message states its own counts (any `add` or any stated count, `message_sets_counts`), the difference is not applied at all. Equal defaults (3 → 4 people) move nothing.
- **The request** takes the new headcount.
- **Must change** (`must_change`): the dishes that break a rule of the new set (locked dishes included) plus those the moved counts drop. When more than half of the plan's dishes must change (`remakes`) and some dish is unlocked, the plan is **made again**: `build_frame(remake=True)` turns every unlocked dish into a replace slot, and a locked dish that breaks no rule stays. Otherwise the frame **adjusts**: rule breakers become replace slots, and the moved counts add or drop dishes as on any stated count. With every dish locked a remake would change nothing, so none is claimed.
- **The plan stays** only as on any change; even then the new constraints stay and `plan_request` takes the new headcount. When the confirmed set changed (`diners_changed`), the same dishes make a new version, so the card's diners line shows the new set.
- **The reply** leads with the who-eats sentence ("现在是 4 个人吃。", then "所以加了一道汤" and the like). The "所以…" part states the result: the result's counts against the counts before, for the counts the headcount moved, so a count that did not move (locked dishes kept, an add that found no dish) is not said as moved. When the moved counts would drop dishes that are all locked, the reply says they stay and the count did not drop. A made-again plan says so, and says the hand-added dishes were kept only when a locked dish stayed in the result.
- `change["diner_change"]` keeps `old_headcount`, `new_headcount`, `present` (the plan's counts), `moved`, `must_change`, `remade` and `skipped`; it is None on any other turn.

### Locked dishes and versions

- **Locked dishes** = dishes added by hand (`locked`) + dishes with a confirmed keep. A dish with a red unconfirmed conflict is not locked, and is replaced (removed when nothing replaces it).
- A locked dish is never a candidate of a choice; it leaves only when the user's words point at it, or when it breaks a rule or this meal's avoidance.
- A change makes a new **model version** (`edited: False`) carrying the locked dishes and confirmed conflicts that stay. A change of conditions with the same dishes is a new version too (for example, only the mode changed).
  - A typed any-mix reading (`any_mix`) that lifts the plan's meat/vegetable split is such a change even when no dish changes: the new version keeps the same dishes and has the split cleared in its spec and `plan_request` (`present_change`, `lifted_split`).
- "Restore the model's plan" restores the newest model version, a change's version included, with its locks and confirmations.
- When the plan stays: `current_plan` and the version list do not change; `request` keeps this turn's request, so a later plan again uses the newest request. The reply's card carries this turn's request and `plan_kept`, so a next-action button on it changes the current plan again.

### Records

Every change turn is a planning run: the request holds `reading` (`button` on a button turn) and `revision.from_version`. Its events, in order:
- the reader's `model_call` (step `read_follow_up`; two when it is asked again, with a `reader_reask` event between them keeping the problem and the first reading);
- on a people turn, the parse's `model_call` (step `parse`), then `diner_change` (the keys of `change["diner_change"]`);
- `frame` (the reading used, the breaking dishes, the must-use names no dish uses, the frame);
- one `pick_attempt` per picker attempt (the answer in code's form, its problems, `empty_replies`, `salvaged`, `salvage_set_aside`); a tool call whose arguments could not be read is kept on the `model_call` event as `invalid_tool_calls`;
- `change_outcome`.

The tools version is `PICK_TOOLS_VERSION`.

### After the plan: saving and the shopping list (since plan 3c)

Saving calls no model. The button "就这个了" on the newest card posts to an endpoint (`api/saved_plans.py`); a typed message the reader reads as `accept` ("就这个了", "就按这个做") saves in the graph node `save_by_words` (plan 3b-3a). Both run the same steps, `save_newest` (`agent/saving_flow.py`, with `agent/saving.py`): the check, the `meal_plans` row and the list draft.

- **Typed saving.** The run already holds the thread's lock, so `save_newest` takes none (the lock is not reentrant); the endpoint takes it and checks the `reply_id` and card version before calling it, while a typed save is about the newest card by definition. A typed save of a card already saved and unchanged writes nothing (`skip_saved`, the fixed "already saved" reply), so a confirmed list stays confirmed. The node commits the rows, then returns the state update (`saved_plan_id`, `saved_plans`), which the checkpoint after the node writes; if that write fails, the plan is saved but the thread does not know it (accepted as rare; the button keeps its stricter order: state first, then commit, with a rollback either way). The reply is fixed text: saved "已保存，购物清单在方案卡下面。" / "Saved. The shopping list is under the plan card."; a conflict (open, or found by the check, which marks the newest card in place as after the button) "还有未处理的冲突，先确认保留或删除标红的菜，再保存。" / "There is an unresolved conflict: keep or remove the marked dish first, then save."; a newest card with no dishes, or none, "现在没有可以保存的方案。" / "There is no plan to save right now."; a newest card already saved and unchanged "这个方案已经保存了，购物清单在方案卡下面。" / "This plan is already saved. The shopping list is under the plan card.". The reply has no card, so the list shows under the saved card. The SSE stream sends `card_updated` (`reply_id` and the card) when the check rewrote the newest card, and `saved` (`plan_id`) when it saved; the client then reads the thread's saved state again.

- **Who may act.** Every card action (the dish edits and the save) carries the `reply_id` of the card it acts on and the card's `version` the client showed (`card_version`, a hash of the dishes and overrides; the search carries only the `reply_id`). A card that is not the newest, or a version the newest card no longer is (another tab edited it under the same reply), gets 409 `stale_card`. A shopping list write carries the list's `rev` and gets 409 `stale_list` when the list changed since. One lock per thread is held by a card action and by a whole run, so a message sent while the lock is held gets the error `thread_busy`. The SSE `plan` event carries the new card's `reply_id` and `version`.
- **Save.** The save checks the card again against today's data (`recheck`, the same check an edit runs). A new conflict blocks the save (409 `unresolved_conflicts`) and the card is written back with the dish marked red. A card that passes is not rewritten, except that a dish that left the library is dropped: the card is rewritten without it, the save goes ahead, and the 200 returns that card. Open conflicts on the card also block it.
- **One row per meal.** The state keeps `saved_plan_id` for the current meal and `saved_plans` (per plan id: the reply it was saved from and the card's fingerprint). Saving again in the same meal overwrites that `meal_plans` row and its items; the card then says "已保存", and after a later change it says "已保存的是之前的版本" with a button to save this version.
- **What a new meal clears.** A new meal (the route reads `plan`, or the reader reads `new_meal`) clears `saved_plan_id`, so its save makes a new row. Change turns, people turns, buttons and "plan again" keep it. The earlier meal's plan stays in `saved_plans`, with its list under its card.
- **The list.** The save builds a draft in code (`planning/shopping.py`) from the saved dishes and today's inventory and stores it as a `shopping_lists` row with `confirmed` false. It lists each missing line, one line per ingredient across dishes with each dish's amount; an exact shortfall only for plain (not choice-group), non-optional lines whose amounts sum exactly; a choice group missing every option as one "A 或 B" line; groups by dictionary category. Editing a line, adding one, removing one and confirming use the list endpoints, which lock the row, not the thread, so the list stays editable during a run. Saving again in the same meal rebuilds the draft and carries over hand-added lines, removals and note edits.
- **Recently cooked.** The shortlist, search and the feasibility check read saved plans for `exclude_recent_days`, leaving out the current meal's own saved plan (`MealConstraints.own_plan_id`), so changing a dish after saving does not hide the meal's own dishes. The feasibility check falls short with the reason `not_enough_in_library` when too few dishes remain.

---

## 4. Model calls per message

| Path | Calls |
|---|---|
| A first message, a message after an early stop | route 1 + parse 1 + the planner's 1–6 per attempt (search round trips included), at most 3 attempts; a route answer other: route 1 only |
| On a plan with dishes, read as other or accept | reader 1 (an accept then saves in code, no further call) |
| On a plan with dishes, read as change | reader 1 + the picker when needed, 1–3 per attempt, at most 2 attempts, re-asks included, at most 6 picker calls a turn; when the reader is asked again, reader 2 + at most 5 picker calls. So at most 7. Usually 2 in all; 1 when no new dish and no choice of which dishes go is needed (a stated lower count with more candidates than dishes to drop calls the picker even with no new dish). Evaluation round 11: 2.1–2.3 on average, 4 at most |
| On a plan with dishes, read as people | reader 1 (2 when asked again) + parse 1 + the picker when needed, from the same budget of 6 less the parse (and a reader re-ask). So at most 7 |
| On a plan with dishes, read as new_meal | reader 1 (2 when asked again) + parse 1 + the planner's calls per attempt, at most 3 attempts |
| Plan again | the planner's calls per attempt |
| A next-action button on a card that keeps its request | no route, reader or parse call; the picker when needed on a card whose plan was kept or changed in part (at most 6), the planner per attempt on any other card |
| Save, a list edit, confirming a list (since 3c) | no model call; endpoints, not messages |

---

## 5. [Earlier] The 3b-1 / 3b-1b revise flow, and what replaced it

None of this is in the code any more. Its prompt files (`revise_v1` – `revise_v4`, older `route_*` and `parse_*` versions) stay in `backend/minemydinner/agent/prompts/` as frozen records of past runs.

In 3b-1 and 3b-1b a follow-up went through three models: the route (`route_v3` → `route_v6`, answering plan / revise / unsure / other), the parse (with the app note), and the revise step (`revise_v1` → `revise_v4`, answering a change list, `RevisionProposal`, which code checked after the fact with rules R1–R9 and sent back at most 2 times). A route answer unsure showed a revise-or-plan choice card. Most misses of evaluation rounds 9 and 10 fell on the boundaries where the three models read the same message differently (`docs/planning-evaluation-history.md`).

| Topic | Earlier (3b-1 / 3b-1b) | Now (3b-2 (one)) |
|---|---|---|
| Who reads a follow-up on a plan with dishes | Route, then parse, then the revise step | The reader, once |
| Unsure route answer | Revise-or-plan choice card | Treated as plan (a plan with dishes never reaches the route) |
| Who decides which dishes change | The revise model's change list | Code's frame (`build_frame`) |
| How rules are enforced | R1–R9 checked the change list afterwards and sent it back | The frame steps build the rules in (table in Section 3); the picker's answer is checked by `apply_picks`, `validate_plan` and `must_use_misses` |
| What the model answers | The whole change list (`RevisionProposal`) | A dish or 0 per slot and the bounded choices (`PickerAnswer`) |
| Calls per change turn | Route 1 + parse 1 + the revise step per attempt, up to 3 attempts | At most 7 in all, usually 2 |

No **[Compatibility]** leftover of that flow is in the code: plan 3b-2 (two) removed them with every other branch kept for older threads (its design 5.9), including the chat page's history line for an answered choice card. The modules once named `agent/revise_step.py` and `agent/revision.py` are now `agent/change_text.py` (the change reply's sentences) and `agent/change_rules.py` (the spec, carry-over and limit rules).

---

## 6. The main agent engine (since the main agent plan 1)

Sections 1 to 5 describe the **workflow engine**. A second engine, the **main agent**, runs a chat thread when the thread was created while `CHAT_ENGINE=agent` (`docs/local-development.md`). A thread keeps the engine it was created with: its checkpoint names it (`engine` in the state, read by `thread_engine` in `api/chat.py`), and a thread with no name is a workflow thread. The agent is `build_main_graph` in `backend/minemydinner/agent/main/engine.py`: one tool-calling model (task `chat_agent`) that reads the whole conversation, decides what the message asks for, acts through tools and writes the reply. There is no route, reader, parse or picker call on this engine; the model's own choice of tool replaces them. A whole new meal still goes through the planner: `make_plan` runs the workflow's planning nodes as a nested graph (`build_plan_flow` in `agent/graph.py`).

### One turn

```mermaid
flowchart TD
    M["A typed message"] --> TS["TurnStartMiddleware<br/>planning record, turn snapshot, diner labels"]
    TS --> B{"A button's fixed message<br/>or plan again?"}
    B -->|"yes"| AB["apply_button ⏸ (in code, no model call)"]
    AB --> A
    B -->|"no"| A["The main agent<br/>(model call: system prompt, context block, messages)"]
    A -->|"no tool call"| FIN
    A -->|"tool calls"| T["Tools"]
    T --> A
    T -.- RT["search_recipes, get_recipe, get_inventory: read only"]
    T -.- MP["make_plan ⏸: the plan flow (nested graph)<br/>diner card and request-style question interrupt here"]
    T -.- CH["change_plan: change by dish ids, in code"]
    T -.- CC["change_plan with confirm: true ⏸: asks the user to confirm conflicts, then changes"]
    T -.- CN["change_counts: the meal target, only when the user asks, in code"]
    T -.- CO["change_conditions: mode, time, ingredients, this meal's avoidances, in code"]
    T -.- CD["change_diners ⏸: the diner card, then the new people applied in code"]
    T -.- OA["offer_action: a button under this turn's reply (import recipes or a condition button), in code"]
    T -.- SP["save_plan: the card's save button, for a plan the user has seen"]
    FIN["FinishTurnMiddleware<br/>limit reply, guarantee check, card on the reply"] --> E["Reply (and card) to the user"]
```

1. **Start of the turn** (`TurnStartMiddleware`, `agent/main/turn.py`). It starts the turn's `PlanningRun` (prompt version `main_v8` since the main_v6 plan's held-out runs, `main_v7` since its development run 2, `main_v6` before it, `main_v5` since the main agent tools decoupling plan, `main_v4` since the main agent memory plan, `main_v3` since the dish counts plan, `main_v2` since the main agent plan 2a, `main_v1` before; the tools version), resets the turn's fields (`turn_card`, `turn_actions`), gives every settled diner a label ("Diner N"), and keeps a snapshot of the thread's persistent keys (`turn_before`) so a failed guarantee check can put them back.
2. **The agent loop.** Each model call sees the system prompt, the context block and the messages (`planner-what-each-model-sees.md`, Section 16). The model answers with text (the reply) or tool calls. A tool result goes back to the model, which calls another tool or writes the reply. `make_plan`, `change_diners`, `apply_button` and a `change_plan` call with `confirm: true` run alone (`SOLO_TOOLS`, `is_solo_call`, `SoloToolMiddleware`): a call beside one of them is not run and is told to call again after it. Of the tools that write the plan (`PLAN_WRITING_TOOLS`: `make_plan`, `change_plan`, `change_diners`, `apply_button`, `change_conditions`, `change_counts`, and the rule tools `save_rule` and `offer_allergy`, `RULE_TOOLS`, whose line may fix the current plan) only the first in one model message runs; the others get "Not run: call this after … has returned.", because the plan keys have no reducer. A message with a rule call runs its first rule call, and its other plan-writing and solo calls get "Not run: call this after the memory tools have returned." (`MEMORY_FIRST_REPLY`), so the plan made next follows the rule. The other memory tools (`save_rating`, `save_note`, `save_preference`, `ask_which_dish`; `agent/main/tools_memory.py`) write no plan and run beside any call. The agent calls them one at a time, for example `change_conditions`, then `change_plan` to refill after its result. `offer_action` writes no plan either: it runs beside any call but a solo one. The read tools (`agent/main/tools_read.py`) write nothing: `search_recipes`, whose `dish_type` is an enum of the planner's dish types; `get_recipe`, which returns the recipe with the user's `rating` and the dish's `notes`; and `get_inventory`.
3. **`make_plan`** (`agent/main/tools_plan.py`) takes a `brief` (what the user wants, quoting the user) and a `request` (a `PlanRequest`, which is `ParsedRequest` plus `favourites`: only what the user stated). It starts the nested plan flow with the conversation's user messages and final replies, the request, and the thread's persistent keys. The flow's interrupts pause the turn inside the tool: the request-style question (text answer) and the diner card (`kind` `diners`, answered with the card's answer object or null). After the answer the tool runs again from its start and the flow resumes from its own checkpoint. The tool returns one of: `needs_answers` (the flow stopped at a gate; the agent asks in its reply), or the plan (`planned`, `closest` or `no_plan`, with the dishes, the planner's note, unmet rules, reasons, missing ingredients and the defaults used, and the counts: `target`, `target_from_defaults`, `present`, `count_gaps`, `count_surplus`). A plan sets `turn_card`, the card the user sees under the turn's reply, and the thread's meal target (`meal_target`, `agent/main/counts.py`, also carried on the card): the counts the request stated, or the user's default table with `from_defaults` true when it stated none. On a thread whose target the user stated, a request that states no count plans that target again; a plan returned short keeps its target and the shortfall shows as a gap. On the agent engine the planner (`planner_v7`) also gets the `brief` and the turn's user words in its opening, with the date and the taste preferences, and its shortlist candidates and search hits carry each dish's rating and newest notes (`planner-what-each-model-sees.md`, Section 16). When the request's `favourites` switch is set (the user asked for dishes they like or cook often), the opening also names that in the request summary, lists the matching favourites first in the shortlist and marks them `saved_plans_90d`, and the result says which were left out (the same Section 16).
4. **`change_plan`** (`agent/main/tools_change.py`, `apply_agent_change` in `agent/main/changes.py`) changes the current plan by dish ids: `remove` (dishes the agent drops itself: the target stays, so they leave a gap), `user_removes` (dishes the user asked to drop: each runs the `hand_remove` count operation, so the meal asks for one dish fewer, and on a free split the side it came from becomes bound), `add`, `replace` (`{"out", "in"}`) and a `quote`. A locked dish is removed only when `quote` holds the user's own words from this turn, copied exactly. The change stays within the meal target: after the removals, an add or a replacement that would take a category past the target is refused `past_target`, and one that moves a dish across a stated meat/vegetable split is refused `breaks_split`; the agent asks the user and then uses `change_counts`. Code re-checks the changed plan; the result is `changed` (with refused ids and their reasons, the rules the plan no longer meets, and the counts), `unchanged`, `no_plan`, or `needs_confirmation`. When a dish to add breaks a diner's rule or has unknown allergens, nothing changes and the result lists the conflicts. A `changed` or `unchanged` result with gaps carries `candidates` (per missing category, up to five library dishes that fit the meal, or `left_out`: why none fit, including `no_other_dish` when no other dish of the type exists), and one with a surplus carries `surplus_dishes` (unlocked dishes that could go, net of a meat or vegetable side); code adds and removes nothing for them (`agent/main/candidates.py`).
5. **`change_plan` with `confirm: true`** is the same call with the same arguments, made after the user wants the dish. When there are conflicts it raises an interrupt of `kind` `confirm_conflicts` with the conflicts and the dish titles; the chat page shows them as the card's own confirmation does. The resume value is `{"confirm": [the conflicts shown]}` to confirm, or null to decline (`POST /threads/{id}/resume`, `ConflictConfirmation` in `api/chat.py`). Raised before any write, so the tool writes once when it runs again on resume. On a decline the result is `declined` and nothing changes. On a confirmation the change is computed again and only the conflicts the user saw are granted, compared by key: a conflict that appeared since the question is not granted, and the result asks again.
6. **`save_plan`** saves the newest card as the card's save button does (`saved`, `already`, `blocked`, `nothing`). In the turn that made or changed the plan it returns `not_shown_yet`: only a plan the user has seen is saved.
7. **`change_conditions`** (`agent/main/tools_conditions.py`, since the main agent plan 2a) changes the conditions of the current plan in code (`condition_change`, `agent/main/conditions.py`, the workflow's `build_change` steps without the frame and the picker): stock mode, time limit, ingredients to use or prefer, and this meal's avoidances (`avoid_add`, `avoid_remove`). An `avoid_remove` word takes back a stored avoidance when it equals the stored word or a name, in either locale, of an ingredient the word resolves to, so naming one food of an avoided kind takes back the whole kind; words that match nothing come back as `not_avoided`. Unlocked dishes that now break a diner's rule or this meal's avoidance, or have unknown allergens, leave the plan (`removed`, each with its reason and rule by label). Locked dishes stay as open conflicts (`kept_conflicts`): a dish added by hand, or one with a confirmed conflict; a hand-added dish with an unconfirmed conflict is not locked. Stock, cookware and time problems are `warnings` only. The result also gives the counts: `target` (what the meal asks for), `target_from_defaults`, `present` (the plan's counts), `count_gaps` (category: how many dishes the plan now lacks) and `count_surplus` (category: how many dishes the plan has over the target, against the high end of a meat or vegetable range; code removes nothing for it, the agent removes the extra dishes with `change_plan` or asks which), and `must_unmet`; or `unchanged`, `unclear` (with the `problem`) or `no_plan`. No model picks dishes here: the agent fills the gaps with `change_plan` or asks. A result with gaps carries `candidates` and one with a surplus `surplus_dishes`, as `change_plan`'s do (also from `change_counts`, `change_diners`, a revising button and a rule tool that changed the plan). The new card carries `plan_kept`, so its buttons revise this plan; a changed card with no dishes left (here, from `change_plan`, or from a Restore or save recheck whose dishes all left the library) offers no buttons. The tool takes no counts: the spec's counts are the meal target's, and a rule change never changes the target (removed dishes show as gaps). It has no any-mix argument (since `main_v5`): freeing the meat/vegetable split ("荤素都行") is `change_counts` `relax_split` only. Hand edits of the card on an agent thread move the target too (`hand_add` / `hand_remove`: an edit meets a gap or a surplus first, else the meal asks for one dish more or fewer, and any hand edit ends `from_defaults`); Restore brings back the target of the version it restores.
8. **`change_diners`** (`agent/main/tools_diners.py`) takes the people facts the user stated (make_plan's `ParsedRequest`) and runs the diner card flow nested (`deps.diner_flow`), with the card in its follow-up shape. In the main agent's copy of the request (`agent/main/schemas.py`), `self_rules` holds only `diet_words`: the user's own allergies and avoided foods go to `save_rule` and `offer_allergy`, so the card proposes no rule for the user from these tools. An allergen outside the fixed list, stated for a guest or a friend, is kept as an avoided food, and the `change_diners` and `make_plan` results name it in `not_on_allergen_list` (the workflow parse drops it). The card's interrupt pauses the turn as make_plan's does. A skipped card returns `skipped` and changes nothing. A `meal_avoid` written in `people` is not used (this meal's avoidances belong to `change_conditions`); the result names its words in `meal_avoid_not_used`. Contradictory stated counts return `unclear` with the `problem` and save nothing: the constraints, the confirmed diner set, the plan's request and the plan stay as they were (rules and friends the card saved to profiles stay saved). Otherwise code applies the confirmed people through `condition_change`: the new headcount moves the target only while it came from the defaults (the `headcount` count operation, with the user's default table), rule breakers that are not locked leave, and so does a locked dish that breaks an allergy coming with the change: a saved allergy of a diner who joins, or one the card just confirmed, a guest's or anyone's, saved or for this meal (not one only offered in the thread; a dish whose conflict the user already confirmed stays). The workflow's people turn replaces a locked dish for any diner rule it breaks (`build_frame`); here a dietary restriction or unknown allergens keep the hand-added dish as an open conflict. The result has the fields of `change_conditions` plus `headcount` (before and after), `defaults_moved` (true only when the defaults moved the target's dishes or soups; the agent tells the user) and `remake_advised`: true when more than half of the plan had to change (`remakes`, as the workflow's people turn) and some dish is unlocked. The agent then chooses `make_plan` for a new meal, a refill with `change_plan`, or a question. A target the user stated is not moved by the headcount. Counts the people facts state build the target as `make_plan` does for the same words. The stored request (`request`, `plan_request`) takes the target's full counts (`planned_request`), so "plan again" plans the meal the card asks for (exact sides below the total are written as "at least"). Unlike the workflow's people turn, there is no remake through the picker (a deviation from the main agent design, recorded in `docs/phase-1-carryover.md`).
9. **Buttons** (`ButtonMiddleware`, `apply_button` in `agent/main/tools_button.py`). When the turn's newest message is a plan card button's fixed message or "plan again" (`pressed`, only on a thread that holds a request), the turn's first model call is replaced by a call of `apply_button`, and no model reads the fixed message. As the workflow's `route_intent`: a button on a card that kept its plan (`plan_kept`) revises the current plan through `condition_change` (a result shaped as `change_conditions`'); any other button, and "plan again", plans a new meal through make_plan's path. The count buttons ("少做一道菜" `fewer_dishes`, "荤素都行" `relax_split`) first change the meal target (the `fewer_dishes` / `relax_split` count operations); on a card that kept its plan they then revise it with the new target (the agent fills or removes), and on a fresh card they plan the meal again from it. "Plan again" and the other buttons plan or revise with the current target. "少做一道菜" on a one-dish meal changes nothing and returns `unchanged`; a count change that cannot apply returns `problem`. The result names the `button`. The model is then called for the reply. A call the model makes itself returns `no_card`.
10. **`change_counts`** (`agent/main/tools_counts.py`, since the dish counts plan) is the only way the agent changes the meal target, when the user asks. Its `changes` are applied in order, all or nothing, through `apply_count_change` (`agent/main/counts.py`): `add` / `remove` (a category and a number; a meat or vegetable dish moves the total with it), `swap` (one dish to a side from the other; the total stays), `set` (the stated numbers; a total frees the split unless sides are given with it; a meat or vegetable side is exact unless `meat_bound` / `vegetable_bound` says `at_least` or `at_most`; exact sides alone set the total to their sum, while a bounded side with no total leaves the total as it is, raised to fit the lower bounds and, when both sides have an upper bound, lowered to their sum, as `make_plan` does; a bound without its count fails the argument check; when every stated side is bounded and no total or other category is stated, the soups, staples, desserts and snacks of the current target stay, also on a default target) and `relax_split`. A meal that would be empty or above the maximum, a count below 0, or a split that cannot hold returns `problem` with its code, and nothing changes. Otherwise code runs the same rule check and card build as `change_conditions` with the new target and returns its fields; the agent fills the gaps and removes the surplus with `change_plan`.
11. **`offer_action`** (`agent/main/tools_action.py`, since the main agent tools decoupling plan) puts a button under this turn's reply. The agent decides when; code checks that the button fits the current plan. `action` is `import_recipes` (the card's link to the import page; it needs `dish`, the name the user gave for a dish the library does not have, and without it returns `problem` `dish_required`) or a condition button: `switch_to_shopping` (only a `fridge_only` plan), `drop_time_limit` (only with a time limit), `relax_split` (only with a stated meat or vegetable count), `fewer_dishes` (only when the meal has more than one dish, counted as the card's next actions count it) or `relax_named` (only with a must-use ingredient). A button that does not fit returns `not_applicable` with the reason; the page links `update_inventory` and `register_cookware` are not offered. The tool only notes the action (`turn_actions`) and returns `offered`; it changes no plan and makes no plan version. When the current plan has no dishes it returns `no_plan` and nothing is shown. Any other action fails the argument check. A press is an ordinary button turn (`apply_button`). On the copy of the current plan (below), which is marked `plan_kept` and carries the plan's request, a condition button therefore revises the current plan instead of planning a new meal. On a card the turn itself made, it acts as that card's own buttons do.
12. **End of the turn** (`FinishTurnMiddleware`):
   - **A limit.** The turn is ended by `MAIN_MODEL_CALL_LIMIT`, `MAIN_TOOL_CALL_LIMIT` or `MAIN_INPUT_TOKEN_BUDGET` (`agent/main/engine.py`), and its reply is the fixed `LIMIT_REPLY`. The token budget stops only a model call that asks for tools (`TokenBudgetMiddleware.after_model`, `agent/budget.py`); a final text answer is kept at any size. A tool call the limit stopped gets the result "Not run: the turn ended.", so the history stays valid.
   - **The guarantee check** (`check_guarantees`). It runs only when the turn changed the plan (`current_plan` differs from the turn-start snapshot). It fails when a dish is not a library recipe (`not_in_library`) or breaks a diner's rule that no override of the plan covers (`unconfirmed_rule`). Only conflicts new in this turn count, judged per dish (since the main agent plan 2a): a conflict does not count when the same conflict of the same dish was already open at the turn's start (a rule added after the plan was made is not the turn's doing), or when the dish was on the plan at the turn's start and is locked in the new plan (added by hand or covered by an override), because the turn kept it. Every other dish counts, so a new plan that keeps an old dish without its override, or an unlocked kept dish with a new conflict, fails. On a failure the thread's persistent keys go back to the turn-start snapshot (the reply cards and the label table stay), the turn's card is dropped, the reply becomes the fixed `GUARANTEE_REPLY`, and the planning record gets a `guarantee` event.
   - **The card.** The turn's card (`turn_card`) is attached to the final reply (`reply_plans`), so the chat page shows it under that reply. A turn with no card shows none (except for an offered action, below).
   - **Offered actions.** When the turn called `offer_action`, no limit ended it and it passed the guarantee check, the actions are added to the `next_actions` of the turn's card; with no turn card, the reply gets a copy of `current_plan` that also offers them, marked `plan_kept` and carrying the plan's request (`plan_request`, else `request`), so any button on it revises this plan (the plan and `plan_versions` stay as they are). A button that no longer applies to the shown card (`not_applicable`, the check `offer_action` makes) is dropped. A card with no dishes gets none.
   - The turn's `PlanningRun` is finished; it passes when no limit and no guarantee failure ended the turn.

A hand edit of the card goes through the same API as on the workflow engine, and an agent thread accepts it: a card written from outside the turn is written as the agent's finish node, so the thread's next step stays the end (`card_writer` in `api/chat.py`).

### What the agent engine does not do yet

The workflow engine does these; the agent engine does not yet (changing the conditions and who eats, and the card's buttons, came in the main agent plan 2a, steps 7 to 9 above):

- **Memory extraction.** The memory extraction (`POST /threads/{id}/messages` with `MessageMemory`) runs beside workflow threads only. Since the main agent memory plan, an agent thread writes memory through the agent's own memory tools instead (`agent/main/tools_memory.py`), one line per call in the turn's `MemoryWrite` row.
