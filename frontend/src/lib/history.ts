import { del, get, patch } from "@/lib/chat";
import type { ListItem, ListView } from "@/lib/shopping";

export type Conversation = { thread_id: string; title: string; updated_at: string };

export type GroupKey = "today" | "yesterday" | "week" | "older";

export async function listConversations(): Promise<Conversation[]> {
  return (await (await get("/api/conversations")).json()) as Conversation[];
}

export async function renameConversation(id: string, title: string): Promise<Conversation> {
  return (await (await patch(`/api/conversations/${id}`, { title })).json()) as Conversation;
}

export type SavedPlan = {
  plan_id: number;
  saved_at: string;
  headcount: number | null;
  titles: string[];
  /** The dishes in order; `recipe_id` is null once the recipe was deleted from the library. */
  dishes: { title: string; recipe_id: number | null }[];
  /** `none`: the plan has no list row (the list was never confirmed and went with its conversation). */
  list_state: "confirmed" | "draft" | "none";
  items: ListItem[];
  item_count: number;
  thread_id: string;
  conversation_exists: boolean;
};

export async function listSavedPlans(): Promise<SavedPlan[]> {
  return (await (await get("/api/saved-plans")).json()) as SavedPlan[];
}

export async function savedPlanList(planId: number): Promise<ListView> {
  return (await (await get(`/api/saved-plans/${planId}/list`)).json()) as ListView;
}

export async function deleteSavedPlan(planId: number): Promise<void> {
  await del(`/api/saved-plans/${planId}`);
}

export async function deleteConversation(id: string): Promise<void> {
  await del(`/api/conversations/${id}`);
}

/** Whole local days from `then` to `now`, by the browser's time zone. */
function daysAgo(then: Date, now: Date): number {
  const start = (date: Date) => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
  return Math.round((start(now) - start(then)) / 86_400_000);
}

/** Groups newest-first conversations by local day, keeping their order and leaving out empty groups. */
export function groupConversations(
  items: Conversation[],
  now: Date,
): { key: GroupKey; items: Conversation[] }[] {
  const groups: Record<GroupKey, Conversation[]> = { today: [], yesterday: [], week: [], older: [] };
  for (const item of items) {
    const days = daysAgo(new Date(item.updated_at), now);
    const key: GroupKey = days <= 0 ? "today" : days === 1 ? "yesterday" : days <= 7 ? "week" : "older";
    groups[key].push(item);
  }
  return (Object.keys(groups) as GroupKey[])
    .filter((key) => groups[key].length > 0)
    .map((key) => ({ key, items: groups[key] }));
}
