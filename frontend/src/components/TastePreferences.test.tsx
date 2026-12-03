import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { REMIND_AFTER_DAYS, TastePreferences } from "@/components/TastePreferences";
import { callsTo, mockFetch, renderWithProviders, reply } from "@/test/helpers";

// A fixed "now": local noon on 2026-12-03.
const NOW = new Date(2026, 11, 3, 12, 0, 0);

function daysAgo(days: number): string {
  return new Date(2026, 11, 3 - days, 8, 0, 0).toISOString();
}

function preference(key: string, text: string, days: number, extra: object = {}) {
  return {
    key,
    text,
    created_at: daysAgo(days),
    confirmed_at: daysAgo(days),
    status: "active",
    replaced_by: null,
    ...extra,
  };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("TastePreferences", () => {
  it("lists the active preferences with their age", async () => {
    mockFetch({
      "GET /api/memory/preferences": () => [preference("a", "不吃香菜", 3), preference("b", "爱吃辣", 1)],
    });
    renderWithProviders(<TastePreferences />);
    expect(await screen.findByText("不吃香菜")).toBeInTheDocument();
    expect(screen.getByText("爱吃辣")).toBeInTheDocument();
    expect(screen.getByText("Noted 3 days ago")).toBeInTheDocument();
    expect(screen.getByText("Noted 1 day ago")).toBeInTheDocument();
    expect(screen.queryByText(/still true/)).toBeNull();
  });

  it("shows the reminder at 30 days and not at 29", async () => {
    expect(REMIND_AFTER_DAYS).toBe(30);
    mockFetch({
      "GET /api/memory/preferences": () => [preference("old", "不吃香菜", 30), preference("new", "爱吃辣", 29)],
    });
    renderWithProviders(<TastePreferences />);
    await screen.findByText("不吃香菜");
    expect(screen.getAllByText(/still true\?/)).toHaveLength(1);
    expect(screen.getByText("Noted 30 days ago — still true?")).toBeInTheDocument();
    expect(screen.queryByText("Noted 29 days ago — still true?")).toBeNull();
    expect(screen.getByText("Noted 29 days ago")).toBeInTheDocument();
  });

  it("keep calls the endpoint and the reminder goes", async () => {
    const user = userEvent.setup();
    let stored = preference("old", "不吃香菜", 40);
    const calls = mockFetch({
      "GET /api/memory/preferences": () => [stored],
      "POST /api/memory/preferences/old/keep": () => {
        stored = preference("old", "不吃香菜", 0);
        return stored;
      },
    });
    renderWithProviders(<TastePreferences />);
    await user.click(await screen.findByRole("button", { name: "Still true" }));
    await waitFor(() => expect(screen.queryByText(/still true\?/)).toBeNull());
    expect(callsTo(calls, "POST", "/api/memory/preferences/old/keep")).toHaveLength(1);
    expect(screen.getByText("Noted today")).toBeInTheDocument();
  });

  it("keeps the replaced ones folded and shows what replaced them", async () => {
    mockFetch({
      "GET /api/memory/preferences": () => [
        preference("a", "爱吃辣", 2),
        preference("b", "不吃辣", 9, { status: "replaced", replaced_by: "a", replaced_text: "爱吃辣" }),
      ],
    });
    renderWithProviders(<TastePreferences />);
    await screen.findByText("Noted 2 days ago");
    const summary = screen.getByText("Replaced (1)");
    const details = summary.closest("details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(within(details).getByText("不吃辣")).toBeInTheDocument();
    expect(within(details).getByText("Replaced by “爱吃辣”")).toBeInTheDocument();
    // The replaced one is not in the active list.
    expect(screen.getAllByText("不吃辣")).toHaveLength(1);
  });

  it("deletes one replaced entry after the small confirm", async () => {
    const user = userEvent.setup();
    let stored: object[] = [
      preference("a", "爱吃辣", 2),
      preference("b", "不吃辣", 9, { status: "replaced", replaced_by: "a", replaced_text: "爱吃辣" }),
    ];
    const calls = mockFetch({
      "GET /api/memory/preferences": () => stored,
      "DELETE /api/memory/preferences/b": () => {
        stored = [stored[0]];
        return new Response(null, { status: 204 });
      },
    });
    renderWithProviders(<TastePreferences />);
    const row = (await screen.findByText("不吃辣")).closest("li") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Delete" }));
    expect(callsTo(calls, "DELETE", "/api/memory/preferences/b")).toHaveLength(0);
    expect(within(row).getByRole("button", { name: "Yes, delete" })).toHaveClass("btn-small");
    await user.click(within(row).getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(screen.queryByText("不吃辣")).toBeNull());
    expect(callsTo(calls, "DELETE", "/api/memory/preferences/b")).toHaveLength(1);
  });

  it("shows a tombstone placeholder in chain order and a deleted replacement", async () => {
    mockFetch({
      "GET /api/memory/preferences": () => [
        preference("c", "三", 1),
        preference("b", "", 5, { status: "deleted", replaced_by: "c" }),
        preference("a", "一", 9, { status: "replaced", replaced_by: "b", replaced_deleted: true }),
      ],
    });
    renderWithProviders(<TastePreferences />);
    await screen.findByText("Replaced (1)");
    const rows = within(screen.getByText("Replaced (1)").closest("details") as HTMLElement).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("一");
    expect(rows[0]).toHaveTextContent("Replaced by a deleted memory");
    expect(rows[1]).toHaveTextContent("This memory was deleted");
    expect(within(rows[1]).queryByRole("button")).toBeNull();
  });

  it("clears all history after the confirm", async () => {
    const user = userEvent.setup();
    let stored: object[] = [
      preference("a", "爱吃辣", 2),
      preference("b", "不吃辣", 9, { status: "replaced", replaced_by: "a", replaced_text: "爱吃辣" }),
    ];
    const calls = mockFetch({
      "GET /api/memory/preferences": () => stored,
      "DELETE /api/memory/preferences/replaced": () => {
        stored = [stored[0]];
        return { deleted: 1 };
      },
    });
    renderWithProviders(<TastePreferences />);
    await screen.findByText("Replaced (1)");
    await user.click(screen.getByRole("button", { name: "Clear all history" }));
    expect(screen.getByText("Clear all history?")).toBeInTheDocument();
    expect(callsTo(calls, "DELETE", "/api/memory/preferences/replaced")).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(screen.queryByText(/Replaced \(/)).toBeNull());
    expect(callsTo(calls, "DELETE", "/api/memory/preferences/replaced")).toHaveLength(1);
    expect(screen.getByText("爱吃辣")).toBeInTheDocument();
  });

  it("adds, edits and deletes a preference", async () => {
    const user = userEvent.setup();
    let stored = [preference("a", "爱吃辣", 2)];
    const calls = mockFetch({
      "GET /api/memory/preferences": () => stored,
      "POST /api/memory/preferences": (body) => {
        stored = [...stored, preference("c", (body as { text: string }).text, 0)];
        return reply(201, stored[1]);
      },
      "PATCH /api/memory/preferences/a": (body) => {
        stored = [preference("a", (body as { text: string }).text, 2)];
        return stored[0];
      },
      "DELETE /api/memory/preferences/a": () => {
        stored = [];
        return new Response(null, { status: 204 });
      },
    });
    renderWithProviders(<TastePreferences />);
    await screen.findByText("爱吃辣");

    expect(screen.queryByRole("textbox", { name: "Preference" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Add preference" }));
    await user.type(screen.getByRole("textbox", { name: "Preference" }), "少油");
    await user.click(screen.getByRole("button", { name: "Add a preference" }));
    expect(await screen.findByText("少油")).toBeInTheDocument();

    const row = screen.getByText("爱吃辣").closest("li") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Edit" }));
    const field = within(row).getByRole("textbox");
    await user.clear(field);
    await user.type(field, "很爱吃辣");
    await user.click(within(row).getByRole("button", { name: "Save" }));
    expect(await screen.findByText("很爱吃辣")).toBeInTheDocument();
    expect(callsTo(calls, "PATCH", "/api/memory/preferences/a")[0].body).toEqual({ text: "很爱吃辣" });

    const edited = screen.getByText("很爱吃辣").closest("li") as HTMLElement;
    await user.click(within(edited).getByRole("button", { name: "Delete" }));
    await user.click(within(edited).getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(screen.queryByText("很爱吃辣")).toBeNull());
  });

  it("shows the inline error for a duplicate preference", async () => {
    const user = userEvent.setup();
    mockFetch({
      "GET /api/memory/preferences": () => [preference("a", "爱吃辣", 2)],
      "POST /api/memory/preferences": () => reply(409, { code: "duplicate_preference" }),
    });
    renderWithProviders(<TastePreferences />);
    await screen.findByText("爱吃辣");
    await user.click(screen.getByRole("button", { name: "Add preference" }));
    await user.type(screen.getByRole("textbox", { name: "Preference" }), "爱吃辣");
    await user.click(screen.getByRole("button", { name: "Add a preference" }));
    expect(await screen.findByText("That preference already exists.")).toBeInTheDocument();
  });
});

describe("TastePreferences edit keys", () => {
  it("saves with Enter (trimmed) and cancels with Escape", async () => {
    const user = userEvent.setup();
    const calls = mockFetch({
      "GET /api/memory/preferences": () => [preference("a", "爱吃辣", 2)],
      "PATCH /api/memory/preferences/a": () => preference("a", "很爱吃辣", 2),
    });
    renderWithProviders(<TastePreferences />);
    const row = (await screen.findByText("爱吃辣")).closest("li") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Edit" }));
    await user.type(within(row).getByRole("textbox"), "{Escape}");
    expect(within(row).queryByRole("textbox")).toBeNull();

    await user.click(within(row).getByRole("button", { name: "Edit" }));
    const field = within(row).getByRole("textbox");
    await user.clear(field);
    await user.type(field, "  很爱吃辣  {Enter}");
    await waitFor(() => expect(callsTo(calls, "PATCH", "/api/memory/preferences/a")).toHaveLength(1));
    expect(callsTo(calls, "PATCH", "/api/memory/preferences/a")[0].body).toEqual({ text: "很爱吃辣" });
  });
});
