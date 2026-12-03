import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RecipeMemory } from "@/components/RecipeMemory";
import { callsTo, mockFetch, renderWithProviders, reply } from "@/test/helpers";

const NOTES = [
  { key: "n1", recipe_id: 5, text: "少放糖", created_at: "2026-11-01T10:00:00Z", source: "page" },
  { key: "n2", recipe_id: 5, text: "多放葱", created_at: "2026-11-20T10:00:00Z", source: "chat" },
];

afterEach(() => vi.unstubAllGlobals());

describe("RecipeMemory rating", () => {
  it("sets, changes and clears the rating", async () => {
    const user = userEvent.setup();
    const calls = mockFetch({
      "GET /api/memory/recipes/5/notes": () => [],
      "PUT /api/memory/recipes/5/rating": (body) => ({ score: (body as { score: number | null }).score }),
    });
    renderWithProviders(<RecipeMemory recipeId={5} rating={null} />);

    await user.click(screen.getByRole("button", { name: "4 stars" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "4 stars" })).toHaveAttribute("aria-pressed", "true"));
    expect(callsTo(calls, "PUT", "/api/memory/recipes/5/rating")[0].body).toEqual({ score: 4 });

    await user.click(screen.getByRole("button", { name: "2 stars" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "2 stars" })).toHaveAttribute("aria-pressed", "true"));
    expect(callsTo(calls, "PUT", "/api/memory/recipes/5/rating")[1].body).toEqual({ score: 2 });

    // Clicking the current star clears it.
    await user.click(screen.getByRole("button", { name: "2 stars" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "2 stars" })).toHaveAttribute("aria-pressed", "false"));
    expect(callsTo(calls, "PUT", "/api/memory/recipes/5/rating")[2].body).toEqual({ score: null });
  });

  it("clears with the clear button and starts from the saved rating", async () => {
    const user = userEvent.setup();
    const calls = mockFetch({
      "GET /api/memory/recipes/5/notes": () => [],
      "PUT /api/memory/recipes/5/rating": () => ({ score: null }),
    });
    renderWithProviders(<RecipeMemory recipeId={5} rating={3} />);
    expect(screen.getByRole("button", { name: "3 stars" })).toHaveAttribute("aria-pressed", "true");
    await user.click(screen.getByRole("button", { name: "Clear rating" }));
    await waitFor(() => expect(callsTo(calls, "PUT", "/api/memory/recipes/5/rating")).toHaveLength(1));
    expect(screen.queryByRole("button", { name: "Clear rating" })).toBeNull();
  });
});

