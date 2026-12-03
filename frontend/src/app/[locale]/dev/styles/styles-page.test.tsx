import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import en from "../../../../../messages/en.json";
import StylesPage from "./page";

const notFound = vi.hoisted(() =>
  vi.fn(() => {
    throw new Error("NEXT_NOT_FOUND");
  }),
);

vi.mock("next/navigation", () => ({ notFound }));
vi.mock("next-intl/server", () => ({ setRequestLocale: vi.fn() }));

const tokensFile = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "../../../styles/tokens.css",
);

function tokenNames(): string[] {
  const text = fs.readFileSync(tokensFile, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  return [...new Set([...text.matchAll(/(--[\w-]+)\s*:/g)].map((m) => m[1]))];
}

async function renderPage() {
  const page = (await StylesPage({ params: Promise.resolve({ locale: "en" }) })) as ReactElement;
  return render(
    <NextIntlClientProvider locale="en" messages={en}>
      {page}
    </NextIntlClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllEnvs();
  notFound.mockClear();
});

describe("style overview page", () => {
  it("is a 404 in production", async () => {
    vi.stubEnv("NODE_ENV", "production");
    await expect(StylesPage({ params: Promise.resolve({ locale: "en" }) })).rejects.toThrow("NEXT_NOT_FOUND");
    expect(notFound).toHaveBeenCalled();
  });

  it("shows a sample for every token in tokens.css", async () => {
    vi.stubEnv("NODE_ENV", "development");
    await renderPage();
    const names = tokenNames();
    expect(names).toContain("--fs-xs");
    expect(names).toContain("--danger");
    for (const name of names) {
      expect(screen.getAllByText(name, { selector: "code" }).length, name).toBeGreaterThan(0);
    }
  });

  it("lists only tokens that exist in tokens.css", async () => {
    vi.stubEnv("NODE_ENV", "development");
    const { container } = await renderPage();
    const defined = new Set(tokenNames());
    for (const code of container.querySelectorAll("code")) {
      const name = code.textContent ?? "";
      if (name.startsWith("--")) expect(defined.has(name), name).toBe(true);
    }
  });

  it("shows every button kind in both sizes, enabled and disabled", async () => {
    vi.stubEnv("NODE_ENV", "development");
    const { container } = await renderPage();
    for (const kind of ["", "btn-primary", "btn-text", "btn-danger", "btn-danger-text", "btn-remove"]) {
      const base = `button.btn${kind ? `.${kind}` : ":not(.btn-primary):not(.btn-text):not(.btn-danger):not(.btn-danger-text):not(.btn-remove)"}`;
      for (const size of [":not(.btn-small)", ".btn-small"]) {
        expect(container.querySelector(`${base}${size}:enabled`), `${base}${size}`).not.toBeNull();
        expect(container.querySelector(`${base}${size}:disabled`), `${base}${size} disabled`).not.toBeNull();
      }
    }
  });

  it("shows inputs, a card, the four notices on the page and in a card, and inline lines", async () => {
    vi.stubEnv("NODE_ENV", "development");
    const { container } = await renderPage();
    expect(container.querySelector("input.ui-input")).not.toBeNull();
    expect(container.querySelector("select.ui-input")).not.toBeNull();
    expect(container.querySelector("textarea.ui-input")).not.toBeNull();
    expect(container.querySelector(".ui-field")).not.toBeNull();
    for (const kind of ["info", "warning", "error", "success"]) {
      const boxes = [...container.querySelectorAll(`.notice-${kind}:not(.notice-inline)`)];
      expect(boxes.some((box) => !box.closest(".ui-card")), `${kind} on the page`).toBe(true);
      expect(boxes.some((box) => box.closest(".ui-card")), `${kind} in a card`).toBe(true);
    }
    expect(container.querySelector(".notice-inline.notice-error")).not.toBeNull();
    expect(container.querySelector(".notice-inline.notice-warning")).not.toBeNull();
    expect(screen.getByRole("heading", { level: 1, name: "Style overview" })).toBeInTheDocument();
  });
});
