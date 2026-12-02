import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { StrictMode } from "react";
import { afterEach, expect, it, vi } from "vitest";

import en from "../../messages/en.json";
import { AllergenPicker } from "@/components/AllergenPicker";
import { api, type EntrySuggestion } from "@/lib/api";
import { callsTo, mockFetch } from "@/test/helpers";

afterEach(() => vi.unstubAllGlobals());

it("asks the model once when the same name is requested at the same time", async () => {
  const calls = mockFetch({ "POST /api/allergen-suggestions": () => ({ suggested: ["soy"] }) });
  // Development mode runs effects twice, which used to send two paid requests.
  render(
    <StrictMode>
      <NextIntlClientProvider locale="en" messages={en}>
        <AllergenPicker name="紫薯酱" onChange={() => {}} />
      </NextIntlClientProvider>
    </StrictMode>,
  );
  await waitFor(() => expect(screen.getByRole("checkbox", { name: "Soy" })).toBeChecked());
  expect(callsTo(calls, "POST", "/api/allergen-suggestions")).toHaveLength(1);
});

function renderConfirm(onChange = vi.fn()) {
  render(
    <NextIntlClientProvider locale="en" messages={en}>
      <AllergenPicker name="酱油" onChange={onChange} />
    </NextIntlClientProvider>,
  );
  return onChange;
}

it("is checkboxes only by default (confirm mode): no buttons, and a live status line", async () => {
  mockFetch({ "POST /api/allergen-suggestions": () => ({ suggested: null }) });
  const onChange = renderConfirm();
  await screen.findByText(/Suggestions are unavailable/);
  expect(screen.queryAllByRole("button")).toHaveLength(0);
  expect(screen.getByRole("status")).toHaveTextContent("Nothing ticked: allergens stay unknown.");

  await userEvent.click(screen.getByRole("checkbox", { name: "Soy" }));
  expect(onChange).toHaveBeenLastCalledWith(["soy"]);
  await userEvent.click(screen.getByRole("checkbox", { name: "Fish" }));
  expect(onChange).toHaveBeenLastCalledWith(["fish", "soy"]);
  expect(screen.getByRole("status")).toHaveTextContent("Confirmed: Fish, Soy");

  await userEvent.click(screen.getByRole("checkbox", { name: "Soy" }));
  await userEvent.click(screen.getByRole("checkbox", { name: "Fish" }));
  expect(onChange).toHaveBeenLastCalledWith(null);
  expect(screen.getByRole("status")).toHaveTextContent("Nothing ticked: allergens stay unknown.");
});

it("makes contains-none and the allergens exclusive", async () => {
  mockFetch({ "POST /api/allergen-suggestions": () => ({ suggested: [] }) });
  const onChange = renderConfirm();
  await screen.findByText(/The model suggested none/);
  const none = screen.getByRole("checkbox", { name: "Confirm: contains none" });
  await userEvent.click(screen.getByRole("checkbox", { name: "Soy" }));
  await userEvent.click(none);
  expect(onChange).toHaveBeenLastCalledWith([]);
  expect(none).toBeChecked();
  expect(screen.getByRole("checkbox", { name: "Soy" })).not.toBeChecked();
  expect(screen.getByRole("status")).toHaveTextContent("Confirmed: contains none");

  await userEvent.click(screen.getByRole("checkbox", { name: "Peanut" }));
  expect(onChange).toHaveBeenLastCalledWith(["peanut"]);
  expect(none).not.toBeChecked();

  await userEvent.click(screen.getByRole("checkbox", { name: "Peanut" }));
  await userEvent.click(none);
  await userEvent.click(none);
  expect(onChange).toHaveBeenLastCalledWith(null);
});

