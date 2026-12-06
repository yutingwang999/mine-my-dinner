import {
  type Allergen,
  type DishType,
  type MemoryItem,
  fetchOrFail,
  type Rule,
  type RuleType,
  type RuleWrite,
  type TimeSource,
} from "@/lib/api";
import type { Conflict } from "@/lib/planEdits";
import type { ListView } from "@/lib/shopping";

export type Locale = "zh" | "en";
export type NextAction =
  | "switch_to_shopping"
  | "fewer_dishes"
  | "drop_time_limit"
  | "relax_split"
  | "relax_named"
  | "update_inventory"
  | "register_cookware"
  | "import_recipes";
export type RequestStyle = "ask_first" | "plan_then_adjust";

export type PlanFinding = {
  code: string;
  recipe_id: number | null;
  detail: Record<string, unknown>;
  /** The sentence for a hard check an edited plan allows (H1, H3, H6, H7). */
  text?: string;
};

/** How an edited plan differs from a count the user stated (backend edits._count_notes). */
export type CountNote = {
  field: "dishes" | "soups" | "meat_dishes" | "vegetable_dishes" | "staples" | "desserts" | "snacks";
  stated: number;
  now: number;
};

/** A quiet note on a rebuilt card: dishes dropped because they left the library. */
export type PlanNote = { field: "deleted_recipes"; titles: string[] };

/**
 * A manual version's overrides and edit log, the conflicts still to keep or remove, and the
 * conflicts its overrides cover (`kept`, named for display; absent on cards before it existed).
 */
export type PlanEdit = { overrides: unknown[]; log: unknown[]; conflicts: Conflict[]; kept?: Conflict[] };

/** How a named meat or vegetable count binds (design 5.11). */
export type Bound = "exact" | "at_least" | "at_most";

/** A dish left out because an ingredient's allergens are unknown (backend _merge_notes). */
export type LeftOutDish = { id: number; title: string; lines: string[] };

/** One person on the plan's diners line (backend diners_line); the user has no name. */
export type PlanDiner = { name: string | null; is_self: boolean; guest: boolean };

export type ChatPlan = {
  recipes: {
    id: number;
    title: string;
    dish_type: DishType;
    time_min: number | null;
    time_source: TimeSource | null;
    servings: number | null;
  }[];
  missing: Record<string, string[]>;
  missing_cookware: Record<string, string[]>;
  warnings: PlanFinding[];
  unmet: { code: string; recipe_id: number | null; text: string }[];
  reasons: { reason: string; category: string | null; needed: number | null; available: number | null; text: string }[];
  next_actions: NextAction[];
  defaults_used: string[];
  spec: {
    mode: "fridge_only" | "shopping";
    dishes: number;
    soups: number;
    meat_dishes: number | null;
    vegetable_dishes: number | null;
    /** How a named side binds; null when that side is not named. */
    meat_bound: Bound | null;
    vegetable_bound: Bound | null;
    staples: number;
    desserts: number;
    snacks: number;
    time_limit_min: number | null;
    must_use: string[];
    all_use: string[];
    prefer_use: string[];
  };
  headcount: number;
  servings_notes: { recipe_id: number; servings: number; headcount: number }[];
  left_out_unknown_allergens: string[];
  /** Per left-out dish, the ingredient line names that caused it. */
  left_out_details: LeftOutDish[];
  /** Whose rules the plan was checked against: the user first, then friends, then guests. */
  diners: PlanDiner[];
  /** People eating who match no diner; their limits are unknown. */
  others: number;
  /** What the diner card's answer said about them; absent on cards saved earlier (unknown). */
  others_answer?: "none" | "unsure" | null;
  semantic_paused: boolean;
  passed: boolean;
  /**
   * The card's version token (backend `card_version`): a save or a dish edit sends it back, and
   * is refused as 409 `stale_card` when the card changed since (another tab edited it).
   */
  version: string;
  /** True on a manual version (plan 3a); a model card omits it. */
  edited?: boolean;
  /** The index of the model version this card edits or restores. */
  model_version?: number;
  edit?: PlanEdit;
  count_notes?: CountNote[];
  notes?: PlanNote[];
};

/** A rule the user stated in the chat, proposed on the diner card (backend agent/diners.py). */
export type ProposedRule = {
  rule_type: RuleType;
  allergen: Allergen | null;
  ingredient_id: number | null;
  /** The dictionary name the stated name matched, for display. */
  ingredient_name: string | null;
  text: string | null;
  /** A text rule, which matches recipe lines by wording and may match loosely. */
  by_wording: boolean;
  /** The same turn's memory line holds this rule, so the card offers no "save to profile". */
  memory_line: boolean;
};

/** The user (name null) or a saved friend on the diner card. */
export type DinerRow = {
  diner_id: number;
  name: string | null;
  is_self: boolean;
  selected: boolean;
  rules: Rule[];
  proposed: ProposedRule[];
  /** Diet words ("vegetarian") the person stated: shown as a hint, never as a rule. */
  diet_words: string[];
};

