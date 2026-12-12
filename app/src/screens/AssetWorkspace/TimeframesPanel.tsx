/**
 * The Timeframes tab: the same instrument read at each timeframe it has bars for, as one
 * table row per timeframe. Trend with the numbers behind it, ADX, RSI and its zone, ATR as
 * a percentage of the close and where it sits in its own history, where the close sits in
 * the last 100 bars' range, relative volume, flagged bars and whether the dataset is still
 * provisional (older history still filling) or complete.
 *
 * It reports what each timeframe shows; it does not combine them into a score or a
 * direction, and the sentences above the table only say where they agree. Colour is never
 * the only cue: everything is text. A missing number reads "n/a".
 */

import { RotateCw } from "lucide-react";
import { LoadingStatus } from "../../shared/Activity";
import { Button } from "../../design/primitives";
import { formatCount } from "./format";
import type { MtfResponse, UseMtf } from "./useMtf";

export interface TimeframesPanelProps {
  mtf: UseMtf;
}

const NA = "n/a";

/** The RSI zone in words (the engine's labels are neutral: no "overbought"). */
const ZONE_TEXT: Record<"above_70" | "below_30" | "neutral", string> = {
  above_70: "above 70",
  below_30: "below 30",
  neutral: "neutral",
};

type Row = MtfResponse["timeframes"][number];

function fixed(v: number | null | undefined, digits: number): string | null {
  return v === null || v === undefined || !Number.isFinite(v)
    ? null
    : v.toFixed(digits);
}

function signed(v: number, digits: number): string {
  return `${v >= 0 ? "+" : "-"}${Math.abs(v).toFixed(digits)}`;
}

function ordinal(n: number): string {
  const r = Math.round(n);
  const mod100 = r % 100;
  if (mod100 >= 11 && mod100 <= 13) return `${String(r)}th`;
  const suffix = ({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[
    r % 10
  ];
  return `${String(r)}${suffix ?? "th"}`;
}

function trendDetail(r: Row): string | null {
  const parts: string[] = [];
  const slope = r.sma50_slope_pct_10;
  if (slope !== null && Number.isFinite(slope))
    parts.push(`SMA50 slope ${signed(slope, 2)}% over 10 bars`);
  const vs = r.close_vs_sma50_pct;
  if (vs !== null && Number.isFinite(vs))
    parts.push(
      `close ${Math.abs(vs).toFixed(2)}% ${vs >= 0 ? "above" : "below"} SMA50`,
    );
  return parts.length ? parts.join("; ") : null;
}

export function TimeframesPanel({ mtf }: TimeframesPanelProps) {
  if (mtf.state === "idle")
    return <p className="q-ev-empty">No bars to summarise.</p>;
  if (mtf.state === "loading")
    return (
      <LoadingStatus
        className="q-ev-empty"
        label="Summarising each timeframe..."
      />
    );
  if (mtf.state === "error") {
    const hint = (mtf.error as { hint?: string | null }).hint;
    return (
      <div className="q-ev-error" role="alert">
        <p>{mtf.error.message}</p>
        {hint ? <p className="q-ev-note">{hint}</p> : null}
        <Button
          icon={RotateCw}
          variant="default"
          size="compact"
          onClick={mtf.retry}
        >
          Try again
        </Button>
      </div>
    );
  }
  const d = mtf.data;
  if (d.timeframes.length === 0)
    return (
      <>
        <p className="q-ev-empty">No timeframe has bars to summarise.</p>
        <Omitted omitted={d.omitted} />
      </>
    );
  return (
    <div className="q-stats">
      <section className="q-stats-block" aria-labelledby="q-mtf-agree">
        <h3 id="q-mtf-agree" className="q-stats-heading">
          Where they agree
        </h3>
        {d.agreement.length > 0 ? (
          <ul
            className="q-insight-summary"
            aria-label="Where the timeframes agree"
          >
            {d.agreement.map((s) => (
              <li key={s}>{s}</li>
            ))}
          </ul>
        ) : (
          <p className="q-ev-empty">Nothing to compare.</p>
        )}
      </section>
      <section className="q-stats-block" aria-labelledby="q-mtf-table">
        <h3 id="q-mtf-table" className="q-stats-heading">
          By timeframe
        </h3>
        <div
          className="q-struct-scroll"
          tabIndex={0}
          role="region"
          aria-label="Timeframe summaries, scrollable"
        >
          <table
            className="q-stats-table q-struct-table q-stacked q-workspace-table"
            aria-label="Timeframes"
          >
            <thead>
              <tr>
                <th scope="col">Timeframe</th>
                <th scope="col">Trend</th>
                <th scope="col">ADX</th>
                <th scope="col">RSI</th>
                <th scope="col">ATR %</th>
                <th scope="col">Range position</th>
                <th scope="col">Relative volume</th>
                <th scope="col">Flagged bars</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {d.timeframes.map((r) => (
                <TfRow key={`${r.tf}-${r.source}`} r={r} />
              ))}
            </tbody>
          </table>
        </div>
        <Omitted omitted={d.omitted} />
      </section>
      <section className="q-stats-block" aria-labelledby="q-mtf-how">
        <h3 id="q-mtf-how" className="q-stats-heading">
          How this was calculated
        </h3>
        <ul className="q-stats-notes">
          {(d.evidence.notes ?? []).map((n) => (
            <li key={n}>{n}</li>
          ))}
          <li>
            Each timeframe uses its own primary bars and only its latest 400
            bars. Calculated from open, high, low, close and volume only.
          </li>
        </ul>
      </section>
    </div>
  );
}

function TfRow({ r }: { r: Row }) {
  const detail = trendDetail(r);
  const rsi = fixed(r.rsi, 1);
  const atr = fixed(r.atr_pct, 2);
  const pctile =
    r.atr_percentile !== null && Number.isFinite(r.atr_percentile)
      ? ordinal(r.atr_percentile)
      : null;
  const pos =
    r.range_position !== null && Number.isFinite(r.range_position)
      ? `${String(Math.round(r.range_position * 100))}%`
      : NA;
  const rel = fixed(r.rel_volume, 2);
  return (
    <tr>
      <th scope="row">{r.tf}</th>
      <td className="q-timeframe-trend">
        {r.trend ?? NA}
        {detail ? <span className="q-ev-detail">{detail}</span> : null}
      </td>
      <td>{fixed(r.adx, 1) ?? NA}</td>
      <td>
        {rsi === null
          ? NA
          : r.rsi_zone
            ? `${rsi}, ${ZONE_TEXT[r.rsi_zone]}`
            : rsi}
      </td>
      <td>
        {atr === null
          ? NA
          : pctile
            ? `${atr}%, ${pctile} percentile`
            : `${atr}%`}
      </td>
      <td>{pos}</td>
      <td>{rel === null ? NA : `${rel}x`}</td>
      <td>{formatCount(r.flagged_bars)}</td>
      <td data-provisional={r.provisional || undefined}>
        {r.provisional ? "Provisional" : "Complete"}
      </td>
    </tr>
  );
}

function Omitted({ omitted }: { omitted: MtfResponse["omitted"] }) {
  if (omitted.length === 0) return null;
  return (
    <>
      <p className="q-ev-note">Left out:</p>
      <ul className="q-stats-notes" aria-label="Timeframes left out">
        {omitted.map((o) => (
          <li key={o.tf}>{`${o.tf}: ${o.reason}`}</li>
        ))}
      </ul>
    </>
  );
}
