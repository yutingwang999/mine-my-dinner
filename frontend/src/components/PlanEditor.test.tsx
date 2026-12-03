import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import zh from "../../messages/zh.json";

import { PlanCard } from "@/components/PlanCard";
import type { ChatPlan } from "@/lib/chat";
import type { Conflict, SearchHit } from "@/lib/planEdits";
import { plan } from "@/test/chatFixtures";
import { callsTo, mockFetch, renderWithProviders, reply } from "@/test/helpers";

const BASE = "/api/chat/threads/t1/plan";

/** The newest card of thread t1, keeping the card each edit returns. */
function Editable({ initial, onRefused }: { initial: ChatPlan; onRefused?: () => void }) {
  const [current, setCurrent] = useState(initial);
  return <PlanCard plan={current} editable threadId="t1" replyId="r1" onEdited={setCurrent} onEditRefused={onRefused} />;
}

function conflict(fields: Partial<Conflict> = {}): Conflict {
  return {
    recipe_id: 7,
    diner_key: "diner:2",
    diner_name: "小王",
    is_self: false,
    kind: "ingredient",
    allergen: null,
    ingredient_id: 30,
    ingredient_name: "豆腐",
    text: null,
    rule_type: "dietary restriction",
    lines: ["豆腐"],
    ...fields,
  };
}

function hit(fields: Partial<SearchHit> = {}): SearchHit {
  return {
    id: 7,
    title: "小白菜豆腐汤",
    dish_type: "soup",
    time_min: 15,
    missing: ["小白菜"],
    missing_cookware: [],
    conflicts: [],
    blocked_unknown: [],
    dislikes: [],
    in_plan: false,
    ...fields,
  };
}

const ADDED = plan({
  recipes: [
    { id: 1, title: "葱花蛋", dish_type: "vegetable dish", time_min: 10, time_source: "stated", servings: 2 },
    { id: 7, title: "小白菜豆腐汤", dish_type: "soup", time_min: 15, time_source: "stated", servings: 2 },
  ],
  edited: true,
  model_version: 0,
  edit: { overrides: [], log: [], conflicts: [] },
  count_notes: [],
  notes: [],
});

async function searchFor(query: string) {
  await userEvent.click(screen.getByRole("button", { name: "+ Add a dish" }));
  await userEvent.type(screen.getByRole("searchbox", { name: "Search by dish name or ingredient" }), query);
  await userEvent.click(screen.getByRole("button", { name: "Search" }));
}