/** A person from the conversation who is not a saved friend. */
export type GuestRow = { key?: string | null; name: string | null; proposed: ProposedRule[]; diet_words: string[] };

/** The diner card's interrupt value (backend build_card). */
export type DinersPending = {
  kind: "diners";
  headcount: number;
  rows: DinerRow[];
  guests: GuestRow[];
  /** People eating who match no row. */
  others: number;
  /** The request mentions a restriction, but no rule was parsed. */
  nudge: boolean;
  /** Follow-up card only: the unmatched answer already given. The key is always present on a follow-up card (null when unanswered) and never on a first-turn card, so it tells them apart. */
  others_answer?: "none" | "unsure" | null;
  /** Follow-up card only: the message's number, when it is below the preselected people. */
  stated_total?: number | null;
};

/** A rule ticked or entered on the card; `save` writes it to the person's profile. */
export type RuleChoice = RuleWrite & { save: boolean };

export type GuestAnswer = { key?: string | null; name: string | null; rules: RuleChoice[]; save: boolean };

/** The confirmed diner card (backend DinerAnswer). */
export type DinerAnswer = {
  selected: number[];
  stated: Record<number, RuleChoice[]>;
  guests: GuestAnswer[];
  others: number;
  others_answer: "none" | "unsure" | null;
  /** The card's confirmed total; the backend derives the unmatched people from it. */
  headcount?: number;
};

/** The history summary of a confirmed card: friends' and guests' names, and how many more. */
export type DinerSummary = { self: boolean; names: string[]; others: number };

/** The agent asks to confirm the conflicts of a dish it is adding; `titles` are keyed by recipe id. */
export type ConfirmConflictsPending = {
  kind: "confirm_conflicts";
  conflicts: Conflict[];
  titles: Record<string, string>;
};

/** Confirming resumes with the exact conflicts shown (the backend takes only these); cancelling resumes with null. */
export type ConfirmAnswer = { confirm: Conflict[] };

export type Pending =
  | { kind: "request_style" }
  | DinersPending
  | ConfirmConflictsPending
  | {
      kind: "question";
      fields: string[];
      problem?: "split_conflicts_total" | "too_many";
    };

export type ChatEvent =
  | { event: "progress"; data: { step: string } }
  | { event: "message"; data: { role: "assistant"; text: string } }
  | { event: "plan"; data: ChatPlan & { reply_id: string } }
  /** A typed save's check rewrote an earlier reply's card (a conflict marked): it replaces that card in place. */
  | { event: "card_updated"; data: ChatPlan & { reply_id: string } }
  /** A typed save saved the newest card (plan 3b-3a): the thread's saved state changed. */
  | { event: "saved"; data: { plan_id: number } }
  | { event: "interrupt"; data: Pending }
  | { event: "error"; data: { code: string } }
  | { event: "token"; data: { text: string } }
  /** What this message made the chat remember (backend `client_memory`); it follows the graph run. */
  | { event: "memory"; data: MemoryItem }
  | { event: "done"; data: Record<string, never> };

/** One entry of the conversation as shown: a user line, an assistant reply (with its plan), or a question. */
export type ThreadItem =
  | { type: "user"; text: string }
  | {
      type: "assistant";
      id: string | null;
      text: string;
      plan: ChatPlan | null;
      /** Set on the reply whose card was saved; `current` is false once that card changed. */
      saved?: SavedMark | null;
    }
  | { type: "question"; value: AskedQuestion }
  | { type: "memory"; writeId: number; userIndex: number; lines: MemoryItem["lines"] };

/** A question as the history records it; the diner card keeps only a summary (null when skipped). */
export type AskedQuestion =
  | Exclude<Pending, { kind: "diners" }>
  | { kind: "diners"; summary: DinerSummary | null };

/** The saved plan a reply's card went into (backend api/chat.py `saved`). */
export type SavedMark = { plan_id: number; current: boolean; list: boolean };

export type ThreadState = {
  items: ThreadItem[];
  pending: Pending | null;
  /** Whether the newest card takes manual edits now (no run in progress, nothing pending). */
  editable: boolean;
  /** The saved plan of the thread's current meal, or null. */
  savedPlanId: number | null;
  /** Every saved plan's shopping list, by plan id. */
  lists: Record<string, ListView>;
};

type RawThread = {
  items: (ThreadItem | MemoryItem)[];
  pending: Pending | null;
  editable: boolean;
  saved_plan_id: number | null;
  lists: Record<string, ListView>;
};

export const THREAD_KEY = "mmd.chat.thread";

export function storedThreadId(): string | null {
  try {
    return window.localStorage.getItem(THREAD_KEY);
  } catch {
    return null;
  }
}

export function storeThreadId(threadId: string | null): void {
  try {
    if (threadId === null) {
      window.localStorage.removeItem(THREAD_KEY);
    } else {
      window.localStorage.setItem(THREAD_KEY, threadId);
    }
  } catch {
    // Without storage the conversation simply is not remembered after a reload.
  }
}

