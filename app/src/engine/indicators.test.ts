import { QueryClient } from "@tanstack/react-query";
import {
  Schema,
  Table,
  tableToIPC,
  vectorFromArray as vfa,
} from "apache-arrow";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useSystem } from "../state/system";
import { useEngineStatus } from "../state/engineStatus";
import { serveDecode } from "./bars.decode";
import { type BarsDeps } from "./bars";
import { EngineUnavailable } from "./errors";
import { EventStream, onAnalysisUpdated } from "./events";
import {
  columnPrefix,
  columnPrefixFor,
  fetchIndicators,
  type IndicatorDef,
} from "./indicators";
import { decodeIndicators, EVIDENCE_KEY } from "./indicators.decode";
import { queryKeys } from "./queries";
import { ManualFrames, MockWebSocket } from "./testing";

const EVIDENCE = {
  kind: "calculated",
  engine_version: "1",
  schema_version: 2,
  instrument_id: 7,
  timeframe: "1m",
  source: "binance",
  adjust: "split",
  sessions: "all",
  volume_scope: "single_venue",
  derived_from: null,
  range_start: 1_700_000_000_000,
  range_end: 1_700_000_120_000,
  series_start: 1_699_999_000_000,
  first_valid: { "sma_2.value": 1_700_000_060_000 },
  indicators: [
    {
      id: "sma",
      key: "sma(n=2)",
      params: { n: 2 },
      family: "trend",
      inputs: ["close"],
    },
  ],
  input_fingerprint: "abc",
  flagged_counts: { gap: 1 },
  null_counts: { "sma_2.value": { warmup: 1 } },
  notes: ["volume is from a single venue"],
  provisional: { active: true, message: "Older history is still syncing." },
};

/** The engine's /analysis/series wire table with evidence in the schema metadata. */
function ipc(): Uint8Array {
  const ts = BigInt64Array.from(
    [0n, 60_000n, 120_000n],
    (v) => v + 1_700_000_000_000n,
  );
  const value = vfa([null, 1.5, 2.5] as (number | null)[]);
  const restart = vfa(Uint8Array.from([0, 1, 0]));
  const flags = vfa(Uint8Array.from([0, 1, 0]));
  const table = new Table({
    ts: vfa(ts),
    "sma_2.value": value,
    "obv.restart": restart,
    flags,
  });
  const withMeta = new Table(
    new Schema(
      table.schema.fields,
      new Map([[EVIDENCE_KEY, JSON.stringify(EVIDENCE)]]),
    ),
    table.batches,
  );
  return tableToIPC(withMeta, "stream");
}

function toBuffer(bytes: Uint8Array): ArrayBuffer {
  return bytes.buffer.slice(
    bytes.byteOffset,
    bytes.byteOffset + bytes.byteLength,
  ) as ArrayBuffer;
}

function depsFor(response: () => Response): BarsDeps {
  return {
    getConnection: () =>
      Promise.resolve({
        baseUrl: "http://127.0.0.1:1",
        wsUrl: "",
        token: "t",
      }),
    fetch: () => Promise.resolve(response()),
    decoder: {
      decode: () => Promise.reject(new Error("not bars")),
      decodeIndicators: (b, z) => Promise.resolve(decodeIndicators(b, z)),
    },
  };
}

const ARGS = {
  instrumentId: 7,
  tf: "1m",
  source: null,
  sessions: "all",
  start: 1_700_000_000_000,
  end: 1_700_000_120_000,
  specs: [{ id: "sma", params: { n: 2 } }],
} as const;
const arrow = () =>
  new Response(toBuffer(ipc()), {
    headers: { "content-type": "application/vnd.apache.arrow.stream" },
  });

describe("columnPrefix", () => {
  it("columnPrefix_matches_engine", () => {
    expect(columnPrefix("sma", { n: 50 }, ["n"])).toBe("sma_50");
    // 2.0 and 2 are the same JS number: the kind comes from the registry.
    expect(
      columnPrefix("bbands", { n: 20, k: 2.0 }, ["n", "k"], {
        n: "int",
        k: "float",
      }),
    ).toBe("bbands_20_2p0");
    expect(columnPrefix("bbands", { n: 20, k: 2.5 }, ["n", "k"])).toBe(
      "bbands_20_2p5",
    );
    expect(
      columnPrefix("macd", { fast: 12, slow: 26, signal: 9 }, [
        "fast",
        "slow",
        "signal",
      ]),
    ).toBe("macd_12_26_9");
    expect(columnPrefix("obv", {}, [])).toBe("obv");
    const def = {
      id: "bbands",
      params: [
        { name: "n", kind: "int", default: 20, min: 2, max: 1000 },
        { name: "k", kind: "float", default: 2, min: 0.1, max: 10 },
      ],
    } as unknown as IndicatorDef;
    expect(columnPrefixFor(def, {})).toBe("bbands_20_2p0");
  });
});

