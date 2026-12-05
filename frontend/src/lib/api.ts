// Values mirror backend/minemydinner/constants.py.
export const LANGUAGES = ["zh", "en"] as const;
export const DISH_TYPES = [
  "meat dish",
  "vegetable dish",
  "soup",
  "staple food",
  "snack",
  "dessert",
  "other",
] as const;
// "spoon" is a spoon whose size the source does not state.
export const UNITS = [
  "g",
  "ml",
  "piece",
  "stalk",
  "tablespoon",
  "teaspoon",
  "spoon",
] as const;
export const AMOUNT_TYPES = ["exact", "count", "spoon", "vague", "missing"] as const;
export const ROLES = ["main", "secondary", "seasoning"] as const;
export const CATEGORIES = [
  "vegetable",
  "fruit",
  "mushroom",
  "meat",
  "seafood",
  "egg and dairy",
  "soy product",
  "staple food",
  "nut",
  "seasoning",
  "other",
] as const;
export const STOCK_MODES = ["availability", "count", "level"] as const;
export const ALLERGENS = [
  "crustaceans",
  "shellfish",
  "fish",
  "egg",
  "milk",
  "peanut",
  "tree nut",
  "soy",
  "wheat",
  "sesame",
] as const;

export type Lang = (typeof LANGUAGES)[number];
export type DishType = (typeof DISH_TYPES)[number];
export type Unit = (typeof UNITS)[number];
export type AmountType = (typeof AMOUNT_TYPES)[number];
export type Role = (typeof ROLES)[number];
export type Category = (typeof CATEGORIES)[number];
export type StockMode = (typeof STOCK_MODES)[number];
export type Allergen = (typeof ALLERGENS)[number];
export type TimeSource = "stated" | "user" | "estimated";

export type IngredientLine = {
  raw: string;
  name: string;
  amount: number | null;
  unit: Unit | null;
  amount_type: AmountType;
  role: Role;
  optional: boolean;
  /** Lines sharing a value are alternatives: one of the group is required. */
  choice_group: number | null;
  ingredient_id: number | null;
  /** Sent on save: remember the name as an alias of the linked entry. */
  remember_link?: boolean;
  /** The linked entry's own names, for display only; the server does not read them. */
  linked_name_zh?: string | null;
  linked_name_en?: string | null;
};

export type Provenance = {
  input_text: string;
  model_output: Record<string, unknown>;
  model_name: string;
  prompt_version: string;
};

type RecipeFields = {
  lang: Lang;
  title: string;
  dish_type: DishType;
  time_min: number | null;
  time_source: TimeSource | null;
  servings: number | null;
  tags: string[];
  steps_summary: string | null;
  ingredients: IngredientLine[];
  /** Consumables such as plastic wrap: a reminder, never checked when planning. */
  supplies: string[];
  source_type: string;
  source_url: string | null;
};

export type RecipeDraft = RecipeFields & {
  cookware: { name: string; cookware_id: number | null }[];
  provenance: Provenance;
  /** How many recipes the model saw in the input; absent on drafts queued before it existed. */
  recipe_count?: number;
  /** Screenshots of a screenshot import, held in the browser until the recipe is saved. */
  images?: File[];
};

export type RecipeWrite = RecipeFields & {
  cookware_ids: number[];
  provenance: Provenance | null;
};

export type BatchItem = { index: number; draft: RecipeDraft | null; error: string | null };

export type DictionaryEntry = {
  /** How many recipes use the entry; sent by the dictionary list routes. */
  dish_count?: number;
  id: number;
  name_zh: string | null;
  name_en: string | null;
  aliases_zh: string[];
  aliases_en: string[];
  source: string;
};

export type IngredientEntry = DictionaryEntry & {
  /** The user's own wordings; only meaningful on built-in entries. */
  user_aliases_zh: string[];
  user_aliases_en: string[];
  category: Category;
  stock_mode: StockMode;
  allergens: Allergen[] | null;
  parent_id: number | null;
};

export type IngredientCreate = {
  name_zh: string | null;
  name_en: string | null;
  category: Category;
  stock_mode: StockMode;
  allergens: Allergen[] | null;
};

