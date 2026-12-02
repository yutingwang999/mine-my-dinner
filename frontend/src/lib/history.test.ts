import { describe, expect, it } from "vitest";

import { type Conversation, groupConversations } from "@/lib/history";

const NOW = new Date(2026, 11, 10, 15, 0, 0);

function at(daysBack: number, hour = 9): Conversation {
  const date = new Date(2026, 11, 10 - daysBack, hour, 0, 0);
  return { thread_id: `t${daysBack}-${hour}`, title: `d${daysBack}`, updated_at: date.toISOString() };
}

describe("groupConversations", () => {
  it("groups by local day", () => {
    const groups = groupConversations([at(0), at(1, 23), at(3), at(7), at(10)], NOW);
    expect(groups.map((group) => group.key)).toEqual(["today", "yesterday", "week", "older"]);
    expect(groups[2].items.map((item) => item.title)).toEqual(["d3", "d7"]);
    expect(groups[3].items.map((item) => item.title)).toEqual(["d10"]);
  });

  it("puts 00:00 of today in today and 23:59 yesterday in yesterday", () => {
    const early = { thread_id: "a", title: "a", updated_at: new Date(2026, 11, 10, 0, 0, 0).toISOString() };
    const late = { thread_id: "b", title: "b", updated_at: new Date(2026, 11, 9, 23, 59, 0).toISOString() };
    const groups = groupConversations([early, late], NOW);
    expect(groups.map((group) => group.key)).toEqual(["today", "yesterday"]);
  });

  it("leaves out empty groups and keeps the order", () => {
    const groups = groupConversations([at(10, 12), at(20), at(0)], NOW);
    expect(groups.map((group) => group.key)).toEqual(["today", "older"]);
    expect(groups[1].items.map((item) => item.title)).toEqual(["d10", "d20"]);
    expect(groupConversations([], NOW)).toEqual([]);
  });
});