describe("decodeIndicators", () => {
  it("decode_maps_nulls_to_nan_and_keeps_flag_columns", () => {
    const d = decodeIndicators(toBuffer(ipc()));
    expect(Array.from(d.ts)).toEqual([
      1_700_000_000_000, 1_700_000_060_000, 1_700_000_120_000,
    ]);
    expect(Array.from(d.flags)).toEqual([0, 1, 0]);
    const [sma, restart] = d.columns;
    expect(sma).toMatchObject({
      key: "sma_2.value",
      id: "sma",
      output: "value",
      kind: "float",
    });
    expect(Number.isNaN(sma?.values[0])).toBe(true);
    expect(Array.from(sma?.values.slice(1) ?? [])).toEqual([1.5, 2.5]);
    expect(restart).toMatchObject({
      key: "obv.restart",
      id: "obv",
      output: "restart",
      kind: "flag",
    });
    expect(Array.from(restart?.values ?? [])).toEqual([0, 1, 0]);
  });

  it("decode_reads_evidence_from_schema_metadata", () => {
    const d = decodeIndicators(toBuffer(ipc()));
    expect(d.evidence).toEqual(EVIDENCE);
    expect(() =>
      decodeIndicators(
        toBuffer(
          tableToIPC(new Table({ ts: vfa(new BigInt64Array(1)) }), "stream"),
        ),
      ),
    ).toThrow();
  });

  it("decode_applies_display_timezone_shift", () => {
    const d = decodeIndicators(toBuffer(ipc()), "America/New_York");
    // 2023-11-14 is standard time: UTC-5.
    expect(Array.from(d.tsDisplay)).toEqual(
      Array.from(d.ts, (t) => t - 5 * 3_600_000),
    );
    expect(d.ts[0]).toBe(1_700_000_000_000);
  });
});

describe("fetchIndicators", () => {
  const display = { tz: "utc", assetClass: "crypto" } as const;

  it("returns ready with provisional from the evidence", async () => {
    const out = await fetchIndicators(ARGS, display, depsFor(arrow));
    expect(out.kind).toBe("ready");
    if (out.kind !== "ready") return;
    expect(out.result.provisional).toBe(true);
    expect(out.result.columns).toHaveLength(2);
  });

  it("202_returns_queued_task_id", async () => {
    const out = await fetchIndicators(
      ARGS,
      display,
      depsFor(
        () =>
          new Response(JSON.stringify({ task_id: "t-1" }), {
            status: 202,
            headers: { "content-type": "application/json" },
          }),
      ),
    );
    expect(out).toEqual({ kind: "queued", taskId: "t-1" });
  });

  it("abort_before_decode_throws_AbortError", async () => {
    const controller = new AbortController();
    const deps = depsFor(() => {
      controller.abort();
      return arrow();
    });
    const err = await fetchIndicators(
      { ...ARGS, signal: controller.signal },
      display,
      deps,
    ).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(DOMException);
    expect((err as DOMException).name).toBe("AbortError");
  });

  it("decode_failure_maps_to_EngineUnavailable", async () => {
    const deps = depsFor(arrow);
    deps.decoder.decodeIndicators = () => Promise.reject(new Error("boom"));
    const err = await fetchIndicators(ARGS, display, deps).catch(
      (e: unknown) => e,
    );
    expect(err).toBeInstanceOf(EngineUnavailable);
  });

  it("posts a SeriesBody with split adjustment", async () => {
    let body: unknown;
    const deps = depsFor(arrow);
    deps.fetch = (_url, init) => {
      body = JSON.parse(init.body as string);
      return Promise.resolve(arrow());
    };
    await fetchIndicators(ARGS, display, deps);
    expect(body).toEqual({
      instrument_id: 7,
      tf: "1m",
      source: null,
      adjust: "split",
      sessions: "all",
      start: ARGS.start,
      end: ARGS.end,
      specs: [{ id: "sma", params: { n: 2 } }],
    });
  });
});

