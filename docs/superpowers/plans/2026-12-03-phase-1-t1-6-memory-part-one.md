# T1.6 Memory, Part One Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remember ratings, dish notes, taste preferences and the user's own rules from anything the user types in the chat, show every write with an undo, let the user see and edit them on the recipe and people pages, clean saved plans when a friend is deleted, and measure the extraction against a hand-written labelled set.

**Architecture:** A separate extraction step (spec approach A, Mem0's flow implemented here): when a message is posted, the chat API starts one structured model call (`memory_v1`) in a worker thread alongside the graph run; code resolves the dish, applies add / same / replace decisions, and records them in `memory_writes`. Ratings and rules live in the existing tables; notes and preferences in LangGraph's `PostgresStore`. The memory result reaches the client as its own conversation item keyed by the user message's position, never as text a planning model reads.

**Tech Stack:** FastAPI, SQLAlchemy 2, Alembic, LangGraph 1.2 (`PostgresStore`, `InMemoryStore` in tests), Pydantic 2, Next.js / React / next-intl, vitest.

**Spec:** `docs/superpowers/specs/2026-12-03-phase-1-t1-6-memory-design.md` (part one: sections 6.1-6.9 and 7.1). Part two (6.10, 7.2) gets its own plan after part one's baseline.

## Global Constraints

- Only the user's own memory. Nothing about friends is stored (spec 3).
- All model calls go through `llm/client.py` `LLMClient.invoke_structured`; new tasks `memory` (chat) and `memory_eval` (evaluation) in `backend/config/models.yaml`, both `essential: false`, `requires: [strict_json]`, primary a cheap catalog model (the implementer names it in the report).
- The extraction prompt is a versioned file `backend/minemydinner/memory/prompts/memory_v1.md`; a version any record used is never edited (the prompt-version rule). `MEMORY_PROMPT_VERSION = "memory_v1"`; `MEMORY_SCHEMA_VERSION = schema_version(MemoryExtraction)`.
- No changes to the route, parse, reader, picker or planner prompts, and no memory text in any message a planning model reads.
- No new packages. `PostgresStore` comes from the installed `langgraph-checkpoint-postgres`.
- Every new UI string has zh and en copies (Chinese quotes “”); UI follows the T1.9b rules: tokens only, `Notice` for messages, one primary per area, `btn-remove` for remove-at-once, inline lines for row-level messages, `InlineConfirm` for deletes.
- Store namespaces: notes `("recipe_notes", str(recipe_id))`, preferences `("preferences",)`. Python names for taste preferences use `taste_preference(s)`; `AppPreference` / `api/preferences.py` are the request-style setting and are not touched.
- Tests use only the test database; the Store's `setup()` runs before any test transaction (its `CREATE INDEX CONCURRENTLY` waits on open transactions). Store writes in unit and API tests use `InMemoryStore`.
- Frontend tests, lint and build run through the PowerShell tool from `frontend/`; vitest fails under Git Bash. Backend pytest with the interpreter from `.vscode/settings.json`, from `backend/`.
- Git: the user runs every repository-changing git command; implementers never `git add` / `git commit`. Commit messages are one short line.
- Subagents never open `docs/private/`, never grep or glob `backend/eval_data`, and never open a file whose name contains `heldout`.

## Review Focus

1. The extraction call fails, times out or hits the monthly cap: the turn behaves exactly as today (same reply, same events), no memory item, no error event. (Task 3)
2. A message with no memory (a plain planning request, "谢谢"): nothing is written, no `memory_writes` row, the "other" reply is the old fixed text. (Task 3)
3. Undo pressed twice, or after the same memory was changed on a page: the second is refused with `memory_changed` and nothing changes. (Task 4)
4. A named dish that matches two library titles, or "这个菜" with several recent dishes: nothing is written until the user chooses; choosing a recipe deleted in the meantime answers `not_found` and writes nothing. (Tasks 2, 4)
5. After a reload, every memory item is back under the right user message, including a turn that ended in the diner card or a question. (Task 3)

---

### Task 1: Storage — `memory_writes`, the Store, and the memory store helpers

**Files:**
- Create: `backend/migrations/versions/0012_memory_writes.py`, `backend/minemydinner/models/memory.py`, `backend/minemydinner/memory/__init__.py`, `backend/minemydinner/memory/store.py`
- Modify: `backend/minemydinner/models/__init__.py`, `backend/minemydinner/agent/checkpoint.py`, `backend/minemydinner/main.py`, `backend/minemydinner/api/deps.py`, `backend/minemydinner/evaluation/planning.py` (`KEPT_TABLES`), `backend/tests/conftest.py`
- Test: `backend/tests/test_memory_store.py`, `backend/tests/test_schema.py` (existing schema check must pass)

**Interfaces:**
- Produces:
  - Table `memory_writes` (revision `'0012'`, down `'0011'`): `id` serial PK; `thread_id` Text not null, indexed; `user_index` Integer not null (the 0-based position of the user message among the thread's `HumanMessage`s); `message` Text not null; `locale` Text not null; `prompt_version` Text not null; `model` Text not null; `extraction` JSONB not null; `decisions` JSONB not null (list); `created_at` timestamptz default now(). Model `MemoryWrite` exported from `minemydinner.models`.
  - `open_store(database_url: str) -> Iterator[PostgresStore]` (contextmanager in `agent/checkpoint.py`, same pool kwargs as `open_checkpointer`, calls `setup()`); `main.lifespan` sets `app.state.store`; `get_store(request) -> BaseStore` and `StoreDep` in `api/deps.py`.
  - `memory/store.py` (all take `store: BaseStore`):
    - `list_notes(store, recipe_id: int) -> list[Note]` newest first; `add_note(store, recipe_id: int, text: str, source: Literal["chat","page"], write_id: int | None) -> Note | None` (None when an equal note exists: compared after `strip().casefold()`); `update_note(store, recipe_id, key, text) -> Note | None`; `delete_note(store, recipe_id, key) -> bool`; `delete_recipe_notes(store, recipe_id) -> None`; `note_counts(store, recipe_ids: list[int]) -> dict[int, int]`.
    - `list_taste_preferences(store, include_replaced: bool = False) -> list[TastePreference]`; `add_taste_preference(store, text, write_id) -> TastePreference`; `restate_taste_preference(store, key) -> TastePreference | None` (sets `confirmed_at` now); `replace_taste_preference(store, old_key, text, write_id) -> TastePreference | None` (old → `status "replaced"`, `replaced_by` new key); `update_taste_preference(store, key, text)`; `delete_taste_preference(store, key) -> bool`; `reactivate_taste_preference(store, key) -> bool`.
    - `Note(key: str, recipe_id: int, text: str, created_at: datetime, source: str)`, `TastePreference(key: str, text: str, created_at: datetime, confirmed_at: datetime, status: Literal["active","replaced"], replaced_by: str | None)` as Pydantic models. Search calls pass an explicit `limit` (the Store's default is 10).

- [ ] **Step 1: Write failing tests** in `test_memory_store.py` against `InMemoryStore()`: `test_add_note_skips_equal_text` (adding "咸了，减盐" twice → second returns None, `list_notes` has 1); `test_notes_newest_first`; `test_delete_recipe_notes_removes_all` (12 notes → none left; proves the limit is not 10); `test_note_counts`; `test_replace_preference_marks_old_replaced` (old status "replaced", `replaced_by` == new key, `list_taste_preferences()` returns only the new one, `include_replaced=True` returns both); `test_restate_updates_confirmed_at`; `test_reactivate_restores_replaced`.
- [ ] **Step 2: Run** `pytest tests/test_memory_store.py -v` → FAIL (module missing).
- [ ] **Step 3: Implement** the migration, model, `memory/store.py`, `open_store`, lifespan, `get_store`/`StoreDep`; add `"store"`, `"store_migrations"` to `KEPT_TABLES`; in `conftest.engine` open and set up the store with `open_store(test_url)` right after the checkpointer setup.
- [ ] **Step 4: Run** `pytest tests/test_memory_store.py tests/test_schema.py -v` → PASS; then the full backend suite → all pass.
- [ ] **Step 5: Commit** — `git commit -m "feat: memory_writes table and memory store"`

---

### Task 2: Extraction and decisions (no chat wiring yet)

**Files:**
- Create: `backend/minemydinner/memory/extraction.py`, `backend/minemydinner/memory/apply.py`, `backend/minemydinner/memory/prompts/memory_v1.md`
- Modify: `backend/config/models.yaml` (tasks `memory`, `memory_eval`), `backend/tests/fakes.py` (`write_config` gets both tasks; map them to a provider the fakes register), `backend/pyproject.toml` package-data (`"minemydinner.memory" = ["prompts/*.md"]`)
- Test: `backend/tests/test_memory_extraction.py`, `backend/tests/test_memory_apply.py`

**Interfaces:**
- Consumes: Task 1 store helpers and `MemoryWrite`; `match_ingredient(session, name)` (`extraction/normalize.py`); `not_yet_known`, `_same_target` semantics (`agent/diners.py`); `DIET_WORDS`; `LLMClient.invoke_structured`.
- Produces (`memory/extraction.py`):
  - Schema `MemoryExtraction(items: list[MemoryItem])` (class name must be unique: fakes key structured replies by class name). `MemoryItem` is a discriminated union on `type`: `RatingItem(type="rating", dish: str, recipe_id: int | None, score: int 1-5)`, `NoteItem(type="note", dish: str, recipe_id: int | None, text: str 1-200)`, `PreferenceItem(type="preference", text: str 1-80, action: Literal["add","same","replaces"], target: str | None)` (target = an active preference key), `RuleItem(type="rule", food: str 1-40, kind: Literal["allergy","restriction","dislike"])`.
  - `MemoryContext(locale: str, preferences: list[TastePreference], rules: list[RuleView], recent: list[RecentDish], conversation_dishes: list[RecentDish])`, `RecentDish(recipe_id: int, title: str, saved_on: date | None)`, `RuleView(rule_type, allergen, ingredient_id, text, shown: str)`.
  - `load_memory_context(session, store, values: dict, locale: str) -> MemoryContext`: recent = the dishes of the last `RECENT_PLANS = 3` saved plans within `RECENT_DAYS = 14` days (recipe id not null), newest first; conversation dishes = the newest card in `values["reply_plans"]`.
  - `extract_memory(client, task: str, text: str, context: MemoryContext) -> StructuredResult[MemoryExtraction]`: messages `[SystemMessage(prompt), HumanMessage(context block + "Message: " + text)]`; the context block lists preferences with their keys, rules, recent dishes with ids and dates, conversation dishes, and the locale.
- Produces (`memory/apply.py`):
  - `resolve_dish(dish: str, recipe_id: int | None, context: MemoryContext, library: Callable[[str], list[RecentDish]]) -> DishResolution` where `DishResolution(kind: Literal["one","choose","none"], recipe: RecentDish | None, candidates: list[RecentDish])`. Order (spec 6.4): an id from `recent`/`conversation_dishes` → one; a name → library exact title (casefold) then contained, exactly one → one, several → choose; no usable name (the model gives an empty or deictic dish like "这个菜") → conversation dishes if any, else recent; one → one, several → choose; nothing → none.
  - `library_titles(session) -> Callable[[str], list[RecentDish]]` (exact then `title_contains`).
  - `apply_extraction(session, store, thread_id: str, user_index: int, text: str, locale: str, result: StructuredResult[MemoryExtraction], context: MemoryContext) -> MemoryTurn | None`: returns None and writes no row when there is no decision. Decisions (one per item, in order), each a dict with `kind` and `state`:
    - rating → `{"kind":"rating","state":"applied","recipe_id","title","score","previous": int|None}` (upsert `ratings`);
    - note → `{"kind":"note","state":"applied","recipe_id","title","text","note_key"}`; an equal note → `{"kind":"note","state":"known",...}` (shown, no undo);
    - preference add / same / replaces → `{"kind":"preference","state":"applied","action","text","key","replaced_key","replaced_text","previous_confirmed_at"}` (`previous_confirmed_at` only for `same`); an unknown target is treated as add;
    - rule (restriction / dislike) → matched by `match_ingredient`, else text; written to the `is_self` diner unless an equal-target rule exists (`{"state":"known"}`); `{"kind":"rule","state":"applied","rule_id","rule_type","ingredient_id","text","shown"}`;
    - allergy → nothing written; always an offer, `{"kind":"allergy","state":"offered","food","target",...}`. An `allergy` rule must name a listed allergen or a dictionary ingredient (never free text), so the target is picked in this order:
      1. the food is an `ALLERGENS` value (the allergen's own name in zh/en, casefold) → `"target":"allergen","allergen"`; confirm writes an `allergy` rule on that allergen;
      2. else `match_ingredient(food)` finds a dictionary entry → `"target":"ingredient","ingredient_id","ingredient_name"`; confirm writes an `allergy` rule on that `ingredient_id`;
      3. else → `"target":"text"`; confirm writes a `restriction` rule with `text = food`, and the line says it is only a text rule and suggests adding the food to the dictionary and saying it again;
      an equal-target rule already on the self diner → `{"state":"known"}` instead of an offer;
    - a diet word (exact casefold match in `DIET_WORDS`) → `{"kind":"diet_word","state":"hint","food"}`;
    - dish not resolved → `{"kind": <rating|note>,"state":"choose","candidates":[{recipe_id,title}], ...item fields}` or `{"state":"not_found","dish"}`.
  - `MemoryTurn(write_id: int, user_index: int, decisions: list[dict])` and `client_memory(write: MemoryWrite) -> dict` = `{"type":"memory","write_id","user_index","lines":[...decisions with an "index"]}`.
- The prompt `memory_v1.md` (English text, Chinese examples allowed) states: only the user's own lasting statements; a request for this meal is nothing; a sentence about anyone else is nothing; a rule names one food or ingredient, a preference is a taste or tendency ("辣", "甜", "清淡" are tastes); "不吃" → restriction, "不爱吃 / 不喜欢" → dislike; the score guidance (very bad 1, bad 2, so-so 3, good 4, very good 5); `same` / `replaces` only against the listed keys; give `recipe_id` only for a listed dish; note text short, in the user's language, as advice for next time. Most messages return `{"items": []}`.

- [ ] **Step 1: Write failing tests.** `test_memory_extraction.py`: `test_context_lists_recent_dishes_newest_first` (two saved plans, an old one beyond 14 days excluded); `test_extract_sends_context_and_message` (a `ScriptedChatModel` with `structured={"MemoryExtraction":[{"items":[]}]}`; the human message contains the preference keys and the recent ids). `test_memory_apply.py`: `test_rating_upserts_and_keeps_previous` (score 4 then 2 → row 2, decision `previous` 4); `test_note_equal_text_is_known`; `test_preference_replaces` ; `test_unknown_target_is_add`; `test_rule_written_to_self_and_known_on_repeat`; `test_allergy_is_offered_not_written` ("花生" → no `dietary_rules` row, decision `offered`, target `allergen`, allergen "peanut"); `test_allergy_dictionary_food_targets_ingredient` ("芒果" in the dictionary, not an allergen → target `ingredient` with its `ingredient_id`); `test_allergy_unknown_food_targets_text` ("某种不在词典的果子" → target `text`); `test_allergy_known_when_rule_exists`; `test_diet_word_is_hint`; `test_exact_title_wins` (library "红烧肉", "红烧肉（快手版）"; dish "红烧肉" → one, the first); `test_contained_title_two_matches_choose` (dish "红烧" → choose with both); `test_deictic_dish_uses_conversation_card`; `test_unknown_dish_not_found_writes_nothing_but_row` (a row with one `not_found` decision); `test_no_items_no_row`.
- [ ] **Step 2: Run** `pytest tests/test_memory_extraction.py tests/test_memory_apply.py -v` → FAIL.
- [ ] **Step 3: Implement** the modules, the prompt, the two tasks in `models.yaml` and `write_config`.
- [ ] **Step 4: Run** the two files → PASS; full backend suite → all pass.
- [ ] **Step 5: Commit** — `git commit -m "feat: memory extraction and decisions"`

---

### Task 2b (added 2026-12-03, done): the extraction sees recent turns

`CONTEXT_TURNS = 3` (at most 6 earlier messages, each cut at `EARLIER_MAX_CHARS = 200`, a card reply as "[plan: …]"), shown for understanding only; `memory_v1` says items come only from the latest message, the conversation dishes are in card order, and a dish named only in earlier messages is given by name.

---

### Task 2c (added 2026-12-03): fuzzy dish matching with a matching model

Runs after Task 3 is committed. Spec 6.4 "Added 2026-12-03".

**Files:**
- Create: `backend/minemydinner/memory/matching.py`, `backend/minemydinner/memory/prompts/match_v1.md`, `backend/tests/test_memory_matching.py`
- Modify: `backend/minemydinner/memory/apply.py` (`resolve_dish` and the dish decisions), `backend/minemydinner/memory/turns.py` (pass the matcher), `backend/config/models.yaml` (task `memory_match`, `essential: false`, `requires: [strict_json]`, the same cheap model as `memory`), `backend/tests/fakes.py` (`write_config`), `backend/tests/planningfakes.py` (fakes answer `DishMatch` if ever asked)

**Interfaces:**
- `similar_recipes(session, name: str) -> list[RecentDish]`: every library title scored against `name` after `normalize_dish_name` (casefold, strip spaces and brackets with their content, then replace each dictionary alias of length ≥ 2 — `aliases_zh`, `user_aliases_zh`, `aliases_en`, `user_aliases_en` — with that ingredient's `name_zh` / `name_en`, longest first); score = Dice over the character sets of the two normalized strings; keep scores ≥ `MATCH_MIN_SCORE = 0.5`, best first, at most `MATCH_TOP_K = 5`.
- `DishMatch(recipe_id: int | None, sure: bool)` (unique class name); `MATCH_PROMPT_VERSION = "match_v1"`; `match_dish(client, task: str, said: str, candidates: list[RecentDish]) -> StructuredResult[DishMatch]`. The prompt: the user's name for a dish they cooked and the candidate titles with ids; same dish with another wording or a synonym ("烧" / "炖", "番茄" / "西红柿") → sure; a different dish that shares words ("红烧肉" vs "红烧鱼", "红烧牛肉" vs "土豆烧牛肉") → not it; cannot tell between several → recipe_id null, sure false; none of them → recipe_id null, sure true.
- `Matcher = Callable[[str, list[RecentDish]], DishMatch | None]` (None = the call failed). `resolve_dish(..., matcher: Matcher | None = None)`:
  1. a listed id → one (unchanged);
  2. a name: exact title, exactly one → one, no model call; otherwise candidates = the exact or contained matches if any (ranked by the same score, at most `MATCH_TOP_K`), else `similar_recipes`; no candidates → none, no model call;
  3. with candidates: no matcher → choose; matcher answers sure with an id among the candidates → one, `matched_from = name`; sure with null → none; anything else (unsure, an id not among them, a failed call) → choose with the candidates;
  4. no usable name → the conversation card or the recent dishes (unchanged, no model call).
  `DishResolution` gains `matched_from: str | None`; a rating or note decision resolved this way carries `"said": <name>` and `"match": {"prompt_version", "model"}`.
- `turns.py` builds the matcher from the client with task `memory_match` and catches its errors (→ None).

- [ ] **Step 1: Write failing tests** in `test_memory_matching.py`: `test_alias_normalization` (dictionary 番茄 with alias 西红柿: "西红柿炒鸡蛋" and "番茄炒蛋" normalize to strings scoring ≥ 0.5); `test_similar_recipes_top_k_and_threshold` (6 similar titles → 5, an unrelated title absent); `test_exact_single_skips_matcher` (a matcher that raises if called); `test_sure_match_applies_and_records_said` (library 土豆炖牛肉, said 土豆烧牛肉, matcher sure → rating applied to it, decision `said` "土豆烧牛肉"); `test_unsure_match_asks_user`; `test_rejected_match_not_found`; `test_id_outside_candidates_asks_user`; `test_failed_match_asks_user`; `test_no_candidates_no_model_call`; `test_match_dish_sends_said_and_candidates` (a `ScriptedChatModel` with `structured={"DishMatch": [...]}`).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the memory test files and the full backend suite → pass.
- [ ] **Step 5: Commit** — `git commit -m "feat: fuzzy dish matching with a matching model"`

Later tasks: Task 5's rating and note lines add `（你说的是“{said}”）` / ` (you said “{said}”)` when `said` is present; Task 7 adds matching cases (said, library, expected recipe id or none / choose) and reports matching accuracy on its own, with the task `memory_eval` for the matching call too.

---

### Task 3: Chat wiring — run the extraction with the turn, the reply, the items

**Files:**
- Create: `backend/minemydinner/memory/turns.py`
- Modify: `backend/minemydinner/api/chat.py`, `backend/minemydinner/agent/graph.py` (`other` node, `GraphDeps`), `backend/minemydinner/agent/conversations.py` (deleting a conversation deletes its `memory_writes` rows), `backend/tests/planningfakes.py` (`FakePlanningLLM` answers `MemoryExtraction` with `{"items": []}`), the `structured=` dicts in `tests/test_chat_api.py` and `tests/test_agent_graph.py` fixtures
- Test: `backend/tests/test_memory_chat.py`

**Interfaces:**
- Consumes: Task 2 `load_memory_context`, `extract_memory`, `apply_extraction`, `client_memory`; `load_label_context`, `labels_scope`, `LabelTable.from_state` (`agent/labels.py`).
- Produces:
  - `MemoryTurns` (`memory/turns.py`): `start(thread_id: str, job: Callable[[], MemoryTurn | None]) -> None` (submits to a small `ThreadPoolExecutor`, copying the context vars), `wait(thread_id: str, timeout: float) -> MemoryTurn | None` (never raises; a failed or timed-out job is None), `pop(thread_id: str) -> MemoryTurn | None` (wait then forget). `MEMORY_WAIT_SECONDS = 20`.
  - `ChatRuntime` gains `memory_turns: MemoryTurns` and `store: BaseStore`; `GraphDeps` gains `memory_turns: MemoryTurns | None = None`.
  - `post_message` (only): when the text is not an `ACTION_MESSAGES` value nor `REPLAN_MESSAGE`, compute `user_index` = number of `HumanMessage`s in the thread before this one, and `runtime.memory_turns.start(thread_id, job)`; the job opens its own session, builds the label scope from the thread's `diner_labels` as `with_labels` does, loads the context, calls `extract_memory(client, "memory", ...)`, applies, and catches every exception (logged, returns None). `resume` never starts a job.
  - The `other` node: `turn = deps.memory_turns.wait(thread_id, MEMORY_WAIT_SECONDS)` when `deps.memory_turns` is set; a turn with at least one decision (any state) replies `MEMORY_REPLY = {"zh": "好的，记下了。", "en": "Got it."}`; no turn → `other_reply` as today.
  - SSE: after the graph stream ends (normally or at an interrupt) and before `done`, `memory_turns.pop(thread_id)`; when it returns a turn, emit `event("memory", client_memory(row))`.
  - `_items(values, memory)`: after the k-th user item (k = 0-based count of `HumanMessage`s), insert the `client_memory` items whose `user_index == k`, read from `memory_writes` by `thread_id` ordered by id. `read_thread` loads them.

- [ ] **Step 1: Write failing tests** in `test_memory_chat.py` (chat API with `install(...)` and a scripted model whose `structured` includes `MemoryExtraction`): `test_feedback_only_message_replies_got_it_and_emits_memory` (route → "other", extraction → one rating on a library recipe; events include `memory` before `done`; reply text "好的，记下了。"; GET thread items are user, memory, assistant in that order); `test_plain_request_has_no_memory_item` (extraction `{"items":[]}` → no `memory` event, no row, normal plan); `test_extraction_failure_leaves_turn_unchanged` (structured payload missing → `AllModelsFailed` inside the job → same events as without memory, no `error` event); `test_memory_item_survives_card_interrupt` (a first-plan message that ends in the diner card with one rule extracted → after reload the memory item sits right after that user message); `test_action_and_resume_messages_are_not_extracted` (scripted model's `.sent` has no memory system prompt for them); `test_deleting_conversation_deletes_memory_rows`.
- [ ] **Step 2: Run** `pytest tests/test_memory_chat.py -v` → FAIL.
- [ ] **Step 3: Implement**; update the fakes so existing graph and chat tests keep their call counts (they answer `MemoryExtraction` with no items).
- [ ] **Step 4: Run** the new file, then the full backend suite → all pass.
- [ ] **Step 5: Commit** — `git commit -m "feat: memory extraction runs with each chat message"`

---

### Task 4: Memory API — undo, choose, confirm; notes, rating, preferences; recipe and friend deletion

**Files:**
- Create: `backend/minemydinner/api/memory.py`
- Modify: `backend/minemydinner/main.py` (router), `backend/minemydinner/api/recipes.py` (`remove_recipe` deletes the notes namespace after the commit, guarded: a Store error is logged, the 204 stands), `backend/minemydinner/api/diners.py` (`delete_diner` cleans saved plans before its commit)
- Test: `backend/tests/test_memory_api.py`, `backend/tests/test_diners_api.py` (friend cleanup)

**Interfaces:**
- Consumes: Tasks 1-2.
- Produces (all under `/api/memory`, JSON, errors as `ApiError` codes):
  - `POST /writes/{write_id}/lines/{index}/undo` → the updated `client_memory` item; reverses exactly (rating → `previous` or delete row; note → delete; preference add → delete, replaces → delete new and reactivate old, same → restore `previous_confirmed_at`; rule → delete the rule; an allergy line is answered with confirm, not undo, but a `confirmed` allergy line can be undone (deletes the rule)). Refused with 409 `memory_changed` when the current value no longer equals what the decision wrote (rating score differs, note text differs or note gone, preference not active or text differs, rule gone); 409 `already_undone` when its state is `undone`. Sets the decision's `state` to `undone`.
  - `POST /writes/{write_id}/lines/{index}/choose` body `{"recipe_id": int | null}` → applies the waiting rating or note to that recipe (must be one of the line's candidates, else 422 `not_a_candidate`; deleted since → 404 `not_found`); `null` → state `dismissed`.
  - `POST /writes/{write_id}/lines/{index}/confirm` body `{"accept": bool}` → for an `offered` allergy: true writes the rule its `target` names on the self diner (`allergen` / `ingredient` → an `allergy` rule on the allergen or `ingredient_id`; `text` → a `restriction` rule with that text), stores `rule_id`, state `confirmed`; false → `declined`. A dictionary entry deleted since the offer → 404 `not_found`. Tests: one confirm per target, decline, and undo of a confirmed line.
  - `GET /recipes/{recipe_id}/notes` → `list[Note]`; `POST /recipes/{recipe_id}/notes` `{"text"}` (1-200 chars) → `Note` (201; 409 `duplicate_note`); `PATCH /recipes/{recipe_id}/notes/{key}` `{"text"}`; `DELETE /recipes/{recipe_id}/notes/{key}`; `GET /notes/counts?recipe_ids=1,2` → `{"1": 2}`.
  - `PUT /recipes/{recipe_id}/rating` `{"score": 1-5 | null}` (null deletes the row) → `{"score"}`; the recipe's GET already exists — add `rating: int | None` to the recipe response.
  - `GET /preferences?include_replaced=bool` → `list[TastePreference]` (+ `replaced_text` for replaced ones); `POST /preferences` `{"text"}`; `PATCH /preferences/{key}` `{"text"}`; `DELETE /preferences/{key}`; `POST /preferences/{key}/keep` (sets `confirmed_at` now).
  - Friend deletion (spec 6.9): `strip_diner(constraints: dict, edits: list, diner_id: int) -> tuple[dict, list]` in `agent/saving.py`: remove the id from `diner_ids`, drop `guest_rules` with `diner_key == f"diner:{id}"`, and in `edits` drop overrides with that key while keeping each entry's `action`, `recipe_id`, `at`; headcount stays. `delete_diner` applies it to every `meal_plans` row, building new objects (JSONB change detection), in the same transaction.

- [ ] **Step 1: Write failing tests.** `test_memory_api.py`: `test_undo_rating_restores_previous`; `test_undo_twice_refused` (409 `already_undone`); `test_undo_after_page_edit_refused` (note edited via PATCH → 409 `memory_changed`, note unchanged); `test_undo_replace_reactivates_old`; `test_choose_writes_to_chosen_candidate`; `test_choose_deleted_recipe_not_found`; `test_choose_non_candidate_422`; `test_confirm_allergy_writes_rule` / `test_decline_allergy_writes_nothing`; notes CRUD and `duplicate_note`; `test_rating_put_and_clear`; preferences CRUD and `keep`; `test_deleting_recipe_deletes_notes`. `test_diners_api.py`: `test_delete_friend_strips_saved_plans` (a plan with the friend in `diner_ids`, a `guest_rules` entry and an edit override for `diner:<id>` → all gone, the self id and the edit entry's `action`/`recipe_id` kept, headcount unchanged).
- [ ] **Step 2: Run** `pytest tests/test_memory_api.py tests/test_diners_api.py -v` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** both files, then the full backend suite → all pass.
- [ ] **Step 5: Commit** — `git commit -m "feat: memory API, recipe notes cleanup, friend cleanup in saved plans"`

---

### Task 5: Chat UI — the memory item

**Files:**
- Create: `frontend/src/components/MemoryNote.tsx`, `frontend/src/components/MemoryNote.test.tsx`
- Modify: `frontend/src/lib/chat.ts` (`ThreadItem` gains `{ type: "memory"; writeId: number; userIndex: number; lines: MemoryLine[] }`; `ChatEvent` gains `"memory"`; `loadThread` maps it), `frontend/src/lib/api.ts` (`undoMemory`, `chooseMemoryDish`, `confirmMemoryAllergy`), `frontend/src/components/ChatPage.tsx` (`case "memory"`: insert the item after the last user item), `frontend/src/components/MessageList.tsx` (render branch), `frontend/messages/zh.json`, `frontend/messages/en.json` (`chat.memory.*`, `errors.memory_changed`, `errors.already_undone`, `errors.not_a_candidate`, `errors.duplicate_note`), `frontend/src/app/styles/chat.css`

**Interfaces:**
- Consumes: Task 3 item and event shape; Task 4 endpoints (each returns the updated item, which replaces the old one in the list).
- Copy (zh / en):
  - rating: `已记下：{title} {score} 分` / `Noted: {title}, {score} out of 5`
  - note: `已记下笔记：{title}——{text}` / `Note saved for {title}: {text}`
  - preference add: `已记下偏好：{text}` / `Preference saved: {text}`; replaces: `已记下偏好：{text}（替换了“{old}”）` / `Preference saved: {text} (replaces “{old}”)`; same: `这条偏好之前记过了：{text}` / `Already noted: {text}`
  - rule: `已记下忌口：{shown}` / `Saved as something you don't eat: {shown}`; dislike: `已记下不喜欢：{shown}` / `Saved as something you don't like: {shown}`; known: `之前已经记过：{shown}` / `Already saved: {shown}`
  - allergy offer (target `allergen` or `ingredient`; `{name}` is the allergen's or the dictionary entry's display name): `要把“{name}”记为你的过敏吗？` with `记为过敏` / `不用` — `Save “{name}” as your allergy?` with `Save as allergy` / `No`; confirmed: `已记下过敏：{name}` / `Allergy saved: {name}`
  - allergy offer (target `text`): `词典里没有“{food}”，没法记成过敏。先记成忌口文字，只能挡住名字里写着它的菜。想记成过敏，请先在词典页添加这个食材，再说一次。` with `记为忌口` / `不用` — `“{food}” isn't in the dictionary, so it can't be saved as an allergy. Save it as a text rule for now? It only catches dishes that name it. To save it as an allergy, add it on the dictionary page and say it again.` with `Save as rule` / `No`; confirmed: the rule line above
  - choose: `记给哪道菜？` with one button per candidate and `都不是` — `Which dish is this for?` / `None of these`
  - not found: `没找到“{dish}”这道菜，没有记下。` / `Couldn't find “{dish}”, so nothing was saved.`
  - diet word: the existing people-page diet-word hint text.
  - undo button `撤销` / `Undo`; undone line: `已撤销` / `Undone`.
- Layout: the item sits under the user's message, muted `--fs-sm` text, each line with a `btn-text btn-small` undo; the chooser and the allergy offer use `btn-small` buttons (allergy "记为过敏" is the one primary); errors as an inline `Notice` under the line.

- [ ] **Step 1: Write failing tests** in `MemoryNote.test.tsx` (each copy line renders; undo calls `api.undoMemory(writeId, index)` and shows the returned state; a 409 shows the inline error text for `memory_changed`; choosing a candidate calls `chooseMemoryDish`; allergy accept/decline) and extend `ChatPage` / `MessageList` tests: a `memory` SSE event puts the item after the last user message; a thread loaded with a memory item shows it after its user message.
- [ ] **Step 2: Run** `npm test -- MemoryNote ChatPage MessageList` (PowerShell) → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `npm test`, `npm run lint` → pass.
- [ ] **Step 5: Commit** — `git commit -m "feat: memory notes in the chat"`

---

### Task 6: Recipe page rating and notes, plan card note marker, people page preferences

**Files:**
- Create: `frontend/src/components/RecipeMemory.tsx` (+ test), `frontend/src/components/TastePreferences.tsx` (+ test)
- Modify: `frontend/src/lib/api.ts`, `frontend/src/components/RecipePage.tsx` (the new section between `<RecipeDetail>` and the source section), `frontend/src/components/PlanCard.tsx` (marker in the dish title slot), `frontend/src/components/PeopleManager.tsx` (`TastePreferences` inside the self `DinerCard`, after the rules), messages, `library.css`, `people.css`, `chat.css`

**Interfaces:**
- Consumes: Task 4 endpoints; `ConfirmDelete` / `InlineConfirm`, `Notice`.
- Produces / copy:
  - Recipe page section heading `我的评价` / `My notes`; stars `1-5 星`, clicking the current star clears (`aria-label` `{n} 星` / `{n} stars`, `清除评分` / `Clear rating`); notes list newest first with date, edit (inline text field, save/cancel) and delete (`InlineConfirm`); an add box with `加一条笔记` / `Add a note` (the section's primary). No source marker on notes (user, 2026-12-03).
  - Plan card: a dish with notes shows a small `btn-text btn-small` marker `笔记 {n}` / `{n} notes`; clicking toggles the dish's notes (read-only list) under the dish. Counts come from one `GET /api/memory/notes/counts` per card render.
  - People page, self row: heading `我的口味偏好` / `My taste`; each active preference with `记了 {days} 天` / `Noted {days} days ago`, edit, delete; when `confirmed_at` is 30 or more days ago a muted line `已记了 {days} 天，还适用吗？` / `Noted {days} days ago — still true?` with `仍然适用` / `Still true` and `删除` / `Delete`; an add field `加一条偏好` / `Add a preference`; a folded `已替换的（{n}）` / `Replaced ({n})` list showing `{text} → {replacement}`. `REMIND_AFTER_DAYS = 30`.

- [ ] **Step 1: Write failing tests**: `RecipeMemory.test.tsx` (set, change and clear the rating; add, edit, delete a note; duplicate note shows the inline error); `TastePreferences.test.tsx` (list, reminder appears at 30 days and not at 29, keep calls the endpoint and the reminder goes, replaced list folded); `PlanCard` test (marker with count, toggle shows notes; no marker when count 0).
- [ ] **Step 2: Run** those tests → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `npm test`, `npm run lint`, `npm run build` → pass.
- [ ] **Step 5: Commit** — `git commit -m "feat: notes, rating and taste preferences on the pages"`

---

### Task 6b (added 2026-12-03): messages that only state memory do not re-plan

Found in the Task 5 browser check: after a plan, "第一个菜很咸" and "最近不太爱吃辣的" were read by the follow-up reader as `change` and re-planned. The user chose (2026-12-03) to leave the route and follow-up prompts unchanged and let the memory extraction say whether a message only states memory. Spec 6.3 "Added 2026-12-03".

**Files:**
- Create: `backend/minemydinner/memory/prompts/memory_v2.md` (memory_v1 plus the `only_memory` section), `backend/minemydinner/memory/prompts/conflict_v1.md`, `backend/minemydinner/memory/conflict.py`, `backend/tests/test_memory_gate.py`
- Modify: `memory/extraction.py` (`MemoryExtraction.only_memory: bool`; `MEMORY_PROMPT_VERSION = "memory_v2"`), `memory/apply.py` / `memory/turns.py` (`MemoryTurn` gains `only_memory: bool` and `conflicts`), `agent/graph.py` (the gate and the `other` reply), `backend/config/models.yaml` (task `memory_conflict`, same settings as `memory_match`), test fakes, `frontend/messages/{zh,en}.json` and the progress line, `backend/eval_data/memory/cases_dev.yaml` is Task 7's.

**Interfaces and rules:**
- `only_memory` (memory_v2): true when the message only states things to remember (a dish judgement, cooking advice for next time, the user's own lasting taste) and asks nothing of the current meal or a new one; false when it also asks for a change or a meal ("太咸了，换一个", "最近不爱吃辣，今天来点清淡的"), and false when items is empty. Examples in the prompt: "第一个菜很咸" true, "最近不太爱吃辣的" true, "红烧肉很好吃" true, "太咸了，换一个" false, "今天不要辣的" false (no items).
- Gate (code): after the route or the follow-up reader decides, when the turn's memory job exists — `wait` for it within the same per-job deadline — and its turn has `only_memory` true, at least one decision, and every item is a rating, note or preference (rules and allergies keep today's path, because a rule changes this meal), the intent becomes `other`. Otherwise, and when the job failed or timed out, the decided intent stands. Action, replan and resume messages have no job, so no gate.
- Conflict question (only when the gate sent the turn to `other` and the conversation has a plan card):
  - a rating or note applied to a dish on the current card → that dish;
  - a preference applied (add / replaces) → one model call, task `memory_conflict`, prompt `conflict_v1`, schema `PlanConflict(recipe_ids: list[int])`, given the preference text and the card's dish titles with ids; ids not on the card are dropped; a failed call → no question. Done inside the memory job, so the `other` node only reads `MemoryTurn.conflicts` (list of `{recipe_id, title, reason: "dish" | "preference"}`).
  - Reply: with a preference conflict `好的，记下了。现在的方案里“{titles}”可能不合这个口味，要按这个调整吗？` / `Got it. “{titles}” in the current plan may not suit this. Should I adjust the plan?`; else with a dish `好的，记下了。要把“{titles}”换掉吗？` / `Got it. Should I swap “{titles}”?`; titles joined with `、` / `, `. No conflict → `MEMORY_REPLY`. A "要" answer then goes through the follow-up reader as today.
- Progress line: while the `other` node waits, a step event with a new progress key `reply`: `正在回复…` / `Replying…`.

- [ ] **Step 1: Write failing tests** (`test_memory_gate.py`, chat-level with scripted models): `test_feedback_after_plan_does_not_replan` (reader says change, extraction only_memory with a note → reply "好的，记下了。要把…换掉吗？", no new card, no planner call); `test_preference_after_plan_asks_on_conflict` (conflict model returns a card id → the preference question); `test_conflict_ids_outside_card_dropped`; `test_mixed_message_still_replans` (only_memory false); `test_rule_is_not_gated` (a rule item with only_memory true → the reader's path stands); `test_failed_extraction_keeps_decided_intent`; `test_no_card_plain_memory_reply`. Unit: `test_extraction_schema_has_only_memory`, `MEMORY_PROMPT_VERSION == "memory_v2"`. Frontend: the `reply` progress line renders.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the memory and chat test files, the full backend suite, and the frontend tests → pass.
- [ ] **Step 5: Commit** — `git commit -m "feat: memory-only messages do not re-plan"`

Task 7 additions: each case may carry `only_memory: true|false`; report gate accuracy and, separately, false gates (a message with a meal request judged memory-only), and conflict cases (card + preference → expected ids).

---

### Task 7: Extraction evaluation

**Files:**
- Create: `backend/minemydinner/evaluation/memory.py`, `backend/eval_data/memory/cases_dev.yaml` (the implementer writes it from fictional dishes), `backend/tests/test_memory_eval.py`, `docs/memory-evaluation-history.md`
- Modify: none outside these (the held-out file `backend/eval_data/memory/memory_heldout.yaml` is written by the user; no subagent opens it)

**Interfaces:**
- Consumes: Task 2 `MemoryContext`, `extract_memory`, `resolve_dish` (with a library function built from the case's `library` list), the `MemoryExtraction` schema; `check_test_database`, `ensure_clean_tree`, `percentile` from `evaluation/planning.py`.
- Case format (YAML key `cases`, optional top-level `role`): `id`, `message`, `locale`, `preferences: [{key, text}]`, `rules: [{type, food}]`, `recent: [{recipe_id, title, saved_on}]`, `conversation: [{recipe_id, title}]`, `library: [{recipe_id, title}]`, `expect: [...]` with `{type: rating, recipe_id | choose: [ids] | not_found: true, score: [lo, hi]}`, `{type: note, recipe_id, means: "..."}`, `{type: preference, action, target?, means: "..."}`, `{type: rule, food, kind}`; `expect: []` for no memory.
- CLI: `python -m minemydinner.evaluation.memory --cases <yaml> [--runs N=1] [--results-dir DIR]` → writes `backend/eval_data/memory/runs/<UTC>-<name>/summary.json` and `results.jsonl` (git-ignored), prints a table. Task `memory_eval`.
- Metrics per run and averaged over runs: item precision and recall per type (an item matches on type + resolved dish/choose/not-found + score in range / action+target / food+kind); dish resolution accuracy (after code); preference action accuracy; false-memory rate (cases with `expect: []` that produced any item); note and preference text judged by meaning — recorded for a human spot check in `results.jsonl` (no LLM judge in part one); cost and latency per message from `llm_calls` for the task. Conditions recorded: prompt version, schema version, model, commit.
- Dev set: 40-60 cases covering spec 7.1's list (no-memory messages, mixed, ambiguous, unknown dish, restated and contradicting preferences, rules "不吃" / "不爱吃" / allergy / diet word, taste words as preferences, a sentence about a friend, Chinese and English).

- [ ] **Step 1: Write failing tests** in `test_memory_eval.py` with a scripted model: `test_scores_precision_recall_per_type`; `test_score_range_match`; `test_false_memory_rate_counts_empty_expect_cases`; `test_choose_expectation_matches_choose_resolution`; `test_refuses_non_test_database`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** the runner and the dev set; `docs/memory-evaluation-history.md` with the format of `docs/planning-evaluation-history.md` and an empty round list.
- [ ] **Step 4: Run** the test file and the full backend suite → pass.
- [ ] **Step 5: Commit** — `git commit -m "feat: memory extraction evaluation"`
- [ ] **Step 6 (controller, with the user):** the user writes `memory_heldout.yaml`; a cost estimate first, then the baseline: dev ×3 and held-out ×3 on `memory_v1`; record round 1 in the history doc; thresholds agreed with the user. Prompt changes after this are new versions (`memory_v2`, ...), tuned on the dev set only.

---

### Task 8: Docs, real-database migration, browser check

**Files:**
- Modify: `docs/design.md` (5.3 Store namespaces and `memory_writes`; 7.1 the extraction step replaces the memory tools; 7.4; 7.6 friend deletion as built and the plans view wording; the T1.6 row), `docs/phase-1-carryover.md` (close: friend-deletion `diner_id` in saved constraints; the T1.6 part of "Work Phase 0 explicitly handed…" about a deleted recipe's notes; the friend-deletion part of "From the plan 2b design"; new section "Deferred from Phase 1 T1.6 (memory)" with every deferred finding; counts table)

- [ ] **Step 1:** Update the docs.
- [ ] **Step 2 (controller):** the full backend suite on a fresh empty database (the Store setup included); browser check with the user on the check database in light and dark mode: feedback-only message, mixed message, chooser, allergy offer, undo, reload; recipe page notes and rating; plan card marker; people page preferences and the 30-day reminder (by editing `confirmed_at` in the check database's store).
- [ ] **Step 3 (controller, with the user's approval):** back up the real database, migrate it to 0012, start the backend once so the Store's tables are created.
- [ ] **Step 4: Commit** — `git commit -m "docs: T1.6 memory part one"`
