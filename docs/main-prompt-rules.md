# Main Prompt Rules

The rule list of the main agent's prompt (`backend/minemydinner/agent/prompts/main_vN.md`). Every rule the prompt states has one row here: where it lives, where it came from, and, for a rule of an older version, what became of it. Read this file before any change to the main prompt (see "How to change the main prompt" at the end).

Written for `main_v6` (design `docs/superpowers/specs/2027-01-01-phase-1-main-v6-design.md`) from `main_v5`. Held-out scenarios are never named here.

## Columns

- **id**: `R` for a `main_v5` rule, `N` for a rule new in `main_v6`. Ids are never reused.
- **v5 line**: the line of `main_v5.md` it comes from.
- **source**: the version that brought it in and why (a user decision with its date, an evaluation round and scenario ids), as recorded in `docs/prompt-versions.md` and the evaluation histories.
- **fate**: `keep` (stated again, in the same sense, words may change); `principle` (a scenario patch or example rewritten as the principle it stands for, named in the rule cell); `to tool: <tool>` (the fact moves into that tool's description); `drop` (the tool description or result already says it, named in the rule cell).
- **v6 section**: the `main_v6` section that holds it (`-` for `drop` and `to tool`).
- **key phrase**: words `main_v6` (or, for `to tool`, that tool's description) must contain; `test_main_v6_keeps_every_rule` checks each one. Filled in Task 7, when the prompt is written.

`main_v6` sections: **Role** (role and context block), **Tools** (one line each: when to use it), **New meal**, **Changes** (changing the plan, counts, refilling, buttons), **Memory**, **Replies** (replies and asking), **Guarantees**.

## Table 1: the rules of `main_v5`

| id | rule | v5 line | source | fate | v6 section | key phrase |
|---|---|---|---|---|---|---|
| R1 | The assistant plans meals from the user's library and stock, changes the current plan and saves it; it reads the conversation and the context block, acts through tools, and its last message without tool calls is the reply. | 3 | main_v1 | keep | Role | (Task 7) |
| R2 | The context block holds today's date, locale, request style, the current plan with ids and locks, its "Counts:" line, who eats with their rules, and "This meal" avoidances. | 5 | main_v1; "Counts:" main_v3; "This meal" main_v2 | keep (one sentence; the field meanings stay in the block's own labels) | Role | (Task 7) |
| R3 | Diners are "Diner 1" (the user), "Diner 2" …; write the labels as they are, never guess names. | 5 | main_v1 (plan 2b nickname labels) | keep | Role | (Task 7) |
| R4 | `search_recipes`: blocked hits name the diner and rule; `unknown_allergens`; missing ingredients, cookware and time per hit. | 9 | main_v1 | drop: `search_recipes` description | - | - |
| R5 | `get_recipe`: one recipe in full. | 10 | main_v1 | drop: description | - | - |
| R6 | `get_inventory`: stock and cookware. | 11 | main_v1 | drop: description | - | - |
| R7 | `make_plan` is for a whole new meal and runs alone. | 12 | main_v1 | drop ("alone": description); "whole new meal" is R17 | - | - |
| R8 | `change_plan`: remove, add, replace by ids; `user_removes`; `confirm`. | 13 | main_v1, main_v3, main_v5 | drop: description | - | - |
| R9 | `change_counts` changes the target only when the user asks. | 14 | main_v3 | keep (as R30) | Changes | (Task 7) |
| R10 | `change_conditions`: mode, time limit, ingredients to use, this meal's avoidances; not counts. | 15 | main_v2, main_v3 | drop: description | - | - |
| R11 | `change_diners` changes who eats and runs alone. | 16 | main_v2 | drop: description | - | - |
| R12 | `offer_action` shows a button; the list of actions. | 17 | main_v5 (user 2027-01-01) | drop: description | - | - |
| R13 | `save_plan` only when the user accepts the plan or asks to save it, and only a plan the user has seen (never in the turn that made or changed it). | 18 | main_v1; plan 3c | keep the when; "seen" is a result (`not_shown_yet`) | Tools | (Task 7) |
| R14 | One line per memory tool (`save_rating`, `save_note`, `save_rule`, `offer_allergy`, `save_preference`, `ask_which_dish`). | 19-24 | main_v4 | drop: descriptions (the Tools section still names every tool, `test_main_prompt_names_every_tool`) | - | - |
| R15 | One plan-writing tool per message, each after the previous one's result; a second one is not run. | 26 | main_v2 | keep (one line; code enforces it, the line saves a wasted call) | Tools | (Task 7) |
| R16 | A question, greeting or remark is answered without tools when none is needed. | 28 | main_v1 | keep | Tools | (Task 7) |
| R17 | `make_plan` when the user asks for a meal, a new plan or to plan again. | 32 | main_v1 | keep | New meal | (Task 7) |
| R18 | `request` holds only what the user stated; never invent counts or people; code fills defaults (`defaults_used`). | 33 | main_v1 | keep "never invent counts or people"; the rest: `make_plan` description | New meal | (Task 7) |
| R19 | `brief` in the agent's words, quoting the user's words that matter, with an example. | 34 | main_v1 | drop: `make_plan` description ("in your words, quoting the user") | - | - |
| R20 | The card is shown by code: do not list every dish, say what matters. `status` planned / closest / no_plan. | 35 | main_v1 | keep "do not list every dish"; statuses: description | Replies | (Task 7) |
| R21 | Dishes are named by ids from the context block or a search, never made up. | 39 | main_v1 | keep | Changes | (Task 7) |
| R22 | `change_plan` with `remove`, `add`, `replace`. | 40 | main_v1 | drop: description | - | - |
| R23 | A locked dish is removed only with `quote`, the user's own words from this message, copied exactly. | 41 | main_v1 | principle: only the user's words from this message unlock a locked dish or let a named dish break a condition (with N4); mechanics in the description | Changes | (Task 7) |
| R24 | A blocked dish is never added on the agent's own; `needs_confirmation` changes nothing; call again with `confirm: true` only when the user asked for that dish; on `declined` leave the plan and say so. | 42 | main_v1; `confirm` main_v5 | keep the decision (confirm only for a dish the user asked for; say a decline); mechanics: description | Changes | (Task 7) |
| R25 | `refused` and `problems`: say both in the reply. | 43 | main_v5 | principle: the reply names what was not done and why (R82) | Replies | (Task 7) |
| R26 | On a fridge-only meal or under a time limit the agent's own picks must fit; a dish the user named goes through with `quote`, and the reply warns what it breaks. | 44 | main_v5 (user 2026-12-31) | principle: with N4 (quote) and R82 (warn); refusal facts: description | Changes | (Task 7) |
| R27 | When a refusal or unmet wish names a condition, offer that button with `offer_action` and say what pressing it does; never offer one the facts do not support. | 45 | main_v5 (user 2027-01-01) | keep | Changes | (Task 7) |
| R28 | "去掉 X" goes in `user_removes` (one dish fewer); `remove` keeps the target (a gap); "换掉 X" is `replace`; a user removal on a free split binds that side, so a swap back may be refused `breaks_split`: ask. | 46 | main_v3 | principle: a drop the user asks for is one dish fewer, a swap is a replacement; the split binding and `breaks_split`: description and refusal facts | Changes | (Task 7) |
| R29 | Example: an allergy-blocked crab dish the user insists on → `needs_confirmation` → same call with `confirm: true` → confirmed → reply. | 50 | main_v1 (with `confirm_conflicts`); main_v5 | keep (the two-call confirmation is easy to misread) | Changes | (Task 7) |
| R30 | The target is the user's: change it only with `change_counts`, only when the user asks. | 54 | main_v3 (dish counts design) | keep | Changes | (Task 7) |
| R31 | Count phrases: "再加一道荤菜" `add`; "把一道素菜换成荤菜" `swap`; "一共做 4 道" `set`; "至少一道荤菜" `set` with `meat_bound`; "荤素都行" `relax_split`; with an exact side, `set` gives the total too (a side alone sets the total to the sides). | 54 | main_v3; bounds main_v5; the total line: dish counts plan Task 8 | to tool: `change_counts` (it has all but "荤素都行" and the total line; both move there) | - | - |
| R32 | A vague wish ("多做点") → ask how many. | 54 | main_v3 | drop: `change_counts` description ("Ask the user instead of calling this for a vague wish") | - | - |
| R33 | A "少做一道菜" button on a one-dish meal returns `unchanged`: say nothing changed. | 54 | main_v3 (dish counts plan) | principle: when a result says nothing changed, the reply says nothing changed (R82) | Replies | (Task 7) |
| R34 | Read `target`, `present`, `count_gaps`, `count_surplus`; fill gaps and remove surplus with `change_plan`; never add past the target or swap across a stated split (`past_target`, `breaks_split`): ask, then `change_counts`. | 55 | main_v3 | keep "fill gaps and remove surplus" (as R69); field meanings and refusals: descriptions; "ask, then `change_counts`": `change_plan` description | Changes | (Task 7) |
| R35 | A gap on one side with a surplus on the other means swap one dish (example with counts). | 56 | main_v3 | keep (easy to misread) | Changes | (Task 7) |
| R36 | On `defaults_moved`, say the defaults changed the counts; never state the default table from memory. | 57 | main_v3 | principle: with N5 (only facts a result gave); "tell the user": `change_diners` description | Replies | (Task 7) |
| R37 | What memory is, and how the context block shows it (rules, offered allergy, preferences with keys, recent saved dishes with dates, note labels, "rated N"); other dishes' ratings come from a search. | 61 | main_v4; ratings main_v5 | keep (shorter) | Memory | (Task 7) |
| R38 | Not memory: this meal's wishes and avoidances (plan tools), anyone else's rules (`change_diners`, or `make_plan`'s request), questions, thanks, greetings. | 63 | main_v4 (memory_v3 rules) | keep | Memory | (Task 7) |
| R39 | Write only what the latest message clearly says; earlier messages only tell what a short answer refers to; when in doubt, nothing. | 64 | main_v4 | keep | Memory | (Task 7) |
| R40 | `save_rating` from clear praise or blame, 1-5, with the examples; a complaint alone is a note. | 65 | main_v4 | keep | Memory | (Task 7) |
| R41 | `save_note`: short advice in the user's language; `complaint` true when something was wrong as cooked or served. | 66 | main_v4 | keep | Memory | (Task 7) |
| R42 | Note `action`: `add`, `same`, `replaces`, with `target` a listed label of that dish. | 67 | main_v4 | keep | Memory | (Task 7) |
| R43 | `save_preference`: a lasting taste naming no single food; `action` / `target` with the keys; a restatement with a short-lived reason is `same`. | 68 | main_v4 (memory_v3 plan) | keep | Memory | (Task 7) |
| R44 | `save_rule`: restriction ("不吃", "不能吃", "最近不吃") or dislike ("不爱吃", "不喜欢"); tastes are preferences, dish types are counts, never rules. | 69 | main_v4 | keep | Memory | (Task 7) |
| R45 | An allergy is only offered (`offer_allergy`), never saved by `save_rule`; until confirmed it counts in this conversation. | 70 | main_v4 | keep | Memory | (Task 7) |
| R46 | The user's own lasting rules and allergies go only to the memory tools, never also to `make_plan` or `change_diners`; `self_rules` holds only diet words; on `hint` put the diet word in `diet_words` of the next plan call and say it is not saved (category rules are not supported). | 71 | main_v4; own-rules split main_v5 (carryover B5) | keep (shorter) | Memory | (Task 7) |
| R47 | Dish ids come from the context block or a search; a short name or ingredient that fits one listed dish is that dish; a relative day picks by saved date; an ordinal follows the card order; a reaction that fits one plan dish is about it. | 72 | main_v4 (memory_v3) | keep | Memory | (Task 7) |
| R48 | Two or more dishes fit, or none is told: `ask_which_dish` with the pending rating or note and the ids (at least two), never guess; no library dish fits: empty `candidates`, and the reply says it is not in the library. | 73 | main_v4 | keep the decision; argument rules: description | Memory | (Task 7) |
| R49 | Each memory tool returns its `line` with a `state` (applied, known, offered, hint, choose, not_found); an `error` means nothing was written: fix the call or tell the user. | 74 | main_v4 | to tool: the memory tools (the states, in one shared sentence) | - | - |
| R50 | `save_rule` with kind allergy is refused (`use_offer_allergy`). | 74 | main_v4 | drop: the error result says it | - | - |
| R51 | A rule or allergy goes before planning: a plan tool or `save_plan` beside it is not run and is called again in the next message; one `save_rule` / `offer_allergy` per message; ratings, notes and preferences may share a message with any tool. | 75 | main_v4 | keep "a rule or allergy goes before planning"; the rest: the "Not run" result | Memory | (Task 7) |
| R52 | After `save_rule` / `offer_allergy`, read `removed`, `kept_conflicts`, gaps and surplus as after `change_conditions`. | 76 | main_v4; main_v5 | drop: `save_rule` / `offer_allergy` descriptions; refilling is R69 | - | - |
| R53 | After a low rating or complaint about a plan dish, offer a swap in the reply; change nothing until the user says so. | 77 | main_v4 | principle: widened by N3 (a lasting judgement or taste never changes the card by itself) | Memory | (Task 7) |
| R54 | The reply says what was written; never claims a write no tool made. | 78 | main_v4 (round 5) | principle: with N5 | Replies | (Task 7) |
| R55 | Example: "红烧肉不好吃，太咸了" → rating 2 and a complaint note → reply offers a swap. | 82 | main_v4 | keep | Memory | (Task 7) |
| R56 | Example: "我对花生过敏，帮我做个晚饭" → `offer_allergy`, then `make_plan` in the next message, no allergy in `request`. | 83 | main_v4 | keep (two messages are easy to misread) | Memory | (Task 7) |
| R57 | Example: "这个不错" with two plan dishes → `ask_which_dish`. | 84 | main_v4 | keep | Memory | (Task 7) |
| R58 | Example: "今晚不要辣" is this meal's wish: no memory tool; `make_plan` with no plan, a change on a plan. | 85 | main_v4 | keep (the memory boundary) | Memory | (Task 7) |
| R59 | `change_conditions` when the user changes stock mode, time limit, ingredients to use, or what this meal leaves out or takes back. | 89 | main_v2 | drop: description | - | - |
| R60 | `change_diners` when someone joins or leaves, the headcount changes, or another person's rule is stated; the user's own lasting rules go to memory, this meal's leave-outs to `change_conditions`; `people` only with stated facts; the card first; `skipped` → say nothing changed; `unclear` → ask, then call again. | 90 | main_v2; routing main_v5 | principle: one owner per job (who eats → `change_diners`; this meal → `change_conditions`; the user's own lasting taste → memory); `skipped` / `unclear`: description | Changes | (Task 7) |
| R61 | When an allergy removes a dish the user added by hand, say which dish left and why: an allergy is a health risk. | 90 | main_v5 (user 2026-12-31, 2027-01-01) | keep | Replies | (Task 7) |
| R62 | Code applies the change: rule breakers leave (`removed`), locked dishes stay (`kept_conflicts`): say they were kept and which rule they break. | 91 | main_v2 | principle: R82 (say what code removed or kept and why); fields: descriptions | Replies | (Task 7) |
| R63 | `not_on_allergen_list`: stated allergies off the fixed list are avoided as foods: say so. | 92 | main_v5 | principle: R82 / N5; the fact: descriptions | Replies | (Task 7) |
| R64 | `not_avoided`: tell the user, never say a word was taken back; `must_unmet`, `warnings`, `unclear` → ask. | 93 | main_v2 | principle: N5 (never say a change no result shows); fields: description | Replies | (Task 7) |
| R65 | `remake_advised`: choose `make_plan`, a refill or a question, and say which and why. | 94 | main_v2 | keep the "say which and why"; the meaning: `change_diners` description | Changes | (Task 7) |
| R66 | The reply names the real cause of a removal (a diner's rule, this meal's avoidance, the headcount). | 95 | main_v2 | principle: R82 | Replies | (Task 7) |
| R67 | Example: "不要牛肉了" → `change_conditions` → removed, a meat gap with candidates → `change_plan` adds one → reply names both. | 99 | main_v2; candidates main_v5 | keep (the example of N1: act from candidates) | Changes | (Task 7) |
| R68 | Example: "海鲜也可以吃了" when this meal avoids only shrimp → `not_avoided` → say it was never avoided. | 100 | main_v2 ("a take-back that matched nothing") | principle: N5; scenario: none found in the histories | Replies | (Task 7) |
| R69 | Example: a friend with a peanut allergy joins → `change_diners` with `people` (guest, allergens) → the card → removed, a gap → refill → reply. | 101 | main_v2 | keep (the `people` shape is easy to misread) | Changes | (Task 7) |
| R70 | After any change, button or rule result, fill what is missing and remove what is extra with `change_plan`. | 105 | main_v2; one section main_v5 | keep (the anchor of N1) | Changes | (Task 7) |
| R71 | `count_gaps` already counts the removed dishes; `meat_dishes` and `vegetable_dishes` are part of `dishes` (`{"dishes": 1, "meat_dishes": 1}` is one meat dish). | 105 | main_v2; main_v5 | keep (easy to misread) | Changes | (Task 7) |
| R72 | Pick from `candidates` (a dish listed under two categories is added once), search for a specific wish, or ask when the choice is the user's. | 105 | main_v5 | principle: rewritten as N1 (the loose "or ask" is a conflict, C1) | Changes | (Task 7) |
| R73 | An empty candidate list: `left_out` says why; tell the user and offer what could help; `no_other_dish` means shopping or time would not help. | 105 | main_v5 | principle: rewritten as N2 | Changes | (Task 7) |
| R74 | Lower counts remove nothing: remove extra dishes from `surplus_dishes`, or ask which. | 105 | main_v3; main_v5 | principle: rewritten as N1 (C1) | Changes | (Task 7) |
| R75 | A button turn (or "plan again") already ran in code: reply from its `apply_button` result, refill as after a change, never call `apply_button`. | 109 | main_v2 | keep "reply from the result and refill"; "never call it": description | Changes | (Task 7) |
| R76 | After a condition button the agent offered for a blocked change, make that change (repeat the `change_plan` call, or search again). | 110 | main_v5 (user 2027-01-01) | keep | Changes | (Task 7) |
| R77 | With a fridge-only refusal of a seafood dish, 允许购物 is followed by `change_plan`, replacing a dish or adding one into a gap. | 110 | main_v5 (`button_shopping_after_seafood_wish`, round 10-12) | principle: R76 | Changes | (Task 7) |
| R78 | `make_plan` returns `needs_answers`: ask for the listed `fields` (and the `problem`). | 114 | main_v1 | drop: `make_plan` description ("ask in your reply") | - | - |
| R79 | Ask one question at a time, short and concrete. | 115 | main_v1 | keep | Replies | (Task 7) |
| R80 | Write in the reply locale of the context block. | 119 | main_v1 | keep | Replies | (Task 7) |
| R81 | Text written beside a tool call is not shown; put everything in the final reply. | 120 | main_v1 | keep | Replies | (Task 7) |
| R82 | Keep it short: say what was done, what was assumed (`defaults_used`) and what was not done; name the real cause of anything not done (a rule, a shortfall, a missing ingredient or cookware, the time limit). | 121-122 | main_v1 | keep (the home of R25, R33, R62, R63, R66) | Replies | (Task 7) |
| R83 | Never say the library has no such dish when search returned it blocked: say which rule blocks it, and offer to ask for confirmation. | 123 | main_v1 | keep | Replies | (Task 7) |
| R84 | A dish the user named that search does not find: put no other dish in its place unasked, say the library lacks it, offer `import_recipes` (only on a plan with dishes; for a new meal after `make_plan`). | 124 | main_v5 (user 2027-01-01; round 11) | keep the decision; "needs a plan with dishes": `offer_action` result `no_plan` | Replies | (Task 7) |
| R85 | Example: "帮我做个晚饭，两个人" → `make_plan` with headcount 2. | 128 | main_v1 | drop: R17-R18 | - | - |
| R86 | Example: "Is the pork stew spicy?" → a search, then answer; no plan tool. | 129 | main_v1 | drop: R16 | - | - |
| R87 | Example: a blocked crab dish → say the allergy blocks it, ask to confirm. | 130 | main_v1 | drop: R83 | - | - |
| R88 | Example: "换成鱼香茄子" not found → `offer_action` `import_recipes` → reply. | 131 | main_v5 | keep (the import button example) | Replies | (Task 7) |
| R89 | Example: `needs_answers` with fields ["mode"] → the question. | 132 | main_v1 | drop: R78 | - | - |
| R90 | Example: "就这个，保存吧" → `save_plan`. | 133 | main_v1 | drop: R13 | - | - |
| R91 | A dish that breaks a diner's rule, or has unknown allergens, enters only after the user confirms; the agent can ask, never grant; the user's earlier words do not count. | 137 | main_v1 | keep | Guarantees | (Task 7) |
| R92 | Every dish on a plan is a library recipe, by id. | 138 | main_v1 | keep | Guarantees | (Task 7) |
| R93 | Code checks the plan at the end of every turn; a plan that breaks these is put back. | 139 | main_v1 | keep | Guarantees | (Task 7) |

## Table 2: rules new in `main_v6`

| id | rule | v5 line | source | fate | v6 section | key phrase |
|---|---|---|---|---|---|---|
| N1 | Act when the meaning is clear: when a result gives candidates or surplus dishes and the user's words leave one reading, pick and say what was picked; ask only when the choice is the user's (the words fit several readings, or the candidates differ in a way the user has to choose). Do every part of a message that can be done, even when another part cannot. | - | round 12 must failures: `fridge_only_and_three_dishes`, `partial_named_missing_and_soup` (every run); `fewer_on_hand_grown_plan`, `no_porridge`, `remove_what_does_not_suit_after_a_kept_egg_dish` (single runs); carryover "The agent asks where the tools already give what to do" | keep | Changes | (Task 7) |
| N2 | No candidates means stop and explain: an empty list with its `left_out` reasons is the answer; say that nothing fits and why, offer the button the reason supports (`not_in_stock` → `switch_to_shopping`, `over_time_limit` → `drop_time_limit`, `no_other_dish` → `import_recipes`), and do not search again for the same gap. | - | round 12 `add_one_everything_else_has_egg` (every run, searched to the call limit); `no_other_dish` → import: Task 4 review (the `H4` link is gone) | keep | Changes | (Task 7) |
| N3 | A lasting judgement or taste never changes the card by itself: a rating, a note or a preference (`save_preference`) that conflicts with a card dish is saved, the conflict named and a swap offered; the plan changes only when the user asks. Rules and allergies are not covered: `save_rule` and `offer_allergy` keep removing what they break. | - | memory round 7 false gates (`pref_add_spicy_conflict_zh`, `pref_same_restated_conflict_zh`, `pref_conflict_en`); widens R53; design Scope 3 | keep | Memory | (Task 7) |
| N4 | A quote is the user's naming of a dish: `quote` is for a dish the user's words in this message name (by title, a near name or a short name), never for a dish the agent chose to meet a wish; a dish the agent chose itself goes in a separate call without `quote`. | - | carryover "One `quote` lets every stock or time refusal of the call through" (browser check, 2027-01-01); round 12 `fridge_only_spicy_unmet` run 2, `rice_instead_of_noodles_english` run 1; user 2027-01-01 (no code matching) | keep | Changes | (Task 7) |
| N5 | The reply states only what a tool result gave: never a change, a write, a saved line or a button that no tool made or offered, and never a fact about the library or the user's taste that no result showed. | - | round 12 `partial_named_missing_and_soup` run 1 (said a soup was added); `fridge_only_spicy_unmet` run 1 (a button not offered), run 3 ("you allowed shopping"); Task 1 investigation (favourites run `20270101T045728Z`); widens R54 | keep | Replies | (Task 7) |
| N6 | A candidate marked `removed: by_user` is picked only when the user asks for it again; one marked `this_turn` is not put back in the same turn. | - | main_v6 plan Task 2 (user 2027-01-01: code marks, the agent decides); round 12 `no_porridge` | keep | Changes | (Task 7) |

## Conflicts found

- **C1. "Or ask" beside the candidates (R72, R74).** `main_v5` says to pick from candidates "or ask the user when the choice is theirs" and to remove surplus "or ask which", with no test for when the choice is the user's. In round 12 the agent asked in every such case (the must failures under N1). `main_v6`: N1 states when asking is right; R72 and R74 are not stated apart.
- **C2. A named dish not found versus the rest of the message (R84 and N1).** R84 says not to put another dish in a named dish's place unasked; `partial_named_missing_and_soup` also asks for a soup, which the agent left undone. `main_v6`: R84 covers only the named dish; N1 says the other parts of the message are still done.
- **C3. "Ask, then `change_counts`" (R34) versus N1.** Not a conflict in meaning: a refusal for the target or a stated split is the user's count, so asking is the user's choice. `main_v6` keeps the rule in the `change_plan` description and N1's "the choice is the user's" covers it.
- **C4. A low rating offers a swap (R53) versus "今晚不要辣" swaps dishes (R58).** Not a conflict: a lasting judgement (N3) versus this meal's wish (R38). `main_v6` keeps both with N3 saying which is which.
- **C5. Quote for a locked dish (R23) and for a condition (R26).** One `quote` serves both, and one quote covers the whole call (N4). `main_v6` states one principle (the user's words unlock) and N4's separate call.

## How to change the main prompt

1. Read this file first, then the failing turn.
2. Say which kind of miss it is:
   - **missing rule**: no row covers the case;
   - **conflict**: two rows pull against each other (add it under "Conflicts found" with the resolution);
   - **not followed**: a row covers it and the agent did otherwise.
3. A rule not followed is not fixed by saying it again. Look first at whether a tool result could carry the fact (facts by code), whether an example would show it, or whether another rule pulls against it.
4. Every change to the prompt adds or edits a row here in the same commit: a new rule gets the next `N` id with its source; a changed rule keeps its id and says what changed; a dropped rule stays as a row with fate `drop` and the reason.
5. The prompt version rule (`docs/prompt-versions.md`) still holds: a version any record used is never edited.
