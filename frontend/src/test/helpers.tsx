import { render } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactNode } from "react";
import { vi } from "vitest";

import en from "../../messages/en.json";
import type { IngredientLine, RecipeDraft, SavedRecipe } from "@/lib/api";
import { DraftsProvider, useDrafts } from "@/lib/drafts";

type Handler = (body: unknown, init: RequestInit, url: string) => unknown;
export type Call = { method: string; path: string; url: string; body: unknown };

/** JSON response helper for route handlers. */
export function reply(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/**
 * What the Next.js rewrite proxy answers when it cannot reach the backend: a bare 500
 * "Internal Server Error" with no Content-Type (a byte body, so Response adds none).
 */
export function proxyFailure(): Response {
  return new Response(new TextEncoder().encode("Internal Server Error"), { status: 500 });
}

/** What FastAPI (Starlette) answers for an unhandled exception: the same text, as text/plain. */
export function backendCrash(): Response {
  return new Response("Internal Server Error", {
    status: 500,
    headers: { "Content-Type": "text/plain; charset=utf-8" },
  });
}

/**
 * Replace fetch with handlers keyed by "METHOD /path". A handler returns a body for
 * a 200 response, or a Response. Every call is recorded.
 */
export function mockFetch(routes: Record<string, Handler>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, init: RequestInit = {}) => {
      const method = init.method ?? "GET";
      const path = input.split("?")[0];
      const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body;
      calls.push({ method, path, url: input, body });
      const handler = routes[`${method} ${path}`];
      if (!handler) {
        return reply(404, { code: "unknown" });
      }
      const result = await handler(body, init, input);
      return result instanceof Response ? result : reply(200, result);
    }),
  );
  return calls;
}

export function callsTo(calls: Call[], method: string, path: string): Call[] {
  return calls.filter((call) => call.method === method && call.path === path);
}

function QueueProbe() {
  const { drafts } = useDrafts();
  return <output data-testid="queue">{drafts.map((draft) => draft.title).join("|")}</output>;
}

export function renderWithProviders(ui: ReactNode, drafts: RecipeDraft[] = []) {
  return render(
    <NextIntlClientProvider locale="en" messages={en}>
      <DraftsProvider initialDrafts={drafts}>
        {ui}
        <QueueProbe />
      </DraftsProvider>
    </NextIntlClientProvider>,
  );
}

export function draft(fields: Partial<RecipeDraft> = {}): RecipeDraft {
  return {
    lang: "zh",
    title: "葱花蛋",
    dish_type: "vegetable dish",
    time_min: 10,
    time_source: "stated",
    servings: 2,
    tags: [],
    steps_summary: "鸡蛋炒熟后撒葱花。",
    ingredients: [
      {
        raw: "少量葱花",
        name: "葱花",
        amount: null,
        unit: null,
        amount_type: "vague",
        role: "secondary",
        optional: false,
        choice_group: null,
        ingredient_id: 1,
        // 葱花 is an alias of the entry 葱, so the names differ on purpose.
        linked_name_zh: "葱",
        linked_name_en: "scallion",
      },
      {
        raw: "秘制酱",
        name: "秘制酱",
        amount: null,
        unit: null,
        amount_type: "missing",
        role: "seasoning",
        optional: false,
        choice_group: null,
        ingredient_id: null,
      },
    ],
    cookware: [
      { name: "炒锅", cookware_id: 3 },
      { name: "神奇锅", cookware_id: null },
    ],
    supplies: [],
    source_type: "text",
    source_url: null,
    provenance: {
      input_text: "葱花蛋",
      model_output: { title: "葱花蛋" },
      model_name: "gemini",
      prompt_version: "extract_v1",
    },
    ...fields,
  };
}

function line(fields: Partial<IngredientLine>): IngredientLine {
  return {
    raw: "",
    name: "x",
    amount: null,
    unit: null,
    amount_type: "missing",
    role: "main",
    optional: false,
    choice_group: null,
    ingredient_id: null,
    ...fields,
  };
}

export function savedRecipe(fields: Partial<SavedRecipe> = {}): SavedRecipe {
  return {
    ...draft(),
    id: 1,
    title: "番茄炒蛋",
    source_url: "https://recipes.example/1",
    cookware: [{ name: "炒锅", cookware_id: 3 }],
    cookware_ids: [3],
    source_text: "原文：番茄两个",
    images: [],
    embedded: true,
    created_at: "2026-11-01T00:00:00Z",
    ingredients: [
      line({ name: "番茄", amount: 300, unit: "g", amount_type: "exact" }),
      line({ name: "盐", amount_type: "vague" }),
      line({ name: "秘制酱", amount_type: "missing" }),
      line({ name: "碗", amount: 1, unit: null, amount_type: "spoon" }),
      line({ name: "葱", amount_type: "vague", optional: true }),
      line({ name: "白糖", amount: 5, unit: "g", amount_type: "exact", choice_group: 1 }),
      line({ name: "蜂蜜", amount: 5, unit: "g", amount_type: "exact", choice_group: 1 }),
    ],
    ...fields,
  };
}
