import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const tauri = vi.hoisted(() => ({
  isTauri: vi.fn(() => true),
  invoke: vi.fn(),
}));
vi.mock("@tauri-apps/api/core", () => tauri);

import {
  getConnection,
  invalidateConnection,
  parseDevConnection,
} from "./connection";
import { EngineUnavailable } from "./errors";

const TOKEN = "tok-SECRET-abcdef";

beforeEach(() => {
  invalidateConnection();
  tauri.isTauri.mockReturnValue(true);
  tauri.invoke.mockReset();
});

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("getConnection in Tauri", () => {
  it("builds the URLs from engine_connection", async () => {
    tauri.invoke.mockResolvedValue({ port: 5123, token: TOKEN });
    await expect(getConnection()).resolves.toEqual({
      baseUrl: "http://127.0.0.1:5123",
      wsUrl: "ws://127.0.0.1:5123/events",
      token: TOKEN,
    });
    expect(tauri.invoke).toHaveBeenCalledWith("engine_connection");
  });

  it("caches until invalidated, then re-resolves (new port and token after a restart)", async () => {
    tauri.invoke.mockResolvedValueOnce({ port: 1, token: "a" });
    tauri.invoke.mockResolvedValueOnce({ port: 2, token: "b" });
    expect((await getConnection()).baseUrl).toBe("http://127.0.0.1:1");
    expect((await getConnection()).baseUrl).toBe("http://127.0.0.1:1");
    invalidateConnection();
    const next = await getConnection();
    expect(next.baseUrl).toBe("http://127.0.0.1:2");
    expect(next.token).toBe("b");
    expect(tauri.invoke).toHaveBeenCalledTimes(2);
  });

  it("no engine yet: EngineUnavailable, and the failure is not cached", async () => {
    tauri.invoke.mockResolvedValueOnce(null);
    tauri.invoke.mockResolvedValueOnce({ port: 3, token: TOKEN });
    await expect(getConnection()).rejects.toBeInstanceOf(EngineUnavailable);
    expect((await getConnection()).baseUrl).toBe("http://127.0.0.1:3");
  });
});

describe("dev-web harness connection", () => {
  it("reads VITE_QUANTORA_DEV_CONNECTION outside Tauri", async () => {
    tauri.isTauri.mockReturnValue(false);
    vi.stubEnv(
      "VITE_QUANTORA_DEV_CONNECTION",
      JSON.stringify({
        baseUrl: "http://127.0.0.1:9000/",
        wsUrl: "ws://127.0.0.1:9000/events",
        token: TOKEN,
      }),
    );
    await expect(getConnection()).resolves.toEqual({
      baseUrl: "http://127.0.0.1:9000",
      wsUrl: "ws://127.0.0.1:9000/events",
      token: TOKEN,
    });
    expect(tauri.invoke).not.toHaveBeenCalled();
  });

  it.each([
    ["missing", undefined],
    ["not JSON", `{token: ${TOKEN}`],
    [
      "no token",
      JSON.stringify({
        baseUrl: "http://127.0.0.1:1",
        wsUrl: "ws://127.0.0.1:1/events",
      }),
    ],
    [
      "remote host",
      JSON.stringify({
        baseUrl: "http://example.com:1",
        wsUrl: "ws://127.0.0.1:1/events",
        token: TOKEN,
      }),
    ],
    [
      "localhost host",
      JSON.stringify({
        baseUrl: "http://localhost:1",
        wsUrl: "ws://localhost:1/events",
        token: TOKEN,
      }),
    ],
    [
      "IPv6 loopback host",
      JSON.stringify({
        baseUrl: "http://[::1]:1",
        wsUrl: "ws://[::1]:1/events",
        token: TOKEN,
      }),
    ],
    [
      "wrong scheme",
      JSON.stringify({
        baseUrl: "ws://127.0.0.1:1",
        wsUrl: "http://127.0.0.1:1/events",
        token: TOKEN,
      }),
    ],
  ])("rejects a %s value without echoing it", (_name, raw) => {
    let caught: unknown;
    try {
      parseDevConnection(raw);
    } catch (e) {
      caught = e;
    }
    expect(caught).toBeInstanceOf(EngineUnavailable);
    expect((caught as Error).message).not.toContain(TOKEN);
    expect((caught as Error).message).not.toContain("example.com");
  });
});
