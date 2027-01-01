import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "../../messages/en.json";
import { ChatPage } from "@/components/ChatPage";
import { type NextAction, THREAD_KEY } from "@/lib/chat";
import { plan } from "@/test/chatFixtures";
import { exampleList } from "@/test/shoppingFixtures";
import {
  backendCrash,
  type Call,
  callsTo,
  mockFetch,
  proxyFailure,
  renderWithProviders,
  reply,
} from "@/test/helpers";

// The app Link needs the Next router; a plain anchor is enough for these tests.
vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

function frame(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}

function stream(...frames: string[]): Response {
  return new Response(frames.join(""), { headers: { "Content-Type": "text/event-stream" } });
}

const DONE = frame("done", {});

let calls: Call[];

function setup(routes: Parameters<typeof mockFetch>[0] = {}) {
  calls = mockFetch({
    "GET /api/preferences/request-style": () => ({ value: null }),
    "POST /api/chat/threads": () => ({ thread_id: "t1" }),
    ...routes,
  });
  renderWithProviders(<ChatPage />);
}

async function send(text: string) {
  await userEvent.type(screen.getByRole("textbox", { name: "Your message" }), text);
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
}

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.unstubAllGlobals());

describe("ChatPage", () => {
  it("shows the fixed provider notice under the input", () => {
    setup();
    expect(screen.getByText(/sent to an AI model provider to plan meals/)).toBeInTheDocument();
  });

  it("starts a thread on the first message, remembers it, and shows the reply and plan", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(
          frame("progress", { step: "parse" }),
          frame("message", { role: "assistant", text: "Here is a plan." }),
          frame("plan", plan()),
          DONE,
        ),
    });
    await send("dinner for me");
    expect(await screen.findByText("Here is a plan.")).toBeInTheDocument();
    expect(screen.getByText("dinner for me")).toBeInTheDocument();
    expect(screen.getByText(/check the actual ingredients for allergens/)).toBeInTheDocument();
    expect(window.localStorage.getItem(THREAD_KEY)).toBe("t1");
    expect(callsTo(calls, "POST", "/api/chat/threads/t1/messages")[0].body).toEqual({
      text: "dinner for me",
      locale: "en",
    });
  });

  it("shows a one-line status while the run progresses", async () => {
    let controller!: ReadableStreamDefaultController<Uint8Array>;
    const encoder = new TextEncoder();
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        new Response(
          new ReadableStream<Uint8Array>({
            start(c) {
              controller = c;
              c.enqueue(encoder.encode(frame("progress", { step: "search" })));
            },
          }),
        ),
    });
    await send("hi");
    expect(await screen.findByText("Searching your recipes…")).toBeInTheDocument();
    controller.enqueue(encoder.encode(frame("message", { role: "assistant", text: "Done." }) + DONE));
    controller.close();
    expect(await screen.findByText("Done.")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText("Searching your recipes…")).toBeNull());
  });

  it("shows the replying line for the reply progress step", async () => {
    let controller!: ReadableStreamDefaultController<Uint8Array>;
    const encoder = new TextEncoder();
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        new Response(
          new ReadableStream<Uint8Array>({
            start(c) {
              controller = c;
              c.enqueue(encoder.encode(frame("progress", { step: "reply" })));
            },
          }),
        ),
    });
    await send("hi");
    expect(await screen.findByText(en.chat.progress.reply)).toBeInTheDocument();
    expect(en.chat.progress.reply).toBe("Replying…");
    controller.enqueue(encoder.encode(frame("message", { role: "assistant", text: "Got it." }) + DONE));
    controller.close();
    expect(await screen.findByText("Got it.")).toBeInTheDocument();
  });

  it("asks the request-style question and resumes with the choice", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(frame("interrupt", { kind: "request_style" }), DONE),
      "POST /api/chat/threads/t1/resume": () =>
        stream(frame("message", { role: "assistant", text: "Planning with your choice." }), DONE),
    });
    await send("dinner");
    expect(await screen.findByRole("button", { name: "Ask me first" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Plan, then I adjust" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Ask me first" }));
    expect(await screen.findByText("Planning with your choice.")).toBeInTheDocument();
    expect(callsTo(calls, "POST", "/api/chat/threads/t1/resume")[0].body).toEqual({
      value: "ask_first",
      locale: "en",
    });
    expect(screen.queryByRole("button", { name: "Ask me first" })).toBeNull();
  });

  it("resumes with null when the request-style question is skipped", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(frame("interrupt", { kind: "request_style" }), DONE),
      "POST /api/chat/threads/t1/resume": () => stream(DONE),
    });
    await send("dinner");
    await userEvent.click(await screen.findByRole("button", { name: "Skip" }));
    await waitFor(() => expect(callsTo(calls, "POST", "/api/chat/threads/t1/resume")).toHaveLength(1));
    expect(callsTo(calls, "POST", "/api/chat/threads/t1/resume")[0].body).toEqual({
      value: null,
      locale: "en",
    });
  });

  it("sends the next message as the answer to a pending question", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(frame("interrupt", { kind: "question", fields: ["mode"] }), DONE),
      "POST /api/chat/threads/t1/resume": () =>
        stream(frame("message", { role: "assistant", text: "Thanks." }), DONE),
    });
    await send("dinner");
    expect(await screen.findByText(/whether to cook only from the fridge/)).toBeInTheDocument();
    await send("shopping is fine");
    expect(await screen.findByText("Thanks.")).toBeInTheDocument();
    expect(callsTo(calls, "POST", "/api/chat/threads/t1/resume")[0].body).toEqual({
      value: "shopping is fine",
      locale: "en",
    });
    expect(callsTo(calls, "POST", "/api/chat/threads/t1/messages")).toHaveLength(1);
    // The question stays in place after it is answered.
    expect(screen.getAllByText(/whether to cook only from the fridge/)).toHaveLength(1);
  });

  it("restores the conversation and a pending question after reload", async () => {
    window.localStorage.setItem(THREAD_KEY, "t9");
    setup({
      "GET /api/chat/threads/t9": () => ({
        items: [
          { type: "user", text: "dinner" },
          { type: "assistant", id: "a1", text: "Earlier reply.", plan: plan() },
        ],
        pending: { kind: "question", fields: ["composition"] },
      }),
      "POST /api/chat/threads/t9/resume": () => stream(DONE),
    });
    expect(await screen.findByText("Earlier reply.")).toBeInTheDocument();
    expect(screen.getByText("dinner")).toBeInTheDocument();
    expect(screen.getByText(/check the actual ingredients for allergens/)).toBeInTheDocument();
    expect(screen.getByText(/how many dishes you want/)).toBeInTheDocument();
    await send("two");
    await waitFor(() => expect(callsTo(calls, "POST", "/api/chat/threads/t9/resume")).toHaveLength(1));
    expect(callsTo(calls, "POST", "/api/chat/threads")).toHaveLength(0);
  });

  it("restores a pending request-style question", async () => {
    window.localStorage.setItem(THREAD_KEY, "t9");
    setup({
      "GET /api/chat/threads/t9": () => ({
        items: [{ type: "user", text: "dinner" }],
        pending: { kind: "request_style" },
      }),
    });
    expect(await screen.findByRole("button", { name: "Skip" })).toBeInTheDocument();
  });

  it("starts a new thread when the remembered one no longer exists", async () => {
    window.localStorage.setItem(THREAD_KEY, "gone");
    setup({
      "GET /api/chat/threads/gone": () => reply(404, { code: "thread_not_found" }),
      "POST /api/chat/threads/t1/messages": () => stream(DONE),
    });
    await waitFor(() => expect(window.localStorage.getItem(THREAD_KEY)).toBeNull());
    await send("hello");
    await waitFor(() => expect(callsTo(calls, "POST", "/api/chat/threads/t1/messages")).toHaveLength(1));
  });

  it("a next-action button sends its fixed message", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": (body) =>
        (body as { text: string }).text === "Allow shopping"
          ? stream(frame("message", { role: "assistant", text: "Shopping allowed." }), DONE)
          : stream(
              frame("message", { role: "assistant", text: "Closest plan." }),
              frame("plan", plan({ passed: false, next_actions: ["switch_to_shopping"] })),
              DONE,
            ),
    });
    await send("dinner");
    await userEvent.click(await screen.findByRole("button", { name: "Allow shopping" }));
    expect(await screen.findByText("Shopping allowed.")).toBeInTheDocument();
    expect(callsTo(calls, "POST", "/api/chat/threads/t1/messages")[1].body).toEqual({
      text: "Allow shopping",
      locale: "en",
    });
  });

  it("plan again sends the fixed replan message after an allergen is confirmed", async () => {
    const entry = {
      id: 9, name_zh: "花椒油", name_en: null, aliases_zh: [], aliases_en: [], user_aliases_zh: [],
      user_aliases_en: [], source: "user", category: "seasoning", stock_mode: "level", allergens: null,
      parent_id: null,
    };
    setup({
      "POST /api/chat/threads/t1/messages": (body) =>
        (body as { text: string }).text === "Plan again with the same request"
          ? stream(frame("message", { role: "assistant", text: "Planned again." }), DONE)
          : stream(
              frame("plan", {
                ...plan({ recipes: [], passed: false, left_out_unknown_allergens: ["宫保鸡丁"] }),
                left_out_details: [{ id: 11, title: "宫保鸡丁", lines: ["花椒油"] }],
              }),
              DONE,
            ),
      "POST /api/ingredients/match": () => ({ matches: [{ name: "花椒油", entry }] }),
      "POST /api/allergen-suggestions": () => ({ suggested: [], category: null, stock_mode: null }),
      "POST /api/allergens/resolve": () => entry,
    });
    await send("dinner");
    await userEvent.click(await screen.findByRole("button", { name: "Confirm allergens" }));
    await userEvent.click(await screen.findByRole("button", { name: "Save as containing none" }));
    await userEvent.click(await screen.findByRole("button", { name: "Plan again" }));
    expect(await screen.findByText("Planned again.")).toBeInTheDocument();
    expect(callsTo(calls, "POST", "/api/chat/threads/t1/messages")[1].body).toEqual({
      text: "Plan again with the same request",
      locale: "en",
    });
  });

  it("has the backend's replan wording in both languages", async () => {
    const zh = (await import("../../messages/zh.json")).default;
    expect(zh.chat.replanMessage).toBe("按同样的要求重新规划");
    expect(en.chat.replanMessage).toBe("Plan again with the same request");
  });

  it.each<[NextAction, string, string]>([
    ["relax_split", "Any mix is fine", "Any mix of meat and vegetable dishes is fine"],
    ["relax_named", "Named ingredients optional", "The named ingredients are optional"],
  ])("sends the fixed %s message", async (action, label, text) => {
    setup({
      "POST /api/chat/threads/t1/messages": (body) =>
        (body as { text: string }).text === text
          ? stream(frame("message", { role: "assistant", text: "Relaxed." }), DONE)
          : stream(frame("plan", plan({ passed: false, next_actions: [action] })), DONE),
    });
    await send("dinner");
    await userEvent.click(await screen.findByRole("button", { name: label }));
    expect(await screen.findByText("Relaxed.")).toBeInTheDocument();
    expect(callsTo(calls, "POST", "/api/chat/threads/t1/messages")[1].body).toEqual({ text, locale: "en" });
  });

  it("shows the conflict hint for counts that do not fit the total", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(
          frame("interrupt", { kind: "question", fields: ["composition"], problem: "split_conflicts_total" }),
          DONE,
        ),
    });
    await send("dinner");
    expect(await screen.findByText(/do not fit the total number of dishes/)).toBeInTheDocument();
  });

  it("shows the too-many hint for a composition question", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(frame("interrupt", { kind: "question", fields: ["composition"], problem: "too_many" }), DONE),
    });
    await send("dinner");
    expect(await screen.findByText(/at most 12 dishes in total/)).toBeInTheDocument();
  });

  it("falls back to the standard hint for an unknown problem", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(frame("interrupt", { kind: "question", fields: ["composition"], problem: "brand_new" }), DONE),
    });
    await send("dinner");
    expect(await screen.findByText(/how many dishes you want/)).toBeInTheDocument();
  });

  it("shows a localized message for an error event and stays usable", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(frame("error", { code: "models_unavailable" }), DONE),
    });
    await send("dinner");
    expect(await screen.findByRole("alert")).toHaveTextContent("No model is available right now");
    expect(screen.getByRole("textbox", { name: "Your message" })).toBeEnabled();
    await userEvent.type(screen.getByRole("textbox", { name: "Your message" }), "try again");
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
  });

  it("asks to send the request again when the diner card is out of date", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () => stream(frame("error", { code: "card_out_of_date" }), DONE),
    });
    await send("dinner");
    expect(await screen.findByRole("alert")).toHaveTextContent("Send your request again");
  });

  it("shows an internal error message", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () => stream(frame("error", { code: "internal" }), DONE),
    });
    await send("dinner");
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong while planning");
  });

  it("appends reserved token events to the streaming text", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(
          frame("token", { text: "Hel" }),
          frame("token", { text: "lo" }),
          frame("message", { role: "assistant", text: "Hello" }),
          DONE,
        ),
    });
    await send("hi");
    expect(await screen.findByText("Hello")).toBeInTheDocument();
    expect(screen.getAllByText(/Hel/)).toHaveLength(1);
  });

  it("starts a new conversation and forgets the old thread", async () => {
    window.localStorage.setItem(THREAD_KEY, "t9");
    setup({
      "GET /api/chat/threads/t9": () => ({
        items: [{ type: "assistant", id: "a1", text: "Old reply.", plan: null }],
        pending: null,
        saved_plan_id: null,
        lists: {},
      }),
    });
    expect(await screen.findByText("Old reply.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "New conversation" }));
    expect(screen.queryByText("Old reply.")).toBeNull();
    expect(window.localStorage.getItem(THREAD_KEY)).toBeNull();
  });

  const styleSwitch = () => screen.findByRole("switch", { name: "Ask me first when details are missing" });

  it("shows the saved request style on the switch and saves a toggle at once", async () => {
    setup({
      "GET /api/preferences/request-style": () => ({ value: "ask_first" }),
      "PUT /api/preferences/request-style": (body) => body,
    });
    const toggle = await styleSwitch();
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));
    await userEvent.click(toggle);
    await waitFor(() => expect(callsTo(calls, "PUT", "/api/preferences/request-style")).toHaveLength(1));
    expect(callsTo(calls, "PUT", "/api/preferences/request-style")[0].body).toEqual({
      value: "plan_then_adjust",
    });
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "false"));
  });

  it("moves the switch when the request-style prompt is answered", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(frame("interrupt", { kind: "request_style" }), DONE),
      "POST /api/chat/threads/t1/resume": () => stream(DONE),
    });
    const toggle = await styleSwitch();
    expect(toggle).toHaveAttribute("aria-checked", "false");
    await send("dinner");
    await userEvent.click(await screen.findByRole("button", { name: "Ask me first" }));
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));
  });

  it("shows the switch off when the prompt is skipped", async () => {
    setup({
      "GET /api/preferences/request-style": () => ({ value: "ask_first" }),
      "POST /api/chat/threads/t1/messages": () =>
        stream(frame("interrupt", { kind: "request_style" }), DONE),
      "POST /api/chat/threads/t1/resume": () => stream(DONE),
    });
    const toggle = await styleSwitch();
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));
    await send("dinner");
    await userEvent.click(await screen.findByRole("button", { name: "Skip" }));
    await waitFor(() => expect(callsTo(calls, "POST", "/api/chat/threads/t1/resume")).toHaveLength(1));
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "false"));
  });

  it("removes the pushed question and restores the prompt when a request-style choice fails", async () => {
    window.localStorage.setItem(THREAD_KEY, "t9");
    setup({
      "GET /api/chat/threads/t9": () => ({
        items: [{ type: "user", text: "dinner" }],
        pending: { kind: "request_style" },
      }),
      "POST /api/chat/threads/t9/resume": () => reply(500, { code: "internal" }),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Ask me first" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    // One copy of the question: the restored prompt, not the pushed item as well.
    expect(screen.getAllByText(/When you leave details out/)).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Skip" })).toBeEnabled();
  });

  describe("confirm_conflicts pending", () => {
    const conflict = {
      recipe_id: 7,
      diner_key: "diner:2",
      diner_name: "Wang",
      is_self: false,
      kind: "ingredient",
      allergen: null,
      ingredient_id: 40,
      ingredient_name: "beef",
      text: null,
      rule_type: "dietary restriction",
      lines: ["beef"],
    };

    function openConfirmation() {
      window.localStorage.setItem(THREAD_KEY, "t9");
      setup({
        "GET /api/chat/threads/t9": () => ({
          items: [{ type: "user", text: "add the beef soup" }],
          pending: { kind: "confirm_conflicts", conflicts: [conflict], titles: { "7": "Beef soup" } },
        }),
        "POST /api/chat/threads/t9/resume": () => stream(DONE),
      });
    }

    it("renders confirm_conflicts with the add question and buttons", async () => {
      openConfirmation();
      expect(await screen.findByText("Wang avoids beef")).toBeInTheDocument();
      expect(screen.getByText("Add it anyway, with the conflict above?")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Add anyway" })).toBeEnabled();
      expect(screen.getByRole("button", { name: "Cancel" })).toBeEnabled();
    });

    it("confirm resumes with the shown conflicts", async () => {
      openConfirmation();
      await userEvent.click(await screen.findByRole("button", { name: "Add anyway" }));
      await waitFor(() => expect(callsTo(calls, "POST", "/api/chat/threads/t9/resume")).toHaveLength(1));
      expect(callsTo(calls, "POST", "/api/chat/threads/t9/resume")[0].body).toMatchObject({
        value: { confirm: [conflict] },
      });
    });

    it("cancel resumes with null", async () => {
      openConfirmation();
      await userEvent.click(await screen.findByRole("button", { name: "Cancel" }));
      await waitFor(() => expect(callsTo(calls, "POST", "/api/chat/threads/t9/resume")).toHaveLength(1));
      expect(callsTo(calls, "POST", "/api/chat/threads/t9/resume")[0].body).toMatchObject({ value: null });
    });

    it("takes one answer: the buttons leave while the answer runs", async () => {
      window.localStorage.setItem(THREAD_KEY, "t9");
      setup({
        "GET /api/chat/threads/t9": () => ({
          items: [{ type: "user", text: "add the beef soup" }],
          pending: { kind: "confirm_conflicts", conflicts: [conflict], titles: {} },
        }),
        "POST /api/chat/threads/t9/resume": () => new Promise(() => {}) as never,
      });
      await userEvent.click(await screen.findByRole("button", { name: "Add anyway" }));
      // The pending card leaves while the run is busy; the page does not offer a second answer.
      await waitFor(() => expect(screen.queryByRole("button", { name: "Add anyway" })).toBeNull());
      expect(callsTo(calls, "POST", "/api/chat/threads/t9/resume")).toHaveLength(1);
    });
  });

  it("shows the welcome state for an empty conversation and an example fills the input only", async () => {
    setup();
    expect(await screen.findByRole("heading", { name: "MineMyDinner" })).toBeInTheDocument();
    expect(screen.getByText(/Dig tonight's dinner out/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Dinner for three, and shopping is fine" }));
    expect(screen.getByRole("textbox", { name: "Your message" })).toHaveValue("Dinner for three, and shopping is fine");
    expect(callsTo(calls, "POST", "/api/chat/threads")).toHaveLength(0);
    expect(calls.some((call) => call.path.endsWith("/messages"))).toBe(false);
  });

  it("does not flash the welcome while a stored thread is loading", async () => {
    window.localStorage.setItem(THREAD_KEY, "t9");
    setup({ "GET /api/chat/threads/t9": () => new Promise(() => {}) as never });
    await screen.findByText("Loading the conversation…");
    expect(screen.queryByRole("heading", { name: "MineMyDinner" })).toBeNull();
  });

  it("disables New conversation while the stored thread is loading", async () => {
    window.localStorage.setItem(THREAD_KEY, "t9");
    setup({ "GET /api/chat/threads/t9": () => new Promise(() => {}) as never });
    await screen.findByText("Loading the conversation…");
    expect(screen.getByRole("button", { name: "New conversation" })).toBeDisabled();
  });

  it("shows an answered question between the user messages of a stored thread", async () => {
    window.localStorage.setItem(THREAD_KEY, "t4");
    setup({
      "GET /api/chat/threads/t4": () => ({
        items: [
          { type: "user", text: "dinner" },
          { type: "question", value: { kind: "question", fields: ["mode"] } },
          { type: "user", text: "yes" },
        ],
        pending: null,
        saved_plan_id: null,
        lists: {},
      }),
    });
    await screen.findByText(/whether to cook only from the fridge/);
    const texts = screen.getAllByRole("listitem").map((li) => li.textContent ?? "");
    expect(texts[0]).toMatch(/dinner/);
    expect(texts[1]).toMatch(/whether to cook only from the fridge/);
    expect(texts[2]).toMatch(/yes/);
  });

  it("reverts the switch when a request-style choice fails", async () => {
    window.localStorage.setItem(THREAD_KEY, "t9");
    setup({
      "GET /api/chat/threads/t9": () => ({
        items: [{ type: "user", text: "dinner" }],
        pending: { kind: "request_style" },
      }),
      "POST /api/chat/threads/t9/resume": () => reply(500, { code: "internal" }),
    });
    const toggle = await styleSwitch();
    await userEvent.click(await screen.findByRole("button", { name: "Ask me first" }));
    await screen.findByRole("alert");
    expect(toggle).toHaveAttribute("aria-checked", "false");
  });

  it("leaves the welcome state after the first message and returns after a new conversation", async () => {
    setup({ "POST /api/chat/threads/t1/messages": () => stream(frame("message", { role: "assistant", text: "Hi." }), DONE) });
    await send("hello");
    expect(await screen.findByText("Hi.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "MineMyDinner" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "New conversation" }));
    expect(screen.getByRole("heading", { name: "MineMyDinner" })).toBeInTheDocument();
  });

  it("sends with Enter and not with Shift+Enter", async () => {
    setup({ "POST /api/chat/threads/t1/messages": () => stream(DONE) });
    const box = screen.getByRole("textbox", { name: "Your message" });
    await userEvent.type(box, "line one{Shift>}{Enter}{/Shift}line two");
    expect(box).toHaveValue("line one\nline two");
    expect(calls.some((call) => call.path.endsWith("/messages"))).toBe(false);
    await userEvent.type(box, "{Enter}");
    await waitFor(() => expect(callsTo(calls, "POST", "/api/chat/threads/t1/messages")).toHaveLength(1));
    expect(callsTo(calls, "POST", "/api/chat/threads/t1/messages")[0].body).toEqual({
      text: "line one\nline two",
      locale: "en",
    });
  });

  it("keeps partial streaming text out of the live log", async () => {
    let controller!: ReadableStreamDefaultController<Uint8Array>;
    const encoder = new TextEncoder();
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        new Response(
          new ReadableStream<Uint8Array>({
            start(c) {
              controller = c;
              c.enqueue(encoder.encode(frame("token", { text: "Partial" })));
            },
          }),
        ),
    });
    await send("hi");
    const partial = await screen.findByText("Partial");
    expect(partial.closest("[aria-live=polite]")).toBeNull();
    controller.enqueue(encoder.encode(frame("message", { role: "assistant", text: "Final" }) + DONE));
    controller.close();
    const final = await screen.findByText("Final");
    expect(final.closest("[aria-live=polite]")).not.toBeNull();
  });

  it("keeps the plan and the pending question when a run fails with an error event", async () => {
    window.localStorage.setItem(THREAD_KEY, "t9");
    let attempt = 0;
    setup({
      "GET /api/chat/threads/t9": () => ({
        items: [{ type: "assistant", id: "a1", text: "Which?", plan: plan() }],
        pending: { kind: "question", fields: ["mode"] },
      }),
      "POST /api/chat/threads/t9/resume": () =>
        ++attempt === 1 ? stream(frame("error", { code: "internal" }), DONE) : stream(DONE),
    });
    await screen.findByText(/whether to cook only from the fridge/);
    await send("shopping");
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong while planning");
    expect(screen.getByText(/check the actual ingredients for allergens/)).toBeInTheDocument();
    expect(screen.getByText(/whether to cook only from the fridge/)).toBeInTheDocument();
    await send("shopping again");
    await waitFor(() => expect(callsTo(calls, "POST", "/api/chat/threads/t9/resume")).toHaveLength(2));
    expect(callsTo(calls, "POST", "/api/chat/threads/t9/messages")).toHaveLength(0);
  });

  it("keeps the plan and the pending question when the request fails", async () => {
    window.localStorage.setItem(THREAD_KEY, "t9");
    setup({
      "GET /api/chat/threads/t9": () => ({
        items: [{ type: "assistant", id: "a1", text: "Reply.", plan: plan() }],
        pending: { kind: "question", fields: ["mode"] },
      }),
      "POST /api/chat/threads/t9/resume": () => reply(500, { code: "internal" }),
    });
    await screen.findByText(/whether to cook only from the fridge/);
    await send("shopping");
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByText(/check the actual ingredients for allergens/)).toBeInTheDocument();
    expect(screen.getByText(/whether to cook only from the fridge/)).toBeInTheDocument();
  });

  const twoPlans = {
    items: [
      { type: "user", text: "dinner" },
      { type: "assistant", id: "a1", text: "First plan.", plan: plan({ next_actions: ["fewer_dishes"] }) },
      { type: "user", text: "more" },
      { type: "assistant", id: "a2", text: "Second plan.", plan: plan({ next_actions: ["switch_to_shopping"] }) },
    ],
    pending: null,
    saved_plan_id: null,
    lists: {},
  };

  it("shows each reply with its own card and only the newest is actionable", async () => {
    window.localStorage.setItem(THREAD_KEY, "t5");
    setup({ "GET /api/chat/threads/t5": () => twoPlans });
    expect(await screen.findByText("Second plan.")).toBeInTheDocument();
    expect(screen.getAllByText(/check the actual ingredients for allergens/)).toHaveLength(2);
    expect(screen.getByRole("button", { name: "One dish fewer" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Allow shopping" })).toBeEnabled();
  });

  it("keeps the newest card actionable after a later reply without a plan", async () => {
    window.localStorage.setItem(THREAD_KEY, "t5");
    setup({
      "GET /api/chat/threads/t5": () => twoPlans,
      "POST /api/chat/threads/t5/messages": () =>
        stream(frame("message", { role: "assistant", text: "Just chatting." }), DONE),
    });
    await screen.findByText("Second plan.");
    await send("thanks");
    expect(await screen.findByText("Just chatting.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Allow shopping" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "One dish fewer" })).toBeDisabled();
  });

  it("disables the newest card while a question is pending", async () => {
    window.localStorage.setItem(THREAD_KEY, "t5");
    setup({ "GET /api/chat/threads/t5": () => ({ ...twoPlans, pending: { kind: "question", fields: ["mode"] } }) });
    await screen.findByText(/whether to cook only from the fridge/);
    expect(screen.getByRole("button", { name: "Allow shopping" })).toBeDisabled();
  });

  it("disables the newest card while a run is busy", async () => {
    window.localStorage.setItem(THREAD_KEY, "t5");
    setup({
      "GET /api/chat/threads/t5": () => twoPlans,
      "POST /api/chat/threads/t5/messages": () => new Promise(() => {}) as never,
    });
    await screen.findByText("Second plan.");
    await send("again");
    await waitFor(() => expect(screen.getByRole("button", { name: "Allow shopping" })).toBeDisabled());
  });

  it("renders a streamed plan with no message as a card-only reply", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () => stream(frame("plan", plan({ next_actions: ["fewer_dishes"] })), DONE),
    });
    await send("dinner");
    expect(await screen.findByRole("button", { name: "One dish fewer" })).toBeEnabled();
    expect(screen.getAllByRole("listitem").filter((li) => li.className.includes("chat-assistant"))).toHaveLength(1);
  });

  it("shows a pending question as an assistant item and keeps it after the answer", async () => {
    window.localStorage.setItem(THREAD_KEY, "t7");
    setup({
      "GET /api/chat/threads/t7": () => ({
        items: [{ type: "user", text: "dinner" }],
        pending: { kind: "question", fields: ["mode"] },
      }),
      "POST /api/chat/threads/t7/resume": () => stream(frame("message", { role: "assistant", text: "Thanks." }), DONE),
    });
    const hint = await screen.findByText(/whether to cook only from the fridge/);
    expect(hint.closest("li")).toHaveClass("chat-assistant");
    await send("yes");
    expect(await screen.findByText("Thanks.")).toBeInTheDocument();
    const texts = screen.getAllByRole("listitem").map((li) => li.textContent ?? "");
    expect(texts[1]).toMatch(/whether to cook only from the fridge/);
    expect(texts[2]).toMatch(/yes/);
  });

  it("shows the diner card for a diners interrupt and resumes with the answer object", async () => {
    const diners = {
      kind: "diners",
      headcount: 2,
      rows: [
        { diner_id: 1, name: null, is_self: true, selected: true, rules: [], proposed: [], diet_words: [] },
        { diner_id: 2, name: "Xiao Wang", is_self: false, selected: true, rules: [], proposed: [], diet_words: [] },
      ],
      guests: [],
      others: 0,
      nudge: false,
    };
    setup({
      "POST /api/chat/threads/t1/messages": () => stream(frame("interrupt", diners), DONE),
      "POST /api/chat/threads/t1/resume": () =>
        stream(frame("message", { role: "assistant", text: "Planning for two." }), DONE),
    });
    await send("dinner with Xiao Wang");
    const confirm = await screen.findByRole("button", { name: "Confirm and start planning" });
    expect(screen.getByRole("checkbox", { name: "Xiao Wang" })).toBeChecked();
    await userEvent.click(confirm);
    expect(await screen.findByText("Planning for two.")).toBeInTheDocument();
    expect(callsTo(calls, "POST", "/api/chat/threads/t1/resume")[0].body).toEqual({
      value: { selected: [1, 2], stated: {}, guests: [], others: 0, others_answer: null, headcount: 2 },
      locale: "en",
    });
    expect(screen.queryByRole("button", { name: "Confirm and start planning" })).toBeNull();
    expect(screen.getByText("Diners confirmed: you and Xiao Wang.")).toBeInTheDocument();
  });

  it("keeps the diner card's edits when confirming fails", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(
          frame("interrupt", {
            kind: "diners",
            headcount: 2,
            rows: [{ diner_id: 1, name: null, is_self: true, selected: true, rules: [], proposed: [], diet_words: [] }],
            guests: [],
            others: 1,
            nudge: false,
          }),
          DONE,
        ),
      "POST /api/chat/threads/t1/resume": () => reply(500, { code: "unknown" }),
    });
    await send("dinner for two");
    await userEvent.click(await screen.findByRole("button", { name: "Add a person" }));
    await userEvent.type(screen.getByLabelText("Name"), "Mia");
    await userEvent.click(screen.getByRole("button", { name: "Confirm and start planning" }));
    await screen.findByRole("alert");
    expect(await screen.findByLabelText("Name")).toHaveValue("Mia");
    expect(screen.queryByText(/Diners confirmed/)).toBeNull();
  });

  it("sends a typed message as a new message while the diner card is pending", async () => {
    window.localStorage.setItem(THREAD_KEY, "t5");
    setup({
      "GET /api/chat/threads/t5": () => ({
        items: [{ type: "user", text: "dinner" }],
        pending: { kind: "diners", headcount: 1, rows: [], guests: [], others: 1, nudge: false },
      }),
      "POST /api/chat/threads/t5/messages": () => stream(DONE),
    });
    await screen.findByRole("button", { name: "Confirm and start planning" });
    await send("never mind");
    await waitFor(() => expect(callsTo(calls, "POST", "/api/chat/threads/t5/messages")).toHaveLength(1));
    expect(callsTo(calls, "POST", "/api/chat/threads/t5/resume")).toHaveLength(0);
  });

  it("shows the summary of an answered diner card in a stored thread", async () => {
    window.localStorage.setItem(THREAD_KEY, "t6");
    setup({
      "GET /api/chat/threads/t6": () => ({
        items: [
          { type: "user", text: "dinner" },
          { type: "question", value: { kind: "diners", summary: { self: true, names: ["Xiao Wang", "Alex"], others: 2 } } },
          { type: "question", value: { kind: "diners", summary: { self: false, names: ["Alex"], others: 0 } } },
          { type: "question", value: { kind: "diners", summary: null } },
        ],
        pending: null,
        saved_plan_id: null,
        lists: {},
      }),
    });
    expect(
      await screen.findByText("Diners confirmed: you, Xiao Wang, Alex, and 2 more people."),
    ).toBeInTheDocument();
    expect(screen.getByText("Diners confirmed: Alex.")).toBeInTheDocument();
    expect(screen.getByText("Who is eating?")).toBeInTheDocument();
  });

  it("edits only the newest card of an editable thread and keeps the returned card", async () => {
    window.localStorage.setItem(THREAD_KEY, "t5");
    const edited = plan({
      recipes: [],
      edited: true,
      model_version: 0,
      edit: { overrides: [], log: [], conflicts: [] },
      count_notes: [],
      notes: [],
    });
    setup({
      "GET /api/chat/threads/t5": () => ({ ...twoPlans, editable: true }),
      "POST /api/chat/threads/t5/plan/remove": () => ({ plan: edited }),
    });
    await screen.findByText("Second plan.");
    const removes = screen.getAllByRole("button", { name: "Remove 葱花蛋" });
    expect(removes).toHaveLength(1);
    await userEvent.click(removes[0]);
    expect(await screen.findByText("Edited by hand")).toBeInTheDocument();
    expect(screen.getByText("The note above describes the original plan.")).toBeInTheDocument();
    // The first reply's card is unchanged.
    expect(screen.getAllByText("葱花蛋")).toHaveLength(1);
  });

  it("blocks sending, a new conversation, and next actions while an edit is in flight", async () => {
    window.localStorage.setItem(THREAD_KEY, "t5");
    setup({
      "GET /api/chat/threads/t5": () => ({ ...twoPlans, editable: true }),
      "POST /api/chat/threads/t5/plan/remove": () => new Promise(() => {}) as never,
    });
    await screen.findByText("Second plan.");
    await userEvent.type(screen.getByRole("textbox", { name: "Your message" }), "more");
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
    await userEvent.click(screen.getByRole("button", { name: "Remove 葱花蛋" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Send" })).toBeDisabled());
    expect(screen.getByRole("button", { name: "New conversation" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Allow shopping" })).toBeDisabled();
  });

  it("shows no edit controls when the thread is not editable", async () => {
    window.localStorage.setItem(THREAD_KEY, "t5");
    setup({ "GET /api/chat/threads/t5": () => ({ ...twoPlans, editable: false }) });
    await screen.findByText("Second plan.");
    expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "+ Add a dish" })).toBeNull();
  });

  it("reloads the editable flag when an edit is refused as busy", async () => {
    window.localStorage.setItem(THREAD_KEY, "t5");
    let reads = 0;
    setup({
      "GET /api/chat/threads/t5": () => {
        reads += 1;
        return { ...twoPlans, editable: reads === 1 };
      },
      "POST /api/chat/threads/t5/plan/remove": () => reply(409, { code: "thread_busy", suggest_paste: false }),
    });
    await screen.findByText("Second plan.");
    await userEvent.click(screen.getByRole("button", { name: "Remove 葱花蛋" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull());
    expect(reads).toBe(2);
  });

  it("a stale card reloads the thread", async () => {
    window.localStorage.setItem(THREAD_KEY, "t5");
    let reads = 0;
    const newer = [
      ...twoPlans.items,
      { type: "user", text: "again" },
      { type: "assistant", id: "a3", text: "Third plan.", plan: plan() },
    ];
    setup({
      "GET /api/chat/threads/t5": () => {
        reads += 1;
        return { ...twoPlans, items: reads === 1 ? twoPlans.items : newer, editable: true };
      },
      "POST /api/chat/threads/t5/plan/remove": () => reply(409, { code: "stale_card", suggest_paste: false }),
    });
    await screen.findByText("Second plan.");
    await userEvent.click(screen.getByRole("button", { name: "Remove 葱花蛋" }));
    expect(await screen.findByText("Third plan.")).toBeInTheDocument();
    expect(reads).toBe(2);
    expect(callsTo(calls, "POST", "/api/chat/threads/t5/plan/remove")[0].body).toMatchObject({ reply_id: "a2" });
    // Told once, in the card that was edited, not also on the page.
    const notice = await screen.findByText(en.errors.stale_card);
    expect(screen.getAllByText(en.errors.stale_card)).toHaveLength(1);
    expect(notice.closest("li")).toHaveTextContent("Second plan.");
    expect(notice.closest(".plan-card")).not.toBeNull();
  });

  it("a search refused as a stale card is told once, in the card, after a newer card arrives", async () => {
    window.localStorage.setItem(THREAD_KEY, "t5");
    let reads = 0;
    const newer = [
      ...twoPlans.items,
      { type: "user", text: "again" },
      { type: "assistant", id: "a3", text: "Third plan.", plan: plan() },
    ];
    setup({
      "GET /api/chat/threads/t5": () => {
        reads += 1;
        return { ...twoPlans, items: reads === 1 ? twoPlans.items : newer, editable: true };
      },
      "POST /api/chat/threads/t5/plan/search": () => reply(409, { code: "stale_card", suggest_paste: false }),
    });
    await screen.findByText("Second plan.");
    await userEvent.click(screen.getByRole("button", { name: "+ Add a dish" }));
    await userEvent.type(screen.getByRole("searchbox", { name: "Search by dish name or ingredient" }), "蛋");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("Third plan.")).toBeInTheDocument();
    const notice = await screen.findByText(en.errors.stale_card);
    expect(screen.getAllByText(en.errors.stale_card)).toHaveLength(1);
    expect(notice.closest("li")).toHaveTextContent("Second plan.");
  });

  it("a stream that closes without its done event says the connection was interrupted, once", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(frame("progress", { step: "parse" }), frame("message", { role: "assistant", text: "Half a reply." })),
    });
    await send("dinner");
    expect(await screen.findByText(en.errors.stream_interrupted)).toBeInTheDocument();
    expect(screen.getAllByText(en.errors.stream_interrupted)).toHaveLength(1);
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(screen.getByText("Half a reply.")).toBeInTheDocument();
    // The run ended as failed: its progress line is gone.
    await waitFor(() => expect(screen.queryByText(en.chat.progress.parse)).toBeNull());
    // As a failed run, and the thread is read again for what the backend kept.
    await waitFor(() => expect(callsTo(calls, "GET", "/api/chat/threads/t1")).toHaveLength(1));
  });

  it("a stream whose body breaks off while it is read says the connection was interrupted", async () => {
    const encoder = new TextEncoder();
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        new Response(
          new ReadableStream<Uint8Array>({
            start(controller) {
              controller.enqueue(encoder.encode(frame("progress", { step: "parse" })));
              controller.error(new TypeError("network error"));
            },
          }),
        ),
    });
    await send("dinner");
    expect(await screen.findByText(en.errors.stream_interrupted)).toBeInTheDocument();
    expect(screen.getAllByRole("alert")).toHaveLength(1);
  });

  it("a stream the proxy ends with its error text after the 200 says the connection was interrupted", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(frame("progress", { step: "parse" }), "Internal Server Error"),
    });
    await send("dinner");
    expect(await screen.findByText(en.errors.stream_interrupted)).toBeInTheDocument();
    expect(screen.getAllByRole("alert")).toHaveLength(1);
  });

  it("a stream cut after an error event shows only that error", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () => stream(frame("error", { code: "models_unavailable" })),
    });
    await send("dinner");
    expect(await screen.findByText(en.errors.models_unavailable)).toBeInTheDocument();
    expect(screen.queryByText(en.errors.stream_interrupted)).toBeNull();
    expect(screen.getAllByRole("alert")).toHaveLength(1);
  });

  it("a stream that ends with done shows no error", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(frame("message", { role: "assistant", text: "All done." }), DONE),
    });
    await send("dinner");
    expect(await screen.findByText("All done.")).toBeInTheDocument();
    await waitFor(() => expect(callsTo(calls, "GET", "/api/conversations").length).toBeGreaterThan(2));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("a resumed stream that closes without done says the connection was interrupted", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () => stream(frame("interrupt", { kind: "request_style" }), DONE),
      "POST /api/chat/threads/t1/resume": () => stream(frame("progress", { step: "parse" })),
    });
    await send("dinner");
    await userEvent.click(await screen.findByRole("button", { name: "Ask me first" }));
    expect(await screen.findByText(en.errors.stream_interrupted)).toBeInTheDocument();
    expect(screen.getAllByRole("alert")).toHaveLength(1);
  });

  it("a message the proxy could not pass on says the connection failed", async () => {
    setup({ "POST /api/chat/threads/t1/messages": () => proxyFailure() });
    await send("dinner");
    expect(await screen.findByText(en.errors.network)).toBeInTheDocument();
    expect(screen.queryByText(en.errors.unknown)).toBeNull();
  });

  it("a message the backend failed on keeps the generic error", async () => {
    setup({ "POST /api/chat/threads/t1/messages": () => backendCrash() });
    await send("dinner");
    expect(await screen.findByText(en.errors.unknown)).toBeInTheDocument();
    expect(screen.queryByText(en.errors.network)).toBeNull();
  });

  it("a busy stream error is shown", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () => stream(frame("error", { code: "thread_busy" }), DONE),
    });
    await send("dinner");
    expect(await screen.findByText(en.errors.thread_busy)).toBeInTheDocument();
  });

  it("a message turned away as busy leaves the newest card editable", async () => {
    window.localStorage.setItem(THREAD_KEY, "t5");
    setup({
      "GET /api/chat/threads/t5": () => ({ ...twoPlans, editable: true }),
      "POST /api/chat/threads/t5/messages": () => stream(frame("error", { code: "thread_busy" }), DONE),
    });
    await screen.findByText("Second plan.");
    await send("turned away");
    expect(await screen.findByText(en.errors.thread_busy)).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Remove 葱花蛋" })).toBeEnabled();
    expect(screen.queryByText("turned away")).toBeNull();
  });

  it("names the reply id of a streamed card in its edits", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () => stream(frame("plan", { ...plan(), reply_id: "a9" }), DONE),
      "POST /api/chat/threads/t1/plan/remove": () => reply(409, { code: "stale_card", suggest_paste: false }),
      "GET /api/chat/threads/t1": () => ({ items: [], pending: null, editable: false, saved_plan_id: null, lists: {} }),
    });
    await send("dinner");
    await userEvent.click(await screen.findByRole("button", { name: "Remove 葱花蛋" }));
    await waitFor(() =>
      expect(callsTo(calls, "POST", "/api/chat/threads/t1/plan/remove")[0].body).toMatchObject({ reply_id: "a9" }),
    );
  });

  it("allows edits after a run ends with a plan", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () => stream(frame("plan", { ...plan(), reply_id: "a1" }), DONE),
    });
    await send("dinner");
    expect(await screen.findByRole("button", { name: "Remove 葱花蛋" })).toBeEnabled();
  });

  it("allows no edits after a run fails", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(frame("plan", plan()), frame("error", { code: "models_unavailable" }), DONE),
    });
    await send("dinner");
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull();
  });

  it("renders the same first markup as the server when a thread is remembered", () => {
    window.localStorage.setItem(THREAD_KEY, "t9");
    calls = mockFetch({
      "GET /api/preferences/request-style": () => ({ value: null }),
      "GET /api/chat/threads/t9": () => new Promise(() => {}) as never,
    });
    const first = renderToString(
      <NextIntlClientProvider locale="en" messages={en}>
        <ChatPage />
      </NextIntlClientProvider>,
    );
    expect(first).not.toContain("Loading the conversation");
  });
});

