# Phase 1: one main agent for the chat (design)

Date: 2026-12-05. Branch: `feat/phase-1-main-agent` (from `main` at 1cfd937, after T1.6 memory_v3 merged as PR #22).

## Intent

Replace the chat's fixed workflow with one main agent that reads the whole conversation and the user's own words, decides what to do, and does it by calling tools. The existing planner agent stays, as one of those tools.

Why (user, 2026-12-05):

- **Meaning drifts down the chain.** Each model acts on the previous model's output, so what the user meant drifts as it is passed along.
- **Later models see only fixed-format summaries.** They do not see the user's words or the context, only a short structured output an earlier model wrote by its rules. Anything the user says that the format cannot hold is lost; nothing downstream can handle it.
- **The models have too little room.** Several models are chained to understand one short sentence. A rating could be a tool call. A model that sees the context could decide which dish to swap and call a tool to find what can take its place.

The user chose approach B below. This step comes before T1.6 part two and replaces it: the two-flow split and "memory in planning" are now parts of this design.

## How the chat works today (summary)

Details in `docs/planner-chat-flow.md` and `docs/planner-what-each-model-sees.md`.

- A typed message starts **two flows**.
  - **The memory job** is a thread-pool job started by the chat API (`api/chat.py`, `memory/turns.py`), not a graph node. It runs `memory_v3` → `match_v1` → code writes → `conflict_v1`.
  - **The LangGraph workflow** (`agent/graph.py`) runs in parallel.
    - Without a card: `route_v6` → `parse_v10` → feasibility → planner → validate.
    - With a card: `follow_up_v12` → `build_change` → picker (`pick_v6`) → `apply_picks`.
    - Diner card, request style and questions are interrupts.
- The two flows meet only at `memory_gate` (up to a 20 s wait) and in the `other` node's reply.
- Two small agents call tools:
  - the planner: the planning tools, at most 6 model calls and 10 tool calls per attempt;
  - the picker: search only.
- Every other model returns a fixed structure that code acts on.
- Code excludes rule-blocked dishes inside search (`planning/search.py`), so no model ever sees them. A request for such a dish is answered as "the library has none" (carryover, "An allergy-excluded dish is answered as 'the library has none'").
- The replies are assembled from fixed sentences (`card_text.py`, `change_text.py`, `memory_turn_reply`) plus the planner's or picker's note.

## Goals

1. **One judgement per message.** One model, the main agent, sees the conversation, the card and the user's words for every typed message. It decides everything that message asks for: plan, change, save, remember, ask, or just answer.
2. **No fixed-format handoffs between models.** The only model-to-model handoff left is the main agent calling the planner for a whole new meal. It passes the user's words and a free-text brief, and the main agent checks what comes back.
3. **Tools say why.** A tool never silently drops something. A dish blocked by a rule, missing stock, missing cookware or the time limit comes back marked, with the reason, so the agent can tell the user the real cause.
4. **Memory in the same turn.** Ratings, notes, rules and preferences are written by tool calls of the same agent, in the same turn as any plan change. They can no longer disagree about which dish a sentence meant.
5. **Room to grow.** Importing or discovering recipes in the chat (later, not this design) should only mean adding tools.

## Guarantees code keeps (user, 2026-12-05)

These hold whatever the model does. They are enforced inside the tools and at the end of the turn, never by the prompt alone.

1. **No blocked dish on the plan without the user's confirmation.** A dish that breaks a diner's rule (allergy, dietary restriction, ingredient rule) or has unknown allergens never enters the plan unless the user confirms it.
   - Every rule can be overridden this way, allergies included.
   - The confirmation is the same one as when the user adds such a dish on the card by hand: the same conflicts, the same control, the same `H2Override` in the edit log, covering only that diner and rule.
   - The agent can ask for the confirmation; it can never grant it.
2. **Only library dishes.** Every dish on a plan is a recipe in the user's library, referenced by id. Names never become dishes without a library match.
3. **Every memory write is visible and undoable.** Each rating, note, rule or preference the agent writes appears as a memory line under the user's message, with the existing undo, choose and confirm actions.
   - An allergy is only offered; the user confirms it, as today.

The existing code-side checks of a plan also stay: `validate_plan` (H1-H7, S1-S8), counts, locks of hand-added and overridden dishes, the edit log.

## Non-goals

- Recipe import or discovery in the chat (later; the architecture must allow it as new tools).
- Rewriting the planner. Its tools, feasibility check and validate-retry loop stay; only its input changes, in a new prompt version `planner_v6` (see "Memory in planning").
- Changing manual card edits, the plans view, saving, inventory, or the recipe pages.
- Token-by-token streaming of the reply (the frontend already has an unused `token` event type; later).
- Changing database models for plans, rules, ratings or the edit log, beyond what the confirmations and memory lines need.

## Anti-goals (a failure even if it works)

- A blocked dish appears on a plan without the user's confirmation.
- A memory write the user cannot see or undo, or false memory above today's level (0 on the memory sets).
- The reply blames the library for something a rule, the stock or the user's own settings caused.
- The new engine is worse than the old one on the existing planning or memory sets.
- Old threads break or need compatibility branches (see "Rollout").

## Approaches considered

- **A. One agent does everything, including whole-meal planning.**
  - The main agent finds, combines and checks dishes itself with small tools.
  - Most freedom and no handoff at all.
  - But the tuned planner and its evaluation rounds are thrown away, a whole meal needs many tool calls (slowest, most expensive), and planning quality starts over.
- **B. One main agent; whole-meal planning stays as a tool (chosen).**
  - The main agent understands and decides everything and does changes, memory and questions itself.
  - For a whole new meal it calls a `make_plan` tool, which runs the existing planner sub-agent with the user's words and a free-text brief.
  - It solves all three problems above except one handoff, which now carries free text and whose result the main agent checks.
  - The planner and its evaluation keep working.
  - Moving to A later means splitting this one tool.
- **C. Keep the workflow; give every model a shared turn record with the user's words.** This is the earlier carryover direction. It keeps the number of models and the narrow formats, which is what the user wants to change.

In LangGraph terms B is an agent that uses another agent as a tool (the simplest multi-agent form): only the main agent talks to the user and decides; the planner runs only when called, sees no conversation, and returns a proposal.

## Design

### Shape

- **One graph per thread, built with `create_agent`** (as the planner is today), with:
  - the existing Postgres checkpointer and Store (`agent/checkpoint.py`);
  - `CallLayerMiddleware` (failover, monthly cap, call records);
  - `TokenBudgetMiddleware`;
  - model-call and tool-call limits.
- **Tools change state by returning `Command` updates.** The plan, plan versions, diners and memory lines live in custom state fields alongside `messages`.
- **Confirmations and cards are interrupts raised inside tools** (LangGraph `interrupt()`), resumed through the existing `POST /threads/{id}/resume`.
- **The agent's final message is the reply.** At the end of the turn, code:
  - builds the card from the turn's plan state, if the plan changed;
  - checks the guarantees;
  - emits the existing SSE events.

```
typed message ─→ main agent ⇄ tools ─→ end of turn (code)
                    │                     ├─ guarantee check
                    │                     ├─ card (if the plan changed)
                    │                     └─ memory item (if anything was written)
                    └─ interrupt (confirmation / diner card / question) ─→ resume
```

- **What goes away in the new engine:**
  - nodes: route, parse, follow_up, picker, `build_change`, `memory_gate`, `other`, `unclear`;
  - the memory job and its 20 s wait;
  - `memory_v3`, `match_v1` and `conflict_v1` as separate calls.
- **What stays, used by the tools:** the code under them, which is most of the code.
  - search, shortlist, dietary checks, `validate_plan`;
  - the planner agent and its feasibility and retry loop;
  - plan card building, edits and overrides;
  - Store and memory writing (`memory/store.py`, the write parts of `memory/apply.py`, `memory/lines.py`);
  - dish name resolution (`resolve_dish`, `listed_hits`).

### What the agent sees

- **The system prompt** (`agent/prompts/main_v1.md`). It says:
  - what each tool is for;
  - the guarantees (so the agent asks instead of trying);
  - how to read references to dishes;
  - when to ask the user;
  - that the reply must name the real cause of anything not done.
- **A context block code writes each turn.** It holds:
  - today's date and weekday (`app_today`);
  - the reply locale;
  - the current card: dishes with ids, which are locked and why, overrides;
  - the settled diners with "Diner N" labels and their rules (labels as today, names never sent);
  - the active preferences with keys;
  - the recent saved dishes with `saved_on`;
  - the listed dishes' notes, labelled n1… as in `memory_v3`;
  - hand edits since the last turn (`hand_edit_line`);
  - whether a request style is stored.
- **The conversation's messages,** including earlier tool calls and results, trimmed to a token budget (oldest tool results first, then oldest messages; builder's call on details).