describe("RecipeMemory notes", () => {
  it("lists the notes newest first", async () => {
    mockFetch({ "GET /api/memory/recipes/5/notes": () => NOTES });
    renderWithProviders(<RecipeMemory recipeId={5} rating={null} />);
    const items = await screen.findAllByRole("listitem");
    expect(items[0]).toHaveTextContent("多放葱");
    expect(items[1]).toHaveTextContent("少放糖");
  });

  it("adds a note", async () => {
    const user = userEvent.setup();
    const calls = mockFetch({
      "GET /api/memory/recipes/5/notes": () => [],
      "POST /api/memory/recipes/5/notes": (body) => reply(201, { ...NOTES[0], text: (body as { text: string }).text }),
    });
    renderWithProviders(<RecipeMemory recipeId={5} rating={null} />);
    await user.type(screen.getByRole("textbox", { name: "Note" }), "加点醋");
    await user.click(screen.getByRole("button", { name: "Add a note" }));
    expect(await screen.findByText("加点醋")).toBeInTheDocument();
    expect(callsTo(calls, "POST", "/api/memory/recipes/5/notes")[0].body).toEqual({ text: "加点醋" });
    expect(screen.getByRole("textbox", { name: "Note" })).toHaveValue("");
  });

  it("shows the inline error for a duplicate note", async () => {
    const user = userEvent.setup();
    mockFetch({
      "GET /api/memory/recipes/5/notes": () => NOTES,
      "POST /api/memory/recipes/5/notes": () => reply(409, { code: "duplicate_note" }),
    });
    renderWithProviders(<RecipeMemory recipeId={5} rating={null} />);
    await screen.findByText("少放糖");
    await user.type(screen.getByRole("textbox", { name: "Note" }), "少放糖");
    await user.click(screen.getByRole("button", { name: "Add a note" }));
    expect(await screen.findByText("That note already exists.")).toBeInTheDocument();
  });

  it("edits a note", async () => {
    const user = userEvent.setup();
    const calls = mockFetch({
      "GET /api/memory/recipes/5/notes": () => NOTES,
      "PATCH /api/memory/recipes/5/notes/n1": (body) => ({ ...NOTES[0], text: (body as { text: string }).text }),
    });
    renderWithProviders(<RecipeMemory recipeId={5} rating={null} />);
    const row = (await screen.findByText("少放糖")).closest("li") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Edit" }));
    const field = within(row).getByRole("textbox");
    await user.clear(field);
    await user.type(field, "不放糖");
    await user.click(within(row).getByRole("button", { name: "Save" }));
    expect(await screen.findByText("不放糖")).toBeInTheDocument();
    expect(callsTo(calls, "PATCH", "/api/memory/recipes/5/notes/n1")[0].body).toEqual({ text: "不放糖" });
  });

  it("cancels an edit without a request", async () => {
    const user = userEvent.setup();
    const calls = mockFetch({ "GET /api/memory/recipes/5/notes": () => NOTES });
    renderWithProviders(<RecipeMemory recipeId={5} rating={null} />);
    const row = (await screen.findByText("少放糖")).closest("li") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Edit" }));
    await user.click(within(row).getByRole("button", { name: "Cancel" }));
    expect(within(row).queryByRole("textbox")).toBeNull();
    expect(calls.filter((call) => call.method === "PATCH")).toHaveLength(0);
  });

  it("deletes a note after the inline confirm", async () => {
    const user = userEvent.setup();
    const calls = mockFetch({
      "GET /api/memory/recipes/5/notes": () => NOTES,
      "DELETE /api/memory/recipes/5/notes/n1": () => new Response(null, { status: 204 }),
    });
    renderWithProviders(<RecipeMemory recipeId={5} rating={null} />);
    const row = (await screen.findByText("少放糖")).closest("li") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Delete" }));
    expect(callsTo(calls, "DELETE", "/api/memory/recipes/5/notes/n1")).toHaveLength(0);
    await user.click(within(row).getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(screen.queryByText("少放糖")).toBeNull());
    expect(callsTo(calls, "DELETE", "/api/memory/recipes/5/notes/n1")).toHaveLength(1);
  });
});

describe("RecipeMemory edit keys and trimming", () => {
  it("saves with Enter (trimmed) and cancels with Escape", async () => {
    const user = userEvent.setup();
    const calls = mockFetch({
      "GET /api/memory/recipes/5/notes": () => NOTES,
      "PATCH /api/memory/recipes/5/notes/n1": (body) => ({ ...NOTES[0], text: (body as { text: string }).text }),
    });
    renderWithProviders(<RecipeMemory recipeId={5} rating={null} />);
    const row = (await screen.findByText("少放糖")).closest("li") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Edit" }));
    await user.type(within(row).getByRole("textbox"), "{Escape}");
    expect(within(row).queryByRole("textbox")).toBeNull();
    expect(screen.getByText("少放糖")).toBeInTheDocument();

    await user.click(within(row).getByRole("button", { name: "Edit" }));
    const field = within(row).getByRole("textbox");
    await user.clear(field);
    await user.type(field, "  不放糖  {Enter}");
    expect(await screen.findByText("不放糖")).toBeInTheDocument();
    expect(callsTo(calls, "PATCH", "/api/memory/recipes/5/notes/n1")[0].body).toEqual({ text: "不放糖" });
  });
});