it("pre-ticks a suggestion as the confirmed list and asks the user to check it", async () => {
  mockFetch({ "POST /api/allergen-suggestions": () => ({ suggested: ["shellfish", "soy"] }) });
  const onChange = renderConfirm();
  await waitFor(() => expect(screen.getByRole("checkbox", { name: "Soy" })).toBeChecked());
  expect(screen.getByRole("checkbox", { name: "Shellfish" })).toBeChecked();
  expect(onChange).toHaveBeenLastCalledWith(["shellfish", "soy"]);
  expect(screen.getByRole("status")).toHaveTextContent(
    "Ticked from the model's suggestion: Shellfish, Soy. Please check before saving.",
  );
  // Any change hands the line back to the live status.
  await userEvent.click(screen.getByRole("checkbox", { name: "Shellfish" }));
  expect(onChange).toHaveBeenLastCalledWith(["soy"]);
  expect(screen.getByRole("status")).toHaveTextContent("Confirmed: Soy");
  expect(screen.queryByText(/Ticked from the model's suggestion/)).toBeNull();
});

it("never overwrites boxes the user touched before the suggestion arrived", async () => {
  let answer: (value: EntrySuggestion) => void = () => {};
  const spy = vi
    .spyOn(api, "suggestEntry")
    .mockReturnValue(new Promise<EntrySuggestion>((resolve) => (answer = resolve)));
  const onChange = renderConfirm();
  await userEvent.click(screen.getByRole("checkbox", { name: "Peanut" }));
  await act(async () => answer({ suggested: ["soy"], category: null, stock_mode: null }));
  expect(screen.getByRole("checkbox", { name: "Soy" })).not.toBeChecked();
  expect(screen.getByRole("checkbox", { name: "Peanut" })).toBeChecked();
  expect(onChange).toHaveBeenLastCalledWith(["peanut"]);
  expect(screen.getByRole("status")).toHaveTextContent("Confirmed: Peanut");
  spy.mockRestore();
});

function renderNamed(name: string, onChange: (value: unknown) => void) {
  return (
    <NextIntlClientProvider locale="en" messages={en}>
      <AllergenPicker name={name} onChange={onChange} />
    </NextIntlClientProvider>
  );
}

const BY_NAME: Record<string, { suggested: string[] | null }> = {
  老抽: { suggested: ["soy"] },
  白糖: { suggested: [] },
  米醋: { suggested: null },
  花生酱: { suggested: ["peanut"] },
};

it.each(["白糖", "米醋"])(
  "drops an untouched suggestion when the name changes to one with no suggestion (%s)",
  async (next) => {
    mockFetch({ "POST /api/allergen-suggestions": (body) => BY_NAME[(body as { name: string }).name] });
    const onChange = vi.fn();
    const { rerender } = render(renderNamed("老抽", onChange));
    await waitFor(() => expect(screen.getByRole("checkbox", { name: "Soy" })).toBeChecked());
    rerender(renderNamed(next, onChange));
    await screen.findByText(/The model suggested none|Suggestions are unavailable/);
    expect(screen.getByRole("checkbox", { name: "Soy" })).not.toBeChecked();
    expect(onChange).toHaveBeenLastCalledWith(null);
    expect(screen.queryByText(/Ticked from the model's suggestion/)).toBeNull();
    expect(screen.getByRole("status")).toHaveTextContent("Nothing ticked: allergens stay unknown.");
  },
);

it("replaces an untouched suggestion with the new name's suggestion", async () => {
  mockFetch({ "POST /api/allergen-suggestions": (body) => BY_NAME[(body as { name: string }).name] });
  const onChange = vi.fn();
  const { rerender } = render(renderNamed("老抽", onChange));
  await waitFor(() => expect(screen.getByRole("checkbox", { name: "Soy" })).toBeChecked());
  rerender(renderNamed("花生酱", onChange));
  await waitFor(() => expect(screen.getByRole("checkbox", { name: "Peanut" })).toBeChecked());
  expect(screen.getByRole("checkbox", { name: "Soy" })).not.toBeChecked();
  expect(onChange).toHaveBeenLastCalledWith(["peanut"]);
  expect(screen.getByRole("status")).toHaveTextContent("Ticked from the model's suggestion: Peanut.");
});

it("keeps a touched choice when the name changes", async () => {
  mockFetch({ "POST /api/allergen-suggestions": (body) => BY_NAME[(body as { name: string }).name] });
  const onChange = vi.fn();
  const { rerender } = render(renderNamed("老抽", onChange));
  await waitFor(() => expect(screen.getByRole("checkbox", { name: "Soy" })).toBeChecked());
  await userEvent.click(screen.getByRole("checkbox", { name: "Fish" }));
  rerender(renderNamed("白糖", onChange));
  await screen.findByText(/The model suggested none/);
  expect(screen.getByRole("checkbox", { name: "Fish" })).toBeChecked();
  expect(screen.getByRole("checkbox", { name: "Soy" })).toBeChecked();
  expect(onChange).toHaveBeenLastCalledWith(["fish", "soy"]);
});

it("leaves an empty suggestion unknown and never ticks contains-none", async () => {
  mockFetch({ "POST /api/allergen-suggestions": () => ({ suggested: [] }) });
  const onChange = renderConfirm();
  await screen.findByText(/The model suggested none/);
  expect(screen.getByRole("checkbox", { name: "Confirm: contains none" })).not.toBeChecked();
  expect(onChange).not.toHaveBeenCalled();
  expect(screen.getByRole("status")).toHaveTextContent("Nothing ticked: allergens stay unknown.");
});

it("saves at once in save mode, and disables both buttons while busy", async () => {
  mockFetch({ "POST /api/allergen-suggestions": () => ({ suggested: ["soy"] }) });
  const onSave = vi.fn();
  const { rerender } = render(
    <NextIntlClientProvider locale="en" messages={en}>
      <AllergenPicker name="豆瓣酱" mode="save" onSave={onSave} />
    </NextIntlClientProvider>,
  );
  await waitFor(() => expect(screen.getByRole("checkbox", { name: "Soy" })).toBeChecked());
  expect(screen.queryByRole("button", { name: "Confirm selected allergens" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Save the selected allergens" }));
  expect(onSave).toHaveBeenLastCalledWith(["soy"]);
  await userEvent.click(screen.getByRole("button", { name: "Save as containing none" }));
  expect(onSave).toHaveBeenLastCalledWith([]);
  rerender(
    <NextIntlClientProvider locale="en" messages={en}>
      <AllergenPicker name="豆瓣酱" mode="save" onSave={onSave} busy />
    </NextIntlClientProvider>,
  );
  expect(screen.getByRole("button", { name: "Save as containing none" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Save the selected allergens" })).toBeDisabled();
});