### Tools (first version)

Each tool returns a short structured result the model reads.

**Read**

- `search_recipes`: the existing hybrid search, with one change: rule-blocked and unknown-allergen dishes are **returned, marked** (`blocked: [{diner, rule}]` or `unknown_allergens`) instead of dropped. Missing stock, missing cookware and time are marked as today.
  - The planner's own search tool is unchanged (it still drops blocked dishes).
- `get_recipe`: one recipe, with its ratings and notes.
- `get_inventory`: the stock.

**Plan**

- `make_plan(brief, request)`: a whole new meal.
  - `request` holds the structured fields `ParsedRequest` holds today (Claude's call: the agent fills the same fields parse fills, so the existing code paths keep working):
    - headcount and dish counts by category;
    - time limit and stock mode;
    - `must_use` and `prefer_use`;
    - this meal's avoidances;
    - the people facts: others mentioned, guests, friends named, the rules stated for guests and friends, and the user's own rules stated for this meal.
  - `brief` is free text: what the user wants, in the agent's words, quoting the user.
  - It runs the existing path: feasibility → planner sub-agent → `validate_plan` retries. It returns the proposal, the validation result and any shortfall with reasons.
  - Defaults stay in code, as today: missing fields are filled inside `make_plan`, and the result lists them (`defaults_used`) so the reply can say what was assumed (Claude's call).
  - Preconditions are checked in code before the planner runs, and returned as results the agent must act on (Claude's call: today's code rules stay code rules):
    - `needs_diners` when today's `diner_card_needed` condition holds;
    - `needs_style` when no request style is stored;
    - `needs_answers` with the fields to ask, when the stored style is "ask first" and today's `needs_question` holds. The agent asks in its reply.
- `change_conditions(...)`: changes the current plan's conditions without naming dishes. It covers dish counts, time limit, stock mode, `must_use` / `prefer_use` / no longer must use, and this meal's avoidances (Claude's call). Code writes them into the plan's spec the way `build_change` does today (`request_after`, `revision_spec`, `carry_unstated`). It then returns what the current dishes now break, so the agent can drop, replace or add dishes with `change_plan`. Locks carry over as today.
- `change_diners(people)`: changes who eats on the current plan. It takes the same people facts as `make_plan`, raises the diner card when today's people path would, and runs today's `diner_change` path, including remaking the plan when more than half would change (Claude's call: version one keeps every flow the chat has today).
- `change_plan(remove, add, replace, quote)`: edits the current plan by ids. Code checks:
  - each added id is a library recipe (guarantee 2);
  - each added dish's conflicts, computed like `edits._conflicts`. A dish with a conflict is **not added**; the result lists the conflicts so the agent can call `confirm_conflicts`;
  - a locked dish is removed only when `quote` is a non-empty substring of this message (today's `_locked_quote_ok`);
  - the counts and `validate_plan` after the change, with failures returned to the agent.
  - Each successful call makes a new plan version, as a change does today.
- `confirm_conflicts(recipe_id, conflicts)`: raises an interrupt with the same conflicts and control as the hand-add confirmation (`AllergenPicker` confirm mode). Only the user's resume adds the dish with its `H2Override`s; a refusal leaves the plan unchanged. Either way the result goes back to the agent.
- `ask_diners(people)`: the existing diner card interrupt (`select_diners`), pre-filled from the people facts as today.
- `ask_style()`: the existing request-style interrupt.
- `save_plan()`: what "accept" does today (`save_by_words`).

**Memory.** All memory tools of one turn write into one `MemoryWrite` with one line per call, shown as today's memory item.

- `save_rating(recipe_id, score)`.
- `save_note(recipe_id, text, complaint, action, target)`, with `action` add / same / replaces and `target` a note label, as in `memory_v3`. `note_actions` and `apply_note` apply it.
- `save_rule(food, kind)` and `offer_allergy(food)`. A rule's food is resolved to the ingredient dictionary as today. An allergy is only offered.
  - **An offered allergy already counts in this thread** (Claude's call, a safety path). Code treats it as a hard rule of the user for every plan and change in the thread until the user refuses the offer; confirming saves it to the profile. So "我对花生过敏，帮我做个晚饭" never gets peanuts while the offer waits. Today the diner card does the same for an allergy stated in the request.
- `save_preference(text, action, target)`.
- `ask_which_dish(name, candidates)`: when the agent cannot tell which dish a rating or note is for. It makes today's "choose" line; nothing is written until the user picks.
- Each line keeps today's states (applied, known, choose, offered, not_found) and undo.
- The swap question after a low rating or a complaint is no longer code: the agent sees the card and decides whether to offer a swap in its reply.

**Asking.** A plain question is the agent's reply. The turn ends, and the next message is read with the whole conversation, so no question interrupt is needed. `ask_question` and its `parse_request` loop are retired in the new engine.

### Memory in planning (user, 2026-12-05)

Memory reaches planning, by a fixed split: **code always delivers the facts; the main agent decides how they weigh for this meal.** No model has to remember to fetch memory.

- **Dish memory is attached to search results by code.**
  - Each hit of every search carries the dish's ratings and its newest notes, with complaint notes marked. This covers the planner's `search_recipes_tool` and the shortlist in its opening, as well as the main agent's `search_recipes`.
  - The planner sees a dish's memory exactly when it considers the dish, with no extra tool call against its call limits.
  - How many notes per hit, and the rating form (latest, average, count), are the builder's call.
- **Preferences are put in the planner's opening by code.** All active preferences, short text each.
- **The brief says how to weigh them.** The main agent writes in the brief what this meal does with memory, for example "the user usually likes light food, but today asked for spicy: follow today". Only the main agent sees the conversation, so only it can make that call.
- **`planner_v6`.** The planner's input gains:
  - the user's words;
  - the brief;
  - the preferences;
  - the dish memory in search hits.
  
  Today's fixed request lines stay. `planner_v5` is frozen; `planner_v6` gets its own planning rounds.
- **No separate with/without-memory comparison.** The end-to-end evaluation covers it, through cases where memory should change the plan.

### Later tools (not in version one)

Version one matches what the chat does today, plus memory in planning, so the two engines can be compared. Everything below waits for a later version (user, 2026-12-05). Each one should only need new tools, not another change of architecture.

1. **Recipe import in the chat.** Paste text or a picture, edit the draft in the conversation, then save.
2. **Recipe discovery.** For example "找个新的鱼的做法": find recipes outside the library, then import them.
3. **Stock changes in the chat.** For example "我买了两斤排骨" or "鸡蛋用完了". `update_inventory_tool` (`planning/tools.py`) already exists but is not wired into the chat; today the card's "update stock" action only opens the stock page.
4. **Managing memory in the chat.** For example "把那条说太咸的笔记删掉" or "我其实不讨厌香菜了". Today only this turn's writes can be undone; the rest is edited on the recipe and profile pages.
5. **Rules for friends from the chat.** For example "小王对虾过敏，记一下". Today a friend's stated rule holds for that meal only; lasting rules are added on the people page.
6. **Skills** (see below), once import and discovery bring long instructions.
7. **Token-by-token replies.** The frontend has an unused `token` event; the backend does not send it.
8. **Whole-meal planning by the main agent** (approach A): split `make_plan` into smaller tools if the main agent proves it can combine a meal well.

### Skills: not in version one

Version one keeps one main prompt, written in sections by task (planning, changes, memory, asking, replies), so a section can later move into a skill: a file the agent loads with a "load instructions" tool only when it needs it.

That move is for later, when recipe import and discovery arrive: their instructions are long and most turns do not need them. Each skill file will be a versioned, frozen prompt like any other. The models in use (DeepSeek, OpenAI, Gemini) have no built-in skills, so it will be a plain tool.

### Reply and card

- The reply text is written by the agent. Code no longer assembles fixed sentences, except the card's own facts:
  - dishes, counts, missing ingredients, warnings and next actions, built by `plan_card.py` and `card_text.py` as today;
  - an allergen notice.
- Tool results carry the facts the reply needs (shortfalls, blocked reasons, what changed), so the agent can explain them.
- The end-of-turn check covers the guarantees, not the wording.

### Limits and models

- **New config task `chat_agent`** in `models.yaml`:
  - primary and fallback models, which must have `tool_calling`;
  - which models is decided by the evaluation (the builder compares at least the current `planning` primary and one stronger model).
  - The planner keeps task `planning`.
- **Per-turn limits** (starting values, tuned in evaluation):
  - at most 8 main-agent model calls and 12 tool calls per turn;
  - an input token budget per call, enforced by `TokenBudgetMiddleware`.
  - When a limit is hit, the agent's turn ends with a fixed short reply asking the user to say it again, and the run record notes the limit.
- **Recording.** `PlanningRun` records the main agent's model calls, tool calls and results (as the planner's are recorded today), plus `prompt_version` `main_v1` and `tools_version` over the main agent's tools.
  - A planner run started by `make_plan` stays its own `PlanningRun`, linked to the turn.

### Rollout: two engines side by side

- **Setting `CHAT_ENGINE`**, `workflow` (default) or `agent`.
  - A thread records the engine it was created with and keeps it, so old threads keep running on the old graph with no compatibility code.
  - The API picks the graph by the thread's engine.
- **The old engine stays unchanged** until the new one passes evaluation and the user switches the default. Removing it is a later step.
- **Frontend:**
  - the same SSE events;
  - one new interrupt kind, `confirm_conflicts`, rendered with the existing confirm control;
  - memory items as today.
  - "Plan again" and the next-action buttons send their text as a message; the agent handles them like any message (builder's call whether code pre-fills the request as `apply_action` does today).

### Evaluation

- **New runner `evaluation/chat_agent.py`.** It drives the agent graph end to end on an empty test database, as `evaluation/planning.py` does, answering interrupts the same way.
  - Confirmations are answered from the scenario: confirm, or refuse.
- **It reuses existing sets** with the same checks:
  - the planning and follow-up scenarios: `check_expectations`, `must_failures`, card, rule, nickname and label checks;
  - the memory cases: each case becomes a one-message turn with its library, card, recent dishes, notes and preferences set up in the database and Store. The memory tool calls are scored like extraction items today, with the same metrics and thresholds: false memory 0, `complaint_missed` 0, `note_lost` 0, precision and recall.
  - Some case fields map to the new engine differently. For example, `only_memory` becomes "no plan tool called", and the conflict expectations become "the reply offers the swap". The mapping is the builder's, written in the runner's docs.
- **New held-out set (user, 2026-12-05).**
  - **Who writes what.** The user writes sentences the current system handles badly. Claude sets each up as a case in the main session: the scene (card, library, memory) and expectations code can check (dishes that must or must not be on the plan, memory lines that must or must not be written, a question that must be asked). The user confirms the expectations, as for earlier held-out sets. Subagents never open it.
  - **Two-engine mode.** The runner can drive either engine on the same cases. Each run writes both engines' full conversations side by side for the user to read.
  - **Bar on this set:**
    - the new engine passes at least 80% of cases;
    - of the cases the old engine passes, the new one fails at most 1;
    - the user, having read the side-by-side conversations, judges the new engine better.
- **Bar to switch the default:**
  - on the existing planning and memory sets (development and held-out), the new engine is not worse than the latest recorded round on any threshold;
  - the new held-out set's bar above is met;
  - cost and latency per turn are reported and the user accepts them.
- **Prompt versions:** `main_v1` and later versions follow `docs/prompt-versions.md`. A version any record used is frozen and its sha256 pinned in a test.
- Every round goes into a new `docs/chat-agent-evaluation-history.md`.

## Constraints

- The project rules in `CLAUDE.md`:
  - the user runs every git command that changes the repo;
  - the interpreter from `.vscode/settings.json`;
  - no new packages without asking;
  - no `.env` access.
- Test database only, or the check database `minemydinner_check`; one pytest at a time.
- Paid evaluation runs need the user's approval of a cost estimate first.
- Frozen prompt versions are never edited.
- Subagents never open `docs/private/` or files named `*heldout*`.
- `langchain` / `langgraph` versions as installed (`create_agent`, middleware, `interrupt` inside tools). If something needed is missing, stop and say which package and why.

## Decided by the user

- Approach B (2026-12-05).
- The three guarantees, and that every rule including allergies can be overridden after the user confirms, the same way as a hand-added dish (2026-12-05).
- Tools return blocked items with the reason instead of hiding them (agreed with the 葱姜河蟹 example, 2026-12-05).
- Recipe import and discovery in the chat come later; this design only has to leave room for them (2026-12-05).
- Running both engines behind a switch, and judging the new one on the existing sets plus a new held-out set the user writes (proposed 2026-12-05, not objected to).
- Memory reaches planning: code attaches dish memory to search results and puts preferences in the planner's opening; the main agent's brief says how they weigh; a new `planner_v6` (2026-12-05).
- The new held-out set is scored by code checks plus the user's side-by-side reading, with the bar in "Evaluation" (2026-12-05).
- The eight items in "Later tools" all wait for a later version; a pointer item in `docs/phase-1-carryover.md` tracks them (2026-12-05).
- No skills in version one; the main prompt is written in sections so they can become skills when recipe import and discovery arrive (proposed 2026-12-05, accepted with the memory answer).

## Left to the builder

- Where a thread's engine is stored (for example in the checkpoint's values rather than a new column).
- How manual card edits write the plan state without the `present_plan` node.
- Making memory writes safe when an interrupt makes a tool step run again (no line written twice).
- The `MemoryWrite` fields for lines the agent writes.

- The order of the work and how it is split into plan tasks.
- The exact tool argument and result schemas, and how much each result says.
- Conversation trimming details under the token budget.
- The mapping of existing memory-case fields to the new runner.
- How "plan again" and the next-action buttons reach the agent.
- Which carryover items this design closes. At least these become obsolete in the new engine:
  - "The memory step and the main flow each read the same message: who decides";
  - "What each model sees: slices and retold outputs";
  - "An allergy-excluded dish is answered as 'the library has none'".
  They are marked in `docs/phase-1-carryover.md` when the new engine becomes the default, not before.
- `docs/planner-chat-flow.md` and `docs/planner-what-each-model-sees.md` get a section for the new engine.