function parseFrame(frame: string): ChatEvent | null {
  let name = "";
  const data: string[] = [];
  for (const line of frame.split("\n")) {
    if (line.startsWith("event:")) name = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
  }
  if (!name) return null;
  try {
    return { event: name, data: data.length ? JSON.parse(data.join("\n")) : {} } as ChatEvent;
  } catch {
    return null;
  }
}

/** Parses the `event:`/`data:` frames of a server-sent-events body, however the chunks split. */
export async function* readEvents(response: Response): AsyncGenerator<ChatEvent> {
  if (!response.body) return;
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done }).replace(/\r\n/g, "\n");
      let end = buffer.indexOf("\n\n");
      while (end !== -1) {
        const event = parseFrame(buffer.slice(0, end));
        buffer = buffer.slice(end + 2);
        if (event) yield event;
        end = buffer.indexOf("\n\n");
      }
      if (done) break;
    }
    const last = buffer.trim() ? parseFrame(buffer) : null;
    if (last) yield last;
  } finally {
    reader.releaseLock();
  }
}

/** A failed response becomes an `ApiError` the same way as in `lib/api.ts`. */
function call(path: string, init: RequestInit): Promise<Response> {
  return fetchOrFail(path, init);
}

export function get(path: string): Promise<Response> {
  return call(path, { method: "GET" });
}

export function post(path: string, data?: unknown): Promise<Response> {
  return call(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: data === undefined ? undefined : JSON.stringify(data),
  });
}

export function put(path: string, data: unknown): Promise<Response> {
  return call(path, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export function patch(path: string, data: unknown): Promise<Response> {
  return call(path, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export function del(path: string): Promise<Response> {
  return call(path, { method: "DELETE" });
}

export async function startThread(): Promise<string> {
  const body = (await (await post("/api/chat/threads")).json()) as { thread_id: string };
  return body.thread_id;
}

/** Sends a message; the response is an event stream for `readEvents`. */
export function sendMessage(threadId: string, text: string, locale: Locale): Promise<Response> {
  return post(`/api/chat/threads/${threadId}/messages`, { text, locale });
}

/** Answers a pending question with text, or the diner card with its answer; null skips it. */
export function resume(
  threadId: string,
  value: string | DinerAnswer | ConfirmAnswer | null,
  locale: Locale,
): Promise<Response> {
  return post(`/api/chat/threads/${threadId}/resume`, { value, locale });
}

/** A memory item arrives in the backend's shape; the other items are used as they are. */
export function threadItem(item: ThreadItem | MemoryItem): ThreadItem {
  return "write_id" in item
    ? { type: "memory", writeId: item.write_id, userIndex: item.user_index, lines: item.lines }
    : item;
}

export async function loadThread(threadId: string): Promise<ThreadState> {
  const raw = (await (await get(`/api/chat/threads/${threadId}`)).json()) as RawThread;
  return {
    items: raw.items.map(threadItem),
    pending: raw.pending,
    editable: raw.editable,
    savedPlanId: raw.saved_plan_id,
    lists: raw.lists,
  };
}

/** The history summary of a confirmed card, built as the backend's answer_summary builds it. */
export function dinerSummary(pending: DinersPending, answer: DinerAnswer): DinerSummary {
  const friends = new Map<number, string>();
  let selfId: number | null = null;
  for (const row of pending.rows) {
    if (row.is_self) selfId = row.diner_id;
    else if (row.name) friends.set(row.diner_id, row.name);
  }
  const names = answer.selected.flatMap((id) => {
    const name = friends.get(id);
    return name ? [name] : [];
  });
  names.push(...answer.guests.flatMap((guest) => (guest.name ? [guest.name] : [])));
  const unnamed = answer.guests.filter((guest) => !guest.name).length;
  return { self: selfId !== null && answer.selected.includes(selfId), names, others: answer.others + unnamed };
}

export async function getRequestStyle(): Promise<RequestStyle | null> {
  const body = (await (await call("/api/preferences/request-style", { method: "GET" })).json()) as {
    value: RequestStyle | null;
  };
  return body.value;
}

export async function putRequestStyle(value: RequestStyle): Promise<RequestStyle | null> {
  const response = await call("/api/preferences/request-style", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ value }),
  });
  return ((await response.json()) as { value: RequestStyle | null }).value;
}

export type CountsRow = { dishes: number; soups: number };
export type DefaultCounts = { rows: CountsRow[]; builtin: CountsRow[] };

export async function getDefaultCounts(): Promise<DefaultCounts> {
  return (await (await call("/api/preferences/default-counts", { method: "GET" })).json()) as DefaultCounts;
}

export async function putDefaultCounts(rows: CountsRow[]): Promise<DefaultCounts> {
  const response = await call("/api/preferences/default-counts", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rows }),
  });
  return (await response.json()) as DefaultCounts;
}

export const KNOWN_ACTIONS: readonly NextAction[] = [
  "switch_to_shopping",
  "fewer_dishes",
  "drop_time_limit",
  "relax_split",
  "relax_named",
  "update_inventory",
  "register_cookware",
  "import_recipes",
];
