/**
 * Pure Arrow IPC decoding for `/analysis/series`, run by the bars worker as a second message
 * kind (`kind: "indicators"`). Kept free of `self`/DOM globals, like `bars.decode.ts`.
 *
 * Wire schema (engine `analysis/`): ts int64 epoch ms, one column per output named
 * `<prefix>.<output>` (float64, null during warm-up), and `flags` uint8. A uint8 output
 * column (OBV's `restart`) is a flag column. Evidence is JSON in the schema metadata under
 * `quantora.evidence`.
 */

import { DataType, tableFromIPC } from "apache-arrow";

import { shiftToZone } from "../shared/time";

export const EVIDENCE_KEY = "quantora.evidence";

export interface IndicatorInstanceMeta {
  id: string;
  /** Canonical key, e.g. `sma(n=50)`. */
  key: string;
  params: Record<string, number>;
  family: "trend" | "momentum" | "volatility" | "volume";
  inputs: string[];
}

/** Mirrors the engine's `EvidenceMeta` (docs/ANALYSIS.md). Times are epoch ms. */
export interface IndicatorEvidence {
  kind: "calculated";
  engine_version: string;
  schema_version: number;
  instrument_id: number;
  timeframe: string;
  source: string;
  adjust: string;
  sessions: string;
  volume_scope: "single_venue" | "consolidated" | "unknown";
  derived_from?: string | null;
  range_start: number | null;
  range_end: number | null;
  series_start: number | null;
  /** Series-wide ts of each output's first non-null value, by column name. */
  first_valid: Record<string, number | null>;
  indicators: IndicatorInstanceMeta[];
  input_fingerprint: string;
  /** Bars in the window flagged by kind (and `gap`). */
  flagged_counts: Record<string, number>;
  /** Per column: nulls by reason. */
  null_counts: Record<
    string,
    { missing_volume?: number; warmup?: number; undefined?: number }
  >;
  notes: string[];
  provisional: { active: boolean; message: string | null };
}

export interface IndicatorColumn {
  /** The wire column name, `<prefix>.<output>`, e.g. `bbands_20_2p0.upper`. */
  key: string;
  /** The indicator id, e.g. `bbands`. */
  id: string;
  /** The output name, e.g. `upper`. */
  output: string;
  kind: "float" | "flag";
  /**
   * One value per bar. `float`: NaN is a null (warm-up, undefined, missing volume).
   * `flag`: 0 or 1 (never NaN).
   */
  values: Float64Array;
}

export interface DecodedIndicators {
  ts: Float64Array;
  tsDisplay: Float64Array;
  /** The bar's own data flags (same bits as bars). */
  flags: Uint8Array;
  columns: IndicatorColumn[];
  evidence: IndicatorEvidence;
}

export function decodeIndicators(
  buffer: ArrayBuffer,
  zone = "UTC",
): DecodedIndicators {
  const table = tableFromIPC(new Uint8Array(buffer));
  const raw = table.schema.metadata.get(EVIDENCE_KEY);
  if (raw === undefined) throw new Error("indicators: missing evidence");
  const evidence = JSON.parse(raw) as IndicatorEvidence;

  const n = table.numRows;
  const ts = new Float64Array(n);
  const flags = new Uint8Array(n);
  const cols = table.schema.fields
    .filter((f) => f.name !== "ts" && f.name !== "flags")
    .map((f) => {
      const isFlag =
        DataType.isInt(f.type) && f.type.bitWidth === 8 && !f.type.isSigned;
      const dot = f.name.lastIndexOf(".");
      const prefix = dot < 0 ? f.name : f.name.slice(0, dot);
      const column: IndicatorColumn = {
        key: f.name,
        id: prefix.split("_")[0] ?? prefix,
        output: dot < 0 ? f.name : f.name.slice(dot + 1),
        kind: isFlag ? "flag" : "float",
        values: new Float64Array(n),
      };
      return column;
    });

  let offset = 0;
  for (const batch of table.batches) {
    const len = batch.numRows;
    const tsCol = batch.getChild("ts");
    if (!tsCol) throw new Error("indicators: missing column ts");
    const tsValues = tsCol.toArray() as BigInt64Array | Float64Array;
    for (let i = 0; i < len; i++) ts[offset + i] = Number(tsValues[i]);
    const flagCol = batch.getChild("flags");
    if (flagCol) flags.set(flagCol.toArray() as Uint8Array, offset);
    for (const column of cols) {
      const col = batch.getChild(column.key);
      if (!col) throw new Error(`indicators: missing column ${column.key}`);
      const nullValue = column.kind === "flag" ? 0 : NaN;
      for (let i = 0; i < len; i++) {
        const v = col.get(i) as number | bigint | null;
        column.values[offset + i] = v === null ? nullValue : Number(v);
      }
    }
    offset += len;
  }
  return {
    ts,
    tsDisplay: shiftToZone(ts, zone),
    flags,
    columns: cols,
    evidence,
  };
}

/** A decode request for the worker. `kind` tells it apart from a bars request. */
export interface IndicatorDecodeRequest {
  id: number;
  kind: "indicators";
  buffer: ArrayBuffer;
  zone: string;
}

export type IndicatorDecodeResponse =
  | { id: number; ok: true; indicators: DecodedIndicators }
  | { id: number; ok: false; error: string };

/** The buffers to transfer back with a decoded result. */
export function indicatorTransferList(d: DecodedIndicators): ArrayBuffer[] {
  return [
    d.ts.buffer as ArrayBuffer,
    d.tsDisplay.buffer as ArrayBuffer,
    d.flags.buffer as ArrayBuffer,
    ...d.columns.map((c) => c.values.buffer as ArrayBuffer),
  ];
}
