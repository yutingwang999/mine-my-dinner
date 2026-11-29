import type { Allergen, DishType, RuleType } from "@/lib/api";
import { type ChatPlan, type Locale, post } from "@/lib/chat";

/**
 * One H2 conflict of a dish (backend agent/edits.py `Conflict`). Diners are named by display
 * name; the user is `is_self` with no name; an unnamed guest (or a friend deleted since) has
 * neither. `lines` are the unknown-allergen lines, or the recipe lines that hit the rule.
 */
export type Conflict = {
  recipe_id: number;
  diner_key: string;
  diner_name: string | null;
  is_self: boolean;
  kind: "allergen" | "ingredient" | "text" | "unknown_allergens";
  allergen: Allergen | null;
  ingredient_id: number | null;
  ingredient_name: string | null;
  text: string | null;
  rule_type: RuleType | null;
  lines: string[];
};

/** The `diner_key` of this meal's own wish ("今天不想吃肉"): never a person (plan 3b-1b spec 5.4). */
export const MEAL_KEY = "meal";

/** A diner's dislike a search result touches, named like a conflict. */
export type SearchDislike = { diner_key: string; diner_name: string | null; is_self: boolean; line: string };

/** One result of the card's search (backend api/plan_edits.py). */
export type SearchHit = {
  id: number;
  title: string;
  dish_type: DishType;
  time_min: number | null;
  missing: string[];
  missing_cookware: string[];
  /** The same conflicts adding the dish asks to confirm. */
  conflicts: Conflict[];
  /** Not shown: unknown allergens reach the UI as `unknown_allergens` entries of `conflicts`. */
  blocked_unknown: string[];
  dislikes: SearchDislike[];
  in_plan: boolean;
};

/** A plain text match of the library (no model call), at most 10 hits. */
export type SearchResult = { hits: SearchHit[] };

const base = (threadId: string) => `/api/chat/threads/${threadId}/plan`;

/**
 * The card a change is made on, as the page shows it: the reply's id and the card's `version`.
 * An older card, or a version the card no longer is (another tab edited it), is refused as 409
 * `stale_card`.
 */
export type CardRef = { replyId: string; version: string };

/** The fields every change of the card sends. */
export function cardFields(card: CardRef): { reply_id: string; card_version: string } {
  return { reply_id: card.replyId, card_version: card.version };
}

async function edit(threadId: string, action: string, card: CardRef, body: Record<string, unknown>): Promise<ChatPlan> {
  const response = await post(`${base(threadId)}/${action}`, { ...body, ...cardFields(card) });
  return ((await response.json()) as { plan: ChatPlan }).plan;
}

export async function searchPlan(
  threadId: string,
  replyId: string,
  query: string,
  locale: Locale,
): Promise<SearchResult> {
  const body = { query, reply_id: replyId, locale };
  return (await (await post(`${base(threadId)}/search`, body)).json()) as SearchResult;
}

export function removeDish(threadId: string, card: CardRef, recipeId: number, locale: Locale): Promise<ChatPlan> {
  return edit(threadId, "remove", card, { recipe_id: recipeId, locale });
}

/** Adds a dish; a conflict not in `confirm` is refused with 409 `needs_confirmation`. */
export function addDish(
  threadId: string,
  card: CardRef,
  recipeId: number,
  confirm: Conflict[],
  locale: Locale,
): Promise<ChatPlan> {
  return edit(threadId, "add", card, { recipe_id: recipeId, confirm, locale });
}

/** Keeps a dish that gained a conflict since planning, confirming its conflicts. */
export function keepDish(
  threadId: string,
  card: CardRef,
  recipeId: number,
  confirm: Conflict[],
  locale: Locale,
): Promise<ChatPlan> {
  return edit(threadId, "keep", card, { recipe_id: recipeId, confirm, locale });
}

export function restorePlan(threadId: string, card: CardRef, locale: Locale): Promise<ChatPlan> {
  return edit(threadId, "restore", card, { locale });
}
