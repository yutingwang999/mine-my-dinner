import { afterEach, describe, expect, it, vi } from "vitest";

import { api, ApiError } from "@/lib/api";
import { get, post } from "@/lib/chat";
import { backendCrash, proxyFailure, reply } from "@/test/helpers";

function answer(response: () => Response) {
  vi.stubGlobal("fetch", vi.fn(async () => response()));
}

async function caught(request: () => Promise<unknown>): Promise<ApiError> {
  try {
    await request();
  } catch (error) {
    expect(error).toBeInstanceOf(ApiError);
    return error as ApiError;
  }
  throw new Error("the request did not fail");
}

afterEach(() => vi.unstubAllGlobals());

// Both helpers that call the backend (`lib/api.ts` and `lib/chat.ts`) turn a response into
// an error the same way.
describe.each([
  ["api helpers", () => api.listDiners()],
  ["chat get", () => get("/api/chat/threads/t1")],
  ["chat post", () => post("/api/chat/threads/t1/messages", { text: "hi" })],
])("request failures (%s)", (_, request) => {
  it("a fetch that throws is a network failure", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new TypeError("Failed to fetch");
      }),
    );
    expect((await caught(request)).code).toBe("network");
  });

  it("the proxy's own failure (500, no content type, its fixed text) is a network failure", async () => {
    answer(proxyFailure);
    expect((await caught(request)).code).toBe("network");
  });

  it("a 502, 503 or 504 without an API code is a network failure", async () => {
    for (const status of [502, 503, 504]) {
      answer(() => new Response("<html>Bad Gateway</html>", { status, headers: { "Content-Type": "text/html" } }));
      expect((await caught(request)).code).toBe("network");
    }
  });

  it("a backend 500 keeps the generic error", async () => {
    answer(backendCrash);
    const error = await caught(request);
    expect(error.code).toBe("unknown");
    expect(error.status).toBe(500);
  });

  it("a 500 with other text and no content type keeps the generic error", async () => {
    answer(() => new Response(new TextEncoder().encode("boom"), { status: 500 }));
    expect((await caught(request)).code).toBe("unknown");
  });

  it("an API error keeps its code, also on a 503", async () => {
    answer(() => reply(503, { code: "models_unavailable", suggest_paste: false }));
    const error = await caught(request);
    expect(error.code).toBe("models_unavailable");
    expect(error.status).toBe(503);
  });
});
