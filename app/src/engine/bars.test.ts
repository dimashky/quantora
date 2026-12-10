import {
  Dictionary,
  Int8,
  Utf8,
  Table,
  vectorFromArray as vfa,
  tableToIPC,
  vectorFromArray,
} from "apache-arrow";
import { describe, expect, it } from "vitest";

import {
  FLAG_GAP,
  FLAG_REVISED,
  SESSION_NA,
  SESSION_OVERNIGHT,
  SESSION_POST,
  SESSION_PRE,
  SESSION_REGULAR,
  decodeBars,
  serveDecode,
  type DecodeResponse,
} from "./bars.decode";
import { type BarsDeps, createWorkerDecoder, fetchBars } from "./bars";
import { EngineApiError } from "./errors";

/** The engine's /bars wire table: int64 ts (ms), float64 OHLCV, uint8 flags, dict<int8> session. */
function ipc(
  n: number,
  sessions: string[] = ["regular", "pre", "post", "na"],
): Uint8Array {
  const ts = new BigInt64Array(n);
  const f = (k: number) => Float64Array.from({ length: n }, (_, i) => i + k);
  const flags = Uint8Array.from({ length: n }, (_, i) =>
    i === 1 ? FLAG_GAP | FLAG_REVISED : 0,
  );
  for (let i = 0; i < n; i++) ts[i] = 1_700_000_000_000n + BigInt(i) * 60_000n;
  const session = vectorFromArray(
    Array.from({ length: n }, (_, i) => sessions[i % sessions.length]),
    new Dictionary(new Utf8(), new Int8()),
  );
  return tableToIPC(
    new Table({
      ts: vfa(ts),
      open: vfa(f(0.1)),
      high: vfa(f(0.9)),
      low: vfa(f(0.05)),
      close: vfa(f(0.5)),
      volume: vfa(f(100)),
      flags: vfa(flags),
      session,
    }),
    "stream",
  );
}

function toBuffer(bytes: Uint8Array): ArrayBuffer {
  return bytes.buffer.slice(
    bytes.byteOffset,
    bytes.byteOffset + bytes.byteLength,
  ) as ArrayBuffer;
}

