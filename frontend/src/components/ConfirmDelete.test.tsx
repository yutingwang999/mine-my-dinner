import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ConfirmDelete } from "@/components/ConfirmDelete";
import { ApiError } from "@/lib/api";
import { renderWithProviders } from "@/test/helpers";

function setup(onDelete: () => Promise<unknown> = async () => {}) {
  renderWithProviders(
    <ConfirmDelete name="Tofu" notice="Two dishes use it." onDelete={onDelete} />,
  );
  return screen.getByRole("button", { name: "Delete" });
}

describe("ConfirmDelete", () => {
  it("asks in place, without a box: plain text, a solid danger confirm and a text cancel", async () => {
    await userEvent.click(setup());
    const group = screen.getByRole("group", { name: /Tofu.*Two dishes use it\./ });
    expect(group).not.toHaveClass("confirm-box");
    expect(group).toHaveClass("inline-confirm");
    expect(group.querySelector(".inline-confirm-text")).toHaveTextContent("Two dishes use it.");
    expect(screen.getByRole("button", { name: "Yes, delete" })).toHaveClass("btn-danger");
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveClass("btn-text");
    expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
  });

  it("moves the focus to the confirm button when it opens", async () => {
    await userEvent.click(setup());
    expect(screen.getByRole("button", { name: "Yes, delete" })).toHaveFocus();
  });

  it("cancels with the button or Escape and returns the focus to the trigger", async () => {
    await userEvent.click(setup());
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("button", { name: "Delete" })).toHaveFocus();

    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("group")).toBeNull();
    expect(screen.getByRole("button", { name: "Delete" })).toHaveFocus();
  });

  it("deletes on confirm, and shows a failure as an error line in place", async () => {
    const onDelete = vi.fn().mockRejectedValueOnce(new ApiError(500, "unknown")).mockResolvedValueOnce(undefined);
    await userEvent.click(setup(onDelete));
    await userEvent.click(screen.getByRole("button", { name: "Yes, delete" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("alert").closest(".notice")).toHaveClass("notice-error", "notice-inline");
    await userEvent.click(screen.getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(onDelete).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByRole("group")).toBeNull());
  });
});
