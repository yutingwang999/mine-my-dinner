# Phase 1: one owner of the dish counts (design)

Branch `feat/phase-1-dish-counts`. Comes before main agent plan 4 (prompt tuning, default switch) and is followed by plan 2b (memory tools).

## Intent

On agent threads (`CHAT_ENGINE=agent`) the number of dishes a meal asks for must change only when the user changes it. Today it also changes when code derives it from the dishes on screen, when a headcount change moves it by the default table, when a button counts from the dishes shown, and when the model turns a relative wish into an absolute count or adds a dish because it thinks the meal is too small. The browser check of main agent plan 2a found two such bugs. Fixing them one by one kept pulling in more code paths (the `count_owed` patch). This design gives the counts one owner, so the rules are simple to state, simple to test, and the agent always knows how many dishes the meal asks for and how many it has.

It must be done before plan 4: paid evaluation runs that tune the prompt are wasted if the tools change afterwards.

## How the counts work today (summary)

A read-only inventory (commit 53477be) found 23 places in 7 rules that set or change counts:

1. defaults from the headcount (`apply_defaults`, `default_composition`, `dish_total`);
2. the plan's present dishes as the spec on every revision (`revision_spec`, `on_plan_counts`, `condition_change`, hand edits);
3. headcount-moved counts (`moved_counts`, `changed_request`);
4. button edits (`_fewer_dishes`, `relax_split`);
5. counts stated by the reading or by tool arguments (`request_after`, `_changed_counts`, `ConditionArgs.counts`);
6. the stored request as the base of "plan again" and of non-revising buttons;
7. workflow-only code that adds and drops dishes to meet counts.

Rules 1 and 2 disagree about the base: a new plan measures against the request, every revision against what is on screen. The two engines behave differently for the same event. `count_owed` (main agent plan 2a, browser check) patches rule 2 for the agent engine. The model is an eighth owner: it converts "add a meat dish" into an absolute count and adds dishes on its own idea of portion size. Remaining risks are listed in `docs/phase-1-carryover.md`, item "One owner of the dish counts", (a) to (j).

## Goals

1. On agent threads, the meal's target counts are stored in one place and change only through one function, for the reasons listed under "When the target changes".
2. The agent sees, in every tool result that touches the plan and in the context block, the target and the plan's present counts.
3. Relative count wishes are applied by code, not converted by the model.
4. The user sets the default composition (dishes and soups by headcount) on the People page.
5. The `count_owed` patch is removed; its tests' intent (a shortfall is never silently dropped, a hand removal is never asked for again) holds under the new design.

## Non-goals

- The workflow engine's count logic. It is not changed (user, 2026-12-06). Its known bug stays recorded as an `Open` carryover item: after a diner change, "plan again" can plan no dish and one soup, and earlier tests did not cover it.
- Prompt tuning beyond what the new tool needs; that is plan 4.
- Memory tools (plan 2b), agent scoring of change turns, the default engine switch (plan 4).
- Defaults for staples, desserts and snacks (always 0 unless stated).

## Anti-goals (a failure even if it works)

- A count changes and neither the user's words nor a button press caused it.
- The agent tells the user a count that differs from the target (for example "two dishes and a soup" when the default is two dishes).
- Another patch on `revision_spec` or the button helpers instead of one owner.
- A change to the workflow engine's behaviour, other than the shared default table and the button label decided below.

## Decided by the user (2026-12-06)

1. **The target and the plan are stored apart.** The target is what the meal asks for; the gap or surplus is the difference from the dishes on the plan. Every tool reports both.
2. **The target changes only when:**
   - the user states an exact count ("一共做 4 道");
   - the user states a relative change, applied by code (table below);
   - the user presses a count button;
   - the user adds or removes a dish by hand on the card: an added dish raises the target by one of its category, a removed dish lowers it by one ("删掉就是少做一道");
   - the headcount changes and the counts came from the defaults (below).
3. **Relative changes** (example target: 3 dishes, 1 meat, 2 vegetable):

   | The user says | The new target |
   |---|---|
   | 再加一道荤菜 | total +1, meat +1 → 4: 2 meat, 2 vegetable |
   | 少一道素菜 | total −1, vegetable −1 → 2: 1 meat, 1 vegetable |
   | 把一道素菜换成荤菜 | total unchanged, meat +1, vegetable −1 → 3: 2 meat, 1 vegetable |
   | 加个汤 | soups +1, dishes unchanged |
   | 一共做 4 道 | absolute: total 4, the meat/vegetable split freed |

   A vague wish ("多来点素菜", "清淡一点") is not a count change: the agent asks.
