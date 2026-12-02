import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import en from "../../messages/en.json";
import { PlansView } from "@/components/PlansView";
import type { SavedPlan } from "@/lib/history";
import { shoppingText } from "@/lib/shopping";
import { exampleList, translator } from "@/test/shoppingFixtures";
import { type Call, callsTo, mockFetch, renderWithProviders, reply } from "@/test/helpers";

// The app Link adds the locale prefix itself; here it renders a plain anchor with the same props.
vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const LIST = exampleList({ plan_id: 7, confirmed: true });

function plan(fields: Partial<SavedPlan> = {}): SavedPlan {
  return {
    plan_id: 7,
    saved_at: "2026-11-29T10:00:00",
    headcount: 4,
    titles: ["番茄炒蛋", "葱爆羊肉"],
    dishes: [
      { title: "番茄炒蛋", recipe_id: 11 },
      { title: "葱爆羊肉", recipe_id: 12 },
    ],
    list_state: "confirmed",
    items: LIST.items,
    item_count: LIST.items.length,
    thread_id: "t1",
    conversation_exists: true,
    ...fields,
  };
}

const DISHES_LINE = (_: string, node: Element | null) => node?.tagName === "P" && node.textContent === "番茄炒蛋 · 葱爆羊肉";
const dishesLine = () => screen.findByText(DISHES_LINE);

let calls: Call[];
const onOpenConversation = vi.fn();

function setup(plans: SavedPlan[], routes: Parameters<typeof mockFetch>[0] = {}) {
  calls = mockFetch({
    "GET /api/saved-plans": () => plans,
    "GET /api/saved-plans/7/list": () => LIST,
    ...routes,
  });
  renderWithProviders(<PlansView onOpenConversation={onOpenConversation} />);
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  onOpenConversation.mockReset();
});

