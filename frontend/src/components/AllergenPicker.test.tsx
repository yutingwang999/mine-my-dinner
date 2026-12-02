import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { StrictMode } from "react";
import { afterEach, expect, it, vi } from "vitest";

import en from "../../messages/en.json";
import { AllergenPicker } from "@/components/AllergenPicker";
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
  expect(await screen.findByRole("checkbox", { name: "Soy" })).toBeChecked();
  expect(callsTo(calls, "POST", "/api/allergen-suggestions")).toHaveLength(1);
});

it("keeps its confirm buttons and status line by default (the review page)", async () => {
  mockFetch({ "POST /api/allergen-suggestions": () => ({ suggested: ["soy"] }) });
  const onChange = vi.fn();
  render(
    <NextIntlClientProvider locale="en" messages={en}>
      <AllergenPicker name="酱油" onChange={onChange} />
    </NextIntlClientProvider>,
  );
  expect(await screen.findByRole("checkbox", { name: "Soy" })).toBeChecked();
  expect(screen.queryByRole("button", { name: "Save the selected allergens" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Save as containing none" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Confirm selected allergens" }));
  expect(onChange).toHaveBeenLastCalledWith(["soy"]);
  expect(screen.getByRole("status")).toHaveTextContent("Confirmed: Soy");
  await userEvent.click(screen.getByRole("button", { name: "Confirm it contains none" }));
  expect(onChange).toHaveBeenLastCalledWith([]);
});

it("saves at once in save mode, and disables both buttons while busy", async () => {
  mockFetch({ "POST /api/allergen-suggestions": () => ({ suggested: ["soy"] }) });
  const onSave = vi.fn();
  const { rerender } = render(
    <NextIntlClientProvider locale="en" messages={en}>
      <AllergenPicker name="豆瓣酱" mode="save" onSave={onSave} />
    </NextIntlClientProvider>,
  );
  expect(await screen.findByRole("checkbox", { name: "Soy" })).toBeChecked();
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