export type IngredientUpdate = IngredientCreate & { aliases_zh: string[]; aliases_en: string[] };

export type CookwareCreate = { name_zh: string | null; name_en: string | null; owned: boolean };

export const STOCK_LEVELS = ["plenty", "low", "none"] as const;
export const RULE_TYPES = ["allergy", "dietary restriction", "dislike"] as const;
export type StockLevel = (typeof STOCK_LEVELS)[number];
export type RuleType = (typeof RULE_TYPES)[number];

/** A draft or a saved recipe, as the review form edits it. */
export type EditableRecipe = Omit<RecipeDraft, "provenance"> & { provenance: Provenance | null };

export type SavedRecipe = RecipeFields & {
  id: number;
  cookware: { name: string; cookware_id: number | null }[];
  cookware_ids: number[];
  source_text: string | null;
  images: RecipeImage[];
  embedded: boolean;
  created_at: string;
  /** The user's rating, 1 to 5; null or absent when not rated. */
  rating?: number | null;
};

export type RecipeImage = { file_name: string; mime_type: string; position: number };

export type CreatedRecipe = {
  id: number;
  embedded: boolean;
  log_id: number | null;
  /** Names not remembered because another entry already owns them. */
  alias_conflicts?: string[];
};

export type RecipePage = { items: SavedRecipe[]; total: number; page: number };

export type EntryRef = { id: number; name_zh: string | null; name_en: string | null };

export type InventoryRow = {
  ingredient_id: number;
  name_zh: string | null;
  name_en: string | null;
  stock_mode: StockMode;
  count: number | null;
  level: StockLevel | null;
  grams: number | null;
  expires_on: string | null;
  updated_at: string;
};

export type InventoryWrite = {
  ingredient_id: number;
  count: number | null;
  level: StockLevel | null;
  grams: number | null;
  expires_on: string | null;
};

export type Diner = {
  id: number;
  display_name: string;
  is_self: boolean;
  /** The nickname is short or also an ingredient name, so planning may misread it (spec 5.5). */
  nickname_warning?: boolean;
};

export type Rule = {
  id: number;
  diner_id: number;
  rule_type: RuleType;
  allergen: Allergen | null;
  ingredient_id: number | null;
  ingredient_name_zh: string | null;
  ingredient_name_en: string | null;
  text: string | null;
};

export type RuleWrite = {
  rule_type: RuleType;
  allergen: Allergen | null;
  ingredient_id: number | null;
  text: string | null;
};

/** What the model suggests for a new entry; each part is null when it gave no valid value. */
export type EntrySuggestion = {
  suggested: Allergen[] | null;
  category: Category | null;
  stock_mode: StockMode | null;
};

export type Unresolved = {
  entries: { id: number; name: string; dish_count: number }[];
  unmatched: { name: string; dish_count: number }[];
};

export type AllergyCheck = {
  conflicts: { line_name: string; allergen: Allergen | null; ingredient_id: number | null }[];
  unknown: string[];
};

/** An error the UI can explain through `errors.<code>`. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    readonly suggestPaste: boolean = false,
    readonly body: Record<string, unknown> = {},
  ) {
    super(code);
  }
}

/** The text the Next.js rewrite proxy (and the backend, as text/plain) sends with a bare 500. */
const PROXY_FAILURE_TEXT = "Internal Server Error";

/**
 * True when a response without an API code means the request never reached the backend.
 * The Next.js rewrite proxy answers a request it could not pass on (backend down, connection
 * reset, its `proxyTimeout` of 180 s in next.config.ts) with a 500 whose body is "Internal Server Error" and which has no
 * Content-Type (`next/dist/server/lib/router-utils/proxy-request.js`). The backend's own 500
 * (Starlette's `ServerErrorMiddleware`, or uvicorn) has the same text but always says
 * text/plain, so it keeps the generic error. A 502, 503 or 504 without a code comes from
 * another proxy in front of the app.
 */
function neverReached(response: Response, text: string): boolean {
  if (response.status === 502 || response.status === 503 || response.status === 504) return true;
  return (
    response.status === 500 && !response.headers.has("content-type") && text.trim() === PROXY_FAILURE_TEXT
  );
}

