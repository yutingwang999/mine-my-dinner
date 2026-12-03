import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ConversationSidebar } from "@/components/ConversationSidebar";
import type { Conversation } from "@/lib/history";
import { type Call, callsTo, mockFetch, renderWithProviders, reply } from "@/test/helpers";

function row(id: string, title: string, daysBack = 0): Conversation {
  const date = new Date();
  date.setDate(date.getDate() - daysBack);
  return { thread_id: id, title, updated_at: date.toISOString() };
}

const ITEMS = [row("t1", "Friday dinner"), row("t2", "Light on Wednesday", 1), row("t3", "Old plan", 30)];

let calls: Call[];
const handlers = {
  onOpen: vi.fn(),
  onNew: vi.fn(),
  onPlans: vi.fn(),
  onChanged: vi.fn(),
  onDeleted: vi.fn(),
};

function setup(routes: Parameters<typeof mockFetch>[0] = {}, openId: string | null = "t1") {
  calls = mockFetch(routes);
  renderWithProviders(
    <ConversationSidebar
      conversations={ITEMS}
      openId={openId}
      plansOpen={false}
      disabled={false}
      {...handlers}
    />,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  Object.values(handlers).forEach((fn) => fn.mockReset());
});

describe("ConversationSidebar", () => {
  it("lists conversations under their group with the open one highlighted", async () => {
    setup();
    expect(screen.getByText("Today")).toBeInTheDocument();
    expect(screen.getByText("Yesterday")).toBeInTheDocument();
    expect(screen.getByText("Older")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Friday dinner" })).toHaveAttribute("aria-current", "true");
    expect(screen.getByRole("button", { name: "Old plan" })).not.toHaveAttribute("aria-current");
    await userEvent.click(screen.getByRole("button", { name: "Old plan" }));
    expect(handlers.onOpen).toHaveBeenCalledWith("t3");
  });

  it("has the new conversation and plans buttons", async () => {
    setup();
    await userEvent.click(screen.getByRole("button", { name: "New conversation" }));
    expect(handlers.onNew).toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Plans and lists" }));
    expect(handlers.onPlans).toHaveBeenCalled();
  });

  it("renames inline: Enter saves, Escape cancels", async () => {
    setup({
      "PATCH /api/conversations/t1": (body) => ({ thread_id: "t1", title: (body as { title: string }).title, updated_at: "" }),
    });
    await userEvent.click(screen.getByRole("button", { name: "Actions for Friday dinner" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Rename" }));
    const box = screen.getByRole("textbox", { name: "Conversation name" });
    expect(box).toHaveValue("Friday dinner");
    await userEvent.clear(box);
    await userEvent.type(box, "Family dinner{Enter}");
    await waitFor(() => expect(handlers.onChanged).toHaveBeenCalled());
    expect(callsTo(calls, "PATCH", "/api/conversations/t1")[0].body).toEqual({ title: "Family dinner" });
    expect(screen.queryByRole("textbox", { name: "Conversation name" })).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Actions for Light on Wednesday" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Rename" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Conversation name" }), " x{Escape}");
    expect(screen.queryByRole("textbox", { name: "Conversation name" })).toBeNull();
    expect(callsTo(calls, "PATCH", "/api/conversations/t2")).toHaveLength(0);
  });

  it("shows a refused name and keeps the box open", async () => {
    setup({ "PATCH /api/conversations/t1": () => reply(422, { code: "invalid_title" }) });
    await userEvent.click(screen.getByRole("button", { name: "Actions for Friday dinner" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Rename" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Conversation name" }), "!{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("1 to 60 characters");
    expect(screen.getByRole("textbox", { name: "Conversation name" })).toBeInTheDocument();
  });

  it("asks before deleting and names what is kept", async () => {
    setup({ "DELETE /api/conversations/t2": () => new Response(null, { status: 204 }) });
    await userEvent.click(screen.getByRole("button", { name: "Actions for Light on Wednesday" }));
    // A delete that opens a confirmation keeps the red text kind.
    expect(screen.getByRole("menuitem", { name: "Delete" })).toHaveClass("btn-danger-text");
    await userEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    const dialog = screen.getByRole("dialog", { name: 'Delete conversation "Light on Wednesday"?' });
    expect(within(dialog).getByText(/saved plans and confirmed lists stay in "Plans and lists"/)).toBeInTheDocument();
    expect(callsTo(calls, "DELETE", "/api/conversations/t2")).toHaveLength(0);
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(handlers.onDeleted).toHaveBeenCalledWith("t2"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("cancel deletes nothing", async () => {
    setup();
    await userEvent.click(screen.getByRole("button", { name: "Actions for Old plan" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(callsTo(calls, "DELETE", "/api/conversations/t3")).toHaveLength(0);
  });

  it("shows thread_busy as a notice and keeps the row", async () => {
    setup({ "DELETE /api/conversations/t1": () => reply(409, { code: "thread_busy" }) });
    await userEvent.click(screen.getByRole("button", { name: "Actions for Friday dinner" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("This conversation is busy");
    expect(handlers.onDeleted).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Friday dinner" })).toBeInTheDocument();
  });

  it("treats a not_found answer to a delete as deleted", async () => {
    setup({ "DELETE /api/conversations/t2": () => reply(404, { code: "not_found" }) });
    await userEvent.click(screen.getByRole("button", { name: "Actions for Light on Wednesday" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(handlers.onDeleted).toHaveBeenCalledWith("t2"));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("opens the keeping note from the sidebar and from the delete dialog", async () => {
    setup();
    await userEvent.click(screen.getByRole("button", { name: "How conversations are kept" }));
    let note = screen.getByRole("dialog", { name: "How conversations are kept" });
    expect(within(note).getByText(/stored in a database on your own computer/)).toBeInTheDocument();
    await userEvent.click(within(note).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Actions for Friday dinner" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    await userEvent.click(
      within(screen.getByRole("dialog", { name: /Delete conversation/ })).getByRole("button", {
        name: "How conversations are kept",
      }),
    );
    note = screen.getByRole("dialog", { name: "How conversations are kept" });
    expect(note).toBeInTheDocument();
  });
});
