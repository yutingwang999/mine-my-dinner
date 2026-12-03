import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RecipeToggles } from "@/components/RecipeToggles";
import { mockFetch, renderWithProviders, reply, savedRecipe } from "@/test/helpers";

afterEach(() => vi.unstubAllGlobals());

describe("RecipeToggles", () => {
  it("shows a failed panel load as an inline error and retries it", async () => {
    let attempts = 0;
    mockFetch({
      "GET /api/recipes/1": () => (++attempts === 1 ? reply(500, { code: "boom" }) : savedRecipe()),
    });
    renderWithProviders(<RecipeToggles recipeId={1} title="Tomato eggs" />);

    await userEvent.click(screen.getByRole("button", { name: /How to cook/ }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveClass("notice", "notice-error", "notice-inline");

    await userEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Ingredients")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(attempts).toBe(2);
  });
});