describe("analysis.updated", () => {
  let frames: ManualFrames;
  let queryClient: QueryClient;

  beforeEach(() => {
    vi.useFakeTimers();
    MockWebSocket.reset();
    frames = new ManualFrames();
    queryClient = new QueryClient();
    useEngineStatus.getState().reset();
    useSystem.getState().reset();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("analysis_updated_event_notifies_listeners_and_invalidates_series_queries", async () => {
    const stream = new EventStream({
      queryClient,
      getConnection: () =>
        Promise.resolve({
          baseUrl: "http://127.0.0.1:4000",
          wsUrl: "ws://127.0.0.1:4000/events",
          token: "tok",
        }),
      WebSocketImpl: MockWebSocket,
      requestFrame: frames.request,
      cancelFrame: frames.cancel,
      random: () => 0,
    });
    stream.connect();
    await vi.advanceTimersByTimeAsync(0);
    MockWebSocket.last().open();
    const range = { start: 0, end: 10 };
    const keys = {
      match: queryKeys.analysis.series(
        { instrument_id: 1, tf: "1m", source: "binance" },
        "sma(n=2)",
        range,
      ),
      primary: queryKeys.analysis.series(
        { instrument_id: 1, tf: "1m", source: null },
        "sma(n=2)",
        range,
      ),
      otherSource: queryKeys.analysis.series(
        { instrument_id: 1, tf: "1m", source: "alpaca" },
        "sma(n=2)",
        range,
      ),
      otherTf: queryKeys.analysis.series(
        { instrument_id: 1, tf: "5m", source: "binance" },
        "sma(n=2)",
        range,
      ),
      otherInstrument: queryKeys.analysis.series(
        { instrument_id: 2, tf: "1m", source: "binance" },
        "sma(n=2)",
        range,
      ),
      registry: queryKeys.analysis.indicators(),
      bars: queryKeys.bars({ instrument_id: 1, tf: "1m", source: "binance" }),
    };
    for (const key of Object.values(keys))
      queryClient.setQueryData(key, "cached");
    const heard: unknown[] = [];
    const off = onAnalysisUpdated((e) => heard.push(e));
    MockWebSocket.last().send({
      type: "analysis.updated",
      data: {
        instrument_id: 1,
        tf: "1m",
        source: "binance",
        start_ts: 0,
        end_ts: 10,
      },
    });
    frames.flush();
    off();
    const invalidated = Object.fromEntries(
      Object.entries(keys).map(([name, key]) => [
        name,
        queryClient.getQueryState(key)?.isInvalidated ?? false,
      ]),
    );
    expect(invalidated).toEqual({
      match: true,
      primary: true,
      otherSource: false,
      otherTf: false,
      otherInstrument: false,
      registry: false,
      bars: false,
    });
    expect(heard).toEqual([
      {
        instrument_id: 1,
        tf: "1m",
        source: "binance",
        start_ts: 0,
        end_ts: 10,
      },
    ]);
    stream.disconnect();
  });
});

describe("worker message kind", () => {
  it("serves indicator requests and transfers every typed array", () => {
    const posted: { message: unknown; transfer: Transferable[] }[] = [];
    const fake = {
      onmessage: null as ((ev: MessageEvent) => void) | null,
      postMessage(message: unknown, transfer: Transferable[]) {
        posted.push({ message, transfer });
      },
    };
    serveDecode(fake);
    fake.onmessage?.({
      data: {
        id: 1,
        kind: "indicators",
        buffer: toBuffer(ipc()),
        zone: "UTC",
      },
    } as MessageEvent);
    const reply = posted[0];
    expect((reply?.message as { ok: boolean }).ok).toBe(true);
    // ts, tsDisplay, flags and two columns.
    expect(reply?.transfer).toHaveLength(5);
    fake.onmessage?.({
      data: {
        id: 2,
        kind: "indicators",
        buffer: new ArrayBuffer(4),
        zone: "UTC",
      },
    } as MessageEvent);
    expect(posted[1]?.message).toMatchObject({ id: 2, ok: false });
  });
});