describe("ChatPage note counts", () => {
  const COUNTS = "/api/memory/notes/counts";
  const dish = (id: number, title: string) => ({
    id,
    title,
    dish_type: "vegetable dish" as const,
    time_min: 10,
    time_source: "stated" as const,
    servings: 2,
  });
  const card = (id: string, ...recipes: ReturnType<typeof dish>[]) => ({
    type: "assistant",
    id,
    text: `Reply ${id}.`,
    plan: plan({ recipes }),
  });
  const noteLine = (state: string) => ({
    index: 0,
    kind: "note",
    state,
    recipe_id: 36,
    title: "红烧肉",
    text: "少放糖",
    note_key: "n1",
  });
  const noteItem = (state: string) => ({ type: "memory", write_id: 5, user_index: 0, lines: [noteLine(state)] });
  const idsOf = (call: Call) => new URL(call.url, "http://x").searchParams.get("recipe_ids");

  function openThread(counts: () => Record<string, number>, extra: Parameters<typeof mockFetch>[0] = {}) {
    window.localStorage.setItem(THREAD_KEY, "t9");
    setup({
      "GET /api/chat/threads/t9": () => ({
        items: [
          { type: "user", text: "dinner" },
          noteItem("applied"),
          card("a1", dish(36, "红烧肉"), dish(40, "拍黄瓜")),
          card("a2", dish(36, "红烧肉")),
          card("a3", dish(41, "炒青菜")),
        ],
        pending: null,
      }),
      [`GET ${COUNTS}`]: counts,
      ...extra,
    });
  }

  it("makes one counts request for every dish on the loaded conversation's cards", async () => {
    openThread(() => ({ "36": 1 }));
    expect(await screen.findAllByRole("button", { name: "Notes for “红烧肉” (1)" })).toHaveLength(2);
    expect(callsTo(calls, "GET", COUNTS)).toHaveLength(1);
    expect(idsOf(callsTo(calls, "GET", COUNTS)[0])).toBe("36,40,41");
  });

  it("an undo asks for the touched dish only, and a zero count clears every card's marker", async () => {
    let n = 0;
    openThread((): Record<string, number> => (n++ === 0 ? { "36": 1 } : {}), {
      "POST /api/memory/writes/5/lines/0/undo": () => noteItem("undone"),
    });
    await screen.findAllByRole("button", { name: "Notes for “红烧肉” (1)" });
    await userEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: /^Notes for/ })).toBeNull());
    const counts = callsTo(calls, "GET", COUNTS);
    expect(counts).toHaveLength(2);
    expect(idsOf(counts[1])).toBe("36");
  });

  it("an undo of a replaced note asks for the touched dish's count like any note undo", async () => {
    window.localStorage.setItem(THREAD_KEY, "t9");
    const replaced = (state: string) => ({
      type: "memory",
      write_id: 5,
      user_index: 0,
      lines: [{ ...noteLine(state), action: "replaces", replaced_text: "多放糖" }],
    });
    setup({
      "GET /api/chat/threads/t9": () => ({
        items: [{ type: "user", text: "dinner" }, replaced("applied"), card("a1", dish(36, "红烧肉"))],
        pending: null,
      }),
      [`GET ${COUNTS}`]: () => ({ "36": 1 }),
      "POST /api/memory/writes/5/lines/0/undo": () => replaced("undone"),
    });
    await screen.findByText("Note updated: 红烧肉 — 少放糖");
    await userEvent.click(screen.getByRole("button", { name: "Undo" }));
    await screen.findByText("Undone");
    const counts = callsTo(calls, "GET", COUNTS);
    expect(counts).toHaveLength(2);
    expect(idsOf(counts[1])).toBe("36");
  });

  it("a streamed memory item and a streamed card each ask only for what is new", async () => {
    let n = 0;
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(
          frame("message", { role: "assistant", text: "Here." }),
          frame("plan", { ...plan({ recipes: [dish(36, "红烧肉"), dish(40, "拍黄瓜")] }), reply_id: "a1" }),
          frame("memory", noteItem("applied")),
          DONE,
        ),
      [`GET ${COUNTS}`]: () => (n++ === 0 ? { "36": 0, "40": 0 } : { "36": 2 }),
    });
    await send("note it");
    expect(await screen.findByRole("button", { name: "Notes for “红烧肉” (2)" })).toBeInTheDocument();
    const counts = callsTo(calls, "GET", COUNTS);
    expect(counts.map(idsOf)).toEqual(["36,40", "36"]);
  });
});

