import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ShoppingList } from "@/components/ShoppingList";
import { type ListView, shoppingText } from "@/lib/shopping";
import { callsTo, mockFetch, renderWithProviders, reply } from "@/test/helpers";
import { exampleList, item, translator } from "@/test/shoppingFixtures";

const PATH = "/api/chat/threads/t1/shopping-lists/7";
const tEn = translator("en");

function Harness({ initial }: { initial: ListView }) {
  const [list, setList] = useState(initial);
  return <ShoppingList threadId="t1" list={list} onChange={setList} />;
}

afterEach(() => vi.unstubAllGlobals());

describe("ShoppingList", () => {
  it("renders the groups in order with each line's parts", () => {
    renderWithProviders(<Harness initial={exampleList()} />);
    const headings = screen.getAllByRole("heading", { level: 4 }).map((h) => h.textContent);
    expect(headings).toEqual(["Vegetables", "Meat", "Eggs and dairy"]);
    expect(screen.getByText("番茄炒蛋: 3 piece, have 2 piece")).toBeInTheDocument();
    expect(screen.getByDisplayValue("1 piece more")).toBeInTheDocument();
  });

  it("removes a generated line by naming its key", async () => {
    const calls = mockFetch({
      [`PUT ${PATH}`]: (body) => ({
        ...exampleList(),
        items: (body as { items: ListView["items"] }).items,
      }),
    });
    renderWithProviders(<Harness initial={exampleList()} />);
    await userEvent.click(screen.getByRole("button", { name: "Remove 番茄" }));
    await waitFor(() => expect(screen.queryByDisplayValue("番茄")).toBeNull());
    const body = callsTo(calls, "PUT", PATH)[0].body as { items: { key: string }[]; removed_keys: string[] };
    expect(body.items.map((i) => i.key)).toEqual(["i:2", "i:3", "i:4"]);
    expect(body.removed_keys).toEqual(["i:1"]);
  });

  it("saves an edited amount as the line's note", async () => {
    const calls = mockFetch({
      [`PUT ${PATH}`]: (body) => ({ ...exampleList(), items: (body as { items: ListView["items"] }).items }),
    });
    renderWithProviders(<Harness initial={exampleList()} />);
    const field = screen.getByLabelText("Amount of 番茄");
    await userEvent.clear(field);
    await userEvent.type(field, "5个{Enter}");
    await waitFor(() => expect(callsTo(calls, "PUT", PATH)).toHaveLength(1));
    const body = callsTo(calls, "PUT", PATH)[0].body as { items: { key: string; note: string | null; edited: boolean }[] };
    expect(body.items[0]).toMatchObject({ key: "i:1", note: "5个", edited: true });
    expect(body.items[1]).toMatchObject({ key: "i:2", note: null, edited: false });
  });

  it("adds a line and puts it in the group the dictionary names", async () => {
    const calls = mockFetch({
      "POST /api/chat/threads/t1/shopping-lists/group": () => ({ group: "vegetable" }),
      [`PUT ${PATH}`]: (body) => ({ ...exampleList(), items: (body as { items: ListView["items"] }).items }),
    });
    renderWithProviders(<Harness initial={exampleList()} />);
    await userEvent.click(screen.getByRole("button", { name: "+ Add a line" }));
    await userEvent.type(screen.getByLabelText("New line name"), "香菜");
    await userEvent.type(screen.getByLabelText("New line amount"), "一把");
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    await screen.findByLabelText("Amount of 香菜");
    expect(callsTo(calls, "POST", "/api/chat/threads/t1/shopping-lists/group")[0].body).toEqual({ name: "香菜" });
    const body = callsTo(calls, "PUT", PATH)[0].body as { items: Record<string, unknown>[] };
    const added = body.items.find((i) => (i.names as string[])[0] === "香菜");
    expect(added).toMatchObject({ group: "vegetable", note: "一把", added: true });
    expect(String(added?.key).startsWith("u:")).toBe(true);
    // Under Vegetables, the first group.
    const vegetables = screen.getByRole("heading", { name: "Vegetables" }).closest("section") as HTMLElement;
    expect(vegetables.querySelector('[aria-label="Amount of 香菜"]')).not.toBeNull();
  });

  it("an empty list says nothing to buy, and can add and confirm", async () => {
    const calls = mockFetch({
      "POST /api/chat/threads/t1/shopping-lists/group": () => ({ group: "other" }),
      [`PUT ${PATH}`]: (body) => ({ ...exampleList(), items: (body as { items: ListView["items"] }).items }),
      [`POST ${PATH}/confirm`]: (body) => ({ ...exampleList(), confirmed: true, items: (body as { items: ListView["items"] }).items }),
    });
    renderWithProviders(<Harness initial={exampleList({ items: [] })} />);
    expect(screen.getByText("Nothing to buy")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm and copy" })).toBeEnabled();
    await userEvent.click(screen.getByRole("button", { name: "+ Add a line" }));
    await userEvent.type(screen.getByLabelText("New line name"), "tissues");
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    await screen.findByLabelText("Amount of tissues");
    expect(screen.queryByText("Nothing to buy")).toBeNull();
    expect(callsTo(calls, "PUT", PATH)).toHaveLength(1);
  });

  it("confirms, then copies the text of what was saved", async () => {
    const user = userEvent.setup();
    const saved = exampleList({ confirmed: true });
    const calls = mockFetch({ [`POST ${PATH}/confirm`]: () => saved });
    const write = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
    renderWithProviders(<Harness initial={exampleList()} />);
    await user.click(screen.getByRole("button", { name: "Confirm and copy" }));
    await waitFor(() => expect(write).toHaveBeenCalledWith(shoppingText(saved, tEn, "en")));
    const body = callsTo(calls, "POST", `${PATH}/confirm`)[0].body as { items: unknown[]; removed_keys: string[] };
    expect(body.items).toHaveLength(4);
    expect(body.removed_keys).toEqual([]);
    expect(await screen.findByText("Confirmed and copied")).toBeInTheDocument();
  });

  it("falls back to a text box when copying is refused", async () => {
    const user = userEvent.setup();
    const saved = exampleList({ confirmed: true });
    mockFetch({ [`POST ${PATH}/confirm`]: () => saved });
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));
    renderWithProviders(<Harness initial={exampleList()} />);
    await user.click(screen.getByRole("button", { name: "Confirm and copy" }));
    const box = await screen.findByRole("textbox", { name: "Shopping list text" });
    expect(box).toHaveValue(shoppingText(saved, tEn, "en"));
  });

  it("shows unconfirmed changes after editing a confirmed list", async () => {
    mockFetch({
      [`PUT ${PATH}`]: (body) => ({
        ...exampleList(),
        confirmed: false,
        items: (body as { items: ListView["items"] }).items,
      }),
    });
    renderWithProviders(<Harness initial={exampleList({ confirmed: true, items: [item({})] })} />);
    expect(screen.queryByText("Unconfirmed changes")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Remove 番茄" }));
    expect(await screen.findByText("Unconfirmed changes")).toBeInTheDocument();
  });

  it("selects the fallback text so it can be copied at once", async () => {
    const user = userEvent.setup();
    const saved = exampleList({ confirmed: true });
    mockFetch({ [`POST ${PATH}/confirm`]: () => saved });
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));
    renderWithProviders(<Harness initial={exampleList()} />);
    await user.click(screen.getByRole("button", { name: "Confirm and copy" }));
    const box = (await screen.findByRole("textbox", { name: "Shopping list text" })) as HTMLTextAreaElement;
    await waitFor(() => expect(box).toHaveFocus());
    expect(box.selectionStart).toBe(0);
    expect(box.selectionEnd).toBe(box.value.length);
  });

  it("one click saves a typed amount and confirms", async () => {
    const user = userEvent.setup();
    const put = (body: unknown) => ({ ...exampleList(), items: (body as { items: ListView["items"] }).items });
    const calls = mockFetch({
      [`PUT ${PATH}`]: put,
      [`POST ${PATH}/confirm`]: (body) => ({ ...put(body), confirmed: true }),
    });
    const write = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
    renderWithProviders(<Harness initial={exampleList()} />);
    const field = screen.getByLabelText("Amount of 番茄");
    await user.clear(field);
    await user.type(field, "5个");
    await user.click(screen.getByRole("button", { name: "Confirm and copy" }));
    await waitFor(() => expect(write).toHaveBeenCalled());
    const confirms = callsTo(calls, "POST", `${PATH}/confirm`);
    expect(confirms).toHaveLength(1);
    const items = (confirms[0].body as { items: { key: string; note: string | null }[] }).items;
    expect(items.find((i) => i.key === "i:1")?.note).toBe("5个");
    expect(write.mock.calls[0][0]).toContain("- 番茄 5个");
  });

  it("confirms on a second click after a failed confirm", async () => {
    const user = userEvent.setup();
    const saved = exampleList({ confirmed: true });
    let tries = 0;
    mockFetch({
      [`POST ${PATH}/confirm`]: () => {
        tries += 1;
        return tries === 1 ? reply(500, { code: "internal" }) : saved;
      },
    });
    const write = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
    renderWithProviders(<Harness initial={exampleList()} />);
    await user.click(screen.getByRole("button", { name: "Confirm and copy" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm and copy" }));
    await waitFor(() => expect(write).toHaveBeenCalledWith(shoppingText(saved, tEn, "en")));
  });

  it("confirms after an earlier edit failed", async () => {
    const user = userEvent.setup();
    const saved = exampleList({ confirmed: true });
    const calls = mockFetch({
      [`PUT ${PATH}`]: () => reply(500, { code: "internal" }),
      [`POST ${PATH}/confirm`]: () => saved,
    });
    const write = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
    renderWithProviders(<Harness initial={exampleList()} />);
    await user.click(screen.getByRole("button", { name: "Remove 番茄" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm and copy" }));
    await waitFor(() => expect(write).toHaveBeenCalled());
    expect(callsTo(calls, "POST", `${PATH}/confirm`)).toHaveLength(1);
  });
});
