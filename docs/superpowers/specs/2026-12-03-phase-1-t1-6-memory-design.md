# Phase 1 T1.6: memory — ratings, dish notes and taste preferences from the chat

Branch: `feat/phase-1-t1-6-memory`. Design sections it builds on: 5.3 (`ratings`, the LangGraph Store), 7.1 (memory tools), 7.4 (state layers), 7.6 (only the user's own information is kept long term; deleting a friend). Carryover: "T1.6: friend deletion leaves the deleted friend's `diner_id` in saved `constraints`", the friend-deletion part of "From the plan 2b design (spec Section 8 and non-goals)", and the T1.6 part of "Work Phase 0 explicitly handed to Phase 1 tasks" (a deleted recipe's notes). Category rules ("吃素") are not part of this design and stay open.

## 1. Why

The app forgets what the user tells it. Saying "这个菜不好吃", "这个方子咸了，减盐" or "最近不太爱吃甜的" in the chat changes nothing today: the `ratings` table exists and planning ranks by it, but nothing writes to it; there are no dish notes and no taste preferences. The user wants to say such a thing once, in any conversation, and have it remembered, without going to a page to enter it (user, 2026-12-03).

The work also has to be measurable: memory extraction gets its own evaluation, with numbers, the same way extraction and planning are evaluated (section 8 of the design).

## 2. Goals

1. **Ratings from the chat.** "这个菜不好吃" / "这道太好吃了" becomes a 1-5 score on that recipe. Planning already ranks by `ratings`.
2. **Dish notes from the chat.** "这个方子咸了，减盐" becomes a note on that recipe, shown where the user cooks from it.
3. **Taste preferences from the chat.** "最近不太爱吃甜的" becomes one of the user's preferences, kept until the user removes it or a newer statement replaces it.
4. **The user's own rules from the chat** (user chose, 2026-12-03). "我不吃香菜" / "我不爱吃香菜" becomes a rule on the user's own profile (`dietary_rules`, dietary restriction or dislike) at once; "我对花生过敏" is offered as an allergy rule the user confirms (design 7.6 and the T1.6 row: non-allergy rules written directly, allergies confirmed). Code applies rules in planning today, so these take effect in part one.
5. **Works from any conversation** (user: never assume the feedback comes in the conversation that planned the meal).
6. **Visible and undoable.** Every write shows in the conversation, under the user's message, as one line with an undo; the user can see, edit and delete everything that was remembered.
7. **Measured.** Part one: extraction precision and recall against a hand-written labelled set. Part two: the effect of preferences on planning (with and without memory), plus tokens and latency.
8. **Friend deletion cleans saved plans** (design 7.6).

## 3. Non-goals

- Memory about anyone but the user (user, 2026-12-03). A sentence about a friend's taste ("老王觉得太辣") records nothing. Ratings stay the user's own, as design 7.6 says.
- Category rules ("吃素" as a rule); they stay open in the carryover.
- Substitution experience and vector search over memories (the Store is set up so that both can be added later; see 6.2).
- Expiring preferences by time (user chose: no expiry, a reminder instead).
- Compressing long conversations.
- Memory writes in the public demo: when a demo setting exists it turns them off (design 7.6); this design adds no demo setting.

## 4. Anti-goals

- A wrong memory the user cannot see or undo. Every write is shown once, in the reply, with an undo.
- Guessing the dish. When the dish cannot be told with certainty, the user chooses; when nothing matches, nothing is written.
- Recording a planning request as a preference or a rule. "今天来点清淡的" and "今天不想吃肉" are this meal's request; only statements about the user's lasting taste ("最近不太爱吃甜的") are preferences, and only lasting statements about one food ("我不吃香菜") are rules.
- Saving an allergy without the user's confirmation.
- The same rule stored twice because the diner card proposed it in the same turn.
- Changing the prompts that planning already depends on (route, parse, reader, picker, planner) in part one.
- Model calls outside `llm/client.py`, so every call is counted in `llm_calls` and the monthly cap.

## 5. Approaches

Considered (user chose A, 2026-12-03):

- **A. A separate memory-extraction step** (chosen). Every typed user message also goes to one dedicated model call that only finds memory items, compares them with what is already stored, and returns new / update / replace / no-op decisions; code resolves the dish and writes. This is the flow of Mem0 (extract, then compare with existing memories: ADD / UPDATE / DELETE / NOOP) and of LangMem's background memory manager. It leaves the tuned planning prompts untouched, and the extraction prompt is versioned and evaluated on its own. Cost: one more model call per message, on a cheap model, run alongside the turn.
- **B. A memory field in the existing parse and reader outputs.** No extra call, but both prompts would need new versions and every regression set run again, and a weak extraction could not be tuned apart from planning. Rejected.
- **C. Memory tools the model calls** (design 7.1's `save_note` / `save_rating`, the ChatGPT and MemGPT/Letta style). The chat graph is not a free tool-calling agent; it calls each model from code. Rejected.

Libraries: Mem0 (`mem0ai`) and LangMem were considered and not used (user agreed, 2026-12-03). They call models themselves, outside `llm/client.py` (no `llm_calls` row, no monthly cap, no fallback); their prompts are built in and cannot follow the prompt-version rule or be evaluated per version; Mem0 stores free-text facts, while these memories point at recipes in the database. The flow is implemented in this project after Mem0's; the store is LangGraph's `PostgresStore`, which ships with the installed `langgraph-checkpoint-postgres` (no new package).

## 6. Design

### 6.1 Two parts

- **Part one: memory and its extraction evaluation.** Sections 6.2-6.9 and 7.1. Planning keeps reading `ratings` and the user's rules as today, so ratings and rules from the chat change planning at once; preferences and notes are stored and shown but not yet given to a planning model.
- **Part two: memory in planning.** Section 6.10 and 7.2: preferences go to the planning models (new prompt versions), and planning is evaluated with and without memory.

Decision (controller's call, for the user to check): preferences reach the planning models only in part two. Giving them to the planner and the picker means new versions of `planner` and `pick` and the regression runs that every prompt version needs; part two's comparison needs exactly those runs, so they are done once, there. Ratings already change planning in part one (code ranking).

### 6.2 What is stored, and where

| Memory | Where | Shape |
|---|---|---|
| Rating | `ratings` (existing table) | `recipe_id`, `score` 1-5; one row per recipe; a new rating replaces the old one |
| Dish note | LangGraph `PostgresStore`, namespace `("recipe_notes", "<recipe_id>")` | key: a new id; value: `text`, `created_at`, `source` (`chat` / `page`), `write_id` |
| Taste preference | `PostgresStore`, namespace `("preferences",)` | key: a new id; value: `text` (the preference in the user's words, short), `created_at`, `confirmed_at` (last time it was stated again or kept), `status` (`active` / `replaced`), `replaced_by`, `write_id` |
| The user's own rule | `dietary_rules` (existing), on the user's `is_self` diner | as the people page writes it today: an ingredient (`ingredient_id`, matched through the dictionary as the card does) or `text`; `rule_type` dietary restriction ("不吃") or dislike ("不爱吃"); an allergy only after the user confirms it. Diet words stay refused with the existing hint (category rules are not built) |
| Write record | new table `memory_writes` | one row per message that produced a decision: `thread_id`, the message text, the locale, the prompt version, the model, the extraction output (JSON), the decisions applied (JSON: each with its target and the previous value, for undo), `pending` (a dish choice the user has not made yet), `undone_at`. It is the source for undo, for debugging and for adding real sentences to the evaluation set |

The Store is created without an embedding index for now (`index` not set): notes are read by recipe, preferences are read in full. Adding an index later lets semantic search over notes and substitution experience be added without moving data. The Store's tables are created by `PostgresStore.setup()` at startup, like the checkpointer's; the test setup must create them before the session transaction starts (see the fresh-database lesson: LangGraph's setup can run `CREATE INDEX CONCURRENTLY`).

Deleting a recipe deletes its notes namespace (closes the carryover item); its rating already cascades.

### 6.3 The extraction step

**When it runs:** on every message the user typed. Not on button messages (`ACTION_MESSAGES`), "plan again", or the diner card's confirm. It runs alongside the turn's own route or reader call, so the turn waits for the slower of the two, not both.

**What the model sees:**
- the message, with saved friends' nicknames replaced by labels as for every model call;
- the user's active preferences (id and text);
- the recent dishes: the dishes of the user's last few saved plans (recipe id, title, the plan's date), newest first, and the dishes of this conversation's newest card if any;
- the locale.

It sees no recipes beyond these titles and no friends' rules.

**What it returns** (structured output, a new versioned prompt `memory_v1` with its own schema version):
- a list of items, each one of:
  - `rating`: the dish reference (the words the user used, and a recipe id when it is one of the recent dishes), a score 1-5 (guidance in the prompt: very bad 1, bad 2, so-so 3, good 4, very good 5);
  - `note`: the dish reference, the note text (short, in the user's language, as an instruction for next time: "咸了，减盐");
  - `preference`: the preference text, and an action against the active list: `add`, `same_as <id>` (restated), or `replaces <id>` (contradicts it: "最近爱吃辣了" replaces "不爱吃辣");
  - `rule`: a lasting statement about one food the user does not eat: the food as said, and the kind (`allergy`, `restriction` for "不吃", `dislike` for "不爱吃 / 不喜欢");
- an empty list when the message holds no memory (most planning requests).

A sentence about anyone but the user returns nothing. A request for this meal ("今天来点清淡的", "不要辣的", "今天不想吃肉") is neither a preference nor a rule. The line between a preference and a rule: a rule names one food or ingredient ("香菜", "花生"); a preference is a taste or a tendency that names none ("甜的", "清淡", "辣") — "辣" and "甜" are tastes, not ingredients.

The model also sees the user's current rules (as it sees the preferences), so a restated rule is a no-op.

**Code, after the model:**
- Resolves each dish reference (6.4).
- Applies the decisions: a rating upserts `ratings`; a note is added unless the recipe already has a note with the same text (compared after trimming and case folding); a preference `add` adds an active entry; `same_as` updates that entry's `confirmed_at`; `replaces` marks the old entry `replaced` (with `replaced_by`) and adds the new one. An id the model names that is not active is treated as `add`.
- A `rule` is matched to a dictionary ingredient the way the diner card matches typed rules (an unmatched food is stored as text, as the people page allows); a non-allergy rule is added to the user's profile unless an equal rule exists; an allergy rule is not written but offered (6.5). A diet word is not written; the memory line shows the existing diet-word hint.
- **The same turn's diner card:** when the parse also proposed the user's rule on the card (`self_rules`, design 7.6), the card shows it as already on the profile once the extraction saved it, and confirming the card adds nothing twice (code compares with the profile before writing, as it does today). The order of the two is not assumed: whichever writes second finds the rule there.
- Writes one `memory_writes` row with what was done and the previous values.

A failure of the extraction call (error, cap reached, invalid output after the client's retry) writes nothing and does not affect the turn; it is logged like other calls.

**Added 2026-12-03 (user): memory-only messages do not re-plan.** In the browser check, "第一个菜很咸" and "最近不太爱吃辣的" after a plan were read by the follow-up reader as a change and re-planned. The route and follow-up prompts stay unchanged; instead the extraction (memory_v2) also says `only_memory`: the message only states things to remember and asks nothing of this meal or a new one. When it is true, something was written, and every item is a rating, note or preference (a rule still changes this meal, so rules keep today's path), the turn takes the `other` path: no planning. When the extraction fails or is late, the route's or reader's decision stands. On that path, if the conversation has a plan and the memory touches it (a note on a dish of the plan, a rating of 2 or lower on one (user 2026-12-03: praise does not ask to swap the dish), or a preference, new, replacing or restated (user 2026-12-03: a restated preference is checked too), that a small model call finds some dishes conflict with), the reply asks whether to adjust the plan; a "yes" goes through the reader as a normal follow-up. The question names only dishes that have at least one replacement candidate under the meal's current conditions, checked by code without a model call; when none has one, the reply is only "好的，记下了。" (user 2026-12-03). A preference question leaves out dishes the user added or kept by hand; a note or a low rating still asks about such a dish, because the user is judging it directly (user 2026-12-03). When every memory item of such a turn named a dish the library does not have (nothing written, nothing waiting for a choice), the reply says so instead of "好的，记下了。": "这道菜不在菜谱库里，所以没有记下。" (user 2026-12-03). The `other` path shows a progress line while it waits. The memory evaluation measures the gate, with false gates (a meal request judged memory-only) counted on their own.

**Changed 2026-12-04 (branch feat/phase-1-t1-6-memory-fixes, commit 1cf6464): a note no longer asks to swap.** A note on a dish of the plan does not make the reply ask whether to adjust the plan (a good note asked "要把“X”换掉吗？" today). A rating of 2 or lower (`SWAP_MAX_SCORE`) and a preference conflict still ask, as written above. This is temporary: the next memory prompt version is to mark a note as a complaint or not (carryover), and complaints may ask again then.

**Changed 2026-12-05 (memory_v3 plan, branch feat/phase-1-t1-6-memory-v3, commits 0e2c6a1, 6825da7 and 9bee237): notes carry a complaint marker and an action; the context has today's date.** The prompt is now `memory_v3`. Each note item carries `complaint` (true when the note says something was wrong with the dish, false for neutral or positive advice; stored with the note, and a note with no marker, such as one saved before this change or from the recipe page, is not marked) and `action` (`add`, `same`, `replaces`) with a `target`. Under each listed dish (the card's dishes and the recent dishes) the context lists that dish's 5 newest notes (`NOTES_PER_DISH`), each with a label `n1`, `n2`, ... that code assigns for the call and maps back to the Store keys. `same` writes nothing: the line says the note was already there (the known-note line). `replaces` changes the target note's text and marker in place (key, creation time and source stay); undo restores the old text and the old marker, or its absence, and is refused with `memory_changed` when the note changed since. A target that is not a label of that dish's listed notes, and a later item aimed at a label an earlier item of the same message already acted on, become an `add`; the equal-text rule stays, so an `add` equal to an existing note is `known`. A dish that is not listed has no notes in the context, so its notes are always `add`. The context also starts with today's date and weekday ("Today: 2026-12-05 (Saturday)"), and the prompt says how relative days ("昨天的排骨") pick among recent dishes by their saved date. Today's date and a plan's `saved_on` are read in the app's time zone: the setting `app_time_zone` (environment `APP_TIME_ZONE`, an IANA name), default the local zone of the machine the backend runs on.

**Changed 2026-12-05 (memory_v3 plan, branch feat/phase-1-t1-6-memory-v3, commit 6825da7): a complaint note asks to swap again.** This replaces the 2026-12-04 rule that a note never asks. A note that is a complaint (`complaint` true), written in this turn (added, or replacing another note; a `same` note wrote nothing and a note with no marker is no complaint), on a dish of the conversation's card asks whether to adjust the plan under the same conditions as a rating of 2 or lower: the turn only states memory, and the dish has a replacement under the meal's current conditions (`asks_swap` and `with_replacements` in `memory/conflict.py`). A note that is not a complaint asks nothing. A complaint on a listed dish that is not on the card asks nothing; its marker is still stored. A stored complaint never asks again in a later turn.

### 6.4 Which dish

The model names the dish in the user's words, and a recipe id only when the dish is in the recent list it was given. Code decides:

1. A recipe id from the recent list: that recipe.
2. A name: the library recipe whose title matches it (exact, then contained, after case folding); exactly one match → that recipe.
3. No name ("这个菜", "昨天那顿"): the recent dishes. Exactly one candidate (for example a one-dish plan, or the conversation's card has one dish) → that recipe; several → the user chooses.
4. Several matches or several candidates: the reply shows the memory line with the candidates as choices (6.5); the decision waits in `memory_writes.pending`. Choosing one applies it without a model call. A new message does not cancel it; it simply stays unapplied if never chosen.
5. Nothing matches: nothing is written; the reply says which dish was not found ("没找到“酸菜鱼”这道菜，没有记下。").

How many saved plans count as recent is left to the builder (suggestion: the last 3, within 14 days).

**Changed 2026-12-04 (branch feat/phase-1-t1-6-memory-fixes, commit 2b4216a), step 2:** only an exact title (case folded), and only when exactly one recipe has it, is a single match that is written at once. A title that merely contains the name is never written at once: the containing titles, even one, are ranked and at most 5 (`MATCH_TOP_K`) go to the matching model (sure → written, with the "你说的是…" hint; unsure or a failed call → the user chooses). A Latin-script name matches by whole word, with a trailing "s" or "es" plural allowed ("egg" matches "Eggs" and "Egg Fried Rice", not "Eggplant"); a name with any Chinese character matches by containment.

**Changed 2026-12-04 (branch feat/phase-1-t1-6-memory-fixes, commits 2b4216a and a36c836), step 4:** the chooser shows every candidate, none is cut. When the conversation has a card, only its dishes are offered, as before (the candidates carry `on_card`); otherwise the recent saved plans' dishes are grouped under their plan's date (`saved_on`), and a dish in two plans is listed once, under the newest.

**Changed 2026-12-05 (memory_v3 plan, branch feat/phase-1-t1-6-memory-v3, commits 0e2c6a1 and 6825da7): listed dishes go to the matcher first.** The prompt says a listed dish always gets its `recipe_id`, also when the user names it by an ingredient or a short name. When a name still comes without an id, the listed dishes that fit it, scored as retrieval scores titles (dictionary aliases, character overlap; a lower threshold than for library titles, `LISTED_MIN_SCORE`; or a title that contains the name) are sent to the matching model ahead of the library titles (`listed_hits`, `memory/apply.py`). An exact library title is still the only match written at once; no new model call. When two listed dishes fit, the prompt tells the model to leave `recipe_id` empty, and both go to the matcher.

**Added 2026-12-03 (user):**
- The extraction also sees the last 3 exchanges of the conversation, for understanding only; when the latest message names no dish but the earlier messages make it clear, the model gives that dish's name.
- Fuzzy matching with a matching model, after steps 1-3 find no single recipe. Extraction and matching stay separate steps: the extraction prompt never changes for matching.
  1. Code retrieval: library titles scored by character overlap after replacing ingredient aliases from the dictionary with the ingredient's name (so "番茄炒蛋" finds "西红柿炒鸡蛋"); the top 5 above a threshold. No embeddings in part one.
  2. A matching model (its own task and versioned prompt) gets the name the user said and the candidates, and answers one recipe it is sure of, unsure, or none of them.
  3. Code checks the answer is one of the candidates. Sure → written, and the memory line shows what the user said next to the recipe's title, with undo. Unsure → the user chooses (step 4). None → not found (step 5). No candidates → not found without a model call. A failed matching call → the user chooses.
  The matching accuracy is measured on its own in the extraction evaluation.

### 6.5 What the user sees in the chat

- **Memory note in the conversation** (controller's call): the result of the extraction is its own item in the conversation, shown right under the user's message it came from, one line per write: "已记下：红烧肉 2 分", "已记下笔记：红烧肉——咸了，减盐", "已记下偏好：最近不太爱吃甜的", "已记下偏好：最近爱吃辣（替换了“不爱吃辣”）", "已记下忌口：香菜", each with "撤销". English copies to match. It is stored apart from the messages the models read (keyed by the user message's id, the way cards are kept in `reply_plans`), so no planning model sees it and part one does not change their inputs. It shows again after a reload.
- **Allergy offer:** "要把“花生”记为你的过敏吗？" with "记为过敏" and "不用"; confirming writes the allergy rule. Until confirmed nothing is stored. An allergy rule names a listed allergen or a dictionary ingredient, tried in that order (user, 2026-12-03). A food in neither cannot be an allergy: the offer explains this and proposes a text restriction rule instead, which only catches dishes that name the food, and suggests adding the food on the dictionary page and saying it again.
- **Turns that end in a card or a question** (controller's call): the memory note shows at once under the user's message, whatever the turn does next. Text typed as the answer to a pending question (the resume path) is not extracted: it answers that question.
- **Undo** reverses that write exactly: the rating goes back to its previous score (or none), the note is removed, a preference addition is removed and a replaced preference becomes active again, an added rule is removed. Undo stays available on that line (no time limit); an undo after a later write to the same memory is refused with a short message (the memory changed since).
- **Choosing the dish:** "记给哪道菜？" with one small button per candidate and "都不是". Choosing writes and turns the line into the normal memory line.
- **A message that is only feedback:** today such a message ends as "other" (route or reader) and gets the fixed reply ("I can only help plan meals…"). When the extraction wrote or proposed something, the assistant reply is a new fixed short text instead ("好的，记下了。" / "Got it."), and the memory note carries the details; when it found nothing, the old fixed reply stays. A message with both feedback and a request ("昨天的鱼太咸了，今天来点清淡的") gets the memory note and the plan.

Whether the route and the reader send a feedback-only message to "other" today is checked in part one's evaluation (7.1). If they do not, the route or reader change becomes a decision for the user then, not part of this design.

**Changed 2026-12-04 (branch feat/phase-1-t1-6-memory-fixes), the reply to a feedback-only message (commit 1cf6464):** `memory_turn_reply` in `memory/turns.py` chooses it from the line states, with no model call. A line waits for a dish choice → "记给哪道菜？请在下面选。" / "Which dish is it for? Choose below."; a line waits for an allergy confirmation → "要记为过敏吗？请在下面确认。" / "Save it as an allergy? Confirm below."; both wait → "记给哪道菜、要不要记为过敏，请在下面选。" / "Pick the dish and confirm the allergy below."; every line already stored (`known`, or a preference `same`, a lone diet-word hint allowed) → "好的，之前已经记过了。" / "Got it, I already had that."; all `not_found`, or at least one `not_found` with the other lines only stored before (`known`, `same`, `hint`; nothing written, nothing waits) → the not-found reply (not_found takes precedence over the known reply, so [known, not_found] gets it); anything else that wrote something → "好的，记下了。" / "Got it.".

**Changed 2026-12-04 (commit edd0594), the diner card:** when the same turn's memory line holds a rule of the user's own (offered, confirmed, applied or known, not declined), the card marks that proposed rule `memory_line`, keeps its meal tick (checked by default), hides its "存到档案" box and sends save false; lasting storage is decided only on the memory line, so an allergy is asked once. With no finished memory turn the card is as before.

**Changed 2026-12-04 (commit a36c836), a note already saved:** the memory line shows "这条笔记之前记过了：{title}——{text}" instead of looking newly saved.

**Changed 2026-12-05 (memory_v3 plan, branch feat/phase-1-t1-6-memory-v3, commit 6825da7), an updated note:** the memory line shows "已更新笔记：{title}——{text}" (en: "Note updated: {title} — {text}") for a `replaces` note, with undo. A `same` note keeps the known-note line.

### 6.6 The people page: "我的口味偏好"

The user's own rules stay where they are today (the rules list under the user's row); rules written from the chat appear there like any other. Under the user's own row, a new list: the active preferences, each with its text, how long ago it was stated ("记了 12 天"), and edit and delete. A preference older than 30 days since `confirmed_at` shows a muted "已记了 N 天，还适用吗？" with "仍然适用" (sets `confirmed_at` to now) and "删除". No reminder anywhere else (the user is not interrupted while planning). Replaced preferences are listed under a folded "已替换的" with what replaced them. A preference can also be added by hand there. Friends' rows get nothing new.

### 6.7 The recipe page: rating and notes

The recipe detail page shows the rating (1-5 stars, set or cleared by clicking) and the notes (newest first, each with its date, edit and delete, and a box to add one). Writes from the page are the same memories and are not recorded in `memory_writes` (they are not extractions). Notes from the chat and from the page are one list; the page does not show where a note came from (user, 2026-12-03: it makes no difference to the user).

### 6.8 The plan card

A dish with notes shows a small note marker; opening it shows the notes. A dish's rating is not shown on the card (it already orders the search). Exact placement is left to the builder within the T1.9b component rules.

### 6.9 Deleting a friend (design 7.6)

In the delete's transaction, code removes the friend's `diner_id` and their rule details from every `meal_plans.constraints` and `meal_plans.edits` (the edit log keeps only that a dish was added or a rule was overridden). Saved plans keep their dishes, lists and total headcount. The plans view names no diners today (date and headcount only), so nothing is shown in the person's place and no new diners line is added (controller's call; design 7.6's "deleted diner" wording is updated to match). The open-conversation case (the card is shown again) is already built.

### 6.10 Part two: preferences in planning

- The active preferences are given, as text, to the models that choose dishes: the planner on a first plan and the picker on a revision (new prompt versions `planner_v6` and `pick_v7`, each with the regression runs the project requires). They are soft: the prompt says to prefer dishes that fit them and never to break a hard rule for them. Notes are not given to planning models.
- Code does not filter by preferences (a preference is free text; "甜" is not an ingredient).
- The plan card does not explain which dishes were left out because of a preference.

## 7. Evaluation

### 7.1 Part one: extraction

- **Sets:** a development set (the builder may write it, from fictional dishes) and a held-out set written by the user (sentences with their context and the expected result). Subagents never read the held-out set; nobody tunes on it. Each case holds: the message, the active preferences, the recent dishes, and the expected items (type, dish, score range for ratings — for example 1-2 for "不好吃" — note text meaning, preference action and target). It includes messages with no memory (planning requests, thanks, questions), mixed messages, ambiguous dishes, unknown dishes, restatements and contradictions, Chinese and English.
- **Metrics:** item precision and recall per type; dish resolution accuracy (after code); preference action accuracy (add / same / replace and the right target); the false-memory rate on messages with no memory; cost and latency per message from `llm_calls`. Note text is judged by meaning (an LLM judge, for reference) and by a human spot check.
- The cases also cover rules: "不吃" vs "不爱吃" vs allergy, a taste word ("辣", "甜") that must be a preference and not a rule, a food for this meal only that must be nothing, and a diet word.
- **Also checked:** how the current route and reader classify the set's feedback-only messages (counts only; no prompt change).
- **Gate:** results are recorded in `docs/planning-evaluation-history.md`'s style in a new memory section (or a new doc next to it). Thresholds are set with the user after the first baseline run; each prompt version is a new file and is never edited once a record used it.

### 7.2 Part two: memory in planning

- The same planning requests run with and without the preferences, several times each (the project's 3-run averages), on the existing planning sets plus cases written for preferences.
- **Metrics:** preference adherence (LLM judge, for reference) with and without memory; hard-constraint pass rate (must not drop); extra tokens and latency.
- A cost estimate is given to the user before the paid runs.

## 8. Constraints

- All model calls go through `llm/client.py`; the extraction model is a cheap one from the catalog (the builder picks and states it).
- The prompt-version rule: `memory_v1` and later are new files; a version any record used is never edited.
- No new packages.
- Only the user's own memory; friends' nicknames are labelled before the model call, as everywhere.
- Every new string has zh and en copies; UI follows the T1.9b rules (one primary per area, `btn-remove` for remove-at-once, inline lines for row-level messages, `InlineConfirm` for deletes).
- Tests use only the test database; real-app checks use the check database.
- The real database gets a migration for `memory_writes` (backed up first, with the user's approval), and the Store's tables at startup.

## 9. Left to the builder

- How many saved plans count as recent (suggestion 6.4).
- The exact JSON shapes of the extraction output and of `memory_writes`, and the endpoint names (undo, choose a dish, notes and rating from the page, preferences on the people page).
- Which cheap model runs the extraction.
- The layout of the memory line, the dish chooser and the plan card's note marker, within the T1.9b components.
- The size of the development set (suggestion: 40-60 cases).

## 10. Docs

- `docs/design.md`: 5.3 (the Store's namespaces, `memory_writes`), 7.1 (the extraction step replaces the memory tools), 7.4, 7.6 (friend deletion as built), the T1.6 row.
- `docs/phase-1-carryover.md`: the closed items with status lines; leftovers in "Deferred from Phase 1 T1.6 (memory)".
