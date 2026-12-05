import { afterEach, describe, expect, it, vi } from "vitest";

import { createApi } from "./client";
import type { EngineConnection } from "./connection";
import { EngineApiError, EngineUnavailable } from "./errors";

const TOKEN = "tok-SECRET-1234567890abcdef";
const CONN: EngineConnection = {
  baseUrl: "http://127.0.0.1:43210",
  wsUrl: "ws://127.0.0.1:43210/events",
  token: TOKEN,
};

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function setup(respond: (url: string, init: RequestInit) => Promise<Response>) {
  const fetchMock = vi.fn(respond);
  const api = createApi({
    getConnection: () => Promise.resolve(CONN),
    fetch: fetchMock,
  });
  return { api, fetchMock };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("api", () => {
  it("sends the bearer token in a header, never in the URL", async () => {
    const { api, fetchMock } = setup(() =>
      Promise.resolve(jsonResponse(200, { items: [], total: 0 })),
    );
    const page = await api("get", "/tasks", {
      query: { state: ["running", "queued"], limit: 5 },
    });
    expect(page).toEqual({ items: [], total: 0 });
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe(
      "http://127.0.0.1:43210/tasks?state=running&state=queued&limit=5",
    );
    expect(url).not.toContain(TOKEN);
    expect(new Headers(init?.headers).get("authorization")).toBe(
      `Bearer ${TOKEN}`,
    );
  });

  it("fills path parameters and sends a JSON body", async () => {
    const { api, fetchMock } = setup(() =>
      Promise.resolve(jsonResponse(200, { ok: true })),
    );
    await api("put", "/settings/network-mode", { body: { mode: "offline" } });
    await api("post", "/tasks/{task_id}/cancel", {
      path: { task_id: "a b/c" },
    });
    const [url1, init1] = fetchMock.mock.calls[0] ?? [];
    expect(url1).toBe("http://127.0.0.1:43210/settings/network-mode");
    expect(init1?.method).toBe("PUT");
    expect(init1?.body).toBe(JSON.stringify({ mode: "offline" }));
    expect(new Headers(init1?.headers).get("content-type")).toBe(
      "application/json",
    );
    expect(fetchMock.mock.calls[1]?.[0]).toBe(
      "http://127.0.0.1:43210/tasks/a%20b%2Fc/cancel",
    );
  });

  it("returns the Arrow stream of /bars as bytes", async () => {
    const bytes = new Uint8Array([1, 2, 3]);
    const { api, fetchMock } = setup(() =>
      Promise.resolve(
        new Response(bytes, {
          status: 200,
          headers: { "content-type": "application/vnd.apache.arrow.stream" },
        }),
      ),
    );
    const out = await api("get", "/bars", {
      query: { instrument_id: 7, tf: "1D", source: null },
    });
    expect(out).toBeInstanceOf(ArrayBuffer);
    expect(new Uint8Array(out)).toEqual(bytes);
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      "http://127.0.0.1:43210/bars?instrument_id=7&tf=1D",
    );
  });

  it("error body maps to EngineApiError with hint", async () => {
    const { api } = setup(() =>
      Promise.resolve(
        jsonResponse(409, {
          code: "network.offline",
          message: "Quantora is offline.",
          hint: "Switch the network mode to Sync to download data.",
        }),
      ),
    );
    const err = await api("post", "/sync", {
      body: { instrument_ids: [1], timeframes: ["1D"] },
    }).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(EngineApiError);
    const apiErr = err as EngineApiError;
    expect(apiErr.status).toBe(409);
    expect(apiErr.code).toBe("network.offline");
    expect(apiErr.message).toBe("Quantora is offline.");
    expect(apiErr.hint).toBe(
      "Switch the network mode to Sync to download data.",
    );
  });

  it("a non-2xx response without the error shape still throws a plain EngineApiError", async () => {
    const { api } = setup(() =>
      Promise.resolve(new Response("<html>bad</html>", { status: 502 })),
    );
    const err = (await api("get", "/health").catch(
      (e: unknown) => e,
    )) as EngineApiError;
    expect(err).toBeInstanceOf(EngineApiError);
    expect(err.status).toBe(502);
    expect(err.code).toBe("http.502");
    expect(err.hint).toBeNull();
  });

  it("a network failure throws EngineUnavailable", async () => {
    const { api } = setup(() => Promise.reject(new TypeError("Load failed")));
    await expect(api("get", "/health")).rejects.toBeInstanceOf(
      EngineUnavailable,
    );
  });

  it("the engine dying mid-reply throws EngineUnavailable", async () => {
    const broken = () =>
      new ReadableStream<Uint8Array>({
        start(controller) {
          controller.error(new TypeError("network connection was lost"));
        },
      });
    const replies = [
      new Response(broken(), {
        status: 200,
        headers: { "content-type": "application/vnd.apache.arrow.stream" },
      }),
      new Response(broken(), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
      new Response(broken(), {
        status: 500,
        headers: { "content-type": "application/json" },
      }),
    ];
    for (const reply of replies) {
      const { api } = setup(() => Promise.resolve(reply));
      await expect(
        api("get", "/bars", { query: { instrument_id: 1, tf: "1D" } }),
      ).rejects.toBeInstanceOf(EngineUnavailable);
    }
  });

  it("an abort is passed through untouched", async () => {
    const abort = new DOMException("The operation was aborted.", "AbortError");
    const { api } = setup(() => Promise.reject(abort));
    await expect(api("get", "/health")).rejects.toBe(abort);
  });

  it("no token in thrown errors or console", async () => {
    const spies = (["log", "info", "warn", "error", "debug"] as const).map(
      (m) => vi.spyOn(console, m).mockImplementation(() => undefined),
    );
    const failures: ((url: string, init: RequestInit) => Promise<Response>)[] =
      [
        () =>
          Promise.resolve(
            jsonResponse(401, {
              code: "auth.unauthorized",
              message: "No.",
              hint: null,
            }),
          ),
        () => Promise.resolve(new Response(`echo ${TOKEN}`, { status: 500 })),
        () => Promise.resolve(jsonResponse(200, "not json")),
        () => Promise.reject(new TypeError(`connect failed Bearer ${TOKEN}`)),
      ];
    for (const respond of failures) {
      const { api } = setup(respond);
      const err = await api("get", "/settings").then(
        () => null,
        (e: unknown) => e,
      );
      if (err === null) continue;
      expect(err).toBeInstanceOf(Error);
      const e = err as Error & { cause?: unknown };
      expect(e.message).not.toContain(TOKEN);
      expect(String(e.stack)).not.toContain(TOKEN);
      expect(JSON.stringify(e)).not.toContain(TOKEN);
      expect(e.cause).toBeUndefined();
    }
    for (const spy of spies) expect(spy).not.toHaveBeenCalled();
  });
});