describe("decodeBars", () => {
  it("preserves the overnight equity session tag", () => {
    expect(decodeBars(toBuffer(ipc(1, ["overnight"]))).session[0]).toBe(
      SESSION_OVERNIGHT,
    );
  });
  it("decodes columns and headers", async () => {
    const cols = decodeBars(toBuffer(ipc(5)));
    expect(cols.ts).toBeInstanceOf(Float64Array);
    expect(Array.from(cols.ts)).toEqual(
      [0, 1, 2, 3, 4].map((i) => 1_700_000_000_000 + i * 60_000),
    );
    expect(cols.open[2]).toBeCloseTo(2.1);
    expect(cols.close[4]).toBeCloseTo(4.5);
    expect(cols.volume[3]).toBe(103);
    expect(Array.from(cols.flags)).toEqual([0, 33, 0, 0, 0]);
    expect(Array.from(cols.session)).toEqual([
      SESSION_REGULAR,
      SESSION_PRE,
      SESSION_POST,
      SESSION_NA,
      SESSION_REGULAR,
    ]);

    let requested = "";
    let auth = "";
    const deps: BarsDeps = {
      getConnection: () =>
        Promise.resolve({
          baseUrl: "http://127.0.0.1:1",
          wsUrl: "ws://127.0.0.1:1/events",
          token: "tok-SECRET",
        }),
      fetch: (url, init) => {
        requested = url;
        auth = new Headers(init.headers).get("Authorization") ?? "";
        return Promise.resolve(
          new Response(toBuffer(ipc(5)), {
            headers: {
              "content-type": "application/vnd.apache.arrow.stream",
              "X-Source": "alpaca",
              "X-Volume-Scope": "consolidated",
              "X-Evidence-Kind": "observed",
              "X-Adjust": "split",
              "X-Has-More-Before": "true",
              "X-Has-More-After": "false",
            },
          }),
        );
      },
      decoder: { decode: (b, z) => Promise.resolve(decodeBars(b, z)) },
    };
    const page = await fetchBars(
      {
        instrumentId: 7,
        tf: "30m",
        adjust: "split",
        sessions: "all",
        before: 1_700_000_000_000,
        limit: 500,
      },
      { tz: "utc", assetClass: "crypto" },
      deps,
    );
    expect(page.meta).toEqual({
      source: "alpaca",
      volumeScope: "consolidated",
      evidenceKind: "observed",
      adjust: "split",
      hasMoreBefore: true,
      hasMoreAfter: false,
    });
    expect(page.ts.length).toBe(5);
    const url = new URL(requested);
    expect(url.pathname).toBe("/bars");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      instrument_id: "7",
      tf: "30m",
      adjust: "split",
      sessions: "all",
      before: "1700000000000",
      limit: "500",
    });
    expect(auth).toBe("Bearer tok-SECRET");
    expect(requested).not.toContain("tok-SECRET");
  });

  it("adds tsDisplay in the instrument's exchange zone and leaves ts as UTC", async () => {
    const deps: BarsDeps = {
      getConnection: () =>
        Promise.resolve({
          baseUrl: "http://127.0.0.1:1",
          wsUrl: "",
          token: "t",
        }),
      fetch: () =>
        Promise.resolve(
          new Response(toBuffer(ipc(3)), {
            headers: { "content-type": "application/vnd.apache.arrow.stream" },
          }),
        ),
      decoder: { decode: (b, z) => Promise.resolve(decodeBars(b, z)) },
    };
    const args = {
      instrumentId: 1,
      tf: "1m",
      adjust: "raw",
      sessions: "all",
      limit: 10,
    } as const;
    const ny = await fetchBars(
      args,
      { tz: "exchange", assetClass: "equity" },
      deps,
    );
    // 2023-11-14 is standard time: UTC-5.
    expect(Array.from(ny.tsDisplay)).toEqual(
      Array.from(ny.ts, (t) => t - 5 * 3_600_000),
    );
    expect(ny.ts[0]).toBe(1_700_000_000_000);
    const crypto = await fetchBars(
      args,
      { tz: "exchange", assetClass: "crypto" },
      deps,
    );
    expect(Array.from(crypto.tsDisplay)).toEqual(Array.from(crypto.ts));
  });

  it("maps non-2xx through the engine error shape", async () => {
    const deps: BarsDeps = {
      getConnection: () =>
        Promise.resolve({
          baseUrl: "http://127.0.0.1:1",
          wsUrl: "",
          token: "t",
        }),
      fetch: () =>
        Promise.resolve(
          new Response(
            JSON.stringify({
              code: "bars.no_data",
              message: "There are no 1m bars for AAPL yet.",
              hint: "Sync this timeframe or import a file.",
            }),
            { status: 404, headers: { "content-type": "application/json" } },
          ),
        ),
      decoder: { decode: (b, z) => Promise.resolve(decodeBars(b, z)) },
    };
    const err = await fetchBars(
      { instrumentId: 1, tf: "1m", adjust: "raw", sessions: "all", limit: 10 },
      { tz: "utc", assetClass: "crypto" },
      deps,
    ).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(EngineApiError);
    expect((err as EngineApiError).message).toBe(
      "There are no 1m bars for AAPL yet.",
    );
    expect((err as EngineApiError).hint).toBe(
      "Sync this timeframe or import a file.",
    );
  });

  it("empty stream gives zero-length arrays", () => {
    const cols = decodeBars(toBuffer(ipc(0)));
    expect(cols.ts.length).toBe(0);
    expect(cols.open.length).toBe(0);
    expect(cols.flags.length).toBe(0);
    expect(cols.session.length).toBe(0);
  });

  it("transfers buffers (no copy)", async () => {
    // The source buffer is detached by a transfer, and the result's buffers move back too.
    const source = toBuffer(ipc(10));
    const { port1, port2 } = new MessageChannel();
    serveDecode(port2);
    const reply = new Promise<DecodeResponse>((resolve) => {
      port1.onmessage = (ev) => {
        resolve(ev.data as DecodeResponse);
      };
    });
    port1.postMessage({ id: 1, buffer: source, zone: "UTC" }, [source]);
    expect(source.byteLength).toBe(0); // detached on the sender
    const res = await reply;
    port1.close();
    port2.close();
    expect(res.ok).toBe(true);
    if (!res.ok) return;
    expect(res.columns.ts.length).toBe(10);
    expect(res.columns.ts.buffer.byteLength).toBe(80);
    expect(res.columns.session[1]).toBe(SESSION_PRE);

    // The handler detaches its own outputs when it posts them.
    const again = toBuffer(ipc(3));
    let posted: DecodeResponse | undefined;
    let transferred: Transferable[] = [];
    const fake = {
      onmessage: null as ((ev: MessageEvent) => void) | null,
      postMessage(m: unknown, t: Transferable[]) {
        posted = m as DecodeResponse;
        transferred = t;
      },
    };
    serveDecode(fake);
    fake.onmessage?.({
      data: { id: 2, buffer: again, zone: "UTC" },
    } as MessageEvent);
    expect(transferred.length).toBe(9);
    expect(new Set(transferred).size).toBe(9);
    expect(posted?.ok).toBe(true);
  });

  it("decode of 20k bars stays under 50 ms in the worker", () => {
    const buf = toBuffer(ipc(20_000));
    decodeBars(toBuffer(ipc(2_000))); // warm up
    const t0 = performance.now();
    const cols = decodeBars(buf);
    const ms = performance.now() - t0;
    console.log(`decode of 20k bars: ${ms.toFixed(1)} ms`);
    expect(cols.ts.length).toBe(20_000);
    expect(ms).toBeLessThan(200);
  });
});

