import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ShoppingList } from "@/components/ShoppingList";
import { type ListView, shoppingText } from "@/lib/shopping";
import { callsTo, mockFetch, renderWithProviders, reply } from "@/test/helpers";
import { exampleList, item, part, translator } from "@/test/shoppingFixtures";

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
    expect(screen.getByText("番茄炒蛋: 3 pieces, have 2 pieces")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Amount of 鸡蛋" })).toHaveTextContent("1 piece more");
  });

  it("reads first: no inputs, one two-line row per line with the x beside it", () => {
    renderWithProviders(<Harness initial={exampleList()} />);
    expect(screen.queryAllByRole("textbox")).toHaveLength(0);
    expect(screen.queryAllByRole("combobox")).toHaveLength(0);
    const rows = document.querySelectorAll("li.shopping-line");
    expect(rows).toHaveLength(4);
    for (const row of rows) {
      expect(row.children).toHaveLength(2);
      expect(row.children[0].querySelector(".shopping-main")).not.toBeNull();
      expect(row.children[1].tagName).toBe("BUTTON");
      expect(row.children[1]).toHaveAccessibleName(/^Remove /);
      // A remove-at-once button: muted until hover or focus (spec 6.2, "Remove buttons").
      expect(row.children[1]).toHaveClass("btn-remove");
      expect(row.children[1]).not.toHaveClass("btn-danger-text");
    }
    // The status sits in the header line.
    const status = within(screen.getByRole("region", { name: "Shopping list" })).getByRole("status");
    expect(status.closest(".shopping-head")).not.toBeNull();
  });

  it("opens an input on click, commits on Enter and cancels on Escape", async () => {
    const user = userEvent.setup();
    const calls = mockFetch({
      [`PUT ${PATH}`]: (body) => ({ ...exampleList(), items: (body as { items: ListView["items"] }).items }),
    });
    renderWithProviders(<Harness initial={exampleList()} />);
    await user.click(screen.getByRole("button", { name: "Name of 番茄" }));
    const field = screen.getByRole("textbox", { name: "Name of 番茄" });
    expect(field).toHaveFocus();
    await user.type(field, "x{Escape}");
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.getByRole("button", { name: "Name of 番茄" })).toBeInTheDocument();
    expect(callsTo(calls, "PUT", PATH)).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Name of 番茄" }));
    await user.clear(screen.getByRole("textbox", { name: "Name of 番茄" }));
    await user.type(screen.getByRole("textbox", { name: "Name of 番茄" }), "西红柿{Enter}");
    await waitFor(() => expect(callsTo(calls, "PUT", PATH)).toHaveLength(1));
    const body = callsTo(calls, "PUT", PATH)[0].body as { items: { names: string[] }[] };
    expect(body.items[0].names).toEqual(["西红柿"]);
    expect(await screen.findByRole("button", { name: "Name of 西红柿" })).toBeInTheDocument();
  });

  it("has a second line only when there is a detail, and always names the dish", () => {
    const list = exampleList({
      items: [
        item({ key: "i:1", names: ["味素"], parts: [part({ title: "丸子汤", text: "味素" })] }),
        item({ key: "i:2", names: ["盐"], parts: [] }),
      ],
    });
    renderWithProviders(<Harness initial={list} />);
    const rows = document.querySelectorAll("li.shopping-line");
    expect(rows[0].querySelector(".shopping-detail")).toHaveTextContent("丸子汤");
    expect(rows[1].querySelector(".shopping-detail")).toBeNull();
  });

  it("keeps an either line's name read-only", () => {
    renderWithProviders(<Harness initial={exampleList({ items: [item({ names: ["葱", "洋葱"] })] })} />);
    expect(screen.queryByRole("button", { name: /Name of/ })).toBeNull();
    expect(screen.getByText("葱 or 洋葱")).toBeInTheDocument();
  });

  it("shows an added line as added, with the group select only after Change group", async () => {
    const user = userEvent.setup();
    const calls = mockFetch({
      [`PUT ${PATH}`]: (body) => ({ ...exampleList(), items: (body as { items: ListView["items"] }).items }),
    });
    const list = exampleList({ items: [item({ key: "u:1", names: ["香菜"], added: true })] });
    renderWithProviders(<Harness initial={list} />);
    expect(screen.getByText(/Added by you/)).toBeInTheDocument();
    expect(screen.queryByRole("combobox")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Change group" }));
    const select = screen.getByRole("combobox", { name: "Group of 香菜" });
    // A change alone (an arrow key on a closed select) neither saves nor hides it.
    await user.selectOptions(select, "meat");
    expect(screen.getByRole("combobox", { name: "Group of 香菜" })).toBeInTheDocument();
    expect(callsTo(calls, "PUT", PATH)).toHaveLength(0);
    await user.tab();
    await waitFor(() => expect(callsTo(calls, "PUT", PATH)).toHaveLength(1));
    const body = callsTo(calls, "PUT", PATH)[0].body as { items: { group: string }[] };
    expect(body.items[0].group).toBe("meat");
    await waitFor(() => expect(screen.queryByRole("combobox")).toBeNull());
  });

  it("Escape closes the group select without saving and returns focus", async () => {
    const user = userEvent.setup();
    const calls = mockFetch({});
    const list = exampleList({ items: [item({ key: "u:1", names: ["香菜"], added: true })] });
    renderWithProviders(<Harness initial={list} />);
    await user.click(screen.getByRole("button", { name: "Change group" }));
    await user.selectOptions(screen.getByRole("combobox"), "meat");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.getByRole("button", { name: "Change group" })).toHaveFocus();
    expect(callsTo(calls, "PUT", PATH)).toHaveLength(0);
  });

  it("returns focus to the field after Enter or Escape", async () => {
    const user = userEvent.setup();
    mockFetch({
      [`PUT ${PATH}`]: (body) => ({ ...exampleList(), items: (body as { items: ListView["items"] }).items }),
    });
    renderWithProviders(<Harness initial={exampleList()} />);
    await user.click(screen.getByRole("button", { name: "Amount of 番茄" }));
    await user.keyboard("{Escape}");
    expect(screen.getByRole("button", { name: "Amount of 番茄" })).toHaveFocus();
    await user.click(screen.getByRole("button", { name: "Amount of 番茄" }));
    await user.type(screen.getByRole("textbox", { name: "Amount of 番茄" }), "5个{Enter}");
    await waitFor(() => expect(screen.getByRole("button", { name: "Amount of 番茄" })).toHaveFocus());
  });

  it("queues writes: a field left open saves on top of a slower write, and confirm waits for both", async () => {
    const user = userEvent.setup();
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    let puts = 0;
    const put = async (body: unknown) => {
      puts += 1;
      if (puts === 1) await gate;
      return { ...exampleList(), items: (body as { items: ListView["items"] }).items };
    };
    const calls = mockFetch({
      [`PUT ${PATH}`]: put,
      [`POST ${PATH}/confirm`]: (body) => ({ ...exampleList(), confirmed: true, items: (body as { items: ListView["items"] }).items }),
    });
    vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
    renderWithProviders(<Harness initial={exampleList()} />);
    await user.click(screen.getByRole("button", { name: "Amount of 番茄" }));
    await user.type(screen.getByRole("textbox", { name: "Amount of 番茄" }), "5个");
    // A slow write removes another line while the field is still open.
    fireEvent.click(screen.getByRole("button", { name: "Remove 大葱" }));
    await waitFor(() => expect(callsTo(calls, "PUT", PATH)).toHaveLength(1));
    await user.tab();
    expect(callsTo(calls, "PUT", PATH)).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Confirm and copy" }));
    expect(callsTo(calls, "POST", `${PATH}/confirm`)).toHaveLength(0);
    release();
    await waitFor(() => expect(callsTo(calls, "POST", `${PATH}/confirm`)).toHaveLength(1));
    const second = callsTo(calls, "PUT", PATH)[1].body as { items: { key: string; note: string | null }[] };
    expect(second.items.map((i) => i.key)).toEqual(["i:1", "i:3", "i:4"]);
    expect(second.items[0].note).toBe("5个");
    const confirmed = callsTo(calls, "POST", `${PATH}/confirm`)[0].body as { items: { key: string; note: string | null }[] };
    expect(confirmed.items.map((i) => i.key)).toEqual(["i:1", "i:3", "i:4"]);
    expect(confirmed.items[0].note).toBe("5个");
  });

  it("a click on x lands while a field's commit is still in flight", async () => {
    const user = userEvent.setup();
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    let puts = 0;
    const calls = mockFetch({
      [`PUT ${PATH}`]: async (body) => {
        puts += 1;
        if (puts === 1) await gate;
        return { ...exampleList(), items: (body as { items: ListView["items"] }).items };
      },
    });
    renderWithProviders(<Harness initial={exampleList()} />);
    await user.click(screen.getByRole("button", { name: "Amount of 番茄" }));
    await user.type(screen.getByRole("textbox", { name: "Amount of 番茄" }), "5个");
    // The mousedown blurs the field and starts its write; the click must still remove the line.
    await user.click(screen.getByRole("button", { name: "Remove 大葱" }));
    release();
    await waitFor(() => expect(callsTo(calls, "PUT", PATH)).toHaveLength(2));
    const second = callsTo(calls, "PUT", PATH)[1].body as { items: { key: string; note: string | null }[]; removed_keys: string[] };
    expect(second.items.map((i) => i.key)).toEqual(["i:1", "i:3", "i:4"]);
    expect(second.items[0].note).toBe("5个");
    expect(second.removed_keys).toEqual(["i:2"]);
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
    await waitFor(() => expect(screen.queryByRole("button", { name: "Name of 番茄" })).toBeNull());
    const body = callsTo(calls, "PUT", PATH)[0].body as { items: { key: string }[]; removed_keys: string[] };
    expect(body.items.map((i) => i.key)).toEqual(["i:2", "i:3", "i:4"]);
    expect(body.removed_keys).toEqual(["i:1"]);
  });

  it("saves an edited amount as the line's note", async () => {
    const calls = mockFetch({
      [`PUT ${PATH}`]: (body) => ({ ...exampleList(), items: (body as { items: ListView["items"] }).items }),
    });
    renderWithProviders(<Harness initial={exampleList()} />);
    await userEvent.click(screen.getByRole("button", { name: "Amount of 番茄" }));
    const field = screen.getByLabelText("Amount of 番茄");
    await userEvent.clear(field);
    await userEvent.type(field, "5个{Enter}");
    await waitFor(() => expect(callsTo(calls, "PUT", PATH)).toHaveLength(1));
    const body = callsTo(calls, "PUT", PATH)[0].body as { items: { key: string; note: string | null; edited: boolean }[] };
    expect(body.items[0]).toMatchObject({ key: "i:1", note: "5个", edited: true });
    expect(body.items[1]).toMatchObject({ key: "i:2", note: null, edited: false });
  });

  it("a cleared amount shows the generated amount again and is not an edit", async () => {
    const user = userEvent.setup();
    const calls = mockFetch({
      [`PUT ${PATH}`]: (body) => ({ ...exampleList(), items: (body as { items: ListView["items"] }).items }),
    });
    const list = exampleList();
    list.items[3] = { ...list.items[3], note: "一盒", edited: true };
    renderWithProviders(<Harness initial={list} />);
    expect(screen.getByRole("button", { name: "Amount of 鸡蛋" })).toHaveTextContent("一盒");
    await user.click(screen.getByRole("button", { name: "Amount of 鸡蛋" }));
    await user.clear(screen.getByRole("textbox", { name: "Amount of 鸡蛋" }));
    await user.keyboard("{Enter}");
    await waitFor(() => expect(callsTo(calls, "PUT", PATH)).toHaveLength(1));
    const body = callsTo(calls, "PUT", PATH)[0].body as { items: { key: string; note: string | null; edited: boolean }[] };
    expect(body.items[3]).toMatchObject({ key: "i:4", note: null, edited: false });
    expect(await screen.findByRole("button", { name: "Amount of 鸡蛋" })).toHaveTextContent("1 piece more");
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
    await screen.findByRole("button", { name: "Amount of 香菜" });
    expect(callsTo(calls, "POST", "/api/chat/threads/t1/shopping-lists/group")[0].body).toEqual({ name: "香菜" });
    const body = callsTo(calls, "PUT", PATH)[0].body as { items: Record<string, unknown>[] };
    const added = body.items.find((i) => (i.names as string[])[0] === "香菜");
    expect(added).toMatchObject({ group: "vegetable", note: "一把", added: true });
    expect(String(added?.key).startsWith("u:")).toBe(true);
    // Under Vegetables, the first group.
    const vegetables = screen.getByRole("heading", { name: "Vegetables" }).closest("section") as HTMLElement;
    expect(vegetables.querySelector('button[aria-label="Amount of 香菜"]')).not.toBeNull();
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
    await screen.findByRole("button", { name: "Amount of tissues" });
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
    expect(await screen.findByText("✓ Confirmed")).toBeInTheDocument();
    expect(screen.getByText("Copied to the clipboard.")).toBeInTheDocument();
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
        ever_confirmed: true,
        items: (body as { items: ListView["items"] }).items,
      }),
    });
    renderWithProviders(
      <Harness initial={exampleList({ confirmed: true, ever_confirmed: true, items: [item({})] })} />,
    );
    expect(screen.queryByText("Changed, not confirmed")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Remove 番茄" }));
    expect(await screen.findByText("Changed, not confirmed")).toBeInTheDocument();
  });

  it("reads the status from the list: never confirmed, changed after a confirm, confirmed", () => {
    const status = () => within(screen.getByRole("region", { name: "Shopping list" })).getByRole("status");
    const { unmount } = renderWithProviders(<Harness initial={exampleList()} />);
    expect(status()).toHaveTextContent("Not confirmed");
    expect(status()).toHaveClass("shopping-status-pending");
    expect(screen.getByText("This list is saved only after you confirm. Confirming also copies it.")).toBeInTheDocument();
    unmount();
    // After a reload: the list was confirmed once and edited since.
    const second = renderWithProviders(<Harness initial={exampleList({ confirmed: false, ever_confirmed: true })} />);
    expect(status()).toHaveTextContent("Changed, not confirmed");
    expect(status()).toHaveClass("shopping-status-pending");
    expect(screen.getByText("This list is saved only after you confirm. Confirming also copies it.")).toBeInTheDocument();
    second.unmount();
    renderWithProviders(<Harness initial={exampleList({ confirmed: true, ever_confirmed: true })} />);
    expect(status()).toHaveTextContent("✓ Confirmed");
    expect(status()).toHaveClass("shopping-status-confirmed");
    expect(screen.queryByText(/This list is saved only after you confirm/)).toBeNull();
  });

  it("drops a confirm queued behind a write refused as stale_list, and says so once", async () => {
    const user = userEvent.setup();
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const fresh = exampleList({ rev: 9 });
    // The first write is refused; a write built on the list read again would pass.
    const calls = mockFetch({
      [`PUT ${PATH}`]: async (body) => {
        if ((body as { rev: number }).rev !== 9) {
          await gate;
          return reply(409, { code: "stale_list" });
        }
        return { ...fresh, items: (body as { items: ListView["items"] }).items, rev: 10 };
      },
      [`GET ${PATH}`]: () => fresh,
      [`POST ${PATH}/confirm`]: (body) => ({ ...fresh, confirmed: true, items: (body as { items: ListView["items"] }).items }),
    });
    const write = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
    renderWithProviders(<Harness initial={exampleList()} />);
    // One write in flight, a second queued behind it, then the confirm.
    fireEvent.click(screen.getByRole("button", { name: "Remove 大葱" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove 羊肉片" }));
    await waitFor(() => expect(callsTo(calls, "PUT", PATH)).toHaveLength(1));
    await user.click(screen.getByRole("button", { name: "Confirm and copy" }));
    release();
    expect(await screen.findByRole("alert")).toHaveTextContent("The list changed elsewhere and was refreshed.");
    await waitFor(() => expect(screen.getByRole("button", { name: "Confirm and copy" })).toBeEnabled());
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(callsTo(calls, "PUT", PATH)).toHaveLength(1);
    expect(callsTo(calls, "POST", `${PATH}/confirm`)).toHaveLength(0);
    expect(write).not.toHaveBeenCalled();
    expect(callsTo(calls, "GET", PATH)).toHaveLength(1);
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    // The user confirms the refreshed list themselves.
    await user.click(screen.getByRole("button", { name: "Confirm and copy" }));
    await waitFor(() => expect(callsTo(calls, "POST", `${PATH}/confirm`)).toHaveLength(1));
    expect((callsTo(calls, "POST", `${PATH}/confirm`)[0].body as { rev: number }).rev).toBe(9);
  });

  it("drops an edit queued behind a write refused as stale_list", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const calls = mockFetch({
      [`PUT ${PATH}`]: async () => {
        await gate;
        return reply(409, { code: "stale_list" });
      },
      [`GET ${PATH}`]: () => exampleList({ rev: 9 }),
    });
    renderWithProviders(<Harness initial={exampleList()} />);
    fireEvent.click(screen.getByRole("button", { name: "Remove 大葱" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove 羊肉片" }));
    release();
    expect(await screen.findByRole("alert")).toHaveTextContent("The list changed elsewhere and was refreshed.");
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(callsTo(calls, "PUT", PATH)).toHaveLength(1);
    expect(callsTo(calls, "GET", PATH)).toHaveLength(1);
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
    await user.click(screen.getByRole("button", { name: "Amount of 番茄" }));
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

  it("sends the revision of the newest list: each queued write the one the last write returned", async () => {
    const user = userEvent.setup();
    let rev = 3;
    const next = (body: unknown, fields: Partial<ListView> = {}) => {
      rev += 1;
      return { ...exampleList(), items: (body as { items: ListView["items"] }).items, rev, ...fields };
    };
    const calls = mockFetch({
      [`PUT ${PATH}`]: (body) => next(body),
      [`POST ${PATH}/confirm`]: (body) => next(body, { confirmed: true }),
    });
    vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
    renderWithProviders(<Harness initial={exampleList()} />);
    fireEvent.click(screen.getByRole("button", { name: "Remove 大葱" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove 羊肉片" }));
    await user.click(screen.getByRole("button", { name: "Confirm and copy" }));
    await waitFor(() => expect(callsTo(calls, "POST", `${PATH}/confirm`)).toHaveLength(1));
    const revs = [...callsTo(calls, "PUT", PATH), ...callsTo(calls, "POST", `${PATH}/confirm`)].map(
      (call) => (call.body as { rev: number }).rev,
    );
    expect(revs).toEqual([3, 4, 5]);
  });

  it("a write refused as stale_list reads the list again and says so", async () => {
    const user = userEvent.setup();
    const fresh = exampleList({
      rev: 9,
      items: [...exampleList().items, item({ key: "u:9", group: "other", names: ["纸巾"], added: true })],
    });
    const calls = mockFetch({
      [`PUT ${PATH}`]: (body) =>
        (body as { rev: number }).rev === 9
          ? { ...fresh, items: (body as { items: ListView["items"] }).items, rev: 10 }
          : reply(409, { code: "stale_list" }),
      [`GET ${PATH}`]: () => fresh,
    });
    renderWithProviders(<Harness initial={exampleList()} />);
    await user.click(screen.getByRole("button", { name: "Remove 大葱" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The list changed elsewhere and was refreshed.");
    // The list another tab wrote shows; the refused removal is not applied.
    expect(screen.getByRole("button", { name: "Name of 纸巾" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Name of 大葱" })).toBeInTheDocument();
    expect(callsTo(calls, "GET", PATH)).toHaveLength(1);
    // The next write is built on the list read again.
    await user.click(screen.getByRole("button", { name: "Remove 大葱" }));
    await waitFor(() => expect(callsTo(calls, "PUT", PATH)).toHaveLength(2));
    const body = callsTo(calls, "PUT", PATH)[1].body as { rev: number; items: ListView["items"] };
    expect(body.rev).toBe(9);
    expect(body.items.map((i) => i.key)).toEqual(["i:1", "i:3", "i:4", "u:9"]);
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });
});
