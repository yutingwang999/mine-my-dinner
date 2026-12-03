import { type ChatPlan, type Locale, get, post, put } from "@/lib/chat";
import { type CardRef, cardFields } from "@/lib/planEdits";

/** Mirrors backend planning/shopping.py: the categories in shelf order, then the unrecognized. */
export const GROUP_ORDER = [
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
  "unrecognized",
] as const;

/** One dish's stated amount of a line; `in_sum` parts entered the shortfall sum. */
export type ListPart = {
  recipe_id: number;
  title: string;
  amount: number | null;
  unit: string | null;
  text: string | null;
  in_sum: boolean;
};

export type ListShortfall = { amount: number; unit: "g" | "piece"; have: number };

export type ListItem = {
  key: string;
  group: string;
  names: string[];
  parts: ListPart[];
  shortfall: ListShortfall | null;
  note: string | null;
  added: boolean;
  edited: boolean;
};

export type ServingsNote = { recipe_id: number; title: string; servings: number; headcount: number };

export type ListView = {
  plan_id: number;
  confirmed: boolean;
  /** Whether this list was ever confirmed; a re-save that rebuilds the list resets it, an edit never does. */
  ever_confirmed: boolean;
  /** The list's revision: a write sends the one it was built on, refused as 409 `stale_list` once the list moved on. */
  rev: number;
  /** The save date. */
  saved_at: string;
  titles: string[];
  items: ListItem[];
  removed_keys: string[];
  servings_notes: ServingsNote[];
};

/** What a list call sends: the whole draft, the generated lines the user removed, and the revision it was built on. */
export type ListDraft = { items: ListItem[]; removed_keys: string[]; rev: number };

export type SaveResult = {
  plan_id: number;
  list: ListView;
  /** The card, when saving rewrote it (a dish left the library); otherwise null. */
  plan: ChatPlan | null;
};

const base = (threadId: string) => `/api/chat/threads/${threadId}`;

/** Saves the card the page shows; a card changed since (another tab) is refused as 409 `stale_card`. */
export async function savePlan(threadId: string, card: CardRef, locale: Locale): Promise<SaveResult> {
  const response = await post(`${base(threadId)}/plan/save`, { ...cardFields(card), locale });
  return (await response.json()) as SaveResult;
}

export async function readList(threadId: string, planId: number): Promise<ListView> {
  return (await (await get(`${base(threadId)}/shopping-lists/${planId}`)).json()) as ListView;
}

export async function putList(threadId: string, planId: number, draft: ListDraft): Promise<ListView> {
  return (await (await put(`${base(threadId)}/shopping-lists/${planId}`, draft)).json()) as ListView;
}

export async function confirmList(threadId: string, planId: number, draft: ListDraft): Promise<ListView> {
  return (await (await post(`${base(threadId)}/shopping-lists/${planId}/confirm`, draft)).json()) as ListView;
}

/** The group the dictionary puts a hand-typed name in ("other" when it knows no match). */
export async function groupOf(threadId: string, name: string): Promise<string> {
  const response = await post(`${base(threadId)}/shopping-lists/group`, { name });
  return ((await response.json()) as { group: string }).group;
}

/** A translator over the whole message tree: the keys here are `shopping.text.*` and `unit.*`. */
export type Translate = {
  (key: string, values?: Record<string, string | number>): string;
  has: (key: string) => boolean;
};

/** A number without float noise ("0.30000000000000004" is never shown). */
function num(value: number): string {
  return String(Number(value.toFixed(2)));
}

/** The unit's name for a count: English inflects it ("1 piece", "2 pieces"); Chinese does not. */
function unitName(t: Translate, unit: string, count: number): string {
  return t.has(`unit.${unit}`) ? t(`unit.${unit}`, { count }) : unit;
}

/** A part's amount as the recipe states it: its text, else number and unit, else nothing. */
function partAmount(t: Translate, part: ListPart): string {
  if (part.text) return part.text;
  if (part.amount === null) return "";
  return part.unit ? `${num(part.amount)} ${unitName(t, part.unit, part.amount)}` : num(part.amount);
}

/** The line's name: an either line reads "A 或 B". */
export function lineName(t: Translate, item: ListItem): string {
  return item.names.join(t("shopping.text.or"));
}

/** What the line says about the amount: the user's note, else the shortfall, else nothing. */
export function lineAmount(t: Translate, item: ListItem): string {
  if (item.note) return item.note;
  if (!item.shortfall) return "";
  return t("shopping.text.shortfall", { n: num(item.shortfall.amount), unit: unitName(t, item.shortfall.unit, item.shortfall.amount) });
}

/**
 * The dishes that need the line with each one's stated amount; a shortfall adds the stock.
 * The shortfall sums only the parts with `in_sum`; the other parts are plain stated amounts.
 */
export function lineDetail(t: Translate, item: ListItem): string {
  const names = [lineName(t, item), ...item.names].map((name) => name.trim().toLowerCase());
  const text = (part: ListPart) => {
    const amount = partAmount(t, part);
    // A stated amount that only repeats the line's name says nothing: show the dish alone.
    if (names.includes(amount.trim().toLowerCase())) return part.title;
    return amount ? t("shopping.text.part", { title: part.title, amount }) : part.title;
  };
  const join = t("shopping.text.partsJoin");
  if (!item.shortfall) return item.parts.map(text).join(join);
  // The shortfall and the stock concern the summed parts only; the others follow, labelled.
  const summed = item.parts.filter((part) => part.in_sum).map(text);
  summed.push(t("shopping.text.stock", { have: num(item.shortfall.have), unit: unitName(t, item.shortfall.unit, item.shortfall.have) }));
  const others = item.parts.filter((part) => !part.in_sum).map(text);
  const head = summed.join(join);
  return others.length > 0 ? `${head}${t("shopping.text.also")}${others.join(join)}` : head;
}

/** The save date as the list text writes it ("11月29日" / "Nov 29"). */
export function saveDate(t: Translate, savedAt: string, locale: Locale): string {
  const date = new Date(savedAt);
  const month = locale === "zh" ? date.getMonth() + 1 : new Intl.DateTimeFormat("en", { month: "short" }).format(date);
  return t("shopping.text.date", { month, day: date.getDate() });
}

/** The non-empty groups of a list, in shelf order, each with its lines in list order. */
export function groupedItems(items: ListItem[]): { id: string; items: ListItem[] }[] {
  return GROUP_ORDER.map((id) => ({ id, items: items.filter((item) => item.group === id) })).filter(
    (entry) => entry.items.length > 0,
  );
}

/** The plain text of a list, as it is copied: a title, then each non-empty group with its lines. */
export function shoppingText(list: ListView, t: Translate, locale: Locale): string {
  const lines = [
    t("shopping.text.title", {
      date: saveDate(t, list.saved_at, locale),
      titles: list.titles.join(t("shopping.text.titleJoin")),
    }),
    "",
  ];
  for (const { id, items } of groupedItems(list.items)) {
    lines.push(t(`shopping.group.${id}`));
    for (const item of items) {
      const amount = lineAmount(t, item);
      const detail = lineDetail(t, item);
      lines.push(
        `- ${lineName(t, item)}${amount ? ` ${amount}` : ""}${detail ? t("shopping.text.parens", { parts: detail }) : ""}`,
      );
    }
  }
  if (list.servings_notes.length > 0) {
    lines.push("");
    for (const note of list.servings_notes) lines.push(t("shopping.text.servings", { ...note }));
  }
  return lines.join("\n");
}