4. **Partly stated counts:** when the user stated any count, every count they did not state is 0 (soups, staples, desserts, snacks included), and a headcount change never adds to it.
5. **Headcount changes:** when the user stated no count at all (the target came from the defaults), a new headcount takes the new defaults and the agent says so ("人多了，按默认加了一个汤"). When the user stated any count, or edited the dishes by hand, the target does not move; the agent may ask whether to add a dish but must not change it.
6. **The agent's `change_plan` never changes the target.** It may fill a gap or swap dishes within the target. Adding past the target is refused in code, with a message telling the agent to ask the user first.
7. **Buttons count from the target, not from the dishes shown.**
   - "少做一道菜" (renamed from "少做几道菜", both engines' label) lowers the target by one. A short card may then pass. A full card that failed for another reason now has a surplus of one: the agent removes one dish, preferring the dish that caused the failure (a missing ingredient, say), and says which.
   - "荤素都行" keeps the target total and frees the meat/vegetable split.
8. **The default composition is set by the user** on the People page: one row per headcount 1, 2, 3, 4, 5 and "6 or more", each with dishes (at least 1) and soups (0 or more), initial values the current table (1+0, 2+0, 2+1, 2+1, 3+1, 3+1), and a "restore defaults" button.
9. **The workflow engine is not changed** (only the shared default table and the button label reach it).
10. **A removal asked for in chat counts like a removal by hand.** "去掉 X" / "X 不要了": one dish fewer (the target drops by one). "把 X 换掉" / "换一道": the total stays and the agent fills the place. A vague remark ("X 不太好"): the agent asks.
11. **A hand edit meets a gap or a surplus first.** A dish added by hand to a category with a gap fills the gap (the target stays); only with no gap in its category does it raise the target. A dish removed by hand from a category with a surplus removes the surplus (the target stays); only with no surplus does it lower the target. The same holds for a removal asked for in chat (decision 10).
12. **The meat/vegetable split is the user's, like the counts.** When the target's split was stated (or set by the user's own words or a hand edit), the agent's `change_plan` may not change it: a swap of a meat dish for a vegetable dish (or the reverse) that would break the split is refused, with a message to ask the user first; with the user's yes, the agent changes the target (`swap`) and then the dishes. When the split was not stated (defaults, or a total only), the agent may mix freely within the total. When the user asks for the swap, the target changes first, so it is never refused.

## Approaches considered

- **A. A counts module for the agent engine, with its own tool (chosen by the user).** One module owns the target; every path that changes counts on agent threads (tools, buttons, headcount changes, hand edits) calls one function with a count operation. A new tool `change_counts` takes the operations; `change_conditions` keeps only rules and conditions. `count_owed` is removed. The workflow keeps its own count code. Cost: two count implementations, one tool more.
- **B. The same module, with the operations inside `change_conditions`.** One tool fewer, but one tool again owns both rules and counts, and the model has more ways to send wrong arguments.
- **C. More switches on `revision_spec` and the button helpers.** Rejected: this is what grew `count_owed` and the review findings that followed.

## Design

### The target

A new agent-thread state value (name left to the builder, for example `meal_target`), kept with the thread's persistent keys and in the card's model version (server-only, never sent to the client), so Restore and other card versions carry it. It holds:

- the counts: `dishes`, `meat_dishes` and `vegetable_dishes` with their bounds, `soups`, `staples`, `desserts`, `snacks`;
- `from_defaults: bool`: true while the user has stated no count and edited no dish by hand.

The planner and the validation keep reading a `PlanSpec`; the spec's count fields come from the target through one function. The plan's present counts keep coming from `count_categories`. Gaps and surplus are computed in one place from the target and the present counts.

### One function changes the target

`apply_count_change(target, op, ...)` (name the builder's), pure, with these operations:

- `set` (absolute counts; a total frees the split unless sides are given with it);
- `add` / `remove` (a category and a number; total moves with a side);
- `swap` (from one side to the other; total unchanged);
- `fewer_dishes` and `relax_split` (the buttons);
- `hand_add` / `hand_remove` (a dish type);
- `headcount` (old and new headcount; moves only while `from_defaults`, using the user's default table).

Every operation except `headcount` sets `from_defaults` to false. The function returns the new target. It reads the plan's present counts only where a decision needs them (a hand edit meeting a gap or surplus, decision 11; "少做一道菜" taking the dish from the side with a gap; a side added or removed while the split is free); it never sets a count to the present one by itself. `revision_spec`, `on_plan_counts`, `moved_counts` and `count_owed` are no longer used on agent threads.

### Who calls it

- `make_plan`: the target comes from the request through the defaults (the user's table) and `from_defaults` is true when no count was stated. A plan returned short keeps its target; the shortfall shows as a gap.
- `change_counts` (new tool): the user's count wishes as operations. The tool applies them, runs the same rule check and card build as a condition change, and returns the target, the present counts, gaps and surplus.
- `change_conditions`: no `counts` argument any more. A rule change never changes the target; removed dishes show as gaps.
- `change_diners`: the `headcount` operation, then the rule change for the new people.
- `apply_button`: `fewer_dishes` / `relax_split` operations; "plan again" plans from the current target, not from a stored partial request.
- Hand edits on the card (agent threads only; the edit endpoints know the thread's engine): `hand_add` / `hand_remove`. Workflow threads keep today's behaviour.
- `change_plan`: no operation for the agent's own fills and swaps. An add that would pass the target is refused with a message to ask the user; a swap that breaks a stated split is refused the same way (decision 12); a fill or swap within the target is allowed. A removal the user asked for in chat (decision 10) is marked as such in the call (argument name left to the builder) and runs the `hand_remove` rule of decision 11.
- Count buttons on a card that did not keep its plan (a fresh `make_plan` card) plan the meal again from the new target, as the buttons do today; on a card that kept its plan (after a change) they change the target only, and the agent fills or removes. Buttons that change no count (`switch_to_shopping`, `drop_time_limit`, `relax_named`) keep today's routing, planning from the current target. (My call.)
- "少做一道菜" when both sides are exact: the side with a gap loses the dish first, so the gap closes; with no gap, both sides become "at most" and the agent removes one dish, preferring the one that caused the failure. (My call.)
- A typed "重新规划一下" / "换一桌" with no count plans again from the current target, like the button; it does not fall back to the defaults. (My call.)
- `confirm_conflicts`: no operation.

### What the agent sees

Every tool result that touches the plan (`make_plan`, `change_plan`, `confirm_conflicts`, `change_conditions`, `change_counts`, `change_diners`, `apply_button`) carries `target`, `present`, `count_gaps` and `count_surplus`, with labels only (no recipe ids). The context block shows the target and whether it came from the defaults, next to the current plan. The agent therefore never has to guess the target or the default table.

### The default table on the People page

Stored in the existing preferences table (`AppPreference`, as the request style is; no migration), read and written through `api/preferences.py`. `default_composition` reads it, falling back to today's table. Both engines read it (my call: one table for the app; the workflow's behaviour is unchanged unless the user edits the table). The People page gets a "default dish counts" section with the six rows, inputs that refuse a dish count below 1 or a negative soup count, and a "restore defaults" button, following the app's UI rules (T1.9b: one primary per area, inline messages).

### The prompt

The tool list changes, so the agent needs a new prompt version: `main_v3`, written from the frozen `main_v2` with only the count changes (the new tool, the target and present counts in results, ask before adding past the target, ask on vague count wishes, say when the defaults moved the target). Plan 4's tuning then starts from `main_v3` and makes `main_v4`. `main_v2` stays frozen and becomes a frozen-hash test entry like `main_v1`. (My call.)

### Old threads

Agent threads exist only in test and check databases; the real database holds workflow threads. No compatibility branch for old agent state: before the browser check, back up and clear the check database's agent threads (my call, following the rule for old threads).

### Evaluation

No paid run is required by this plan: free tests cover the rules. At the end, a small paid round of the counts and diner-change development sets with `--engine both --with-embeddings` can show the effect; it runs only after the user approves a cost estimate, and it is recorded in `docs/chat-agent-evaluation-history.md`. The held-out sets are not touched. (My call.)

## Constraints

- Repository rules: English in repository files (Chinese only for UI translations, dictionary names, recipe text in tests and prompt examples); no `.env` access; the Python interpreter from `.vscode/settings.json`; no new packages; one pytest process at a time; frontend vitest, lint and build from `frontend/` in PowerShell.
- A used prompt version is never edited (`main_v1`, `main_v2`).
- Payloads carry labels only ("Diner N", dish titles), never ids or personal names.
- The guarantees code keeps (main agent design): rule-breaking dishes never stay unconfirmed, saving is blocked by open conflicts; unchanged.
- The workflow engine's behaviour is unchanged except for the default table (identical until the user edits it) and the button label.

## Left to the builder

- Names of the state value, the function, the operations and the payload fields.
- How the target travels with card versions (model version field vs thread state) so that Restore, Keep and card buttons on older cards stay right.
- How the edit endpoints tell agent threads from workflow threads.
- Whether the bounds (`exact`, `at_least`) need more than today's `PlanSpec` fields.
- Test layout; the browser-check scenarios from main agent plan 2a (the short plan after "no beef / no tripe", 2 → 3 people then plan again, save after Keep) become tests where they can.
- Which of the plan 2a tests that pin `count_owed` are rewritten against the new target and which are deleted because the behaviour they pin is gone (none that guards a stated rule may be lost).
