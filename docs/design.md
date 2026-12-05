# MineMyDinner Design Document

**MineMyDinner — your AI dinner agent**

Dig tonight's dinner out of your saved recipes and your fridge.

> **Status: in planning; implementation has not started (2026-11-01).** Open items are listed in Section 10.
>
> **Naming:** always write the project name as MineMyDinner, never in all lowercase. The repository name is `mine-my-dinner`.

---

## 1. Product Scope

**Target users:** people who have saved many cooking videos and written recipes, but cannot think of what to cook or find a recipe when it is time to cook.

**Core features:**

1. Extract a dish's ingredients from web pages, screenshots, and text, then store the dish in a personal recipe library with its **original source link**. Video import is planned for Phase 3.
2. Record the ingredients, seasonings, and cookware the user has.
3. Generate a meal plan from the user's request, either **using only what is in the fridge** or **allowing shopping**.
4. Batch import text descriptions of dishes from a text file.
5. Record taste preferences, dietary restrictions, dish ratings, and dish notes.
6. Support ingredient substitution: the model suggests and the user decides.
7. Support manual entry of a dish name and its ingredients.
8. Support meals for several people: confirm who is eating each time and combine their allergies and dietary restrictions. The user decides whether to save friends' information.

**Engineering focus:** model-driven tool calling, long-term memory, multi-model comparison, a self-tuned and self-deployed extraction model, constraints validated by code, and measurable evaluation.

---

## 2. Phases

**Principle:** simple data acquisition comes first, because everything else depends on having data in the library. Complex video acquisition comes last, because it takes the most work and platform restrictions are significant, so it is run as a comparison experiment.

| Phase | Estimate | Scope |
|---|---|---|
| **Phase 0: Data foundation** | 11-14.5 working days | Database design; simple import (pasted text, web page text, screenshots, batch text files); structured extraction through APIs; **evaluation set collection starts here** |
| **Phase 1: Agent** | 16.5-20.5 working days | LangGraph orchestration; tool calling; fridge-only and shopping-allowed modes; multi-turn plan revision; long-term memory; ratings; ingredient substitution; manual entry; recommendation ranking; meals for several people; planning evaluation |
| **Phase 2: Model** | Not yet broken down | Complete the evaluation set (100-200 human-labeled items); synthesize and quality-check SFT data (2,000-5,000 items); QLoRA tuning for 1.5B and 3B, optionally 7B; vLLM deployment; comparison against the API baseline. Check the model provider's terms before synthesizing data |
| **Phase 3: Extensions** | Prioritized by available time | Video import (approach comparison); MCP server so DeepSeek, OpenAI, and Gemini share one set of tools; cloud deployment, with a separately deployed demo that uses its own sample database (see 7.6), is reachable through a direct link, and is protected by access limits and call quotas; browser extension; ingredient synonyms and substitution relationships (optional knowledge graph) |

---

## 3. Technology Choices

| Area | Choice |
|---|---|
| Agent orchestration | **LangGraph** |
| LLM APIs | **DeepSeek, OpenAI, and Gemini**, connected through an extensible model factory (see 3.1) |
| Frontend | **Next.js / React** web app |
| Database | **PostgreSQL + pgvector**: business data, vector search, and the LangGraph checkpointer and Store share one database |
| Backend | Python (FastAPI) |
| Fine-tuning | QLoRA; LLaMA-Factory or Unsloth (built on PEFT, TRL, and bitsandbytes) |
| Inference | vLLM (OpenAI-compatible API; supports output constrained by JSON Schema) |
| Experiment tracking | Weights & Biases or TensorBoard |
| Labeling | Label Studio or Argilla (a spreadsheet and scripts are fine at small volumes) |
| Development process | Claude Code + Superpowers (planning, TDD, systematic debugging, subagent execution, code review) |
| Repository | Start as a private GitHub repository and make it public after Phase 1. From the first commit, `.gitignore` excludes `.env`, and only `.env.example` is committed. Before going public, check the full history for secrets and add a README, architecture diagram, and LICENSE |
| Languages | **Chinese and English**: switchable UI (such as next-intl); recipes in both languages; the ingredient dictionary holds Chinese and English names and aliases in both languages; each recipe records its original language |
| Embeddings | **Always use Gemini embeddings** (`gemini-embedding-001`), which are multilingual and allow Chinese and English content to be searched across languages. There is no embedding-model failover; failed calls are retried or queued. The pgvector HNSW index limits `vector` columns to about 2000 dimensions, so set the output dimension to 768 or 1536 before creating tables (follow the official documentation). Changing models requires recomputing all vectors |
| API costs | **Monthly cap**: set budget alerts on each provider. Code records the tokens, cost, and latency of each call in `llm_calls`, and stops non-essential calls once the monthly cap is exceeded |
| Data storage | **No evaluation data or local development recipe data is uploaded to the Git repository.** It stays in the local database or in `data/`, which `.gitignore` excludes. Source text taken from other people's web pages or videos is limited in quantity and never published; prefer self-written or licensed content. The repository holds only evaluation scripts and code. The exceptions are small fictional data hand-written for unit tests, and the hand-written fictional planning evaluation scenarios and recipe library in `backend/eval_data/planning/` (committed so the planning baseline stays versioned and reproducible); neither comes from real recipes or real use. Planning scenarios derived from real use stay in `backend/data/` |

### 3.1 Multi-Model Design

- **Unified call layer:** built on LangChain `init_chat_model`.
- **Model factory:** business code asks the factory for a model by task and does not depend on a specific provider. Adding a provider only requires registering a builder function and adding configuration, with no business-code changes.
- **Capability registry:** each model's capabilities (tool calling, strict JSON, images, video, speech-to-text, embeddings) are registered in a configuration file, and the system selects models by the capabilities a task requires.
- **Per-task model configuration:** extraction, planning, image understanding, allergen suggestions, and video understanding are configured independently. Embeddings always use Gemini.
- **Automatic failover:** when the primary model fails or times out, the system switches to the fallback model without a configuration change or restart. Each switch is recorded in `llm_calls.fallback_used`. Embeddings do not fail over.
- **Self-hosted models:** the tuned Qwen connects through vLLM's OpenAI-compatible API and is treated like any other provider, so comparison experiments only require a configuration change.

**Provider capabilities (verify exact models, prices, and limits in the official documentation before use):**

| Capability | OpenAI | Gemini | DeepSeek | Qwen (Bailian) | Self-hosted Qwen (vLLM) |
|---|---|---|---|---|---|
| Tool calling | ✅ | ✅ | ✅ | ✅ | ✅ (depends on the model and parser) |
| Structured output | ✅ strict JSON Schema | ✅ | ⚠ JSON mode; schema conformance is not guaranteed | ✅ | ✅ constrained decoding |
| Images | ✅ | ✅ | ✅ (deepseek-flash; checked 2026-11-14 by a real call) | ✅ | Depends on the model |
| Direct video understanding | ❌ (needs frame sampling) | ✅ (includes links from some video platforms) | ❌ | ✅ | — |
| Speech-to-text | ✅ | ✅ | ❌ | ✅ | — |
| Embeddings | ✅ | ✅ | ❌ | ✅ | Can be deployed separately |
| OpenAI-compatible API | — | ✅ | ✅ | ✅ | ✅ |
| Relative price | Medium | Low to medium | Very low | Low | GPU cost only |

**Default assignment (Phases 0 and 1):**

| Task | Primary | Fallback |
|---|---|---|
| Recipe extraction, screenshot understanding, allergen suggestions | Gemini | OpenAI |
| Planning agent (tool calling) | DeepSeek | OpenAI |
| Embeddings | Gemini | None (retry or queue) |

**Data sent to model providers (all models):** check each provider's data storage and retention terms before use. Recipe and inventory data has low sensitivity, but prompts must not contain secrets or personally identifying information. Allergies and dietary restrictions are health or personal information: code performs the filtering, and before any model call, including a failover call, the unified call layer replaces saved friends' nicknames with codes such as "Diner 1", and it restores the nicknames in model responses before they are shown to the user (a guest's code becomes the guest's name, and any code left over becomes "another diner", so no code is shown). Constraints use the same form, such as "Diner 1 does not eat cilantro". Local code cannot recognize temporary guests' names, so anonymity cannot be guaranteed for them, and the UI must state that conversation content may be sent to the model provider.

---

## 4. Data Acquisition

### 4.1 Platform Types

| Platform type | Content | Acquisition difficulty |
|---|---|---|
| Long-video platforms | Long videos, often with human or AI subtitles; ingredients often appear in the description and pinned comment | Relatively easy: use only official APIs or subtitles pasted by the user |
| Short-video platforms | Short videos; ingredients are often spoken or shown on screen | Hard: strict anti-scraping measures, and open APIs usually expose only the user's own authorized content |
| Image-and-text social platforms | Many posts with ingredients in the text or images | Hard: usually no public API and strict anti-scraping measures, but screenshots are sufficient |
| Video platforms whose links a model can read directly | Fairly complete subtitles and descriptions | Easy: the Gemini API can take these video links as input |

### 4.2 Acquisition Methods (Most to Least Compliant)