describe("ChatPage saving", () => {
  const THREAD = "/api/chat/threads/t1";
  const flags = { "GET /api/preferences/request-style": () => ({ value: null }) };
  const unsaved = {
    items: [{ type: "assistant", id: "r1", text: "Here you go.", plan: plan(), saved: null }],
    pending: null,
    editable: true,
    saved_plan_id: null,
    lists: {},
  };

  function setupThread(routes: Parameters<typeof mockFetch>[0]) {
    window.localStorage.setItem(THREAD_KEY, "t1");
    calls = mockFetch({ ...flags, [`GET ${THREAD}`]: () => unsaved, ...routes });
    renderWithProviders(<ChatPage />);
  }

  it("shows the list under the saved card after saving", async () => {
    setupThread({
      [`POST ${THREAD}/plan/save`]: () => ({ plan_id: 7, list: exampleList(), plan: null }),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Use this plan" }));
    expect(await screen.findByRole("heading", { name: "Shopping list" })).toBeInTheDocument();
    expect(screen.getByText("Saved")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Name of 番茄" })).toBeInTheDocument();
    expect(callsTo(calls, "POST", `${THREAD}/plan/save`)[0].body).toEqual({
      reply_id: "r1",
      card_version: "v1",
      locale: "en",
    });
  });

  it("after a save, marks an earlier reply with the same card as saved too, without a second list", async () => {
    setupThread({
      [`GET ${THREAD}`]: () => ({
        ...unsaved,
        items: [
          { type: "assistant", id: "r0", text: "Same plan.", plan: plan(), saved: null },
          { type: "user", text: "keep it" },
          { ...unsaved.items[0] },
        ],
      }),
      [`POST ${THREAD}/plan/save`]: () => ({ plan_id: 7, list: exampleList(), plan: null }),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Use this plan" }));
    expect(await screen.findByRole("heading", { name: "Shopping list" })).toBeInTheDocument();
    expect(screen.getAllByText("Saved")).toHaveLength(2);
    expect(screen.queryByText("The saved plan is an earlier version")).toBeNull();
    expect(screen.getAllByRole("heading", { name: "Shopping list" })).toHaveLength(1);
  });

  it("after a save, an earlier reply with the same dishes for other people is not marked saved", async () => {
    setupThread({
      [`GET ${THREAD}`]: () => ({
        ...unsaved,
        items: [
          {
            type: "assistant",
            id: "r0",
            text: "Same dishes, for two.",
            plan: plan({ headcount: 2, diners: [{ name: null, is_self: true, guest: false }] }),
            saved: null,
          },
          { type: "user", text: "小王不来了" },
          { ...unsaved.items[0] },
        ],
      }),
      [`POST ${THREAD}/plan/save`]: () => ({ plan_id: 7, list: exampleList(), plan: null }),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Use this plan" }));
    expect(await screen.findByRole("heading", { name: "Shopping list" })).toBeInTheDocument();
    expect(screen.getAllByText("Saved")).toHaveLength(1);
  });

  it("after a save, an earlier reply with another card no longer carries the plan's mark", async () => {
    setupThread({
      [`GET ${THREAD}`]: () => ({
        ...unsaved,
        items: [
          { type: "assistant", id: "r0", text: "Old plan.", plan: plan({ version: "v0" }), saved: { plan_id: 7, current: true, list: true } },
          { type: "user", text: "change it" },
          { ...unsaved.items[0] },
        ],
        saved_plan_id: 7,
        lists: { "7": exampleList() },
      }),
      [`POST ${THREAD}/plan/save`]: () => ({ plan_id: 7, list: exampleList(), plan: null }),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Save this version" }));
    await waitFor(() => expect(screen.getAllByText("Saved")).toHaveLength(1));
    // The older card is not this plan's saved version any more: it carries no saved line at all.
    expect(screen.queryByText("The saved plan is an earlier version")).toBeNull();
    expect(screen.queryByRole("button", { name: "Save this version" })).toBeNull();
    expect(screen.getAllByRole("heading", { name: "Shopping list" })).toHaveLength(1);
  });

  it("shows the list of a saved plan when the thread is read", async () => {
    setupThread({
      [`GET ${THREAD}`]: () => ({
        ...unsaved,
        items: [{ ...unsaved.items[0], saved: { plan_id: 7, current: true, list: true } }],
        saved_plan_id: 7,
        lists: { "7": exampleList() },
      }),
    });
    expect(await screen.findByRole("heading", { name: "Shopping list" })).toBeInTheDocument();
    expect(screen.getByText("Saved")).toBeInTheDocument();
  });

  it("shows one list for a plan when a second reply carries the same saved plan", async () => {
    setupThread({
      [`GET ${THREAD}`]: () => ({
        ...unsaved,
        items: [
          { ...unsaved.items[0], saved: { plan_id: 7, current: true, list: true } },
          { ...unsaved.items[0], id: "r2", saved: { plan_id: 7, current: true, list: false } },
        ],
        saved_plan_id: 7,
        lists: { "7": exampleList() },
      }),
    });
    expect(await screen.findByRole("heading", { name: "Shopping list" })).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { name: "Shopping list" })).toHaveLength(1);
  });

  it.each(["thread_busy", "stale_card"] as const)(
    "a save refused as %s is told once, in the card",
    async (code) => {
      let reads = 0;
      setupThread({
        [`GET ${THREAD}`]: () => {
          reads += 1;
          return unsaved;
        },
        [`POST ${THREAD}/plan/save`]: () => reply(409, { code, suggest_paste: false }),
      });
      await userEvent.click(await screen.findByRole("button", { name: "Use this plan" }));
      const notice = await screen.findByText(en.errors[code]);
      // The thread is read again after the refusal; the notice stays in the card.
      await waitFor(() => expect(reads).toBe(2));
      expect(screen.getAllByText(en.errors[code])).toHaveLength(1);
      expect(screen.getAllByRole("alert")).toHaveLength(1);
      expect(notice.closest(".plan-card")).not.toBeNull();
    },
  );

  it("replaces the card with the marked one when a conflict blocks the save", async () => {
    const marked = plan({
      edited: true,
      model_version: 0,
      recipes: [{ id: 1, title: "牛肉汤", dish_type: "soup", time_min: 30, time_source: "stated", servings: 2 }],
      edit: {
        overrides: [],
        log: [],
        conflicts: [
          {
            recipe_id: 1,
            diner_key: "diner:2",
            diner_name: "小王",
            is_self: false,
            kind: "ingredient",
            allergen: null,
            ingredient_id: 40,
            ingredient_name: "牛肉",
            text: null,
            rule_type: "dietary restriction",
            lines: ["牛肉"],
          },
        ],
      },
    });
    setupThread({
      [`POST ${THREAD}/plan/save`]: () => reply(409, { code: "unresolved_conflicts", plan: marked }),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Use this plan" }));
    expect(await screen.findByText("牛肉汤")).toBeInTheDocument();
    expect(screen.queryByText("葱花蛋")).toBeNull();
    expect(screen.getByRole("button", { name: "Use this plan" })).toBeDisabled();
  });

  it("a saved event shows the list under the newest card", async () => {
    let reads = 0;
    setupThread({
      [`GET ${THREAD}`]: () => {
        reads += 1;
        if (reads === 1) return unsaved;
        return {
          ...unsaved,
          items: [
            { ...unsaved.items[0], saved: { plan_id: 7, current: true, list: true } },
            { type: "user", text: "Let's go with this" },
            { type: "assistant", id: "r2", text: "Saved. The shopping list is under the plan card.", plan: null, saved: null },
          ],
          saved_plan_id: 7,
          lists: { "7": exampleList() },
        };
      },
      [`POST ${THREAD}/messages`]: () =>
        stream(
          frame("message", { role: "assistant", text: "Saved. The shopping list is under the plan card." }),
          frame("saved", { plan_id: 7 }),
          DONE,
        ),
    });
    await screen.findByRole("button", { name: "Use this plan" });
    expect(screen.queryByRole("heading", { name: "Shopping list" })).toBeNull();
    await send("Let's go with this");
    expect(await screen.findByRole("heading", { name: "Shopping list" })).toBeInTheDocument();
    expect(screen.getByText("Saved")).toBeInTheDocument();
    expect(screen.getByText("Saved. The shopping list is under the plan card.")).toBeInTheDocument();
  });

  it("a card_updated event replaces the shown card in place", async () => {
    const marked = plan({
      recipes: [{ id: 1, title: "牛肉汤", dish_type: "soup", time_min: 30, time_source: "stated", servings: 2 }],
    });
    setupThread({
      [`POST ${THREAD}/messages`]: () =>
        stream(
          frame("message", { role: "assistant", text: "There is an unresolved conflict." }),
          frame("card_updated", { ...marked, reply_id: "r1" }),
          DONE,
        ),
    });
    await screen.findByRole("button", { name: "Use this plan" });
    await send("Let's go with this");
    expect(await screen.findByText("牛肉汤")).toBeInTheDocument();
    expect(screen.queryByText("葱花蛋")).toBeNull();
  });

  it("keeps a list edit that finished while the thread was being read again", async () => {
    let reads = 0;
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const saved = {
      ...unsaved,
      items: [{ ...unsaved.items[0], saved: { plan_id: 7, current: true, list: true } }],
      saved_plan_id: 7,
      lists: { "7": exampleList() },
    };
    setupThread({
      [`GET ${THREAD}`]: async () => {
        reads += 1;
        if (reads === 1) return saved;
        await gate;
        return saved;
      },
      "PUT /api/chat/threads/t1/shopping-lists/7": (body) => ({
        ...exampleList(),
        items: (body as { items: unknown[] }).items,
      }),
      [`POST ${THREAD}/messages`]: () => stream(frame("plan", { ...plan(), reply_id: "r2" }), DONE),
    });
    await screen.findByRole("button", { name: "Name of 番茄" });
    await send("again");
    await waitFor(() => expect(reads).toBe(2));
    await userEvent.click(screen.getByRole("button", { name: "Remove 番茄" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Name of 番茄" })).toBeNull());
    release();
    await waitFor(() => expect(callsTo(calls, "GET", THREAD)).toHaveLength(2));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(screen.queryByRole("button", { name: "Name of 番茄" })).toBeNull();
  });
});

describe("ChatPage conversation sidebar", () => {
  const now = new Date().toISOString();
  const thread = (text: string) => ({ items: [{ type: "assistant", id: "a1", text, plan: null }], pending: null, saved_plan_id: null, lists: {} });

  it("picking a conversation loads it and stores its id", async () => {
    window.localStorage.setItem(THREAD_KEY, "t1");
    setup({
      "GET /api/conversations": () => [
        { thread_id: "t1", title: "First", updated_at: now },
        { thread_id: "t2", title: "Second", updated_at: now },
      ],
      "GET /api/chat/threads/t1": () => thread("Reply one."),
      "GET /api/chat/threads/t2": () => thread("Reply two."),
    });
    expect(await screen.findByText("Reply one.")).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Second" }));
    expect(await screen.findByText("Reply two.")).toBeInTheDocument();
    expect(screen.queryByText("Reply one.")).toBeNull();
    expect(window.localStorage.getItem(THREAD_KEY)).toBe("t2");
    expect(screen.getByRole("button", { name: "Second" })).toHaveAttribute("aria-current", "true");
  });

  it("deleting the open conversation starts a new one", async () => {
    window.localStorage.setItem(THREAD_KEY, "t1");
    let listed = [{ thread_id: "t1", title: "First", updated_at: now }];
    setup({
      "GET /api/conversations": () => listed,
      "GET /api/chat/threads/t1": () => thread("Reply one."),
      "DELETE /api/conversations/t1": () => {
        listed = [];
        return new Response(null, { status: 204 });
      },
    });
    expect(await screen.findByText("Reply one.")).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Actions for First" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.queryByText("Reply one.")).toBeNull());
    expect(window.localStorage.getItem(THREAD_KEY)).toBeNull();
    expect(screen.queryByRole("button", { name: "First" })).toBeNull();
    // The next message opens a fresh thread rather than posting to the deleted one.
    await userEvent.type(screen.getByRole("textbox", { name: "Your message" }), "again");
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
  });

  it("a new conversation appears in the list after its first message", async () => {
    let listed: { thread_id: string; title: string; updated_at: string }[] = [];
    setup({
      "GET /api/conversations": () => listed,
      "POST /api/chat/threads/t1/messages": () => {
        listed = [{ thread_id: "t1", title: "dinner for me", updated_at: now }];
        return stream(frame("message", { role: "assistant", text: "Hi." }), DONE);
      },
    });
    await send("dinner for me");
    expect(await screen.findByRole("button", { name: "dinner for me", hidden: false })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "dinner for me" })).toHaveAttribute("aria-current", "true");
  });

  it("opens the plans area from the sidebar", async () => {
    setup({ "GET /api/saved-plans": () => [] });
    await userEvent.click(screen.getByRole("button", { name: "Plans and lists" }));
    expect(screen.getByTestId("plans-view")).toBeInTheDocument();
  });

  it("deleting another conversation while the plans view is open updates its cards", async () => {
    window.localStorage.setItem(THREAD_KEY, "t1");
    let gone = false;
    const savedPlan = () => ({
      plan_id: 7,
      saved_at: "2026-11-29T10:00:00",
      headcount: 2,
      titles: ["番茄炒蛋"],
      dishes: [{ title: "番茄炒蛋", recipe_id: 11 }],
      list_state: gone ? "none" : "draft",
      items: [],
      item_count: 0,
      thread_id: "t2",
      conversation_exists: !gone,
    });
    setup({
      "GET /api/conversations": () => [
        { thread_id: "t1", title: "First", updated_at: now },
        ...(gone ? [] : [{ thread_id: "t2", title: "Second", updated_at: now }]),
      ],
      "GET /api/chat/threads/t1": () => thread("Reply one."),
      "GET /api/saved-plans": () => [savedPlan()],
      "DELETE /api/conversations/t2": () => {
        gone = true;
        return new Response(null, { status: 204 });
      },
    });
    await screen.findByText("Reply one.");
    await userEvent.click(screen.getByRole("button", { name: "Plans and lists" }));
    expect(await screen.findByRole("button", { name: "Back to the conversation to confirm →" })).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Actions for Second" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    // The draft list went with the conversation: the card shows the dishes and the deleted-list line.
    expect(await screen.findByText("The list was not confirmed and was deleted with the conversation")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete plan" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show list" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Back to the conversation/ })).toBeNull();
  });

  /** A held stream: events enqueue after the test has acted; `close` ends it. */
  function heldStream() {
    const encoder = new TextEncoder();
    let controller!: ReadableStreamDefaultController<Uint8Array>;
    const response = () =>
      new Response(
        new ReadableStream<Uint8Array>({
          start(c) {
            controller = c;
            c.enqueue(encoder.encode(frame("progress", { step: "search" })));
          },
        }),
      );
    return {
      response,
      push: (text: string) => controller.enqueue(encoder.encode(text)),
      close: () => controller.close(),
    };
  }

  it("the plans view cannot open another conversation while a run streams", async () => {
    window.localStorage.setItem(THREAD_KEY, "t1");
    const held = heldStream();
    setup({
      "GET /api/conversations": () => [{ thread_id: "t1", title: "First", updated_at: now }],
      "GET /api/chat/threads/t1": () => thread("Reply one."),
      "GET /api/chat/threads/t2": () => thread("Reply two."),
      "GET /api/saved-plans": () => [
        {
          plan_id: 7,
          saved_at: "2026-11-29T10:00:00",
          headcount: 2,
          titles: ["番茄炒蛋"],
          dishes: [{ title: "番茄炒蛋", recipe_id: 11 }],
          list_state: "draft",
          items: [],
          item_count: 0,
          thread_id: "t2",
          conversation_exists: true,
        },
      ],
      "POST /api/chat/threads/t1/messages": held.response,
    });
    await screen.findByText("Reply one.");
    await send("again");
    await screen.findByText("Searching your recipes…");
    await userEvent.click(screen.getByRole("button", { name: "Plans and lists" }));
    const back = await screen.findByRole("button", { name: "Back to the conversation to confirm →" });
    expect(back).toBeDisabled();
    held.push(frame("message", { role: "assistant", text: "Done." }) + DONE);
    held.close();
    // The run ends and the way back opens again.
    await waitFor(() => expect(back).toBeEnabled());
    expect(callsTo(calls, "GET", "/api/chat/threads/t2")).toHaveLength(0);
  });

  it("ignores the events of a run whose conversation is no longer open", async () => {
    window.localStorage.setItem(THREAD_KEY, "t1");
    const held = heldStream();
    setup({
      "GET /api/conversations": () => [{ thread_id: "t1", title: "First", updated_at: now }],
      "GET /api/chat/threads/t1": () => thread("Reply one."),
      "DELETE /api/conversations/t1": () => new Response(null, { status: 204 }),
      "POST /api/chat/threads/t1/messages": held.response,
    });
    await screen.findByText("Reply one.");
    await send("again");
    await screen.findByText("Searching your recipes…");
    // The open conversation is deleted while its run streams: a fresh conversation opens.
    await userEvent.click(await screen.findByRole("button", { name: "Actions for First" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.queryByText("Reply one.")).toBeNull());
    held.push(frame("message", { role: "assistant", text: "Late words." }) + DONE);
    held.close();
    await waitFor(() => expect(screen.queryByText("Searching your recipes…")).toBeNull());
    expect(screen.queryByText("Late words.")).toBeNull();
  });

  /** Thread t2: a saved plan with its list, so a leak from t1 would be visible. */
  const savedTwo = {
    items: [{ type: "assistant", id: "r1", text: "Reply two.", plan: plan(), saved: { plan_id: 7, current: true, list: true } }],
    pending: null,
    editable: true,
    saved_plan_id: 7,
    lists: { "7": exampleList() },
  };
  /** What a late read of t1 returns: the same card id, nothing saved, other text and a question. */
  const lateOne = {
    items: [{ type: "assistant", id: "r1", text: "Late reply one.", plan: plan(), saved: null }],
    pending: { kind: "request_style" },
    editable: false,
    saved_plan_id: null,
    lists: {},
  };

  async function lateReadScenario(messageStream: () => Response) {
    window.localStorage.setItem(THREAD_KEY, "t1");
    let reads = 0;
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    setup({
      "GET /api/conversations": () => [
        { thread_id: "t1", title: "First", updated_at: now },
        { thread_id: "t2", title: "Second", updated_at: now },
      ],
      "GET /api/chat/threads/t1": async () => {
        reads += 1;
        if (reads === 1) return thread("Reply one.");
        await gate;
        return lateOne;
      },
      "GET /api/chat/threads/t2": () => savedTwo,
      "POST /api/chat/threads/t1/messages": messageStream,
    });
    expect(await screen.findByText("Reply one.")).toBeInTheDocument();
    await send("again");
    await waitFor(() => expect(reads).toBe(2));
    await userEvent.click(await screen.findByRole("button", { name: "Second" }));
    expect(await screen.findByText("Reply two.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Shopping list" })).toBeInTheDocument();
    release();
    await new Promise((resolve) => setTimeout(resolve, 20));
  }

  it("keeps the open conversation when a late saved-state read of the old thread arrives", async () => {
    await lateReadScenario(() => stream(frame("plan", { ...plan(), reply_id: "r9" }), DONE));
    expect(screen.getByText("Saved")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Shopping list" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Name of 番茄" })).toBeInTheDocument();
  });

  it("keeps the open conversation when a late reload of the old thread arrives", async () => {
    await lateReadScenario(() => stream(frame("error", { code: "thread_busy" }), DONE));
    expect(screen.getByText("Reply two.")).toBeInTheDocument();
    expect(screen.queryByText("Late reply one.")).toBeNull();
    expect(screen.queryByRole("button", { name: "Ask me first" })).toBeNull();
  });

  it("puts a streamed memory item right under the user's message, before the reply", async () => {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(
          frame("message", { role: "assistant", text: "Got it." }),
          frame("memory", {
            type: "memory",
            write_id: 5,
            user_index: 0,
            lines: [{ index: 0, kind: "rating", state: "applied", title: "番茄炒蛋", score: 4 }],
          }),
          DONE,
        ),
    });
    await send("I'd give the tomato eggs 4");
    expect(await screen.findByText("Noted: 番茄炒蛋, 4 out of 5")).toBeInTheDocument();
    const order = Array.from(document.querySelector(".chat-log")!.children).map((li) => li.textContent ?? "");
    expect(order[0]).toContain("I'd give the tomato eggs 4");
    expect(order[1]).toContain("Noted: 番茄炒蛋, 4 out of 5");
    expect(order[2]).toContain("Got it.");
  });

  it("shows a loaded thread's memory item after its user message and undoes a line in place", async () => {
    window.localStorage.setItem(THREAD_KEY, "t9");
    setup({
      "GET /api/chat/threads/t9": () => ({
        items: [
          { type: "user", text: "dinner" },
          {
            type: "memory",
            write_id: 5,
            user_index: 0,
            lines: [{ index: 0, kind: "preference", state: "applied", action: "add", text: "少油" }],
          },
          { type: "assistant", id: "a1", text: "Earlier reply.", plan: null },
        ],
        pending: null,
      }),
      "POST /api/memory/writes/5/lines/0/undo": () => ({
        type: "memory",
        write_id: 5,
        user_index: 0,
        lines: [{ index: 0, kind: "preference", state: "undone", action: "add", text: "少油" }],
      }),
    });
    expect(await screen.findByText("Preference saved: 少油")).toBeInTheDocument();
    const order = Array.from(document.querySelector(".chat-log")!.children).map((li) => li.textContent ?? "");
    expect(order[0]).toContain("dinner");
    expect(order[1]).toContain("Preference saved: 少油");
    expect(order[2]).toContain("Earlier reply.");
    await userEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findByText("Undone")).toBeInTheDocument();
    expect(screen.getAllByText("Earlier reply.")).toHaveLength(1);
  });

  it("does not remount a reply that streamed in when its turn's memory item is inserted before it", async () => {
    let controller!: ReadableStreamDefaultController<Uint8Array>;
    const encoder = new TextEncoder();
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        new Response(
          new ReadableStream<Uint8Array>({
            start(c) {
              controller = c;
              c.enqueue(
                encoder.encode(
                  frame("message", { role: "assistant", text: "Here is a plan." }) +
                    frame("plan", { ...plan(), reply_id: "a1" }),
                ),
              );
            },
          }),
        ),
    });
    await send("dinner");
    const reply = (await screen.findByText("Here is a plan.")).closest("li");
    expect(reply).not.toBeNull();
    controller.enqueue(
      encoder.encode(
        frame("memory", {
          type: "memory",
          write_id: 5,
          user_index: 0,
          lines: [{ index: 0, kind: "preference", state: "applied", action: "add", text: "少油" }],
        }) + DONE,
      ),
    );
    controller.close();
    expect(await screen.findByText("Preference saved: 少油")).toBeInTheDocument();
    expect(screen.getByText("Here is a plan.").closest("li")).toBe(reply);
  });

  it("keeps each memory item under its own message, and an action replaces only that item", async () => {
    window.localStorage.setItem(THREAD_KEY, "t9");
    const item = (writeId: number, userIndex: number, text: string, state = "applied") => ({
      type: "memory",
      write_id: writeId,
      user_index: userIndex,
      lines: [{ index: 0, kind: "preference", state, action: "add", text }],
    });
    setup({
      "GET /api/chat/threads/t9": () => ({
        items: [
          { type: "user", text: "first" },
          item(5, 0, "少油"),
          { type: "assistant", id: "a1", text: "Reply one.", plan: null },
          { type: "user", text: "second" },
          item(6, 1, "少盐"),
          { type: "assistant", id: "a2", text: "Reply two.", plan: null },
        ],
        pending: null,
      }),
      "POST /api/memory/writes/6/lines/0/undo": () => item(6, 1, "少盐", "undone"),
    });
    await screen.findByText("Preference saved: 少盐");
    const order = () => Array.from(document.querySelector(".chat-log")!.children).map((li) => li.textContent ?? "");
    expect(order()).toEqual([
      expect.stringContaining("first"),
      expect.stringContaining("Preference saved: 少油"),
      expect.stringContaining("Reply one."),
      expect.stringContaining("second"),
      expect.stringContaining("Preference saved: 少盐"),
      expect.stringContaining("Reply two."),
    ]);
    const undo = screen.getAllByRole("button", { name: "Undo" });
    expect(undo).toHaveLength(2);
    await userEvent.click(undo[1]);
    expect(await screen.findByText("Undone")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Undo" })).toHaveLength(1);
    expect(screen.getByText("Preference saved: 少油")).toBeInTheDocument();
  });
});

describe("ChatPage following late content growth", () => {
  let observers: { callback: () => void; targets: Element[]; disconnected: boolean }[];

  function stubResizeObserver() {
    observers = [];
    vi.stubGlobal(
      "ResizeObserver",
      class {
        private record;
        constructor(callback: () => void) {
          this.record = { callback, targets: [] as Element[], disconnected: false };
          observers.push(this.record);
        }
        observe(target: Element) {
          this.record.targets.push(target);
        }
        disconnect() {
          this.record.disconnected = true;
        }
      },
    );
  }

  /** jsdom lays nothing out, so the scroll box gets its sizes here, and clamps like a browser. */
  function scrollBox(scrollHeight: number) {
    const box = document.querySelector<HTMLElement>(".chat-scroll")!;
    const size = { scrollHeight };
    let top = 0;
    const clamp = (value: number) => Math.max(0, Math.min(value, size.scrollHeight - 200));
    Object.defineProperties(box, {
      scrollTop: {
        configurable: true,
        get: () => clamp(top),
        set: (value: number) => {
          top = clamp(value);
        },
      },
      scrollHeight: { configurable: true, get: () => size.scrollHeight },
      clientHeight: { configurable: true, get: () => 200 },
    });
    return { box, size };
  }

  const grow = () => observers.forEach((observer) => observer.callback());

  /** A conversation with one plan card, its run finished. */
  async function showPlan(fields: Parameters<typeof plan>[0] = {}) {
    setup({
      "POST /api/chat/threads/t1/messages": () =>
        stream(frame("message", { role: "assistant", text: "Here is a plan." }), frame("plan", plan(fields)), DONE),
    });
    await send("dinner");
    await screen.findByRole("button", { name: /How to cook/ });
    await waitFor(() => expect(screen.getByRole("textbox", { name: "Your message" })).toBeEnabled());
  }

  it("scrolls to the bottom when the content grows while following", async () => {
    stubResizeObserver();
    await showPlan();
    const { box, size } = scrollBox(500);
    box.scrollTop = 300;
    fireEvent.scroll(box);
    size.scrollHeight = 900;
    grow();
    expect(box.scrollTop).toBe(700);
    expect(observers.flatMap((observer) => observer.targets)).toEqual([box.querySelector(".chat-thread")]);
  });

  it("does not move a box the user scrolled up", async () => {
    stubResizeObserver();
    await showPlan();
    const { box, size } = scrollBox(500);
    grow();
    box.scrollTop = 219; // 81 px above the bottom
    fireEvent.scroll(box);
    size.scrollHeight = 900;
    grow();
    expect(box.scrollTop).toBe(219);
  });

  it("does not scroll when the user's own toggle makes the content grow", async () => {
    stubResizeObserver();
    await showPlan();
    const { box, size } = scrollBox(500);
    box.scrollTop = 300;
    fireEvent.scroll(box);
    // The click lands on the arrow inside the button.
    await userEvent.click(screen.getByRole("button", { name: /How to cook/ }).querySelector("span")!);
    size.scrollHeight = 900;
    grow();
    expect(box.scrollTop).toBe(300);
  });

  it("follows again when a next-action button sends after a toggle click", async () => {
    stubResizeObserver();
    await showPlan({ next_actions: ["fewer_dishes"] });
    const { box, size } = scrollBox(500);
    box.scrollTop = 300;
    fireEvent.scroll(box);
    await userEvent.click(screen.getByRole("button", { name: /How to cook/ }));
    await userEvent.click(screen.getByRole("button", { name: "One dish fewer" }));
    await waitFor(() => expect(screen.getByRole("textbox", { name: "Your message" })).toBeEnabled());
    size.scrollHeight = 900;
    grow();
    expect(box.scrollTop).toBe(700);
  });

  it("keeps following when content grows before the scroll event of its own scroll", async () => {
    stubResizeObserver();
    await showPlan();
    const { box, size } = scrollBox(500);
    grow();
    size.scrollHeight = 1100;
    fireEvent.scroll(box);
    grow();
    expect(box.scrollTop).toBe(900);
  });

  it("keeps following when shrinking content moves the box up", async () => {
    stubResizeObserver();
    await showPlan();
    const { box, size } = scrollBox(900);
    grow();
    size.scrollHeight = 500;
    fireEvent.scroll(box);
    size.scrollHeight = 1100;
    grow();
    expect(box.scrollTop).toBe(900);
  });

  it("does not scroll the welcome screen", () => {
    stubResizeObserver();
    setup();
    const { box } = scrollBox(500);
    box.scrollTop = 0;
    grow();
    expect(box.scrollTop).toBe(0);
  });

  it("disconnects the observer on unmount", () => {
    stubResizeObserver();
    calls = mockFetch({ "GET /api/preferences/request-style": () => ({ value: null }) });
    const { unmount } = renderWithProviders(<ChatPage />);
    expect(observers).toHaveLength(1);
    unmount();
    expect(observers[0].disconnected).toBe(true);
  });

  it("works without ResizeObserver", () => {
    vi.stubGlobal("ResizeObserver", undefined);
    expect(() => setup()).not.toThrow();
  });
});