describe("PlanEditor search", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("lists results with dish type, missing items, conflicts, and dishes already in the plan", async () => {
    const calls = mockFetch({
      [`POST ${BASE}/search`]: () => ({
        hits: [
          hit({ id: 1, title: "葱花蛋", dish_type: "vegetable dish", missing: [], in_plan: true }),
          hit({
            missing_cookware: ["砂锅"],
            conflicts: [conflict()],
            dislikes: [{ diner_key: "self", diner_name: null, is_self: true, line: "香菜" }],
          }),
        ],
      }),
    });
    renderWithProviders(<Editable initial={plan()} />);
    await searchFor("小白菜");
    const results = await screen.findByRole("list", { name: "Search results" });
    expect(callsTo(calls, "POST", `${BASE}/search`)[0].body).toEqual({ query: "小白菜", reply_id: "r1", locale: "en" });
    const [inPlan, soup] = within(results).getAllByRole("listitem");
    expect(within(inPlan).getByText("Already in the plan")).toBeInTheDocument();
    expect(within(inPlan).queryByRole("button", { name: "Add" })).toBeNull();
    expect(within(soup).getByText(/Soup · 15 min/)).toBeInTheDocument();
    expect(within(soup).getByText("Missing: 小白菜")).toBeInTheDocument();
    expect(within(soup).getByText("Missing cookware: 砂锅")).toBeInTheDocument();
    expect(within(soup).getByText("小王 avoids 豆腐")).toBeInTheDocument();
    expect(within(soup).getByText("you dislike 香菜")).toBeInTheDocument();
    expect(within(soup).getByRole("button", { name: "Add" })).toBeEnabled();
  });

  it("follows the card's dishes: a dish removed while the search is open can be added again", async () => {
    mockFetch({
      [`POST ${BASE}/search`]: () => ({ hits: [hit({ in_plan: true })] }),
      [`POST ${BASE}/remove`]: () => ({ plan: plan({ edited: true, model_version: 0, edit: ADDED.edit, count_notes: [], notes: [], recipes: ADDED.recipes.slice(0, 1) }) }),
    });
    renderWithProviders(<Editable initial={ADDED} />);
    await searchFor("豆腐");
    expect(await screen.findByText("Already in the plan")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Remove 小白菜豆腐汤" }));
    expect(await screen.findByRole("button", { name: "Add" })).toBeEnabled();
    expect(screen.queryByText("Already in the plan")).toBeNull();
  });

  it("focuses the search box when the search opens", async () => {
    renderWithProviders(<Editable initial={plan()} />);
    await userEvent.click(screen.getByRole("button", { name: "+ Add a dish" }));
    expect(screen.getByRole("searchbox", { name: "Search by dish name or ingredient" })).toHaveFocus();
  });

  it("opens the search in place of the add row, and closes it with × or Escape", async () => {
    renderWithProviders(<Editable initial={plan()} />);
    await userEvent.click(screen.getByRole("button", { name: "+ Add a dish" }));
    expect(screen.queryByRole("button", { name: "+ Add a dish" })).toBeNull();
    // An empty box still offers the search button enabled; searching empty text does nothing.
    expect(screen.getByRole("button", { name: "Search" })).toBeEnabled();
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("searchbox")).toBeNull();
    expect(screen.getByRole("button", { name: "+ Add a dish" })).toHaveFocus();
    await userEvent.click(screen.getByRole("button", { name: "+ Add a dish" }));
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("searchbox")).toBeNull();
    expect(screen.getByRole("button", { name: "+ Add a dish" })).toHaveFocus();
  });

  it("shows five results, then the rest on show more", async () => {
    mockFetch({
      [`POST ${BASE}/search`]: () => ({
        hits: Array.from({ length: 8 }, (_, i) => hit({ id: 100 + i, title: `菜${i}` })),
      }),
    });
    renderWithProviders(<Editable initial={plan()} />);
    await searchFor("菜");
    const results = await screen.findByRole("list", { name: "Search results" });
    expect(within(results).getAllByRole("listitem")).toHaveLength(5);
    await userEvent.click(screen.getByRole("button", { name: "Show more" }));
    expect(within(results).getAllByRole("listitem")).toHaveLength(8);
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("says which text found nothing, in both languages", async () => {
    mockFetch({ [`POST ${BASE}/search`]: () => ({ hits: [] }) });
    const { unmount } = renderWithProviders(<Editable initial={plan()} />);
    await searchFor("xyz");
    expect(await screen.findByText("No dish contains “xyz”.")).toBeInTheDocument();
    unmount();
    render(
      <NextIntlClientProvider locale="zh" messages={zh}>
        <Editable initial={plan()} />
      </NextIntlClientProvider>,
    );
    await userEvent.click(screen.getByRole("button", { name: "+ 加一道菜" }));
    await userEvent.type(screen.getByRole("searchbox", { name: "搜索菜名或食材" }), "牛");
    await userEvent.click(screen.getByRole("button", { name: "搜索" }));
    expect(await screen.findByText("没有找到包含“牛”的菜")).toBeInTheDocument();
  });

  it("adds a dish without a conflict and shows the returned card", async () => {
    const calls = mockFetch({
      [`POST ${BASE}/search`]: () => ({ hits: [hit()] }),
      [`POST ${BASE}/add`]: () => ({ plan: ADDED }),
    });
    renderWithProviders(<Editable initial={plan()} />);
    await searchFor("小白菜");
    await userEvent.click(await screen.findByRole("button", { name: "Add" }));
    await waitFor(() => expect(callsTo(calls, "POST", `${BASE}/add`)).toHaveLength(1));
    expect(callsTo(calls, "POST", `${BASE}/add`)[0].body).toEqual({ recipe_id: 7, confirm: [], reply_id: "r1", card_version: "v1", locale: "en" });
    expect(await screen.findByText("Edited by hand")).toBeInTheDocument();
    expect(screen.getAllByText("小白菜豆腐汤").length).toBeGreaterThan(0);
  });

  /** The search result's row: its lines on the left, its button (or the confirmation) on the right. */
  function hitRow() {
    return screen.getByText("小白菜豆腐汤").closest("li") as HTMLElement;
  }

  it("turns Add into Cancel and Add anyway in place, with one question under the conflict lines", async () => {
    const asked = [conflict(), conflict({ diner_key: "self", diner_name: null, is_self: true, kind: "allergen", allergen: "soy", ingredient_id: null, ingredient_name: null, rule_type: "allergy" })];
    const calls = mockFetch({
      [`POST ${BASE}/search`]: () => ({ hits: [hit({ conflicts: asked })] }),
      [`POST ${BASE}/add`]: (body) =>
        (body as { confirm: unknown[] }).confirm.length === 0
          ? reply(409, { code: "needs_confirmation", suggest_paste: false, conflicts: asked })
          : { plan: ADDED },
    });
    renderWithProviders(<Editable initial={plan()} />);
    await searchFor("豆腐");
    await userEvent.click(await screen.findByRole("button", { name: "Add" }));
    // Several conflicts: one plural question; the buttons are a group named by it.
    const question = "Add it anyway, with the conflicts above?";
    const group = await screen.findByRole("group", { name: question });
    const row = hitRow();
    expect(row).toContainElement(group);
    expect(within(row).queryByRole("button", { name: "Add" })).toBeNull();
    const cancel = within(group).getByRole("button", { name: "Cancel" });
    const add = within(group).getByRole("button", { name: "Add anyway" });
    expect(cancel).toHaveClass("btn-small");
    expect(cancel).not.toHaveClass("btn-primary");
    expect(add).toHaveClass("btn-primary", "btn-small");
    // The question is a small line under the conflict lines: no box, no heading, no list again.
    const line = within(row).getByText(question);
    expect(line).toHaveClass("plan-confirm-question");
    expect(screen.getByText("you are allergic to Soy").compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(row.querySelector(".notice:not(.notice-inline)")).toBeNull();
    expect(within(row).queryByRole("heading")).toBeNull();
    expect(within(row).getAllByText("小王 avoids 豆腐")).toHaveLength(1);
    // Focus moves to the confirmation, which announces the question.
    await waitFor(() => expect(group).toHaveFocus());
    expect(screen.queryByRole("alert")).toBeNull();
    await userEvent.click(add);
    await waitFor(() => expect(callsTo(calls, "POST", `${BASE}/add`)).toHaveLength(2));
    expect(callsTo(calls, "POST", `${BASE}/add`)[1].body).toEqual({ recipe_id: 7, confirm: asked, reply_id: "r1", card_version: "v1", locale: "en" });
    expect(await screen.findByText("Edited by hand")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: question })).toBeNull();
  });

  it("asks about one conflict in the singular", async () => {
    mockFetch({
      [`POST ${BASE}/search`]: () => ({ hits: [hit({ conflicts: [conflict()] })] }),
      [`POST ${BASE}/add`]: () =>
        reply(409, { code: "needs_confirmation", suggest_paste: false, conflicts: [conflict()] }),
    });
    renderWithProviders(<Editable initial={plan()} />);
    await searchFor("豆腐");
    await userEvent.click(await screen.findByRole("button", { name: "Add" }));
    const group = await screen.findByRole("group", { name: "Add it anyway, with the conflict above?" });
    expect(within(group).getByRole("button", { name: "Add anyway" })).toBeInTheDocument();
  });

  it("asks in Chinese with 取消 and 仍然加入", async () => {
    mockFetch({
      [`POST ${BASE}/search`]: () => ({ hits: [hit({ conflicts: [conflict()] })] }),
      [`POST ${BASE}/add`]: () =>
        reply(409, { code: "needs_confirmation", suggest_paste: false, conflicts: [conflict()] }),
    });
    render(
      <NextIntlClientProvider locale="zh" messages={zh}>
        <Editable initial={plan()} />
      </NextIntlClientProvider>,
    );
    await userEvent.click(screen.getByRole("button", { name: "+ 加一道菜" }));
    await userEvent.type(screen.getByRole("searchbox", { name: "搜索菜名或食材" }), "豆腐");
    await userEvent.click(screen.getByRole("button", { name: "搜索" }));
    await userEvent.click(await screen.findByRole("button", { name: "加入" }));
    const group = await screen.findByRole("group", { name: "有上面的冲突，仍然加入吗？" });
    expect(within(group).getAllByRole("button").map((button) => button.textContent)).toEqual(["取消", "仍然加入"]);
  });

  it("puts Add back on cancel without adding", async () => {
    const calls = mockFetch({
      [`POST ${BASE}/search`]: () => ({ hits: [hit({ conflicts: [conflict()] })] }),
      [`POST ${BASE}/add`]: () =>
        reply(409, { code: "needs_confirmation", suggest_paste: false, conflicts: [conflict()] }),
    });
    renderWithProviders(<Editable initial={plan()} />);
    await searchFor("豆腐");
    await userEvent.click(await screen.findByRole("button", { name: "Add" }));
    const group = await screen.findByRole("group", { name: /^Add it anyway/ });
    await userEvent.click(within(group).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("group", { name: /^Add it anyway/ })).toBeNull();
    expect(within(hitRow()).getByRole("button", { name: "Add" })).toBeEnabled();
    expect(within(hitRow()).queryByText(/^Add it anyway/)).toBeNull();
    expect(callsTo(calls, "POST", `${BASE}/add`)).toHaveLength(1);
  });

  it("lists a conflict the result did not show as one more warning line before the question", async () => {
    const extra = conflict({ diner_key: "diner:3", diner_name: "小李" });
    mockFetch({
      [`POST ${BASE}/search`]: () => ({ hits: [hit({ conflicts: [conflict()] })] }),
      [`POST ${BASE}/add`]: () =>
        reply(409, { code: "needs_confirmation", suggest_paste: false, conflicts: [conflict(), extra] }),
    });
    renderWithProviders(<Editable initial={plan()} />);
    await searchFor("豆腐");
    expect(screen.queryByText("小李 avoids 豆腐")).toBeNull();
    await userEvent.click(await screen.findByRole("button", { name: "Add" }));
    const question = "Add it anyway, with the conflicts above?";
    await screen.findByRole("group", { name: question });
    const row = hitRow();
    const missing = within(row).getByText("小李 avoids 豆腐");
    // The same inline warning look as the result's own conflict lines, and above the question.
    expect(missing.closest(".notice")).toHaveClass("notice-warning", "notice-inline");
    expect(missing.compareDocumentPosition(within(row).getByText(question)) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // The line the result already showed is not repeated.
    expect(within(row).getAllByText("小王 avoids 豆腐")).toHaveLength(1);
  });

  it("offers the allergen panel for an unknown-allergen ingredient, then asks again", async () => {
    const unknown = conflict({ diner_key: "*", diner_name: null, kind: "unknown_allergens", ingredient_id: null, ingredient_name: null, rule_type: null, lines: ["花椒油"] });
    const ENTRY = {
      id: 9, name_zh: "花椒油", name_en: null, aliases_zh: [], aliases_en: [], user_aliases_zh: [],
      user_aliases_en: [], source: "user", category: "seasoning", stock_mode: "level", allergens: null,
      parent_id: null,
    };
    let resolved = false;
    const calls = mockFetch({
      [`POST ${BASE}/search`]: () => ({ hits: [hit({ conflicts: [unknown], blocked_unknown: ["花椒油"] })] }),
      [`POST ${BASE}/add`]: () =>
        resolved ? { plan: ADDED } : reply(409, { code: "needs_confirmation", suggest_paste: false, conflicts: [unknown] }),
      "POST /api/ingredients/match": () => ({ matches: [{ name: "花椒油", entry: ENTRY }] }),
      "POST /api/allergen-suggestions": () => ({ suggested: [], category: null, stock_mode: null }),
      "POST /api/allergens/resolve": () => {
        resolved = true;
        return { ...ENTRY, allergens: [] };
      },
    });
    renderWithProviders(<Editable initial={plan()} />);
    await searchFor("花椒");
    expect(await screen.findByText("花椒油: allergens unknown")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    await screen.findByRole("group", { name: /^Add it anyway/ });
    const row = within(hitRow());
    await userEvent.click(row.getByRole("button", { name: "Confirm allergens" }));
    await userEvent.click(await row.findByRole("button", { name: "Save as containing none" }));
    await waitFor(() => expect(callsTo(calls, "POST", `${BASE}/add`)).toHaveLength(2));
    expect(callsTo(calls, "POST", `${BASE}/add`)[1].body).toEqual({ recipe_id: 7, confirm: [], reply_id: "r1", card_version: "v1", locale: "en" });
    expect(await screen.findByText("Edited by hand")).toBeInTheDocument();
  });

  it("names a guest without a name as a guest, in Chinese too", async () => {
    mockFetch({
      [`POST ${BASE}/search`]: () => ({
        hits: [hit({ conflicts: [conflict({ diner_key: "guest:1", diner_name: null }), conflict({ kind: "allergen", allergen: "peanut", ingredient_id: null, ingredient_name: null, rule_type: "allergy" })] })],
      }),
    });
    render(
      <NextIntlClientProvider locale="zh" messages={zh}>
        <Editable initial={plan()} />
      </NextIntlClientProvider>,
    );
    await userEvent.click(screen.getByRole("button", { name: "+ 加一道菜" }));
    await userEvent.type(screen.getByRole("searchbox", { name: "搜索菜名或食材" }), "豆腐");
    await userEvent.click(screen.getByRole("button", { name: "搜索" }));
    expect(await screen.findByText("一位客人：忌口豆腐")).toBeInTheDocument();
    expect(screen.getByText("小王：过敏花生")).toBeInTheDocument();
    expect(screen.getByText("缺：小白菜")).toBeInTheDocument();
  });

  it("sends the card's reply id", async () => {
    const calls = mockFetch({ [`POST ${BASE}/remove`]: () => ({ plan: plan({ recipes: [], edited: true }) }) });
    renderWithProviders(<Editable initial={plan()} />);
    await userEvent.click(screen.getByRole("button", { name: "Remove 葱花蛋" }));
    await waitFor(() => expect(callsTo(calls, "POST", `${BASE}/remove`)).toHaveLength(1));
    const recipeId = plan().recipes[0].id;
    expect(callsTo(calls, "POST", `${BASE}/remove`)[0].body).toEqual({
      recipe_id: recipeId,
      reply_id: "r1",
      card_version: "v1",
      locale: "en",
    });
  });
});
