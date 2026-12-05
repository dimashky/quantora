/**
 * Bars for the chart: the fetch runs here on the main thread (it needs the token), the Arrow
 * IPC bytes are transferred to `bars.worker.ts` for decoding, and typed arrays come back
 * transferred too, so neither direction copies.
 */

import { createApi } from "./client";
import { getConnection } from "./connection";
import type { BarColumns, DecodeRequest, DecodeResponse } from "./bars.decode";
import { EngineUnavailable } from "./errors";
import { type DisplayTz, zoneFor } from "../shared/time";

export type { DisplayTz };

export {
  FLAG_GAP,
  FLAG_MISSING_VOLUME,
  FLAG_OHLC_INVALID,
  FLAG_OUTLIER,
  FLAG_REVISED,
  FLAG_ZERO_VOLUME,
  SESSION_NA,
  SESSION_POST,
  SESSION_PRE,
  SESSION_REGULAR,
} from "./bars.decode";

export interface BarsMeta {
  source: string;
  volumeScope: string;
  evidenceKind: string;
  adjust: string;
  hasMoreBefore: boolean;
  hasMoreAfter: boolean;
}

export interface BarsPage extends BarColumns {
  meta: BarsMeta;
}

export type Timeframe =
  "1m" | "5m" | "15m" | "30m" | "1h" | "4h" | "1D" | "1W" | "1M";

interface BarsArgsBase {
  instrumentId: number;
  tf: Timeframe;
  source?: string;
  adjust: "raw" | "split";
  sessions: "regular" | "all";
  limit: number;
  signal?: AbortSignal;
}

/** Exactly one window: `before`, `after`, or `start` with `end` (all epoch ms). */
export type BarsArgs = BarsArgsBase &
  (
    | { before: number; after?: never; start?: never; end?: never }
    | { after: number; before?: never; start?: never; end?: never }
    | { start: number; end: number; before?: never; after?: never }
    | { before?: never; after?: never; start?: never; end?: never }
  );

export interface BarsDecoder {
  decode(buffer: ArrayBuffer, zone: string): Promise<BarColumns>;
}

export interface BarsDeps {
  getConnection: typeof getConnection;
  fetch: (url: string, init: RequestInit) => Promise<Response>;
  decoder: BarsDecoder;
}

/** The part of a `Worker` the decoder uses. */
export interface WorkerLike {
  onmessage: ((ev: MessageEvent) => void) | null;
  onerror: ((ev: ErrorEvent) => void) | null;
  onmessageerror: ((ev: MessageEvent) => void) | null;
  postMessage(message: unknown, transfer: Transferable[]): void;
  terminate(): void;
}

export interface WorkerDecoder extends BarsDecoder {
  /** Requests waiting for the worker (for tests and diagnostics). */
  readonly pendingCount: number;
}

const DECODER_STOPPED = "The bar decoder stopped unexpectedly.";

/**
 * Decoding on one worker, started on first use and restarted after a crash. Every request
 * settles: a reply settles its own; a crash, or a reply that cannot be deserialised (which
 * carries no id), rejects everything pending; a request that cannot be posted is rejected
 * at once and never left pending.
 */
export function createWorkerDecoder(
  makeWorker: () => WorkerLike,
): WorkerDecoder {
  let worker: WorkerLike | undefined;
  const pending = new Map<
    number,
    { resolve: (c: BarColumns) => void; reject: (e: Error) => void }
  >();
  let nextId = 1;

  const failAll = (message: string) => {
    const entries = [...pending.values()];
    pending.clear();
    for (const entry of entries) entry.reject(new Error(message));
  };

  const start = (): WorkerLike => {
    const w = makeWorker();
    w.onmessage = (ev: MessageEvent) => {
      const res = ev.data as DecodeResponse;
      const entry = pending.get(res.id);
      if (!entry) return;
      pending.delete(res.id);
      if (res.ok) entry.resolve(res.columns);
      else entry.reject(new Error(res.error));
    };
    w.onmessageerror = () => {
      failAll("The bar decoder's reply could not be read.");
    };
    w.onerror = () => {
      failAll(DECODER_STOPPED);
      w.terminate();
      if (worker === w) worker = undefined;
    };
    worker = w;
    return w;
  };

  return {
    get pendingCount() {
      return pending.size;
    },
    decode(buffer, zone) {
      const w = worker ?? start();
      const id = nextId++;
      const request: DecodeRequest = { id, buffer, zone };
      return new Promise<BarColumns>((resolve, reject) => {
        pending.set(id, { resolve, reject });
        try {
          w.postMessage(request, [buffer]);
        } catch {
          pending.delete(id);
          reject(new Error("The bar data could not be handed to the decoder."));
        }
      });
    },
  };
}

const defaultDeps: BarsDeps = {
  getConnection,
  fetch: (url, init) => fetch(url, init),
  decoder: createWorkerDecoder(
    () =>
      new Worker(new URL("./bars.worker.ts", import.meta.url), {
        type: "module",
      }),
  ),
};

function parseMeta(headers: Headers): BarsMeta {
  const get = (name: string) => headers.get(name) ?? "";
  return {
    source: get("X-Source"),
    volumeScope: get("X-Volume-Scope"),
    evidenceKind: get("X-Evidence-Kind"),
    adjust: get("X-Adjust"),
    hasMoreBefore: get("X-Has-More-Before") === "true",
    hasMoreAfter: get("X-Has-More-After") === "true",
  };
}

/** How times are displayed: the setting and the instrument's asset class (for "exchange"). */
export interface BarsDisplay {
  tz: DisplayTz;
  assetClass: string;
  /** The instrument's own IANA zone, used by "exchange" when valid. */
  instrumentTz?: string | null | undefined;
}

export async function fetchBars(
  args: BarsArgs,
  display: BarsDisplay,
  deps: BarsDeps = defaultDeps,
): Promise<BarsPage> {
  let headers: Headers | undefined;
  // The shared client does the auth header and error mapping; this only keeps the headers.
  const api = createApi({
    getConnection: deps.getConnection,
    fetch: async (url, init) => {
      const response = await deps.fetch(url, init);
      headers = response.headers;
      return response;
    },
  });
  const buffer = await api("get", "/bars", {
    query: {
      instrument_id: args.instrumentId,
      tf: args.tf,
      source: args.source ?? null,
      adjust: args.adjust,
      sessions: args.sessions,
      before: args.before ?? null,
      after: args.after ?? null,
      start: args.start ?? null,
      end: args.end ?? null,
      limit: args.limit,
    },
    ...(args.signal ? { signal: args.signal } : {}),
  });
  // A caller that has moved on (another symbol, a closed screen) gets no decode.
  if (args.signal?.aborted) {
    throw new DOMException("The bars request was cancelled.", "AbortError");
  }
  let columns: BarColumns;
  try {
    columns = await deps.decoder.decode(
      buffer,
      zoneFor(display.tz, display.assetClass, display.instrumentTz, args.tf),
    );
  } catch {
    throw new EngineUnavailable(
      "The app could not read the bar data the engine sent.",
      "Try again. If it keeps happening, restart the engine.",
    );
  }
  return { ...columns, meta: parseMeta(headers ?? new Headers()) };
}
