import { del, get, patch } from "@/lib/chat";

export type Conversation = { thread_id: string; title: string; updated_at: string };

export type GroupKey = "today" | "yesterday" | "week" | "older";

export async function listConversations(): Promise<Conversation[]> {
  return (await (await get("/api/conversations")).json()) as Conversation[];
}

export async function renameConversation(id: string, title: string): Promise<Conversation> {
  return (await (await patch(`/api/conversations/${id}`, { title })).json()) as Conversation;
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
