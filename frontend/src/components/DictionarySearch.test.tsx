import { fireEvent, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { DictionarySearch } from "@/components/DictionarySearch";
import type { DictionaryEntry } from "@/lib/api";
import { renderWithProviders } from "@/test/helpers";

const BEEF: DictionaryEntry = {
  id: 7,
  name_zh: "牛肉",
  name_en: "beef",
  aliases_zh: [],
  aliases_en: [],
  source: "seed",
};

function setup(entries: DictionaryEntry[], onChoose = vi.fn()) {
  const search = vi.fn(async () => entries);
  renderWithProviders(
    <DictionarySearch
      search={search}
      onChoose={onChoose}
      onAddUnlisted={() => {}}
      unlistedLabel={(name) => `New “${name}”`}
    />,
  );
  return { box: screen.getByRole("searchbox", { name: "Search the dictionary" }), onChoose };
}

describe("DictionarySearch", () => {
  it("opens the results as a floating dropdown under the input", async () => {
    const { box } = setup([BEEF]);
    expect(document.querySelector(".search-dropdown")).toBeNull();
    await userEvent.type(box, "牛");
    const chip = await screen.findByRole("button", { name: "Choose beef" });
    const dropdown = chip.closest(".search-dropdown");
    expect(dropdown).not.toBeNull();
    expect(chip.closest("ul")).toHaveClass("search-results");
    // The dropdown is anchored to the box it belongs to, so it floats right under it.
    expect(dropdown?.parentElement).toHaveClass("search-field");
    expect(dropdown?.parentElement).toContainElement(box);
    // Adding the typed text as a new entry is part of the dropdown too.
    expect(screen.getByRole("button", { name: "New “牛”" }).closest(".search-dropdown")).toBe(dropdown);
  });

  it("shows the no-results line inside the dropdown", async () => {
    const { box } = setup([]);
    await userEvent.type(box, "xyz");
    expect((await screen.findByText("No matches")).closest(".search-dropdown")).not.toBeNull();
  });

  it("closes when the query is emptied or an entry is chosen, and opens again on typing", async () => {
    const { box, onChoose } = setup([BEEF]);
    await userEvent.type(box, "牛");
    await screen.findByRole("button", { name: "Choose beef" });
    await userEvent.clear(box);
    expect(document.querySelector(".search-dropdown")).toBeNull();

    await userEvent.type(box, "牛");
    await userEvent.click(await screen.findByRole("button", { name: "Choose beef" }));
    expect(onChoose).toHaveBeenCalledWith(BEEF, "牛");
    expect(document.querySelector(".search-dropdown")).toBeNull();

    await userEvent.type(box, "肉");
    expect(await screen.findByRole("button", { name: "Choose beef" })).toBeInTheDocument();
  });

  it("closes on Escape, keeps the text and the focus, and opens again on typing", async () => {
    const { box } = setup([BEEF]);
    await userEvent.type(box, "牛");
    await screen.findByRole("button", { name: "Choose beef" });
    await userEvent.keyboard("{Escape}");
    expect(document.querySelector(".search-dropdown")).toBeNull();
    expect(box).toHaveValue("牛");
    expect(box).toHaveFocus();
    await userEvent.type(box, "肉");
    expect(await screen.findByRole("button", { name: "Choose beef" })).toBeInTheDocument();
  });

  it("stays open on an Escape that cancels an IME composition", async () => {
    const { box } = setup([BEEF]);
    await userEvent.type(box, "牛");
    await screen.findByRole("button", { name: "Choose beef" });
    fireEvent.keyDown(box, { key: "Escape", isComposing: true });
    expect(document.querySelector(".search-dropdown")).not.toBeNull();
    fireEvent.keyDown(box, { key: "Escape" });
    expect(document.querySelector(".search-dropdown")).toBeNull();
  });

  it("closes on Escape while a result has the focus, and returns the focus to the box", async () => {
    const { box } = setup([BEEF]);
    await userEvent.type(box, "牛");
    (await screen.findByRole("button", { name: "Choose beef" })).focus();
    await userEvent.keyboard("{Escape}");
    expect(document.querySelector(".search-dropdown")).toBeNull();
    expect(box).toHaveFocus();
  });

  it("closes when the focus leaves the field, keeps the text, and opens again on focus", async () => {
    const { box } = setup([BEEF]);
    const outside = document.createElement("button");
    outside.textContent = "Elsewhere";
    document.body.appendChild(outside);
    await userEvent.type(box, "牛");
    await screen.findByRole("button", { name: "Choose beef" });
    // Tabbing into the results keeps the dropdown open: the focus is still inside the field.
    await userEvent.tab();
    expect(document.activeElement?.closest(".search-dropdown")).not.toBeNull();
    expect(screen.getByRole("button", { name: "Choose beef" })).toBeInTheDocument();
    await userEvent.click(outside);
    expect(document.querySelector(".search-dropdown")).toBeNull();
    expect(box).toHaveValue("牛");
    await userEvent.click(box);
    expect(await screen.findByRole("button", { name: "Choose beef" })).toBeInTheDocument();
    outside.remove();
  });

  it("chooses a result by click after the box had the focus", async () => {
    const { box, onChoose } = setup([BEEF]);
    await userEvent.type(box, "牛");
    await userEvent.click(await screen.findByRole("button", { name: "Choose beef" }));
    expect(onChoose).toHaveBeenCalledWith(BEEF, "牛");
  });
});
