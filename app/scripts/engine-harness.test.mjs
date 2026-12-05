// The harness's exit path, against a fake engine (a local HTTP server and a stop spy).

import { createServer } from "node:http";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stopSafely } from "./engine-harness.mjs";

const servers = [];

async function fakeEngine(handler) {
  const requests = [];
  const server = createServer((req, res) => {
    let body = "";
    req.on("data", (chunk) => (body += chunk));
    req.on("end", () => {
      requests.push({
        method: req.method,
        url: req.url,
        auth: req.headers.authorization,
        body,
      });
      handler(req, res);
    });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  servers.push(server);
  const events = [];
  const engine = {
    baseUrl: `http://127.0.0.1:${String(server.address().port)}`,
    token: "t".repeat(64),
    stop: vi.fn(async () => {
      events.push("stop");
    }),
  };
  return { engine, requests, events };
}

afterEach(async () => {
  vi.restoreAllMocks();
  for (const server of servers.splice(0)) {
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  }
});

describe("stopSafely", () => {
  it("switches the engine to offline, then stops it", async () => {
    const { engine, requests, events } = await fakeEngine((_req, res) => {
      events.push("offline");
      res.setHeader("Content-Type", "application/json");
      res.end('{"network_mode":"offline"}');
    });
    await expect(stopSafely(engine)).resolves.toBe(true);
    expect(requests).toEqual([
      {
        method: "PUT",
        url: "/settings/network-mode",
        auth: `Bearer ${engine.token}`,
        body: '{"mode":"offline"}',
      },
    ]);
    expect(events).toEqual(["offline", "stop"]);
  });

  it("still stops the engine when it refuses", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { engine } = await fakeEngine((_req, res) => {
      res.statusCode = 500;
      res.end('{"code":"engine.internal","message":"boom"}');
    });
    await expect(stopSafely(engine)).resolves.toBe(false);
    expect(engine.stop).toHaveBeenCalledOnce();
  });

  it("still stops the engine when it does not answer in time", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { engine } = await fakeEngine(() => {
      // never answers
    });
    await expect(stopSafely(engine, 100)).resolves.toBe(false);
    expect(engine.stop).toHaveBeenCalledOnce();
  });
});
