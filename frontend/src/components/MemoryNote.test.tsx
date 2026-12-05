import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { MemoryNote } from "@/components/MemoryNote";
import type { MemoryItem, MemoryLine } from "@/lib/api";
import { threadItem } from "@/lib/chat";
import { callsTo, mockFetch, renderWithProviders, reply } from "@/test/helpers";

function memory(...lines: Partial<MemoryLine>[]): MemoryItem {
  return {
    type: "memory",
    write_id: 7,
    user_index: 0,
    lines: lines.map((line, index) => ({ index, kind: "rating", state: "applied", ...line })),
  };
}

function Harness({ initial }: { initial: MemoryItem }) {
  const [item, setItem] = useState(initial);
  const shown = threadItem(item);
  if (shown.type !== "memory") return null;
  return <MemoryNote item={shown} onChange={setItem} />;
}

function show(...lines: Partial<MemoryLine>[]) {
  renderWithProviders(<Harness initial={memory(...lines)} />);
}

afterEach(() => vi.unstubAllGlobals());

describe("MemoryNote copy", () => {
  it("renders a rating and a note, and the dish the user said for a fuzzy match", () => {
    show(
      { kind: "rating", title: "番茄炒蛋", score: 4 },
      { kind: "note", title: "红烧肉", text: "少放糖", said: "红烧" },
    );
    expect(screen.getByText("Noted: 番茄炒蛋, 4 out of 5")).toBeInTheDocument();
    expect(screen.getByText(/Note saved for 红烧肉: 少放糖/)).toHaveTextContent(" (you said “红烧”)");
  });

  it("renders a known note, a dismissed line and a dish that was not found", () => {
    show(
      { kind: "note", state: "known", title: "红烧肉", text: "少放糖" },
      { kind: "rating", state: "dismissed" },
      { kind: "note", state: "not_found", dish: "佛跳墙" },
    );
    expect(screen.getByText("Already noted: 红烧肉 — 少放糖")).toBeInTheDocument();
    expect(screen.queryByText(/Note saved for/)).toBeNull();
    expect(screen.getByText("Dismissed")).toBeInTheDocument();
    expect(screen.getByText("Couldn't find “佛跳墙”, so nothing was saved.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("renders a replaced note as updated, with undo, and a same note as known, without undo", () => {
    show({ kind: "note", action: "replaces", title: "红烧肉", text: "少放糖", replaced_text: "多放糖" });
    expect(screen.getByText("Note updated: 红烧肉 — 少放糖")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Undo" })).toBeInTheDocument();
  });

  it("renders a same note with the known copy and no undo", () => {
    show({ kind: "note", action: "same", state: "known", title: "红烧肉", text: "少放糖" });
    expect(screen.getByText("Already noted: 红烧肉 — 少放糖")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("renders the three preference actions", () => {
    show(
      { kind: "preference", action: "add", text: "少油" },
      { kind: "preference", action: "replaces", text: "少盐", replaced_text: "多盐" },
      { kind: "preference", action: "same", text: "少油" },
    );
    expect(screen.getByText("Preference saved: 少油")).toBeInTheDocument();
    expect(screen.getByText("Preference saved: 少盐 (replaces “多盐”)")).toBeInTheDocument();
    expect(screen.getByText("Already noted: 少油")).toBeInTheDocument();
  });

  it("renders rules, an upgraded rule, a known rule and the diet word hint", () => {
    show(
      { kind: "rule", rule_type: "dietary restriction", shown: "香菜" },
      { kind: "rule", rule_type: "dislike", shown: "葱" },
      { kind: "rule", rule_type: "dietary restriction", shown: "姜", upgraded_from: "dislike" },
      { kind: "rule", state: "known", rule_type: "dislike", shown: "蒜" },
      { kind: "diet_word", state: "hint", food: "素食" },
    );
    expect(screen.getByText("Saved as something you don't eat: 香菜")).toBeInTheDocument();
    expect(screen.getByText("Saved as something you don't like: 葱")).toBeInTheDocument();
    expect(screen.getByText("Saved as something you don't eat: 姜")).toBeInTheDocument();
    expect(screen.getByText("Already saved: 蒜")).toBeInTheDocument();
    expect(screen.getByText(/Rules by food category are not supported yet/)).toBeInTheDocument();
  });

  it("renders an undone line as undone, with no undo button", () => {
    show({ kind: "rating", state: "undone", title: "番茄炒蛋", score: 4 });
    expect(screen.getByText("Undone")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("renders allergy offers for an allergen, a dictionary entry and a text food", () => {
    show(
      { kind: "allergy", state: "offered", target: "allergen", allergen: "peanut", food: "花生" },
      { kind: "allergy", state: "offered", target: "ingredient", ingredient_name: "芒果", food: "芒果" },
      { kind: "allergy", state: "offered", target: "text", food: "榴莲" },
    );
    expect(screen.getByText("Save “Peanut” as your allergy?")).toBeInTheDocument();
    expect(screen.getByText("Save “芒果” as your allergy?")).toBeInTheDocument();
    expect(screen.getByText(/“榴莲” isn't in the dictionary/)).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Save as allergy" })).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Save as rule" })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "No" })).toHaveLength(3);
  });

  it("renders confirmed, declined and known allergy lines", () => {
    show(
      { kind: "allergy", state: "confirmed", target: "allergen", allergen: "peanut", rule_type: "allergy", food: "花生" },
      { kind: "allergy", state: "confirmed", target: "text", rule_type: "dietary restriction", food: "榴莲" },
      { kind: "allergy", state: "declined", target: "text", food: "榴莲" },
      { kind: "allergy", state: "known", target: "ingredient", ingredient_name: "芒果", food: "芒果" },
    );
    expect(screen.getByText("Allergy saved: Peanut")).toBeInTheDocument();
    expect(screen.getByText("Saved as something you don't eat: 榴莲")).toBeInTheDocument();
    expect(screen.getByText("Not saved as an allergy")).toBeInTheDocument();
    expect(screen.getByText("Already saved: 芒果")).toBeInTheDocument();
  });
});

describe("MemoryNote actions", () => {
  const PATH = "/api/memory/writes/7/lines/0/undo";

  it("undo calls the endpoint and shows the returned state", async () => {
    const calls = mockFetch({
      [`POST ${PATH}`]: () => memory({ kind: "rating", state: "undone", title: "番茄炒蛋", score: 4 }),
    });
    show({ kind: "rating", title: "番茄炒蛋", score: 4 });
    await userEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findByText("Undone")).toBeInTheDocument();
    expect(callsTo(calls, "POST", PATH)).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("a 409 shows the inline error text and keeps the line", async () => {
    mockFetch({ [`POST ${PATH}`]: () => reply(409, { code: "memory_changed" }) });
    show({ kind: "rating", title: "番茄炒蛋", score: 4 });
    await userEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findByText("This memory was changed since, so it wasn't undone.")).toBeInTheDocument();
    expect(screen.getByText("Noted: 番茄炒蛋, 4 out of 5")).toBeInTheDocument();
  });

  it("choosing a candidate calls chooseMemoryDish and shows the applied line", async () => {
    const calls = mockFetch({
      "POST /api/memory/writes/7/lines/0/choose": () =>
        memory({ kind: "rating", state: "applied", title: "红烧肉", score: 5 }),
    });
    show({
      kind: "rating",
      state: "choose",
      score: 5,
      candidates: [
        { recipe_id: 3, title: "红烧肉" },
        { recipe_id: 4, title: "红烧鱼" },
      ],
    });
    expect(screen.getByText("Which dish is this for?")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "红烧肉" }));
    expect(await screen.findByText("Noted: 红烧肉, 5 out of 5")).toBeInTheDocument();
    expect(callsTo(calls, "POST", "/api/memory/writes/7/lines/0/choose")[0].body).toEqual({ recipe_id: 3 });
  });

  it("None of these sends a null recipe and shows the line as dismissed", async () => {
    const calls = mockFetch({
      "POST /api/memory/writes/7/lines/0/choose": () => memory({ kind: "rating", state: "dismissed" }),
    });
    show({ kind: "rating", state: "choose", score: 5, candidates: [{ recipe_id: 3, title: "红烧肉" }] });
    await userEvent.click(screen.getByRole("button", { name: "None of these" }));
    expect(await screen.findByText("Dismissed")).toBeInTheDocument();
    expect(callsTo(calls, "POST", "/api/memory/writes/7/lines/0/choose")[0].body).toEqual({ recipe_id: null });
  });

  it("shows every candidate, with None of these", () => {
    const candidates = Array.from({ length: 8 }, (_, i) => ({ recipe_id: i + 1, title: `菜${i + 1}` }));
    show({ kind: "note", state: "choose", text: "少糖", candidates });
    const group = screen.getByRole("group", { name: "Which dish is this for?" });
    expect(within(group).getAllByRole("button")).toHaveLength(9);
    expect(within(group).getByRole("button", { name: "菜8" })).toBeInTheDocument();
    expect(within(group).getByRole("button", { name: "None of these" })).toBeInTheDocument();
  });

  it("lists card dishes first, then recent dishes under their plan's date", () => {
    show({
      kind: "note",
      state: "choose",
      text: "少糖",
      candidates: [
        { recipe_id: 1, title: "近一", saved_on: "2026-12-01", on_card: false },
        { recipe_id: 2, title: "近二", saved_on: "2026-12-01", on_card: false },
        { recipe_id: 3, title: "旧一", saved_on: "2026-11-28", on_card: false },
        { recipe_id: 4, title: "卡一", saved_on: null, on_card: true },
      ],
    });
    const group = screen.getByRole("group", { name: "Which dish is this for?" });
    const names = within(group)
      .getAllByRole("button")
      .map((button) => button.textContent);
    expect(names).toEqual(["卡一", "近一", "近二", "旧一", "None of these"]);
    const first = screen.getByText("Plan of Dec 1");
    expect(first.parentElement).toContainElement(screen.getByRole("button", { name: "近二" }));
    expect(first.parentElement).not.toContainElement(screen.getByRole("button", { name: "旧一" }));
    expect(screen.getByText("Plan of Nov 28").parentElement).toContainElement(screen.getByRole("button", { name: "旧一" }));
    expect(screen.queryByText(/Plan of/, { selector: "button" })).toBeNull();
  });

  it("shows an old item's candidates, which carry no dates, as a flat list in order", () => {
    show({
      kind: "note",
      state: "choose",
      text: "少糖",
      candidates: [
        { recipe_id: 9, title: "乙" },
        { recipe_id: 8, title: "甲" },
      ],
    });
    const group = screen.getByRole("group", { name: "Which dish is this for?" });
    expect(
      within(group)
        .getAllByRole("button")
        .map((button) => button.textContent),
    ).toEqual(["乙", "甲", "None of these"]);
    expect(screen.queryByText(/Plan of/)).toBeNull();
  });

  it("a choice error shows the inline error", async () => {
    mockFetch({ "POST /api/memory/writes/7/lines/0/choose": () => reply(422, { code: "not_a_candidate" }) });
    show({ kind: "rating", state: "choose", score: 5, candidates: [{ recipe_id: 3, title: "红烧肉" }] });
    await userEvent.click(screen.getByRole("button", { name: "红烧肉" }));
    expect(await screen.findByText("Pick one of the listed dishes.")).toBeInTheDocument();
  });

  it("accepting an allergy offer calls confirm with accept true", async () => {
    const calls = mockFetch({
      "POST /api/memory/writes/7/lines/0/confirm": () =>
        memory({ kind: "allergy", state: "confirmed", target: "allergen", allergen: "peanut", rule_type: "allergy" }),
    });
    show({ kind: "allergy", state: "offered", target: "allergen", allergen: "peanut", food: "花生" });
    await userEvent.click(screen.getByRole("button", { name: "Save as allergy" }));
    expect(await screen.findByText("Allergy saved: Peanut")).toBeInTheDocument();
    expect(callsTo(calls, "POST", "/api/memory/writes/7/lines/0/confirm")[0].body).toEqual({ accept: true });
    expect(screen.getByRole("button", { name: "Undo" })).toBeInTheDocument();
  });

  it("declining an allergy offer calls confirm with accept false", async () => {
    const calls = mockFetch({
      "POST /api/memory/writes/7/lines/0/confirm": () =>
        memory({ kind: "allergy", state: "declined", target: "text", food: "榴莲" }),
    });
    show({ kind: "allergy", state: "offered", target: "text", food: "榴莲" });
    await userEvent.click(screen.getByRole("button", { name: "No" }));
    await waitFor(() => expect(screen.getByText("Not saved as an allergy")).toBeInTheDocument());
    expect(callsTo(calls, "POST", "/api/memory/writes/7/lines/0/confirm")[0].body).toEqual({ accept: false });
  });

  it("an unknown error code shows the generic message", async () => {
    mockFetch({ [`POST ${PATH}`]: () => reply(500, { code: "something_else" }) });
    show({ kind: "rating", title: "番茄炒蛋", score: 4 });
    await userEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findByText("Something went wrong.")).toBeInTheDocument();
  });

  it("enables the buttons again after a failed request", async () => {
    mockFetch({ [`POST ${PATH}`]: () => reply(409, { code: "memory_changed" }) });
    show({ kind: "rating", title: "番茄炒蛋", score: 4 });
    await userEvent.click(screen.getByRole("button", { name: "Undo" }));
    await screen.findByText("This memory was changed since, so it wasn't undone.");
    expect(screen.getByRole("button", { name: "Undo" })).toBeEnabled();
  });

  it("sends no second request for a click while one is pending", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => (release = resolve));
    const calls = mockFetch({
      [`POST ${PATH}`]: async () => {
        await gate;
        return memory({ kind: "rating", state: "undone", title: "番茄炒蛋", score: 4 });
      },
    });
    show({ kind: "rating", title: "番茄炒蛋", score: 4 }, { kind: "rating", title: "红烧肉", score: 3 });
    const [first, second] = screen.getAllByRole("button", { name: "Undo" });
    await userEvent.click(first);
    await userEvent.click(first);
    await userEvent.click(second);
    expect(callsTo(calls, "POST", PATH)).toHaveLength(1);
    expect(callsTo(calls, "POST", "/api/memory/writes/7/lines/1/undo")).toHaveLength(0);
    release();
    expect(await screen.findByText("Undone")).toBeInTheDocument();
  });
});