/** The error a failed response stands for; shared by every helper that calls the backend. */
export async function responseError(response: Response): Promise<ApiError> {
  const text = await response.text().catch(() => "");
  let body: Record<string, unknown> = {};
  try {
    const parsed: unknown = JSON.parse(text);
    if (parsed !== null && typeof parsed === "object" && !Array.isArray(parsed)) {
      body = parsed as Record<string, unknown>;
    }
  } catch {
    // Not JSON: no API code.
  }
  if (typeof body.code === "string") {
    return new ApiError(response.status, body.code, body.suggest_paste === true, body);
  }
  if (neverReached(response, text)) return new ApiError(0, "network");
  return new ApiError(response.status, "unknown", false, body);
}

/** `fetch`, with a request that never reaches the backend thrown as `ApiError(0, "network")`. */
export async function fetchOrFail(path: string, init: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new ApiError(0, "network");
  }
  if (!response.ok) throw await responseError(response);
  return response;
}

async function request<T>(path: string, init: RequestInit): Promise<T> {
  const response = await fetchOrFail(path, init);
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

function postJson<T>(path: string, data: unknown): Promise<T> {
  return request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

function postForm<T>(path: string, form: FormData): Promise<T> {
  return request<T>(path, { method: "POST", body: form });
}

function sendJson<T>(method: "PUT" | "PATCH", path: string, data?: unknown): Promise<T> {
  return request<T>(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: data === undefined ? undefined : JSON.stringify(data),
  });
}

const get = <T>(path: string) => request<T>(path, { method: "GET" });
const remove = (path: string) => request<void>(path, { method: "DELETE" });

function query(params: Record<string, string | number | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "") {
      search.set(key, String(value));
    }
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

/** One candidate dish of a rating or note line that waits for the user's choice. */
export type MemoryCandidate = {
  recipe_id: number;
  title: string;
  /** The saved plan's date (ISO) of a recent dish; absent on items stored before the chooser grouped dishes. */
  saved_on?: string | null;
  /** The dish is on the conversation's card; absent on items stored before the chooser grouped dishes. */
  on_card?: boolean;
};

/**
 * One line of a memory item (backend memory/apply.py decisions). Which fields are set depends
 * on `kind` and `state`; the kinds are rating, note, preference, rule, allergy and diet_word.
 */
export type MemoryLine = {
  index: number;
  kind: string;
  state: string;
  title?: string;
  /** The dish a rating or note line is about, once it is known (not on a line that waits for a choice). */
  recipe_id?: number;
  score?: number;
  text?: string | null;
  /** The user's name for the dish, when the matching model picked the recipe. */
  said?: string;
  candidates?: MemoryCandidate[];
  dish?: string;
  action?: "add" | "same" | "replaces";
  replaced_text?: string | null;
  /** A note line: whether the note is a complaint about the dish; null when the model did not say. */
  complaint?: boolean | null;
  rule_type?: string;
  shown?: string;
  upgraded_from?: string | null;
  target?: "allergen" | "ingredient" | "text";
  allergen?: string;
  ingredient_name?: string;
  food?: string;
};

/** What the chat remembered from one user message, shown right under it. */
export type MemoryItem = { type: "memory"; write_id: number; user_index: number; lines: MemoryLine[] };

/** A note on a recipe (backend memory/store.py). */
export type RecipeNote = { key: string; recipe_id: number; text: string; created_at: string; source: string };

/** A taste preference of the user; `replaced_text` names the one that replaced it. */
export type TastePreference = {
  key: string;
  text: string;
  created_at: string;
  confirmed_at: string;
  status: "active" | "replaced" | "deleted";
  replaced_by: string | null;
  replaced_text?: string | null;
  /** True when the preference that replaced this one was deleted. */
  replaced_deleted?: boolean;
};

export const api = {
  importText: (text: string) => postJson<RecipeDraft>("/api/imports/text", { text }),
  importUrl: (url: string) => postJson<RecipeDraft>("/api/imports/url", { url }),
  importScreenshots(files: File[]) {
    const form = new FormData();
    files.forEach((file) => form.append("images", file));
    return postForm<RecipeDraft>("/api/imports/screenshots", form);
  },
  importBatch(file: File) {
    const form = new FormData();
    form.append("file", file);
    return postForm<{ items: BatchItem[] }>("/api/imports/batch", form);
  },
  searchIngredients: (q: string) =>
    request<IngredientEntry[]>(`/api/ingredients?q=${encodeURIComponent(q)}`, { method: "GET" }),
  matchIngredients: (names: string[]) =>
    postJson<{ matches: { name: string; entry: IngredientEntry }[] }>("/api/ingredients/match", {
      names,
    }),
  createIngredient: (data: IngredientCreate) =>
    postJson<IngredientEntry & { linked_lines: number }>("/api/ingredients", data),
  searchCookware: (q: string) =>
    request<DictionaryEntry[]>(`/api/cookware?q=${encodeURIComponent(q)}`, { method: "GET" }),
  createCookware: (data: CookwareCreate) => postJson<DictionaryEntry>("/api/cookware", data),
  suggestEntry: (name: string) => postJson<EntrySuggestion>("/api/allergen-suggestions", { name }),
  checkAllergies: (lines: { name: string; ingredient_id: number | null }[]) =>
    postJson<AllergyCheck>("/api/recipes/allergy-check", { lines }),
  saveRecipe: (data: RecipeWrite) => postJson<CreatedRecipe>("/api/recipes", data),
  uploadRecipeImages(recipeId: number, files: File[], logId: number | null) {
    const form = new FormData();
    files.forEach((file) => form.append("images", file));
    if (logId !== null) form.append("log_id", String(logId));
    return postForm<RecipeImage[]>(`/api/recipes/${recipeId}/images`, form);
  },

  listRecipes: (params: { q?: string; dish_type?: string; page?: number; page_size?: number }) =>
    get<RecipePage>(`/api/recipes${query(params)}`),
  getRecipe: (id: number) => get<SavedRecipe>(`/api/recipes/${id}`),
  updateRecipe: (id: number, data: RecipeWrite) =>
    sendJson<SavedRecipe>("PUT", `/api/recipes/${id}`, data),
  deleteRecipe: (id: number) => remove(`/api/recipes/${id}`),

  listInventory: (sort: "name" | "expiry") => get<InventoryRow[]>(`/api/inventory${query({ sort })}`),
  putInventory: (data: InventoryWrite) => sendJson<InventoryRow>("PUT", "/api/inventory", data),
  deleteInventory: (ingredientId: number) => remove(`/api/inventory/${ingredientId}`),
  listAlwaysInStock: () => get<EntryRef[]>("/api/always-in-stock"),
  addAlwaysInStock: (id: number) => sendJson<EntryRef>("PUT", `/api/always-in-stock/${id}`),
  removeAlwaysInStock: (id: number) => remove(`/api/always-in-stock/${id}`),
  listOwnedCookware: () => get<EntryRef[]>("/api/cookware-owned"),
  addOwnedCookware: (id: number) => sendJson<EntryRef>("PUT", `/api/cookware-owned/${id}`),
  removeOwnedCookware: (id: number) => remove(`/api/cookware-owned/${id}`),

  listDiners: () => get<Diner[]>("/api/diners"),
  createDiner: (displayName: string) =>
    postJson<Diner>("/api/diners", { display_name: displayName }),
  renameDiner: (id: number, displayName: string) =>
    sendJson<Diner>("PATCH", `/api/diners/${id}`, { display_name: displayName }),
  deleteDiner: (id: number) => remove(`/api/diners/${id}`),
  listRules: (dinerId: number) => get<Rule[]>(`/api/diners/${dinerId}/rules`),
  createRule: (dinerId: number, data: RuleWrite) =>
    postJson<Rule>(`/api/diners/${dinerId}/rules`, data),
  deleteRule: (id: number) => remove(`/api/rules/${id}`),

  listUserIngredients: () => get<IngredientEntry[]>("/api/ingredients?source=user"),
  listAllIngredients: () => get<IngredientEntry[]>("/api/ingredients?limit=500"),
  listAllCookware: () => get<DictionaryEntry[]>("/api/cookware?limit=500"),
  updateIngredient: (id: number, data: IngredientUpdate) =>
    sendJson<IngredientEntry>("PATCH", `/api/ingredients/${id}`, data),
  setPersonalAliases: (id: number, aliasesZh: string[], aliasesEn: string[]) =>
    sendJson<IngredientEntry & { linked_lines: number }>(
      "PUT",
      `/api/ingredients/${id}/personal-aliases`,
      { aliases_zh: aliasesZh, aliases_en: aliasesEn },
    ),
  deleteIngredient: (id: number) => remove(`/api/ingredients/${id}`),
  listUserCookware: () => get<DictionaryEntry[]>("/api/cookware?source=user"),
  deleteCookware: (id: number) => remove(`/api/cookware/${id}`),
  undoMemory: (writeId: number, index: number) =>
    postJson<MemoryItem>(`/api/memory/writes/${writeId}/lines/${index}/undo`, {}),
  chooseMemoryDish: (writeId: number, index: number, recipeId: number | null) =>
    postJson<MemoryItem>(`/api/memory/writes/${writeId}/lines/${index}/choose`, { recipe_id: recipeId }),
  confirmMemoryAllergy: (writeId: number, index: number, accept: boolean) =>
    postJson<MemoryItem>(`/api/memory/writes/${writeId}/lines/${index}/confirm`, { accept }),
  listNotes: (recipeId: number) => get<RecipeNote[]>(`/api/memory/recipes/${recipeId}/notes`),
  addNote: (recipeId: number, text: string) =>
    postJson<RecipeNote>(`/api/memory/recipes/${recipeId}/notes`, { text }),
  updateNote: (recipeId: number, key: string, text: string) =>
    sendJson<RecipeNote>("PATCH", `/api/memory/recipes/${recipeId}/notes/${encodeURIComponent(key)}`, { text }),
  deleteNote: (recipeId: number, key: string) =>
    remove(`/api/memory/recipes/${recipeId}/notes/${encodeURIComponent(key)}`),
  noteCounts: (recipeIds: number[]) =>
    get<Record<string, number>>(`/api/memory/notes/counts${query({ recipe_ids: recipeIds.join(",") })}`),
  setRating: (recipeId: number, score: number | null) =>
    sendJson<{ score: number | null }>("PUT", `/api/memory/recipes/${recipeId}/rating`, { score }),
  listTastePreferences: (includeReplaced = false) =>
    get<TastePreference[]>(`/api/memory/preferences${query({ include_replaced: includeReplaced ? "true" : null })}`),
  addTastePreference: (text: string) => postJson<TastePreference>("/api/memory/preferences", { text }),
  updateTastePreference: (key: string, text: string) =>
    sendJson<TastePreference>("PATCH", `/api/memory/preferences/${encodeURIComponent(key)}`, { text }),
  deleteTastePreference: (key: string) => remove(`/api/memory/preferences/${encodeURIComponent(key)}`),
  clearReplacedTastePreferences: () =>
    request<{ deleted: number }>("/api/memory/preferences/replaced", { method: "DELETE" }),
  keepTastePreference: (key: string) =>
    postJson<TastePreference>(`/api/memory/preferences/${encodeURIComponent(key)}/keep`, {}),
  listUnresolved: () => get<Unresolved>("/api/allergens/unresolved"),
  /** The category and stock mode are used only when a new entry is created for a name. */
  resolveAllergens: (
    target: { name: string } | { ingredient_id: number },
    allergens: Allergen[],
    entry?: { category: Category; stock_mode: StockMode },
  ) => postJson<IngredientEntry>("/api/allergens/resolve", { ...target, allergens, ...entry }),
  linkUnknownName: (name: string, ingredientId: number, remember: boolean) =>
    postJson<IngredientEntry & { linked_lines: number; remembered: boolean }>("/api/allergens/link", {
      name,
      ingredient_id: ingredientId,
      remember,
    }),
};

export function imageUrl(fileName: string): string {
  return `/api/images/${fileName}`;
}

export function entryName(entry: DictionaryEntry, locale: string): string {
  const preferred = locale === "zh" ? entry.name_zh : entry.name_en;
  return preferred ?? entry.name_zh ?? entry.name_en ?? "";
}