1. **Provided by the user (main path):** pasted shared text, uploaded screenshots, uploaded video files (Phase 3; the user must confirm they have the right to use the file, and it is not retained after processing), and pasted subtitles or transcripts.
2. **Browser extension:** the user clicks "Save to recipe library" on the current page, and the extension reads what the page already shows. It is read-only, user-triggered, and limited to one page at a time (Phase 3; check the relevant sites' terms before development).
3. **Official APIs:** send video links supported by Gemini to Gemini, and use a platform's subtitle API only when it is official.

**Not used:** unofficial subtitle APIs and video download tools. The system does not bypass login or anti-scraping measures.

**Storage principle:** store refined structured data (dish name, ingredients, step summary), the original link, and the source the user provided, so the user can cook from the full method later:

| Import | Kept as the full method |
|---|---|
| Web link only | The link. The page is the method, so its text is not copied |
| Pasted text, with or without a link | The pasted text, plus the first link if there is one |
| Batch file | That dish's part of the file |
| Screenshots | The images, as files on the local disk |

Source text and images stay on the user's own machine. They are never published, never shown in the public demo, and never committed to the repository. The import page asks the user to import only content they may use, such as recipes they wrote, their own notes, or content shared for personal use. Videos are not stored. Step summaries are short paraphrases and are not publicly displayed.

### 4.3 Tiered Extraction (Cheapest First)

1. Text: title, description, pinned comment, and text pasted by the user.
2. Subtitles.
3. If there are no subtitles, transcribe the audio (OpenAI transcription model or Gemini audio understanding).
4. Finally, inspect the visuals: send key frames to a vision model, or have Gemini understand the whole video.

Each tier checks whether the information is sufficient (for example, whether main ingredients or amounts are missing) and moves on only if it is not. Tiers 2-4 involve video content and are planned for Phase 3.

### 4.4 Video Approach Comparison (Phase 3)

| Approach | Method |
|---|---|
| A | Gemini understands the whole video directly |
| B | Transcription + key frames + text LLM |
| C | Text and subtitles only |

Compare ingredient extraction F1, cost per item, and latency on the same evaluation set.

### 4.5 Scope for Phases 0 and 1

- Supported: pasted links and text; web page text (a single public link from the user, respecting robots.txt, with no batch scraping and no bypassing of login or anti-scraping measures; on failure, ask the user to paste the text); uploaded screenshots; and batch text file import.
- Deferred to Phase 3: video files, video links, browser extension, and official platform subtitle APIs.
- Not built: automatic scraping of short-video and image-and-text social platforms.

---

## 5. Data Model

### 5.1 Ingredients in a Recipe

Each row below describes one field of `recipe_ingredients`, which holds one line per ingredient used in a dish. The `ingredients` table in 5.3 is the shared dictionary those lines link to.

Gram amounts are not required. Keep the source wording, structure it where possible, and mark how certain the amount is.

| Field | Description |
|---|---|
| `raw` | Source wording, always kept ("少量葱花", "2个土豆", "芹菜") |
| `name` | Ingredient name as the source states it, without the amount ("葱花", "土豆") |
| `ingredient_id` | The normalized dictionary entry (葱花 → 葱, 生抽 → 生抽, never 生抽 → 酱油); empty when unmatched (see 5.5) |
| `amount` | Number; may be empty |
| `unit` | Grams, milliliters, pieces, stalks, tablespoons, teaspoons, spoons (size not stated), or empty. A spoon whose size the source does not state stays a spoon. A household measure with no unit in this list, such as a bowl, cup, handful, or pinch, keeps its number with an empty unit, and the source wording names the measure |
| `amount_type` | `exact` (precise weight or volume) / `count` (number of items) / `spoon` (household measures such as spoonfuls, bowls, cups, or handfuls) / `vague` (such as "a little" or "to taste") / `missing` (name only) |
| `role` | Main ingredient / secondary ingredient / seasoning |
| `optional` | Whether the dish can be made without it; H1 does not require optional ingredients |
| `choice_group` | Lines of one recipe sharing a value are alternatives ("yogurt or chocolate spread"): one of the group is required when its members are not optional. Empty for an ordinary line. A group has at least two lines, and its members are optional together |

**Rule:** the model must not overwrite "a little" with an estimated gram amount. When an estimate is genuinely needed, such as a shopping list hint, store it separately and label it as an estimate.

### 5.2 Inventory (Precision by Category)

| Category | How it is recorded |
|---|---|
| Seasonings (salt, soy sauce, sugar, oil) | Whether it is available |
| Countable items (potatoes, eggs, tomatoes, chicken wings) | Count |
| Items that are hard to count (meat, scallions, celery, leafy greens) | Approximate level: plenty / low / none; grams if the user wants |
| Cookware | Whether it is available |

### 5.3 Database Tables (PostgreSQL + pgvector)

**Decided:** the product is single-user, so there are no accounts, sign-up, or login, and tables have no `user_id`. The real instance is not publicly reachable. Expiry dates are optional. The model assigns the dish category at import, and the user can change it. A dish with meat or seafood is a `meat dish`; other dishes, including egg and tofu dishes, are a `vegetable dish`. Fried rice and noodle dishes are `staple food`. Cold dishes are marked in `tags`. Drinks and sauces are `other`.

**Recipes**

| Table | Main fields | Notes |
|---|---|---|
| `ingredients` (ingredient dictionary) | `name_zh`, `name_en` (normalized names), `aliases_zh[]`, `aliases_en[]`, `category` (vegetable / fruit / mushroom / meat / seafood / egg and dairy / soy product / staple food / nut / seasoning / other), `stock_mode` (availability / count / level), `allergens[]` (values from the fixed list in 5.5; empty = confirmed none, null = unknown), `parent_id` (nullable; see "Ingredient hierarchy" below), `source` (`seed` = reviewed seed data / `user` = created by the user) | Normalization, inventory precision, and allergy checks depend on this table. Chinese and English recipes normalize to the same `ingredient_id`, and the UI displays the name in the current language. For example, "海米" is tagged crustaceans and "蚝油" is tagged shellfish |
| `cookware` (cookware dictionary) | `name_zh`, `name_en`, `aliases_zh[]`, `aliases_en[]`, `source` (`seed` / `user`) | Normalizes "炒锅" and "wok" to one `cookware_id` |
| `recipes` | `lang` (original language, zh/en), `title`, `dish_type` (meat dish / vegetable dish / soup / staple food / snack / dessert / other), `time_min` (nullable), `time_source` (`stated` / `user` / `estimated` / empty), `servings`, `tags[]`, `steps_summary`, `source_type`, `source_url`, `source_text` (the pasted text or batch part; null for web and screenshot imports), `supplies[]` (consumables the method uses, such as plastic wrap, foil, baking paper, or skewers: shown as a reminder and never checked when planning), `parent_recipe_id` (a variant points to its original), `variant_note`, `embedding vector` (null until computed) | Stores structured information, the step summary, the link, and the source the user provided (see the storage principle in 4.2) |
| `recipe_images` | `recipe_id`, `file_name` (content hash plus extension), `mime_type`, `size_bytes`, `position` | Screenshots kept as the full method. The files live in `backend/data/images/`, which `.gitignore` excludes. A file is deleted once no recipe and no extraction log refers to it |
| `recipe_ingredients` | `recipe_id`, `raw`, `name`, `ingredient_id` (nullable), `amount`, `unit`, `amount_type`, `role` (main / secondary / seasoning), `optional`, `choice_group` (nullable) | See 5.1. See 5.5 for handling an empty `ingredient_id` |
| `recipe_cookware` | `recipe_id`, `cookware_id` | Availability only |

**Ingredient hierarchy:** normalization maps only different wordings or forms of the same ingredient and keeps the specific kind the source names. A kind of a broader ingredient is its own dictionary entry that points to the broader one through `parent_id`, such as 酱油 → 生抽 and 老抽, or 猪肉 → 五花肉. The hierarchy has one level.

| Use | Rule |
|---|---|
| Inventory | A recipe needing 酱油 is satisfied by 酱油, 生抽, or 老抽. A recipe needing 老抽 is satisfied only by 老抽 |
| Shopping list | List the ingredient as the recipe names it |
| Allergies and dietary restrictions | A rule on a parent also covers its children, and a child inherits its parent's `allergens[]` |
| Substitution | `parent_id` does not mean one child can replace another. Substitution still goes through the suggestion flow, and the user decides |

**Inventory and diners**

| Table | Main fields | Notes |
|---|---|---|
| `diners` | `display_name` (a form of address or nickname only), `is_self` | The user's own record is created automatically. A friend's record is created only after the user chooses to save it (see 7.6) |
| `inventory` | `ingredient_id`, `count`, `level` (plenty / low / none), `grams`, `expires_on` (optional), `updated_at` | The dictionary's `stock_mode` decides which field is filled. In `availability` mode no quantity field is filled: a row existing means the item is available |
| `cookware_owned` | `cookware_id` | |
| `always_in_stock` | `ingredient_id` | Default always-in-stock list (salt, cooking oil, water, sugar, soy sauce, vinegar, and so on); the user can add or remove items |

**Memory (structured and semantic)**

| Table / store | Content | Use |
|---|---|---|
| `dietary_rules` | `diner_id`, `rule_type` (allergy / dietary restriction / dislike), and one of `allergen` (from the fixed list in 5.5), `ingredient_id`, or `text` | Allergies and dietary restrictions are hard constraints; dislikes are soft preferences. Planning reads only the rules of the diners selected for this meal, and code filters directly |
| `ratings` | `recipe_id`, `score` (1-5, optional) | Ranking signal; a rating from the user is written directly |
| LangGraph Store (`PostgresStore`, no vector index yet) | Dish notes under the namespace `("recipe_notes", "<recipe_id>")`; taste preferences under `("preferences",)` | Notes: key a new id, value `text`, `created_at`, `source` (`chat` / `page`), `write_id`. Preferences: key a new id, value `text`, `created_at`, `confirmed_at` (last stated again or kept), `status` (`active` / `replaced` / `deleted`), `replaced_by`, `write_id`. A deleted preference that a replaced one still points to stays as an empty-text tombstone until nothing points to it. Notes are read by recipe and preferences in full; the Store has no embedding index, so semantic retrieval and substitution experience are not built (adding the index later does not move data). Every value carries its own ISO timestamps. Part one shows notes and preferences to the user and does not give them to a planning model (see 7.1) |
| `memory_writes` | `thread_id` (indexed), `user_index` (the 0-based position of the user's message among the thread's human messages), `message`, `locale`, `prompt_version`, `model`, `extraction` (JSON: the model's output), `decisions` (JSON: one entry per extracted item, in order), `created_at` | One row per user message whose extraction returned items (migration 0012). Each decision holds the kind, a `state` (`applied`, `known`, `not_found`, `choose`, `offered`, `confirmed`, `declined`, `dismissed`, `undone`, or `hint` for a diet word), and what undo needs (the previous rating score, the note key, the preference keys and the previous `confirmed_at`, the rule id and the type it was upgraded from). A line's state changes in place when the user undoes, chooses or confirms it, so there are no separate `pending` or `undone_at` columns. The row is the source for undo, for the memory lines shown under the message, for debugging, and for adding real sentences to the evaluation set. Deleting a conversation deletes its rows |

Substituted recipe variants are stored in `recipes` and point to the original through `parent_recipe_id`.

**Deleting a recipe:** saved plans keep the dish by name: `meal_plan_items.recipe_title` stays and `recipe_id` becomes null. The recipe's ratings and notes are deleted (the notes are removed from the Store after the database commit; a Store failure is only logged, and the notes are then left unreachable), and so are its source text and screenshots, except screenshots an extraction log still refers to. Its variants stay, with `parent_recipe_id` set to null.

**Planning and evaluation**

| Table | Content |
|---|---|
| `meal_plans` | `thread_id`, `constraints` (JSON with total headcount, selected `diner_id` values, and anonymous rules for temporary guests, never temporary guests' names), `confirmed_at`, `edits` (JSON; see "Manual plan edits" in 7.5). Holds only plans the user accepted; drafts and versions stay in the checkpointer. `thread_id` may name a conversation that was deleted later; the plan stays |
| `conversations` | `thread_id` (PK), `title` (at most 60 characters), `created_at`, `updated_at`. One row per chat thread, created by the thread's first message (title = the start of that message, 20 characters plus "…"); a message, a resume, a plan edit, a plan save and a list write or confirm move `updated_at`. Deleting a conversation removes its checkpoints and list drafts and keeps saved plans, confirmed lists and planning records |
| `meal_plan_items` | `plan_id`, `recipe_id` (nullable), `recipe_title` (snapshot), `servings` |
| `shopping_lists` | `plan_id` (unique: one row per saved plan), `items` (JSON: the lines, the removed generated keys, the servings notes), `confirmed`, `ever_confirmed` (boolean, default false: set on the first confirm and never reset by edits; saving the plan again rebuilds the list as a new one and resets it; migration 0011, backfilled from `confirmed`), `updated_at` (set on every write), `rev` (the revision, one more on every write; a write names the one it was built on). A row with `confirmed` false is the draft the user edits under the card; confirming sets it true, and editing a confirmed list makes it unconfirmed again. Only a confirmed row is a shopping list (T1.5 part 3c) |
| `extraction_logs` | `input_text`, `model_output`, `user_corrected`, `model_name`, `image_files` (the saved screenshots, so screenshot samples can be rerun) |
| `llm_calls` | `task` (extraction / planning / image understanding / embeddings, and so on), `provider`, `model`, `input_tokens`, `output_tokens`, `cost_estimate`, `latency_ms`, `success`, `fallback_used`, `created_at` |

**Purpose of `llm_calls`:** it is the basis for the monthly cap, the record of whether failover occurred, and the data source for evaluation cost and latency metrics. Per-model prices live in the configuration file with the date they were last updated.

The LangGraph checkpointer and Store create their own tables in the same database: the Store's are created by `PostgresStore.setup()` at startup (`agent/checkpoint.py`), like the checkpointer's.

**`extraction_logs` is separate from recipes:** it keeps the input text, or references to the saved screenshots, together with the model output and the user's correction, so the evaluation set survives when a recipe is edited or deleted. It is used only for private evaluation. It stays local, is limited in quantity, is not displayed in the UI, and is not part of the public demo. The public demo does not write to it.

### 5.4 Inventory Deduction

- **Phase 1: the user maintains inventory manually.** The system does not deduct automatically.
- Rules to add later: deduct by count for countable items; do not deduct seasonings; for hard-to-count or vague items, ask for the remaining level (plenty / low / none) instead of deducting automatically; confirm with the user before deducting.

### 5.5 Allergy Information and Unrecognized Ingredients

**Dishes containing allergens stay in the recipe library.** Allergy rules change with the diners, so import only shows a warning and deletes nothing. Each planning run filters by that meal's diners. A dish can also be saved as a variant with the allergen substituted, and the variant can be selected if it contains no allergen.

**When an ingredient does not match the dictionary (`ingredient_id` is empty):**

1. Import review marks unrecognized ingredients and lets the user link them to an existing ingredient or create a dictionary entry with `source` = `user`.
2. If the user skips this:
   - H1 treats the ingredient as "not in inventory", so the dish is not selected in fridge-only mode.
   - If a diner in this meal has an allergy, dishes containing unrecognized ingredients are not selected.
   - If the diners have only dietary restrictions, use text matching on the source wording and name. If a dish with unrecognized ingredients is selected, remind the user to check it themselves.

**Fixed allergen list:** `crustaceans`, `shellfish`, `fish`, `egg`, `milk`, `peanut`, `tree nut`, `soy`, `wheat`, `sesame`. `allergens[]` and allergy rules accept only these values, so a free-text label can never silently fail to match. An allergy outside the list, or narrower than a tag, is stored as a rule on a specific ingredient through `ingredient_id`.

**Unknown allergens:** an unrecognized ingredient, or a user-created dictionary entry whose `allergens[]` is null, has unknown allergens. A missing value never counts as "contains no allergens". Seed entries are reviewed by a person and are never null.

- **Selection:** if any diner in this meal has an allergy of any kind, the model cannot select dishes containing such an ingredient, because it cannot be shown to be free of that allergen. The user can still add one manually after confirming (see "Manual plan edits" in 7.5).
- **Visibility:** planning tells the user which dishes were left out for this reason and names the ingredient responsible for each, such as "宫保鸡丁：花椒油（过敏原未知）". The list also appears when planning stops early or finds no valid plan, since unknown allergens are often the cause.
- **Resolution:** a model suggests which listed allergens the ingredient may contain, and code discards values outside the list. The user then confirms once which allergens it contains, or that it contains none. A suggestion has no effect until confirmed, and if the user skips this, `allergens[]` stays null. The result is saved to a user-created dictionary entry. Code then links other `recipe_ingredients` rows that have the same `name` and an empty `ingredient_id` to that entry. That dish and other dishes using the ingredient become selectable again unless the confirmed allergens rule them out. The plan card offers this confirmation (or linking the line to an entry) for each listed ingredient, then "Plan again", which reuses the same request.

**When cookware does not match the dictionary:** import review and manual entry let the user link it to existing cookware, create a dictionary entry with `source` = `user`, or skip it. A new entry records only that the dish needs this cookware, so the review also asks whether the user owns it and, if so, adds it to `cookware_owned`. Skipped cookware is not stored, and H3 does not check it. A dish needing that cookware could then be selected, which is an inconvenience rather than a safety risk, so it is not treated like unknown allergens.

**Permanent allergen notice:** the dictionary and extraction can both be wrong, so wherever the UI shows a meal plan or a substituted dish, including revised and saved plans, it shows a notice telling the user to check the actual ingredients for allergens themselves. The notice appears whether or not any diner has a recorded allergy and cannot be dismissed or turned off. It is fixed UI text, not model output, so it does not depend on the model including it. System output must not be presented as a safety guarantee.

---

## 6. Model Roles

| Role | Handled by |
|---|---|
| Meal planning, multi-turn revision, intent detection, substitution suggestions | DeepSeek primary, OpenAI fallback |
| Ingredient extraction (text → structured JSON) | Gemini with OpenAI fallback in Phases 0 and 1. Phase 2 runs a comparison experiment, and **the result decides whether to switch to the tuned small Qwen model** |
| Screenshot extraction | Vision LLM: Gemini primary, OpenAI fallback |
| Allergen suggestions for unknown ingredients (see 5.5); the user confirms, and code performs all allergy filtering | Gemini primary, OpenAI fallback |
| Video understanding (Phase 3) | Gemini (direct understanding) or transcription + key frames (see 4.4) |

**Purpose of the tuned model:** validate cost and speed, the stability of format and normalization rules, and offline availability, and run the full "data synthesis → tuning → deployment → evaluation" workflow. **Treat it as a comparison experiment, report measured results, and do not assume tuning is better.**

**Optional second tuning task:** parse user requests into structured conditions (taste, duration, constraint mode).

---

## 7. Agent Design

### 7.1 Tools (Function Calling)

| Tool | Purpose |
|---|---|
| `get_inventory(category)` | Look up ingredients, seasonings, and cookware; can sort by expiry date |
| `update_inventory(items)` | Add, change, or remove ingredients, seasonings, and cookware the user states in conversation |
| `search_recipes(query, max_time, tags, must_use, exclude_recent_days)` | Search the personal recipe library (vector search + filters). `exclude_recent_days` leaves out dishes in plans saved within that many days, and is set only when the user asks for it in the request. Code automatically excludes dishes that the current plan's diners cannot eat, and the model cannot turn this off |
| `get_recipe(recipe_id)` | Get a dish's full information and source link |
| `compute_missing(recipe_ids)` | Compare with inventory and compute what is missing (done by code) |
| `check_cookware(recipe_ids)` | Check whether the required cookware is available |
| `get_preferences()` | Read the current plan's anonymous constraints and taste preferences. Never returns information about friends who were not selected. Taste preferences are not given to the planning models in part one of T1.6 (see "Memory extraction" below) |
| `get_notes(recipe_id)` | Not built as a tool: notes are read by code (`memory/store.py`) for the recipe page and the plan card, and no model reads them yet |
| `save_note` / `update_preference` / `save_rating` | Not built as tools (T1.6 part one): a separate extraction step writes them, see "Memory extraction" below |
| `save_dietary_rule(diner_id, rule)` | Not a model tool: the extraction step writes the user's own non-allergy rules, and an allergy only after the user confirms it (see "Memory extraction" below). Friends' rules are written from the diner card and the people page as before |
| `make_shopping_list(items)` | Not a model tool since T1.5 part 3c: the list is built by code (`planning/shopping.py`) behind the save endpoint, from the saved plan's dishes and today's inventory |
| `extract_recipe(text)` | Text → structured data (uses the currently configured extraction model) |
| `load_skill(name)` | Load a Skill's full instructions |

**Memory extraction (T1.6 part one; replaces the memory tools).** The chat graph calls each model from code and is not a free tool-calling agent, so the planned memory tools (`extract_memories`, `save_note`, `save_rating`, `update_preference`, `save_dietary_rule`) are replaced by a separate extraction step. The flow follows Mem0's (extract, compare with what is stored, then add / same / replace) and is implemented here, not by a library, so that every call goes through `llm/client.py` (counted in `llm_calls` and under the monthly cap) and every prompt is versioned and evaluated on its own. Design and decisions: `docs/superpowers/specs/2026-12-03-phase-1-t1-6-memory-design.md`; the evaluation: `docs/memory-evaluation-history.md`.

- **When it runs:** on every message the user typed (`extracts_memory` in `api/chat.py`), as a background job beside the turn's own route or reader call, one job per thread with one 20-second deadline (`memory/turns.py`). Not on button messages, "plan again" or the diner card's confirm; text typed as the answer to a pending question goes through `resume` and is not extracted. A failed, late or capped job is the same as no memory: nothing is written and the turn goes on (the task is not essential).
- **The call:** one structured call, task `memory`, prompt `memory_v2`, to the models of the `memory` task (`config/models.yaml`: OpenAI with Gemini as fallback). It sees the message (friends' nicknames replaced by labels, as for every call), the locale, the user's active taste preferences with their keys, the user's own rules, the dishes of the last 3 saved plans within 14 days, the dishes of the conversation's newest card in card order, and the last 3 exchanges of the conversation (for understanding only). It returns a list of items, each a `rating` (1-5), a `note`, a `preference` (action `add`, `same` or `replaces`, with the key of the listed preference) or a `rule` (one food, kind `allergy`, `restriction` or `dislike`), and `only_memory` (see the gate below). A request for this meal, a sentence about anyone else, and a diet word are not memory (a diet word is shown with the existing hint). Changed 2026-12-05 (memory_v3 plan, branch feat/phase-1-t1-6-memory-v3): the prompt is `memory_v3`. The context starts with today's date and weekday in the app's time zone (`app_time_zone`, environment `APP_TIME_ZONE`, an IANA name, default the machine's zone; it also sets each saved plan's `saved_on`), and lists under each listed dish its 5 newest notes with labels `n1`, `n2`, ...; a note item also carries `complaint` (true / false), `action` (`add`, `same`, `replaces`) and `target` (a label).
- **Which dish (code, `memory/apply.py`):** a recipe id from the listed dishes; else the single library title that equals the name (case folded); a deictic or empty name ("这个菜") means the card's dishes, else the recent dishes, and several candidates mean the user chooses. A name matching no single exact title goes to retrieval (library titles scored by character overlap after the dictionary's ingredient aliases are replaced by the ingredient's name; the top 5 at a score of at least 0.5, `memory/matching.py`) and then to the matching model (task `memory_match`, prompt `match_v1`), which names one candidate it is sure of, is unsure, or names none. Sure: the line shows what the user said next to the recipe's title; unsure or a failed call: the user chooses; none or no candidates (no model call): the dish is not found and nothing is written. Changed 2026-12-04 (commit 2b4216a): only an exact title is written at once; the titles that contain the name (a Latin name by whole word, with a trailing s/es plural, so "egg" matches "Eggs" but not "Eggplant"; a CJK name by containment) are candidates for the matching model, ranked, at most 5, even a single one. Changed 2026-12-05 (memory_v3 plan): when a name comes without an id, the listed dishes that fit it (aliases and character overlap, `listed_hits`) go to the matching model ahead of the library titles; an exact title is still the only match written at once.
- **What is written:** a rating replaces the recipe's `ratings` row; a note is added unless the recipe has an equal one; a preference `add` adds an entry, `same` updates `confirmed_at`, `replaces` marks the old entry replaced and adds the new one (a target that is not active becomes an add; a text equal to an active one is a restatement); a restriction or dislike rule is added to the user's own diner, or upgraded in place when a weaker rule on the same target exists, and is only "known" when an equal rule at least as strong exists. An allergy is never written by the extraction: it is offered ("记为过敏" / "不用"), naming a listed allergen or a dictionary ingredient, or, for any other food, a text restriction with an explanation. One `memory_writes` row records the decisions. Changed 2026-12-04 (commit edd0594): when the same turn's memory line holds a rule of the user's own (offered, confirmed, applied or known, not declined), the diner card marks that proposed rule `memory_line`, keeps its meal tick, hides its "存到档案" box and sends save false, so lasting storage is asked once, on the memory line; with no finished memory turn the card is as before. A failure while applying rolls back the row and the database writes; a Store write made before the failure is not rolled back. Changed 2026-12-05 (memory_v3 plan): a note is `add` (unless the dish has an equal one: known), `same` (nothing is written; the line says it was already there) or `replaces` (the target note's text and complaint marker change in place; undo restores the old text and marker, or its absence). A target that is not one of the dish's listed labels, or one an earlier item of the same message already used, makes the item an `add`.
- **What the user sees:** a memory line per decision, under the user's message, with undo, a dish chooser ("都不是" dismisses it; changed 2026-12-04, commits 2b4216a and a36c836: it shows every candidate: when the conversation has a card, only the card's dishes, as before; otherwise the recent plans' dishes grouped under the plan's date, a dish in two plans once under the newest), a known note shown as "这条笔记之前记过了：{title}——{text}" and the allergy offer's two buttons; endpoints under `/api/memory` (`api/memory.py`, `memory/lines.py`). Undo reverses exactly what the line wrote and is refused with 409 `memory_changed` when the memory changed since; a line that wrote nothing has nothing to undo. The recipe page (rating, notes), the plan card (note marker) and the people page (taste preferences, with a reminder on a preference not confirmed for 30 days, `keep` and delete, and a folded list of replaced ones) use the same Store functions; writes from those pages are not in `memory_writes`. Changed 2026-12-05 (memory_v3 plan): a `replaces` note shows "已更新笔记：{title}——{text}" with undo.
- **The memory-only gate (`only_memory`).** The prompt's `only_memory` says the message only states things to remember and asks nothing of the meal. When the extraction says so, wrote at least one decision and every decision is a rating, note or preference, a turn that the route or reader decided to plan or revise goes to the `other` node instead (`memory_gate` in `agent/graph.py`; rules and allergies change this meal, so they keep the planning path). The route and reader prompts are unchanged. The reply is the fixed "好的，记下了。" / "Got it." (changed 2026-12-04, commit 1cf6464: chosen by code from the line states: a dish choice waits → "记给哪道菜？请在下面选。", an allergy confirmation waits → "要记为过敏吗？请在下面确认。", both → "记给哪道菜、要不要记为过敏，请在下面选。", every line already known → "好的，之前已经记过了。", otherwise as before); when every decision was `not_found`, or a line was `not_found` and the others only stored before (`known`, `same`, `hint`) so nothing was written and nothing waits, it says the dish is not in the library (not_found takes precedence over the known reply); when the extraction found nothing the old fixed reply stays. A message with feedback and a request gets the memory lines and the plan.
- **The conflict question (task `memory_conflict`, prompt `conflict_v1`).** On a memory-only turn whose conversation has a plan card, the memory job also finds the card's dishes the memory goes against: a rating of 2 or lower on one (praise does not ask to swap a dish), or, for a preference (new, replacing or restated), the dishes a small model call (`conflict_v1`, no fallback, 8-second timeout) says clearly go against it. Before asking, code keeps only the dishes that have at least one replacement candidate (`with_replacements` in `memory/conflict.py`: a library recipe of the same dish type, not on the plan, that the shortlist's search keeps under the meal's current conditions, with no model call); a preference conflict also leaves out dishes the user added or kept by hand, while a low rating still asks about such a dish. When no dish is left the reply is only "好的，记下了。". Changed 2026-12-04 (commit 1cf6464): a note no longer asks; only a rating of 2 or lower and a preference conflict do. A "yes" goes through the reader as a normal follow-up. A failed conflict call means no question. Changed 2026-12-05 (memory_v3 plan, commit 6825da7): a complaint note written in this turn (added or replacing; not a `same` note, not a note with no marker) on a card dish asks to swap it like a rating of 2 or lower, under the same conditions (`asks_swap`, `memory/conflict.py`). This replaces the 2026-12-04 rule that notes never ask; a note that is not a complaint still asks nothing.
- **Not built in part one:** preferences in planning (part two: they go to the planner and the picker as soft text in new prompt versions, with planning evaluated with and without memory), category rules ("吃素"), memory about anyone but the user, expiry of preferences by time (a reminder instead), vector search over notes.

**Principle:** code handles calculation, comparison, and counting. The model understands the request, chooses tools, and organizes results. All models share one set of tool definitions (JSON Schema), which Phase 3 wraps as an MCP server. `save_recipe` runs as a graph node, and saving a plan is a button endpoint (plan 3c); both run only after user confirmation, and neither is a tool the model can call, so a model cannot skip the confirmation.

### 7.2 Skills (Model-Independent Implementation)

| Skill | Content |
|---|---|
| Meal design | Balance of meat and vegetables, number of dishes and soups, total time, cookware availability, preference for ingredients close to expiry |
| Fridge-clearing mode | Use only existing ingredients; seasoning substitutions are allowed |
| Shopping planning | What is missing, how much to buy, and merging into one list |
| Recipe import | Identify the source type, choose the extraction method, validate before saving |
| Ingredient substitution | Judge whether a substitution is common and what adjustments it needs |

**Implementation:** each Skill is a folder containing `SKILL.md` (name, description, instructions, examples). The system prompt contains only each Skill's name and one-line description. The model calls `load_skill(name)` when it needs the full content, which keeps context small through progressive loading. A plan revision keeps each model's context small too: the reader sees the current plan, the meal's conditions, the diners' anonymous rules and the conversation, but no recipes; the dish picker sees only the frame code built, the plan, the rules, the wish and a shortlist (see 7.3).

### 7.3 LangGraph Graph

**Interaction design:**

- Multi-turn conversation; plans can be revised.
- One meal is planned at a time (a number of dishes and soups).
- Actions that require user confirmation: **writing inferred preferences and notes, turning an allergy stated in conversation into an allergy rule, saving friends' dietary information, setting the diner list for a meal with several people, generating a shopping list, saving an imported recipe, and adopting an ingredient substitution**.
- Actions that do not require confirmation: **content the user states explicitly** (a rating, or "note that this dish needs less salt") is written directly, and the agent replies "Noted".

**Overall structure:**

```
User message → route_intent (a thread's first message; a message on a plan with dishes is read by read_follow_up instead, see subgraph A)
  ├─ Plan a meal / revise a plan (subgraph A)
  ├─ Import a recipe (subgraph B)
  ├─ Enter a dish manually (subgraph C)
  ├─ Substitute an ingredient (subgraph D)
  ├─ Rate a dish (T1.6: not a route; the memory extraction below writes the rating)
  └─ Manage or query inventory (tool calls)
→ memory extraction (T1.6 part one: a job beside each typed message, not a graph node; see 7.1): writes at once, shows a line with undo, and offers allergies for confirmation
→ END (wait for the next message)
```

**Subgraph A: meal planning and multi-turn revision**

```
parse_request ─key information missing→ [interrupt to ask, such as "How many people are eating?"]
  ─several diners→ [interrupt to select diners, see 7.6]
  → load_context (inventory snapshot, this meal's diner constraints, ratings, relevant notes; a one-meal avoidance such as "今天不想吃肉" is this meal's own hard rule, never a person's, and brings no diner card)
  → planner (LLM) ⇄ tools (may load_skill)
  → validate_plan (code check) ─fails→ return to planner with specific errors (at most N times)
  → present_plan → END
  ─an attempt ends with no answer (call limit)→ code picks the dishes from the shortlist, in its order, and checks them like any attempt
  ─no dish fits the taste wish ("想吃点海鲜")→ a plan for the other conditions; the reply says first that the wish was not met, with next actions that fit (import recipes; allow shopping when fridge-only)
  ─every attempt came back with no dish→ no plan; the reply says no dishes could be put together (never "0 dishes" as the reason)
Next turn, a typed message on a plan with dishes ("swap the second dish / make it spicier") → no route call: read_follow_up (LLM, one call, no tools: the current plan with its marks, the diners' anonymous rules, the meal's current conditions, the whole conversation; T1.5 part 3b-2) → a reading: change / new_meal / people / accept / other
  change → the request after the reading (code: the plan's request with the stated counts, the stated conditions, this meal's whole one-meal avoidance list and a stated wish; no parse call)
  → build_change (code, the frame; code checks, it does not interpret: named removals as drops or replacements, a locked dish only with a quote that is the user's own words from this message; dishes that break a diner rule, this meal's avoidance, stock, cookware or the time limit become replacements, a locked dish only for a rule or the avoidance; the dishes a taste wish touches, as the reader names them, become replacements, at most half of the unlocked dishes; a dish the user names is placed directly when it equals a library title, and otherwise the picker finds the dish the words mean; adds; without a stated count the plan's counts follow the change list: "茄子这道不要" drops the dish and the plan gets smaller, "换一个" replaces it, "再加一道" only adds; a stated count wins and is checked on the result)
  → pick_dishes (LLM, only when a new dish must be chosen or a choice of which dishes go must be made: fills each slot with a dish, or none, from a shortlist and at most two searches, and makes each bounded choice; a replacement may be of any type, the picker keeping the plan's balance unless the message suggests otherwise, and an added dish of a stated type is of that type; code checks it against the frame, the stated counts and validate_plan, at most one retry; a choice or add made for a new must-use ingredient no dish uses must bring a dish that uses it, and when none does the original dish stays or the add is not made, and the reply says once that the ingredient was not used; a slot the reader marks as only for the wish stays unfilled when the picker says the wish is not met; an empty or cut picker reply is asked again at once, and a change reading with a wish that changes nothing is read once more, within a turn budget, so a change turn makes at most 7 model calls) → present_change (a new version; what changed is written by code, then the reading sentence when the message was ambiguous, then the picker's note)
  ─part of the change cannot be done→ the rest is applied; an unfilled replacement keeps its dish, except one that breaks a diner rule or this meal's avoidance, which is removed; a named dish the picker finds nothing for (not in the library) or hidden by a hard condition (with the real reason) is not added; a taste wish that touches no dish changes nothing, and the reply says so; the reply says what could not be done and the card offers next actions for those parts only (nothing at all can be done: the plan stays as it was)
  ─the message is ambiguous→ it is acted on with its most likely meaning, and the reply says how it was read; a reference that matches no dish asks which dish was meant (the plan stays as it was)
  ─the change would leave no dish ("全都不要了")→ the plan stays as it was; a plain-text question asks whether to plan a new meal
  new_meal → parse_request → planned as a new request; people → parse_request with the plan line → the diner card (starts from the confirmed set) → build_change on the current plan (see below); other → the fixed reply, the plan unchanged
A one-meal avoidance on a follow-up ("今天不想吃肉") is part of the reading: the meal's whole avoidance list after the message, so a later message can take it back. Every dish of the plan that breaks it is replaced, locked dishes included, or removed when nothing fits; the replacement may be another kind of dish ("不想吃肉" may take a vegetable dish in a meat dish's place). The avoidance stays with the plan for later turns; a lasting rule ("我不吃肉") is read as people and goes to the diner card. Words about an amount ("不要这么多鸡蛋的") are a wish, not an avoidance.
After an early stop or a no-plan reply (no dishes to change), a message is routed: revise → parse_request with the plan line, the unstated fields filled from that request → planned from it; plan → planned as a new request. Without a plan in the conversation, revise is treated as plan; unsure is always treated as plan (no choice card since part 3b-2).
"Xiao Li is coming too / Xiao Wang isn't coming" → the reader reads people → parse_request → the diner card in its follow-up shape (it starts from the confirmed set, so nobody leaves without the user unticking them; a skipped card keeps the set) → build_change adjusts the current plan: dishes that break a rule of the new set are replaced, and the counts move by the difference between the default compositions of the old and new headcount (not applied when the message adds a dish or states counts); when more than half of the plan must change and some dish is unlocked, every unlocked dish is replaced instead (the plan is made again on the change path, no planner call) → present_change, hand edits and locks kept *(T1.5 part 3b-2, plan two)*
"This one is good": the button on the newest plan card (not a message; no model call, no graph node) saves through an endpoint → `meal_plans` and its items, and a shopping list draft built by code (the draft is edited and confirmed with the list endpoints, also while a run goes on) *(T1.5 part 3c)*. Typed words ("就这个了" in chat) the reader reads as accept → save_by_words (code, no model call): the same save steps (`save_newest`) inside the run, which already holds the thread's lock; the node commits the rows, then returns the saved fields; a conflict marks the newest card and blocks the save; the reply is fixed text and the list shows under the saved card. A change that also accepts ("就这个了，不过把汤去掉") only changes the plan, and its reply ends by saying to press the save button *(T1.5 part 3b-3a)*
"Plan again" (after resolving unknown allergens, 5.5) → reuse the previous parsed request (no route or parse call) → load_context → planner → … → present_plan
A fixed next-action button message ("允许购物", "少做几道菜", and the others, both languages) → no route, reader or parse call: code changes one field of the request of the card that offered the button (T1.5 part 3b-1b) → on a card whose plan was kept or whose change was done only in part: build_change again on the current plan with the changed request, re-running the parts not done (no reader call), then pick_dishes and present_change, hand edits and locks kept; on any other card (no plan, early stop, a failed new plan): planned from scratch with the changed request. A card saved before part 3b-1b keeps the old path: parse_request → planned from scratch
```

**Subgraph B: recipe import**

```
detect_source → extract (text: the configured extraction model; screenshot: vision LLM)
  → normalize → validate (Pydantic; flag missing main ingredients)
  → [interrupt to show the extraction result, editable] → save_recipe (with the original link)
  → record "extraction result vs. user correction" to build the evaluation set automatically
```

**Subgraph C: manual entry**

```
parse_manual → normalize → enrich (optional: taste tags, estimated duration, cookware)
  → [interrupt to confirm] → save_recipe (source: user entry)
```

**Subgraph D: ingredient substitution**

```
parse_substitution (such as curry beef: beef → chicken)
  → assess (load the "Ingredient substitution" Skill: is it common, what adjustments are needed, are there similar dishes in the library)
  → suggest: workable / workable with adjustments / not recommended, with reasons
  → [interrupt for the user's decision] → if adopted, save as a recipe variant or note
```

Web search to verify whether a substitution is common is not in Phase 1 and may be added later.

### 7.4 State Design

| Content | Location |
|---|---|
| `messages`, `constraints`, `current_plan`, `plan_versions`, `validation_errors`, `pending_action`, `loaded_skills`, `plan_diners` (this meal's diners and temporary guests' rules) | LangGraph checkpointer (one conversation) |
| Dish notes and taste preferences (substitution experience is not built) | LangGraph Store (across conversations; no vector index yet) |
| The memory result of a user message (its lines, the dish choices waiting, the offers) | `memory_writes`, shown as its own conversation item right under the user message it came from, keyed by that message's position (`user_index`); it is not a message of the checkpointer's `messages`, so no planning model reads it, and it shows again after a reload |
| Recipes (including variants), inventory, seasonings, cookware, diner profiles, allergies and dietary restrictions, ratings, saved plans and shopping lists | PostgreSQL business tables |

### 7.5 validate_plan Rules

**Assumptions:**

- Dishes in a plan **must come from the user's own recipe library**; dishes outside it are not recommended.
- Seasonings have a **default always-in-stock list** (salt, cooking oil, water, sugar, soy sauce, vinegar, and so on) that the user can edit. Only seasonings outside the list need separate entry.
- Dietary limits have two levels: **allergies and dietary restrictions are hard constraints**; **dislikes are soft preferences** (avoid where possible, rank lower, and warn when used).
- Only the rules of **the diners selected for this meal** are checked. If anyone has an allergy or dietary restriction, it applies to the whole table. For allergies, this is also because shared cookware and dishes carry a cross-contact risk.
- Cookware checks **consider only availability**, not two dishes competing for one pan at the same time, and compare by `cookware_id`.
- Duration is not required. It is checked only when the user **explicitly gives a time limit**; see H6.

**Hard constraints (a failure sends the plan back for replanning; the constraint satisfaction rate is calculated at this level):**

| ID | Rule |
|---|---|
| H1 | Fridge-only mode: each dish's main and secondary ingredients (except `optional`) must be in inventory and not at level "none", with matches following the ingredient hierarchy in 5.3. Seasonings are checked for availability only. Items in `always_in_stock` are assumed available. Unrecognized ingredients count as "not in inventory" (see 5.5) |
| H2 | No allergens or restricted ingredients of this meal's diners, and none of this meal's one-meal avoidances ("今天不想吃肉", for this meal only and never a person's rule; a word that means a whole kind of food, such as "肉", covers its whole dictionary category, which the model states). Allergy rules on a listed allergen are checked through the dictionary's `allergens[]`; rules on a specific ingredient and dietary restrictions are checked through `ingredient_id`, normalized names, and aliases. All checks include the ingredient hierarchy in 5.3. Variants are checked too. Unrecognized ingredients follow 5.5 |
| H3 | The user has all required cookware. Supplies such as plastic wrap or foil are not checked |
| H4 | The composition matches the requested number of dishes and soups (`meat dish` and `vegetable dish` count as dishes, and `soup` as soups) |
| H5 | No duplicates; each `recipe_id` must exist in the user's recipe library |
| H6 | When the user gives a time limit: a dish whose duration source is `stated` or `user` must not exceed it |

**Soft warnings (shown only; they do not fail the plan):**

| ID | Rule |
|---|---|
| S1 | The quantity may be insufficient (compared only when units match) |
| S2 | An ingredient this meal's diner dislikes is used; the warning says who |
| S3 | An ingredient close to expiry is unused (only when an expiry date was entered) |
| S4 | A low-rated dish was selected |
| S5 | Unbalanced selection (such as all meat dishes) |
| S6 | A vague amount meets "low" inventory; ask the user to take care |
| S7 | With a time limit: warn "duration is estimated and may exceed the limit" for `estimated` dishes and "duration unknown" for empty ones, and warn when the total duration clearly exceeds the limit (dishes can be cooked in parallel, so this is not a hard constraint) |
| S8 | When any diner's dietary limits are unconfirmed, warn "N diners have unconfirmed dietary limits". When a selected dish contains unrecognized ingredients, remind the user to check it themselves |

**Duration source (`time_source`):**

| Value | Source | With a time limit |
|---|---|---|
| `stated` | Written in the source recipe | Part of the H6 hard constraint |
| `user` | Entered or changed by the user | Part of the H6 hard constraint |
| `estimated` | Not in the source; estimated by the model at import | Can be selected with an S7 warning; dishes with known durations are preferred when otherwise equal |
| Empty | No estimate is available | Can be selected with an S7 warning and ranks lower |

Import confirmation shows the duration and its source. A changed duration becomes `user` by default, and the user can mark it `stated` when the source gives it, which also corrects an extraction that mislabeled a stated time. `estimated` is offered only while the model's own number is unchanged. A later "cooked this meal" feature could let the user record actual time.

**Manual plan edits:** the user can remove a dish from the plan card, or browse the recipe library and add one. After each edit, code reruns `validate_plan` and recomputes missing ingredients without calling a model, and the result is written to the conversation state (`current_plan`) so later turns can read it. A new message now changes the edited plan (T1.5 part 3b-1, see 7.3): a dish added by hand, and a dish whose conflict the user confirmed or kept, is locked: it leaves only when the user's words name it (code checks the reader's quote against them) or when it breaks a diner rule or this meal's one-meal avoidance, and its override stays with it while it is in the plan; the plan's dish count and categories, hand changes included, are the change's starting point, and only the message's drops, replacements, and additions or a stated count change them (parts 3b-1b and 3b-2). A change is a new model version, and later edits start a new manual version on top of it. A next-action button on a card whose plan was kept, or whose change was done only in part, changes the edited plan again; "plan again", a button on any other card, and a change in who eats still plan from scratch, without the edits. Edits live in the conversation state until the plan is saved (T1.5 part 3c), and the save copies the plan's edit log into `meal_plans.edits`; saving again in the same meal overwrites that row, and a new meal makes a new one. Every card action carries the `reply_id` of the card it acts on, and the dish edits and the save also the card's `version` the client showed (a hash of its dishes and overrides); a card that is not the newest, or a version the card no longer is (another tab edited it), is refused with 409 `stale_card`. A card action takes the thread's lock, which a run also holds (a message while the lock is held gets `thread_busy`). Save checks the card again against today's data: a new conflict blocks the save and marks the card, a card that passes is not rewritten, and a dish that left the library is dropped from the card before the save goes ahead. The shopping list is edited with its own endpoints, which use a row lock instead of the thread lock, so a list stays editable during a run; every write sends the list's revision (`rev`) it was built on, and one built on a list changed since (another tab, or a re-save) is refused with 409 `stale_list` and writes nothing. A generated line leaves only through `removed_keys`, a hand-added line (`u:` key) leaves by omission, and the client cannot change a line's parts, shortfall, group or key. "Restore the model's plan" brings back the model's last version (a revision included, with that version's locks and overrides) and checks it again against today's data. The user can also add, remove, and change items when confirming the shopping list.

| Rule | When the user adds a dish that breaks it |
|---|---|
| H2 | Show which diner and which allergen or restriction is affected, or, for a one-meal avoidance, that it breaks this meal's wish (no person is named). The dish is added only after the user confirms again. A dish with an ingredient of unknown allergens (see 5.5) is handled the same way when any diner has an allergy: the prompt names the ingredient and offers to resolve its allergens |
| H1, H3 | Allowed with a warning. Missing ingredients go on the shopping list |
| H4 | Allowed. The edited plan is what counts |
| H5 | Not allowed |

**Edit log:** `meal_plans.edits` records each manual edit: the action, `recipe_id`, time, and any rule overridden, identified by `diner_id` and allergen or ingredient, never by name. A dish with a confirmed H2 override is not sent back for replanning or silently replaced by later validation. For a rule conflict, the override covers only that diner and rule, so a new conflict, including one from a diner added later, asks again. A confirmation for an ingredient of unknown allergens covers the dish for the whole plan: it is not asked again for anyone, including diners who join later, whose known allergens H2 still checks. The log is used to review overrides and to analyze how often users change model plans. It does not change preferences by itself; any preference inferred from it goes through the usual user confirmation.

**Planning metrics:** computed only on plans as the model produced them, before manual edits:

- Constraint satisfaction rate = the share of plans that pass all hard constraints on the first attempt (dishes code picked because the planner gave no answer never count as a first-attempt pass);
- Final pass rate = the share of plans that pass within N retries;
- Average number of retries.

### 7.6 Meals for Several People

**Principle:** the user's own information is stored long term. Other people's information applies only to the current meal by default and enters a friend profile only if the user chooses to save it. A saved friend's rules take effect only when the user selects that friend.

| Type | Location | When it applies |
|---|---|---|
| The user | `diners` and `dietary_rules` | By default; can be deselected if the user is not eating this meal |
| Saved friends | `diners` and `dietary_rules`, nickname only | Only when selected as a diner for this meal |
| Temporary guests | This plan's `plan_diners`; `constraints` stores only anonymous rules | This meal only; no friend profile is created |

**Selecting diners:**

- When one person is eating, plan directly without asking and without mentioning friends. The one exception: when the user states a new rule about themselves, or a diet word such as "我吃素", the card appears with only the user's row, so the proposed rule or the diet-word hint is seen.
- When several people are eating, use an interrupt to show a selection card. The card lists each person's rules, which the user can edit on the spot.
- The user is selected by default; saved friends named in the conversation are preselected; other friends are not selected.
- The card lists all saved friends, sorted by the most recent saved plan that included them (by name until saved plans exist).
- Saved friends' names are matched by local code against nicknames and are not sent to a model for recognition. An occurrence inside a longer food name or recipe title ("鱼" in "鱼香肉丝") is not a match, and the people page warns when a nickname looks like a food word. Code writes the constraints after the user confirms the final list.
- The card shows the total number of people, prefilled from the request and editable; it never falls below the people selected and added. When fewer people are selected than the total, ask whether the rest have dietary limits, with the options "No / Yes, I'll enter them / Not sure". "Not sure" allows planning to continue with an S8 warning.
- One card holds all of it: the selection, the people not yet matched, and the save choices, so the user is not asked several times in a row.
- The confirmed diners carry over in the conversation. A later request reuses them without the card until it states a change in who eats or how many (a new friend or guest, a new rule, or a headcount different from the one stated when the card was confirmed, "only me" included). When confirmed diners include anyone besides the user and the request's reading says nobody else eats (no one else mentioned, no guest, no friend named, no headcount above 1), that is also a change, even without a stated number (decided by the user, 2026-11-19). Any such change shows the card again, and confirming it replaces the diners; they are never cleared silently. "Plan again" reuses them without the card. A conversation whose confirmed diners include a friend deleted since then shows the card again, "plan again" included.

**Saving friend information:** when the user mentions a new friend's rule, ask once, with the options "Use for this meal only (default) / Save to friend profiles", and remind the user to get the friend's agreement before saving. After "Use for this meal only", do not ask again in this conversation. Rules the user states in the chat, for anyone including the user, are proposed on the card and apply to this meal only by default (they stay with the confirmed diners for the rest of the conversation); saving to the profile is a choice per person. Diet words ("吃素", "vegetarian") are not accepted as rules: the card and the people page show a hint to add the ingredients the person does not eat one by one. The friend profile page supports viewing, editing, and deleting, and deleting a person also deletes their rules.

**Deleting a friend:** in one transaction, code deletes the person and their rules, and removes their `diner_id` and related allergen and rule details from `meal_plans.constraints` and `meal_plans.edits`.

- Saved plans stay. Their dishes, shopping lists, and total headcount do not change. In every saved plan, the person's `diner_id` leaves `constraints.diner_ids`, their rules leave `constraints.guest_rules`, and the edit log keeps each entry's action, dish and time but drops the overrides of their rules (`strip_diner` in `agent/saving.py`, called by the delete endpoint). The plans view (date, total headcount, dishes and the list state) names no diner and shows no diner-related field, so nothing is shown in the person's place and there is no "deleted diner" wording.
- The delete dialog says that related conversations may still contain this friend's information and links to conversation deletion. Conversations are not cleaned automatically, because their content cannot be scrubbed reliably.
- If an open conversation's plan includes a deleted diner, code asks the user to confirm again who is eating this meal. It must not silently drop the person, because their limits would then stop applying without notice.

**Changes mid-conversation:** when someone is added, rerun `validate_plan` and replace only the dishes that break the rules. When someone is removed, the plan shrinks or grows only by the difference of the default counts (for example 4 to 2 people drops the soup), and dishes the user kept stay. *(T1.5 part 3b-2, plan two: a change in who eats is confirmed on the diner card, which starts from the confirmed set, and then adjusts the current plan; see the change path above.)*

**Conversation records:** temporary guests' information does not enter friend profiles, but what the user said stays in the checkpointer's conversation records. Saved friends' nicknames are replaced with codes before model calls, but anonymity cannot be guaranteed for temporary guests' names. The product must therefore provide conversation deletion and explain in the UI how conversations are kept and that their content may be sent to the model provider.

**Public demo:** a separate deployment with its own database, which holds only hand-written or licensed sample data and none of the real instance's data. Visitors share that database. Each browser session has its own `thread_id`, so visitors cannot see each other's conversations. Visitors can plan and revise meals, but cannot change shared recipes, inventory, or dictionaries. Import can show an extraction result but does not save it, so no source text or images are stored. Long-term memory writes are off, friend profiles are not available, and the database is reset on a schedule.

**Scope:** Phase 1 supports rules and filtering for several diners. Ratings still record only the user's own scores.

---

## 8. Evaluation

| Target | Metrics |
|---|---|
| Ingredient extraction | Ingredient name F1 (primary metric); amount accuracy (only for lines whose source gives a number: weights, volumes, counts, and household measures, with the number and unit both right); amount type accuracy (whether vague amounts are `vague` and absent amounts are `missing`); **fabrication rate** (the share of outputs with a number where the source has no amount); valid JSON rate |
| Planning | Constraint satisfaction rate (hard constraints); preference adherence rate (LLM as judge); average number of retries |
| Cost and performance | Cost per item, latency, vLLM throughput |
| Video approaches (Phase 3) | F1, cost, and latency comparison across approaches |

**Evaluation set source:** from Phase 0, the user reviews and corrects each import's extraction result, which builds human labels naturally. Phase 2 completes the set to 100-200 items, which are not used for training; prefer self-written or licensed content. The evaluation set **must include Chinese and English recipes**, and metrics are reported separately by language. Evaluation data is not uploaded to the repository (see Section 3). Evaluation runs continuously from Phase 0. CI has no access to the evaluation data and does not run this evaluation.

**Regression gate:** the gate runs manually on the local machine after changes to prompts, models, or graph structure, because it calls real models and has a cost.

- Scripts and gate logic live in the repository. The extraction evaluation set (from real recipes) and baseline scores live in `backend/data/`, with a private backup outside Git. The fictional planning scenarios live in the repository (`backend/eval_data/planning/`, see Section 3).
- The script compares new scores with the baseline, allows a tolerance for normal model variation, reports pass or fail, and exits with a non-zero code on failure.
- The baseline records the evaluation set's version or hash. If the set has changed, the script reports the difference instead of a pass or fail, and the user confirms a new baseline.
- CI tests the score calculations and pass or fail logic with fictional data and mocked responses. This verifies the script, not model quality.

**Three layers of verification:**

| Layer | What it checks | When it runs | Calls a real model |
|---|---|---|---|
| Unit tests | Whether code logic such as `validate_plan` is correct, including whether it rejects known-bad plans | Locally before each commit, and in CI on pull requests to `main` | No |
| Runtime validation | Whether this generated plan satisfies hard constraints; if not, it goes back for replanning | Every planning run | Yes |
| Model evaluation | First-attempt pass rate, final pass rate, and average retries on fixed requests and inventories | Locally, after changing prompts, models, or graph structure | Yes |

Passing evaluation does not prove the validator is bug-free, so generated results must be spot-checked by a person regularly. Whether preferences are met is scored by an LLM judge, and the score is for reference only. Evaluation costs count toward `llm_calls` and the monthly cap.

---

## 9. Fine-Tuning Plan

### 9.1 Hardware

- Local: RTX 4060 Ti **8GB** (WSL Ubuntu). Suitable for coding, debugging, QLoRA training on 1.5B, and vLLM deployment of 1.5B.
- **Google Colab:** the free tier is usually a T4 16GB (not guaranteed). It can train 1.5B-3B, and Unsloth can run 7B-8B QLoRA. Paid tiers offer L4 and A100.
- Alternatives: Kaggle (T4, about 30 hours per week) and AutoDL (4090, billed hourly).

### 9.2 Starting Configuration for 1.5B (Local 8GB)

- Unsloth (or LLaMA-Factory), loaded in 4-bit (QLoRA).
- LoRA r=16, alpha=32, applied to all linear layers.
- Sequence length 1024 (measure the data's token lengths first).
- Batch size 2 with 8 gradient accumulation steps; gradient checkpointing on.
- Use **bf16** on the 4060 Ti. Colab's T4 **does not support bf16, so use fp16**.
- 2-3 epochs.
- If VRAM runs out: first reduce sequence length, then reduce batch size and increase gradient accumulation, and finally switch to a smaller model.

### 9.3 Colab Notes

- Keep checkpoints and datasets on Google Drive so training can resume after a disconnect.
- Put install commands in the first cell and pin versions.
- Clean up the training notebook and add it to the repository (such as `notebooks/finetune_qwen.ipynb`). Clear outputs before committing to avoid including data samples.

### 9.4 Experiment Matrix

| Approach | Where it runs |
|---|---|
| API baseline (OpenAI and Gemini small models, few-shot) | API |
| Qwen 1.5B, untuned | Local |
| Qwen 1.5B + QLoRA | Local |
| Qwen 3B + QLoRA | Colab |
| Qwen 7B + QLoRA (optional) | Colab or AutoDL |

### 9.5 Data

- Evaluation set: 100-200 human-labeled items, not used for training.
- Training set: synthesized through APIs, keeping 2,000-5,000 items after quality checks. Check provider terms first, and use only providers that allow their output to be used to train other models.
- Quality checks: Pydantic format validation, deduplication (vector similarity or MinHash), spot checks with an LLM judge, and human sampling. The key rule is that if the source has no amount, the output must not contain one.

---

## 10. Open Items

- [ ] JSON Schema for each tool.
- [ ] Synthetic data design (seed sources, diversity, difficulty distribution, quality rules).
- [ ] Phase 2 task breakdown and Qwen version choice.

---

## 11. Task Breakdown (Phases 0 and 1)

Estimates assume 4-6 hours per day, with 1 day ≈ one working day. They are only estimates; Phases 0 and 1 total 27.5-35 days. Each task follows the Superpowers process: plan → test first → implement → review → commit.

### Phase 0: Data Foundation (11-14.5 days)

| ID | Task | Deliverable / done criteria | Estimate |
|---|---|---|---|
| T0.1 | Repository skeleton | Private GitHub repository `mine-my-dinner`; backend (FastAPI) and frontend (Next.js with internationalization configured) in one repository; docker-compose starts PostgreSQL + pgvector; `.gitignore` (including `.env` and `data/`), `.env.example`; pytest runs; minimal CI runs unit tests on pull requests to `main`, with no real model calls or evaluation data | 1-1.5 days |
| T0.2 | Database tables and migrations | Create the tables in 5.3 (Alembic migrations, with the vector dimension set per Section 3); **bilingual ingredient dictionary seed data** (about 200 common ingredients with Chinese and English names and aliases, category, `stock_mode`, and `parent_id`; may be generated by an LLM and then checked by a person); the fixed allergen list and ingredient allergen tags (never null for seed entries); cookware dictionary seed data; default always-in-stock list; automatic creation of the user's own `diners` record | 1.5-2 days |
| T0.3 | Multi-model call layer | Implement the model factory, unified calls, capability registry, per-task model selection, and automatic failover per 3.1; pre-call and post-call hooks for nickname replacement and restoration, which T1.4 fills in; embedding calls with no failover; **write every call to `llm_calls` and enforce the monthly cap**; unit tests use mocked (or recorded) responses, plus one smoke script with real calls | 1.5-2 days |
| T0.4 | Extraction format and normalization | Pydantic models (recipes with `lang`, `dish_type`, `time_min`, `time_source`, `servings`, `tags`, `steps_summary`; ingredients with `amount_type`, `role`, `optional`; cookware); extraction prompt v1; normalization (dictionary + alias matching, flagging unmatched ingredients and cookware) | 1 day |
| T0.5 | Import sources | Pasted text; web page text (a single public link from the user, extracting the main text, respecting robots.txt, prompting to paste on failure); screenshots (vision model); batch text file import. All store the source type and link | 1-1.5 days |
| T0.6 | Review and save | Backend API and minimal frontend page: show extraction results, allow edits, and confirm saving; mark unrecognized ingredients, which can be linked to existing ingredients or become user-created dictionary entries, with model-suggested allergens confirmed or left unknown per 5.5; handle unmatched cookware per 5.5; warn when a dish contains the user's own allergens; compute the recipe embedding on save, keeping the recipe and queuing a retry if the call fails; write `extraction_logs` (model output vs. user correction) | 1.5-2 days |
| T0.7 | Inventory, cookware, always-in-stock items, and diner management | CRUD APIs and pages; optional expiry date; manage the user's own allergies (selected from the fixed list or set on a specific ingredient) and dietary restrictions; friend profiles can be viewed, edited, and deleted; a recipe library page for browsing, searching, viewing, editing, and deleting dishes (see 5.3), recomputing the embedding after an edit; management of user-created dictionary entries, including resolving unknown allergens per 5.5 | 2-2.5 days |
| T0.8 | Import real data | Import and review 30-50 real recipes, including both Chinese and English recipes, and start building the evaluation set | 1 day |
| T0.9 | Extraction evaluation script | Export reviewed results from `extraction_logs` to local evaluation data; compute ingredient name F1, amount accuracy, amount type accuracy, fabrication rate, and valid JSON rate, separately by language; report cost per item and latency from `llm_calls`. Data does not enter the repository | 0.5-1 day |

**Phase 0 acceptance:** 30-50 real recipes are imported, the evaluation set has started, and the extraction evaluation script outputs metrics locally.

### Phase 1: Agent (16.5-20.5 days)

| ID | Task | Deliverable / done criteria | Estimate |
|---|---|---|---|
| T1.1 | Deterministic tools | Implement the tool functions in 7.1, with full unit tests for `compute_missing`, `check_cookware`, and `search_recipes` (vector search + filters, excluding dishes the diners cannot eat, `exclude_recent_days`), covering the ingredient hierarchy and unknown allergens | 1-1.5 days |
| T1.2 | `validate_plan` | Implement all of H1-H6 and S1-S8, tested with constructed plans, inventories, and multi-diner scenarios, including the unrecognized-ingredient rules, null `allergens[]`, the ingredient hierarchy, and confirmed H2 overrides | 1 day |
| T1.3 | LangGraph skeleton | State definition, `route_intent`, PostgreSQL checkpointer; multi-turn conversations can resume | 1 day |
| T1.4 | Subgraph A: planning | `parse_request` (interrupt to ask when information is missing) → `load_context` → planner ⇄ tools → `validate_plan` retry loop → `present_plan`; rank candidates by preference, dislikes, rating, inventory, expiry, and duration source; exclude recently eaten dishes only when the request asks for it; report dishes left out for unknown allergens and let the user resolve them per 5.5; use an interrupt to select diners and handle headcount mismatches; match saved friends' nicknames locally, replace them with codes before model calls, and restore them in responses; build a minimal planning evaluation (5-10 scenarios) | 2.5-3 days |
| T1.5 | Plan revision and shopping list | Plan revision (since part 3b-2: one reading of the follow-up, a frame built in code, and a dish picker) and plan versions; revalidate when diners change and replace only dishes that break the rules; save the accepted plan (part 3c: a button on the card and an endpoint, one row per meal; typed saving in plan 3b-3); build the shopping list in code (missing lines, exact shortfalls, one line per ingredient, grouped by category) as a draft the user edits and confirms; APIs for manual plan and shopping list edits, their validation, and the edit log (see 7.5) | 1.5-2 days |
| T1.6 | Memory | **Part one (built on feat/phase-1-t1-6-memory):** a separate memory extraction on each typed message (see 7.1) writes ratings, dish notes and taste preferences from the chat, and the user's own non-allergy rules directly; an allergy is offered and the user confirms it; every write shows as a line under the message with undo, and a dish that cannot be told is chosen by the user; the Store (`PostgresStore`) holds notes and preferences and `memory_writes` (migration 0012) the record; memory-only messages do not re-plan and may ask whether to swap a conflicting dish; the recipe page shows rating and notes, the plan card a note marker, the people page the taste preferences with a 30-day reminder; deleting a recipe deletes its notes and deleting a friend cleans saved plans (see 7.6); the extraction has its own evaluation (`docs/memory-evaluation-history.md`). **Part two (not built):** taste preferences given to the planning models as soft text (new `planner` and `pick` prompt versions) and planning evaluated with and without memory; category rules ("吃素"), substitution experience and vector search over notes stay open. Asking whether to save a friend's information is unchanged from plan 2b | 1.5 days planned for the original scope; part one went well beyond it and its actual days were not tracked; part two is not estimated |
| T1.7 | Skills | `SKILL.md` for each Skill; the `load_skill` tool; the system prompt contains only Skill names and descriptions | 0.5-1 day |
| T1.8 | Subgraphs B, C, and D | Import through the graph (interrupt for review); manual entry; ingredient substitution (suggestion, user decision, saved variant) | 2.5-3 days |
| T1.9 | Chat UI | Next.js chat page: streaming output, confirmation buttons during interrupts, diner selection card, and plan and shopping list display with manual editing; the permanent allergen notice from 5.5; a page for viewing recent saved plans and their shopping lists; the conversation history list (a way to reopen and pick an earlier conversation); a view of dishes left out for unknown allergens, with a way to resolve them; conversation deletion (it keeps the conversation's saved plans and confirmed lists and deletes its unconfirmed list drafts) and an explanation of how conversations are kept and that their content may be sent to the model provider; the delete-friend dialog's warning about conversations and its link to conversation deletion; **Chinese and English UI switching**, with the agent replying in the user's language. Delivered on feat/phase-1-t1-9-conversation-history: the `conversations` table (migration 0010) and `GET/PATCH/DELETE /api/conversations[/{id}]`; `GET /api/saved-plans`, `GET /api/saved-plans/{id}/list` and `DELETE /api/saved-plans/{id}` (only once the conversation is gone); a ChatGPT-style sidebar (new conversation, plans and lists, conversations grouped by day, rename, delete, a note on how conversations are kept); the plans-and-lists view; conversation deletion as described above (a confirmed list edited afterwards counts as a draft; deleting a saved plan removes its items and list and it no longer counts as recently cooked); the plan card's "N others have no limits" line when the diner card answered no limits; the delete-friend hint linking to the conversation list. The view of dishes left out for unknown allergens shipped earlier on the plan card (plan 2b). Delivered on feat/phase-1-t1-9b-ui-polish: design tokens (type, spacing, radius, colours) and shared component classes in style files split by area, with light and dark mode following the system and a development-only style overview page; one notice component (info, warning, error, success; boxed or inline) and five button kinds in two sizes; inline confirmations in place of confirmation boxes; a floating dictionary search dropdown; the saved-plan and shopping-list fixes (a card equal to the saved plan counts as saved, `shopping_lists.ever_confirmed` in migration 0011 with the list's status badges, a stale-list refusal drops the queued confirm, a cleared amount is not an edit, English unit plurals, the saved dishes named on an edited saved card, the diner card's typed total); one notice per refusal, a connection-failed notice, and a 180 s proxy idle timeout for chat streams; the inventory add area opened by a button. Still open: the T1.9b items left in `phase-1-carryover.md` (keyboard and focus, phone widths) | 2.5-3.5 days |
| T1.10 | Planning evaluation | Expand the minimal evaluation from T1.4 to 30-50 test requests with varied inventory scenarios; metrics: constraint satisfaction rate, final pass rate, average retries, preference adherence rate (LLM as judge), and cost and latency from `llm_calls`; **compare DeepSeek, OpenAI, and Gemini as planning models**; implement the local regression gate from Section 8 for extraction and planning | 2 days |
| T1.11 | Wrap-up and publication | README, architecture diagram, LICENSE, a check of the full history for secrets, cleanup of secrets and private data, and making the repository public | 0.5-1 day |

**Phase 1 acceptance:** fridge-only and shopping-allowed planning, multi-turn revision, manual plan edits, meals for several people, memory reads and writes, and all four subgraphs work; the permanent allergen notice appears wherever 5.5 requires it; planning evaluation has numbers; the repository is public.

**Note:** web import handles only a single public link from the user, with no batch scraping and no bypassing of login or anti-scraping measures.