describe("PlansView", () => {
  it("a confirmed plan with its conversation has expand, copy and back to the conversation", async () => {
    setup([plan()]);
    expect(await dishesLine()).toBeInTheDocument();
    expect(screen.getByText("Nov 29 · 4 people")).toBeInTheDocument();
    expect(screen.getByText("✓ Confirmed")).toBeInTheDocument();
    expect(screen.getByText(/^To buy: 番茄, 大葱, 羊肉片…/)).toHaveTextContent("(4 items in all)");
    expect(screen.getByRole("button", { name: "Show list" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy list" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Back to the conversation →" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete plan" })).not.toBeInTheDocument();
  });

  it("an unconfirmed plan has expand and 'back to the conversation to confirm', no copy", async () => {
    setup([plan({ list_state: "draft" })]);
    expect(await screen.findByText("Not confirmed")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Show list" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Copy list" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Back to the conversation to confirm →" })).toBeInTheDocument();
  });

  it("a deleted conversation shows 'Conversation deleted' in the link's place and a delete button", async () => {
    setup([plan({ conversation_exists: false })]);
    expect(await screen.findByText("Conversation deleted")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Back to the conversation/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Show list" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy list" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete plan" })).toBeInTheDocument();
  });

  it("a deleted conversation with no list shows only the dishes", async () => {
    setup([plan({ conversation_exists: false, list_state: "none", items: [], item_count: 0 })]);
    expect(await dishesLine()).toBeInTheDocument();
    expect(screen.getByText("The list was not confirmed and was deleted with the conversation")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show list" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Copy list" })).not.toBeInTheDocument();
    expect(screen.queryByText(/^To buy/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete plan" })).toBeInTheDocument();
    expect(screen.queryByText("Conversation deleted")).not.toBeInTheDocument();
  });

  it("a dish with a recipe links to its page in a new tab; one whose recipe is gone is plain text", async () => {
    setup([plan({ dishes: [{ title: "番茄炒蛋", recipe_id: 11 }, { title: "葱爆羊肉", recipe_id: null }] })]);
    const link = await screen.findByRole("link", { name: "番茄炒蛋" });
    expect(link.getAttribute("href")).toMatch(/\/library\/11$/);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.queryByRole("link", { name: "葱爆羊肉" })).not.toBeInTheDocument();
    expect(await dishesLine()).toBeInTheDocument();
  });

  it("leaves out the people part when the headcount is unknown", async () => {
    setup([plan({ headcount: null })]);
    expect(await screen.findByText("Nov 29")).toBeInTheDocument();
  });

  it("expand shows the list read only, grouped by category", async () => {
    setup([plan()]);
    await userEvent.click(await screen.findByRole("button", { name: "Show list" }));
    const list = await screen.findByRole("region", { name: "Shopping list" });
    expect(within(list).getByRole("heading", { name: "Vegetables" })).toBeInTheDocument();
    expect(within(list).getByRole("heading", { name: "Meat" })).toBeInTheDocument();
    expect(within(list).getByText("羊肉片")).toBeInTheDocument();
    // Each line names the dishes that use it.
    expect(within(list).getByText(/葱爆羊肉: 300 g/)).toBeInTheDocument();
    // Read only: no editing controls.
    expect(within(list).queryByRole("button")).not.toBeInTheDocument();
    expect(within(list).queryByRole("textbox")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Hide list" }));
    expect(screen.queryByRole("region", { name: "Shopping list" })).not.toBeInTheDocument();
  });

  it("copy writes the same text the chat's confirm copies", async () => {
    const user = userEvent.setup();
    const write = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
    setup([plan()]);
    await user.click(await screen.findByRole("button", { name: "Copy list" }));
    expect(await screen.findByText("Copied")).toBeInTheDocument();
    expect(write).toHaveBeenCalledWith(shoppingText(LIST, translator("en"), "en"));
  });

  it("copy shows the text in a box when copying is refused", async () => {
    const user = userEvent.setup();
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));
    setup([plan()]);
    await user.click(await screen.findByRole("button", { name: "Copy list" }));
    const box = await screen.findByRole("textbox", { name: "Shopping list text" });
    expect(box).toHaveValue(shoppingText(LIST, translator("en"), "en"));
  });

  it("delete asks with the recently-cooked warning, then removes the card", async () => {
    setup([plan({ conversation_exists: false })], { "DELETE /api/saved-plans/7": () => new Response(null, { status: 204 }) });
    await userEvent.click(await screen.findByRole("button", { name: "Delete plan" }));
    const dialog = screen.getByRole("dialog", { name: "Delete this plan?" });
    expect(within(dialog).getByText("Nov 29 · 4 people: 番茄炒蛋 · 葱爆羊肉")).toBeInTheDocument();
    expect(within(dialog).getByText(/no longer counts as recently cooked/)).toBeInTheDocument();
    expect(callsTo(calls, "DELETE", "/api/saved-plans/7")).toHaveLength(0);
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    expect(callsTo(calls, "DELETE", "/api/saved-plans/7")).toHaveLength(1);
    await screen.findByText("Saved plans and lists will show here.");
    expect(screen.queryByText(DISHES_LINE, { selector: "p" })).not.toBeInTheDocument();
  });

  it("a delete refused because the conversation exists again says so and reads the plans again", async () => {
    let reads = 0;
    setup([], {
      "GET /api/saved-plans": () => {
        reads += 1;
        return [plan({ conversation_exists: reads === 1 ? false : true })];
      },
      "DELETE /api/saved-plans/7": () => reply(409, { code: "conversation_exists", suggest_paste: false }),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Delete plan" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    const notice = await screen.findByRole("alert");
    expect(notice).toHaveTextContent(en.errors.conversation_exists);
    expect(notice).not.toHaveTextContent(en.errors.unknown);
    expect(await screen.findByRole("button", { name: "Back to the conversation →" })).toBeInTheDocument();
    expect(reads).toBe(2);
  });

  it("a delete of a plan that is already gone reads the plans again without a notice", async () => {
    let reads = 0;
    setup([], {
      "GET /api/saved-plans": () => {
        reads += 1;
        return reads === 1 ? [plan({ conversation_exists: false })] : [];
      },
      "DELETE /api/saved-plans/7": () => reply(404, { code: "not_found", suggest_paste: false }),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Delete plan" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("Saved plans and lists will show here.")).toBeInTheDocument();
    expect(reads).toBe(2);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("cancelling the delete keeps the card", async () => {
    setup([plan({ conversation_exists: false })]);
    await userEvent.click(await screen.findByRole("button", { name: "Delete plan" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(callsTo(calls, "DELETE", "/api/saved-plans/7")).toHaveLength(0);
    expect(screen.getByText(DISHES_LINE, { selector: "p" })).toBeInTheDocument();
  });

  it("shows the empty line when there are no plans", async () => {
    setup([]);
    expect(await screen.findByText("Saved plans and lists will show here.")).toBeInTheDocument();
  });

  it("back to the conversation opens it", async () => {
    setup([plan({ thread_id: "t9" })]);
    await userEvent.click(await screen.findByRole("button", { name: "Back to the conversation →" }));
    expect(onOpenConversation).toHaveBeenCalledWith("t9");
  });
  it("disables both ways back while the page holds the open conversation", async () => {
    calls = mockFetch({
      "GET /api/saved-plans": () => [
        plan({ plan_id: 7, list_state: "confirmed" }),
        plan({ plan_id: 8, list_state: "draft" }),
        plan({ plan_id: 9, list_state: "none", items: [], item_count: 0 }),
      ],
    });
    renderWithProviders(<PlansView onOpenConversation={onOpenConversation} disabled />);
    const backs = await screen.findAllByRole("button", { name: "Back to the conversation →" });
    expect(backs).toHaveLength(2);
    backs.forEach((button) => expect(button).toBeDisabled());
    expect(screen.getByRole("button", { name: "Back to the conversation to confirm →" })).toBeDisabled();
  });

  it("an expanded card stops showing a list that was deleted", async () => {
    let gone = false;
    calls = mockFetch({
      "GET /api/saved-plans": () => [
        gone
          ? plan({ list_state: "none", items: [], item_count: 0, conversation_exists: false })
          : plan({ list_state: "draft" }),
      ],
      "GET /api/saved-plans/7/list": () => LIST,
    });
    function Reloading() {
      const [key, setKey] = useState(0);
      return (
        <>
          <button type="button" onClick={() => setKey(1)}>
            reload
          </button>
          <PlansView onOpenConversation={onOpenConversation} reloadKey={key} />
        </>
      );
    }
    renderWithProviders(<Reloading />);
    await userEvent.click(await screen.findByRole("button", { name: "Show list" }));
    expect(await screen.findByRole("region", { name: "Shopping list" })).toBeInTheDocument();
    gone = true;
    await userEvent.click(screen.getByRole("button", { name: "reload" }));
    expect(await screen.findByText("The list was not confirmed and was deleted with the conversation")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Shopping list" })).not.toBeInTheDocument();
  });
});
