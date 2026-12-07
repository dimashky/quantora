/** Shared test fixtures for the Scanner screen and its hooks. Not imported by the app. */

import type { components } from "../../engine/schema";

export type FeatureDef = components["schemas"]["FeatureDef"];
export type ScanBody = components["schemas"]["ScanBody"];
export type ScanRun = components["schemas"]["ScanRun"];
export type ScanRunDetail = components["schemas"]["ScanRunDetail"];
export type ScanHit = components["schemas"]["ScanHit"];
export type TaskRecord = components["schemas"]["TaskRecord"];

function def(
  id: string,
  label: string,
  unit: string,
  needs_volume = false,
  caveat = false,
): FeatureDef {
  return { id, label, unit, needs_volume, description: `${label}.`, caveat };
}

/**
 * The engine's skip reason for an instrument with too few bars, word for word
 * (`engine/quantora_engine/analysis/scan_task.py`; a test checks the two agree).
 */
export const TOO_FEW_BARS_TEMPLATE =
  'f"Only {n} {tf} bars; at least {MIN_BARS} are needed."';
export const tooFewBars = (n: number, tf: string): string =>
  `Only ${String(n)} ${tf} bars; at least 60 are needed.`;

/** The engine's registry, as `GET /analysis/scan/features` returns it. */
export const FEATURES: FeatureDef[] = [
  def("rel_volume", "Relative volume", "x", true),
  def("atr_pct", "ATR(14) % of close", "%"),
  def("atr_percentile", "ATR percentile", "0 to 1"),
  def("ret_1", "Return, 1 bar", "%"),
  def("ret_5", "Return, 5 bars", "%"),
  def("ret_20", "Return, 20 bars", "%"),
  def("abs_ret_5", "Size of 5-bar return", "%"),
  def("rsi", "RSI(14)", "0 to 100"),
  def("close_vs_sma50_pct", "Close vs SMA(50)", "%"),
  def("dist_high_250_pct", "Distance from 250-bar high", "%"),
  def("dist_low_250_pct", "Distance from 250-bar low", "%"),
  def("breakout", "Breakout on last bar", "-1, 0 or 1"),
  def("adx", "ADX(14)", "0 to 100"),
  def("corr_change", "Correlation change", "-2 to 2"),
  def("abs_corr_change", "Size of correlation change", "0 to 2"),
  def("flagged_bars", "Flagged bars", "bars", false, true),
  def("stale_bars", "Bars behind the newest", "bars", false, true),
  def("last_ts", "Last bar time", "epoch ms", false, true),
];

export const RUN_AT = Date.UTC(2026, 11, 4, 14, 0);
export const LAST_BAR = Date.UTC(2026, 11, 3);

export const CONFIG: ScanBody = {
  universe: { kind: "all", id: null },
  tf: "1D",
  adjust: "split",
  sessions: "all",
  conditions: [{ feature: "rel_volume", op: ">=", value: 2, value2: null }],
  sort: "rel_volume",
  benchmark_id: null,
};

export function hit(
  id: number,
  symbol: string,
  features: Record<string, number | null>,
  caveats: Partial<ScanHit["caveats"]> = {},
): ScanHit {
  return {
    instrument_id: id,
    symbol,
    features,
    caveats: {
      flagged_bars: 0,
      last_ts: LAST_BAR,
      provisional: false,
      stale_bars: 0,
      volume_scope: "consolidated",
      ...caveats,
    },
  };
}

export function run(id: number, over: Partial<ScanRun> = {}): ScanRun {
  return {
    id,
    created_at: RUN_AT,
    status: "completed",
    config: CONFIG,
    matched: 2,
    scanned: 40,
    skipped_count: 1,
    definitions_version: "2f",
    ...over,
  };
}

export function detail(
  id: number,
  over: Partial<ScanRunDetail> = {},
): ScanRunDetail {
  return {
    run: run(id),
    hits: [
      hit(
        10,
        "AAPL",
        { rel_volume: 3.456, last_ts: LAST_BAR },
        { flagged_bars: 2 },
      ),
      hit(
        11,
        "MSFT",
        { rel_volume: 2.1, last_ts: LAST_BAR },
        { stale_bars: 3, provisional: true },
      ),
    ],
    skipped: [
      { instrument_id: 12, symbol: "NEWCO", reason: tooFewBars(39, "1D") },
    ],
    notes: ["Observations on the latest data; they describe the past."],
    ...over,
  };
}

export function task(over: Partial<TaskRecord> = {}): TaskRecord {
  return {
    id: "t1",
    type: "scan_run",
    state: "running",
    priority: "background",
    progress: 0.4,
    params: { config: CONFIG },
    created_at: RUN_AT,
    started_at: RUN_AT,
    finished_at: null,
    notes: [],
    error: null,
    result: null,
    ...over,
  };
}
