/**
 * Pure Arrow IPC decoding for `/bars`, plus the message handler the bars worker runs.
 * Kept free of `self`/DOM globals so tests can drive it directly or through a MessagePort.
 *
 * Wire schema (engine `api/routes/bars.py`): ts int64 epoch ms, open/high/low/close/volume
 * float64, flags uint8, session dictionary<int8, utf8> of regular|pre|post|overnight|na.
 */

import { type Int, type Vector, tableFromIPC } from "apache-arrow";

import { shiftToZone } from "../shared/time";
import {
  type IndicatorDecodeResponse,
  type IndicatorDecodeRequest,
  decodeIndicators,
  indicatorTransferList,
} from "./indicators.decode";

export const FLAG_GAP = 1;
export const FLAG_MISSING_VOLUME = 2;
export const FLAG_ZERO_VOLUME = 4;
export const FLAG_OHLC_INVALID = 8;
export const FLAG_OUTLIER = 16;
export const FLAG_REVISED = 32;

export const SESSION_REGULAR = 0;
export const SESSION_PRE = 1;
export const SESSION_POST = 2;
export const SESSION_NA = 3;
export const SESSION_OVERNIGHT = 4;

const SESSION_CODES: Record<string, number> = {
  regular: SESSION_REGULAR,
  pre: SESSION_PRE,
  post: SESSION_POST,
  overnight: SESSION_OVERNIGHT,
  na: SESSION_NA,
};

export interface BarColumns {
  /** Bar open time, epoch milliseconds. */
  ts: Float64Array;
  /**
   * `ts` shifted by each bar's own offset in the display zone: what the chart's time axis
   * plots. Never an instant; the real time is `ts`.
   */
  tsDisplay: Float64Array;
  open: Float64Array;
  high: Float64Array;
  low: Float64Array;
  close: Float64Array;
  volume: Float64Array;
  flags: Uint8Array;
  session: Uint8Array;
}

const NUMERIC = ["open", "high", "low", "close", "volume"] as const;

function empty(): BarColumns {
  return {
    ts: new Float64Array(0),
    tsDisplay: new Float64Array(0),
    open: new Float64Array(0),
    high: new Float64Array(0),
    low: new Float64Array(0),
    close: new Float64Array(0),
    volume: new Float64Array(0),
    flags: new Uint8Array(0),
    session: new Uint8Array(0),
  };
}

/**
 * Decode an Arrow IPC stream into freshly allocated, independently transferable columns,
 * with `tsDisplay` shifted into `zone` (an IANA name; UTC when omitted).
 */
export function decodeBars(buffer: ArrayBuffer, zone = "UTC"): BarColumns {
  const table = tableFromIPC(new Uint8Array(buffer));
  const n = table.numRows;
  if (n === 0) return empty();
  const out = empty();
  out.ts = new Float64Array(n);
  for (const name of NUMERIC) out[name] = new Float64Array(n);
  out.flags = new Uint8Array(n);
  out.session = new Uint8Array(n);

  let offset = 0;
  for (const batch of table.batches) {
    const len = batch.numRows;
    const ts = batch.getChild("ts");
    if (!ts) throw new Error("bars: missing column ts");
    const tsValues = ts.toArray() as BigInt64Array | Float64Array;
    for (let i = 0; i < len; i++) out.ts[offset + i] = Number(tsValues[i]);
    for (const name of NUMERIC) {
      const col = batch.getChild(name);
      if (!col) throw new Error(`bars: missing column ${name}`);
      out[name].set(col.toArray() as Float64Array, offset);
    }
    const flags = batch.getChild("flags");
    if (flags) out.flags.set(flags.toArray() as Uint8Array, offset);
    const session = batch.getChild("session");
    if (session) {
      const col = session as unknown as {
        dictionary?: Vector;
        indices?: Vector<Int>;
      };
      const dict = col.dictionary;
      const indices = col.indices;
      if (dict && indices) {
        const codes = Array.from(
          { length: dict.length },
          (_, k) => SESSION_CODES[String(dict.get(k))] ?? SESSION_NA,
        );
        const idx = indices.toArray() as ArrayLike<number>;
        for (let i = 0; i < len; i++)
          out.session[offset + i] = codes[idx[i] ?? 0] ?? SESSION_NA;
      } else {
        for (let i = 0; i < len; i++)
          out.session[offset + i] =
            SESSION_CODES[String(session.get(i))] ?? SESSION_NA;
      }
    }
    offset += len;
  }
  out.tsDisplay = shiftToZone(out.ts, zone);
  return out;
}

export interface DecodeRequest {
  id: number;
  kind?: undefined;
  buffer: ArrayBuffer;
  /** IANA zone for `tsDisplay`. */
  zone: string;
}

export type DecodeResponse =
  | { id: number; ok: true; columns: BarColumns }
  | { id: number; ok: false; error: string };

export interface PortLike {
  onmessage: ((ev: MessageEvent) => void) | null;
  postMessage(message: unknown, transfer: Transferable[]): void;
}

/** Answer decode requests on `port`, transferring the typed arrays' buffers back. */
export function serveDecode(port: PortLike): void {
  port.onmessage = (ev: MessageEvent) => {
    const request = ev.data as DecodeRequest | IndicatorDecodeRequest;
    const { id, buffer, zone } = request;
    if (request.kind === "indicators") {
      try {
        const indicators = decodeIndicators(buffer, zone);
        const res: IndicatorDecodeResponse = { id, ok: true, indicators };
        port.postMessage(res, indicatorTransferList(indicators));
      } catch {
        const res: IndicatorDecodeResponse = {
          id,
          ok: false,
          error: "The indicator data could not be read.",
        };
        port.postMessage(res, []);
      }
      return;
    }
    try {
      const columns = decodeBars(buffer, zone);
      const transfer = Object.values(columns).map(
        (a) => (a as Float64Array | Uint8Array).buffer as ArrayBuffer,
      );
      const res: DecodeResponse = { id, ok: true, columns };
      port.postMessage(res, transfer);
    } catch {
      const res: DecodeResponse = {
        id,
        ok: false,
        error: "The bar data could not be read.",
      };
      port.postMessage(res, []);
    }
  };
}