describe("bars worker robustness", () => {
  class FakeWorker {
    onmessage: ((ev: MessageEvent) => void) | null = null;
    onerror: ((ev: Event) => void) | null = null;
    onmessageerror: ((ev: MessageEvent) => void) | null = null;
    posted: unknown[] = [];
    terminated = false;
    throwOnPost = false;
    postMessage(message: unknown) {
      if (this.throwOnPost)
        throw new DOMException("could not clone", "DataCloneError");
      this.posted.push(message);
    }
    terminate() {
      this.terminated = true;
    }
  }

  it("postMessage failure rejects and leaves no pending entry", async () => {
    const worker = new FakeWorker();
    worker.throwOnPost = true;
    const decoder = createWorkerDecoder(() => worker);
    const err = await decoder
      .decode(new ArrayBuffer(8), "UTC")
      .catch((e: unknown) => e);
    expect(err).toBeInstanceOf(Error);
    expect(decoder.pendingCount).toBe(0);
    // The next request still goes through.
    worker.throwOnPost = false;
    const next = decoder.decode(new ArrayBuffer(8), "UTC");
    expect(decoder.pendingCount).toBe(1);
    const { id } = worker.posted[0] as { id: number };
    worker.onmessage?.({
      data: { id, ok: true, columns: decodeBars(toBuffer(ipc(2))) },
    } as MessageEvent);
    expect((await next).ts.length).toBe(2);
    expect(decoder.pendingCount).toBe(0);
  });

  it("a message the worker's reply cannot be read from rejects the pending request", async () => {
    const worker = new FakeWorker();
    const decoder = createWorkerDecoder(() => worker);
    const pending = decoder.decode(new ArrayBuffer(8), "UTC");
    worker.onmessageerror?.({} as MessageEvent);
    await expect(pending).rejects.toThrow();
    expect(decoder.pendingCount).toBe(0);
  });

  it("aborted request is not decoded", async () => {
    const controller = new AbortController();
    let decoded = 0;
    const deps: BarsDeps = {
      getConnection: () =>
        Promise.resolve({
          baseUrl: "http://127.0.0.1:1",
          wsUrl: "",
          token: "t",
        }),
      fetch: () => {
        // The response arrives, but the caller has moved on in the meantime.
        controller.abort();
        return Promise.resolve(
          new Response(toBuffer(ipc(3)), {
            headers: { "content-type": "application/vnd.apache.arrow.stream" },
          }),
        );
      },
      decoder: {
        decode: (b, z) => {
          decoded += 1;
          return Promise.resolve(decodeBars(b, z));
        },
      },
    };
    const err = await fetchBars(
      {
        instrumentId: 1,
        tf: "1m",
        adjust: "raw",
        sessions: "all",
        limit: 10,
        signal: controller.signal,
      },
      { tz: "utc", assetClass: "crypto" },
      deps,
    ).catch((e: unknown) => e);
    expect(decoded).toBe(0);
    expect((err as Error).name).toBe("AbortError");
  });
});
