/**
 * The Regimes tab: what environment the open instrument is in at the last bar, and what it
 * has been in over the bars on the chart, one dimension at a time. Each of trend,
 * volatility, momentum and drawdown has its own sentence with the numbers behind it, a
 * table of the time spent in each label and the returns of those bars, and the latest runs
 * of one label.
 *
 * The labels use fixed thresholds on past bars and describe the past, not what follows. There
 * is no combined regime and no score: the four dimensions are never joined. The returns in
 * the tables are those of the bars carrying each label, so they are partly what produced the
 * label. Colour is never a cue: everything is text. A missing number reads "n/a".
 */

import { RotateCw } from "lucide-react";
import { LoadingStatus } from "../../shared/Activity";
import { Button } from "../../design/primitives";
import type { Timeframe } from "../../engine/bars";
import { formatBarTime, formatCount, formatPrice, plural } from "./format";
import type { RegimesResponse, UseRegimes } from "./useRegimes";

export interface RegimesPanelProps {
  result: UseRegimes;
  tf: Timeframe;
  /** Decimal places for prices (the drawdown's high). */
  precision?: number;
}

const NA = "n/a";
/** The latest runs listed under each dimension. */
const LATEST_RUNS = 8;
/** The most runs per dimension the engine sends. */
const ENGINE_RUNS = 200;

type Dimension = "trend" | "volatility" | "momentum" | "drawdown";
const DIMENSIONS: readonly { id: Dimension; name: string }[] = [
  { id: "trend", name: "Trend" },
  { id: "volatility", name: "Volatility" },
  { id: "momentum", name: "Momentum" },
  { id: "drawdown", name: "Drawdown" },
];

type Current = RegimesResponse["current"];
type Segment = RegimesResponse["segments"][string][number];

const finite = (v: number | null | undefined): v is number =>
  v !== null && v !== undefined && Number.isFinite(v);

function fixed(v: number | null | undefined, digits: number): string {
  return finite(v) ? v.toFixed(digits) : NA;
}

function signedPct(v: number | null | undefined, digits: number): string {
  return finite(v)
    ? `${v >= 0 ? "+" : "-"}${Math.abs(v).toFixed(digits)}%`
    : NA;
}

/** A per-bar log return as a signed percentage. */
const returnPct = (v: number | null | undefined) =>
  signedPct(finite(v) ? v * 100 : v, 3);

function ordinal(n: number): string {
  const r = Math.round(n);
  const mod100 = r % 100;
  if (mod100 >= 11 && mod100 <= 13) return `${String(r)}th`;
  const suffix = ({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[
    r % 10
  ];
  return `${String(r)}${suffix ?? "th"}`;
}

const word = (label: string) => label.replace(/_/g, " ");

function sentences(
  c: Current,
  minHistory: number,
  precision: number,
  bars: number,
): { id: Dimension; text: string }[] {
  // percentiles and highs cover the trailing 250 bars, or every bar loaded when fewer
  const span =
    bars >= 250 ? "the trailing 250 bars" : `the ${String(bars)} bars loaded`;
  const tooFew = (name: string) =>
    `${name}: ${NA}. Too few bars for a label; labels start once ${String(minHistory)} bars exist.`;
  const out: { id: Dimension; text: string }[] = [];

  const t = c.trend;
  out.push({
    id: "trend",
    text:
      t.label === null
        ? tooFew("Trend")
        : `Trend: ${word(t.label)}. The close is ${
            finite(t.close_vs_sma50_pct)
              ? `${Math.abs(t.close_vs_sma50_pct).toFixed(2)}% ${t.close_vs_sma50_pct >= 0 ? "above" : "below"}`
              : `${NA} against`
          } its 50-bar average, which ${
            finite(t.sma50_slope_pct_10)
              ? Math.abs(t.sma50_slope_pct_10).toFixed(2) === "0.00"
                ? "was flat"
                : `${t.sma50_slope_pct_10 >= 0 ? "rose" : "fell"} ${Math.abs(t.sma50_slope_pct_10).toFixed(2)}%`
              : `changed ${NA}`
          } over the last 10 bars.`,
  });

  const v = c.volatility;
  out.push({
    id: "volatility",
    text:
      v.label === null
        ? tooFew("Volatility")
        : `Volatility: ${word(v.label)}. ATR(14) is ${fixed(v.atr_pct, 2)}% of the close, at the ${finite(v.percentile) ? ordinal(v.percentile) : NA} percentile of ${span}.`,
  });

  const m = c.momentum;
  out.push({
    id: "momentum",
    text:
      m.label === null
        ? tooFew("Momentum")
        : `Momentum: ${word(m.label)}. The 12-bar change is ${signedPct(m.roc_pct, 2)}, at the ${finite(m.percentile) ? ordinal(m.percentile) : NA} percentile of ${span}.`,
  });

  const d = c.drawdown;
  const since =
    d.label === "recovery" && d.bars_since_correction !== null
      ? `; it was last in a correction ${plural(d.bars_since_correction, "bar")} ago`
      : "";
  out.push({
    id: "drawdown",
    text:
      d.label === null
        ? tooFew("Drawdown")
        : `Drawdown: ${word(d.label)}. The close is ${fixed(d.drawdown_pct, 2)}% below the highest close of ${span} (${finite(d.high) ? formatPrice(d.high, precision) : NA})${since}.`,
  });
  return out;
}

export function RegimesPanel({ result, tf, precision = 2 }: RegimesPanelProps) {
  if (result.state === "idle")
    return <p className="q-ev-empty">No bars to label.</p>;
  if (result.state === "loading")
    return (
      <LoadingStatus className="q-ev-empty" label="Labelling the bars..." />
    );
  if (result.state === "error") {
    const hint = (result.error as { hint?: string | null }).hint;
    return (
      <div className="q-ev-error" role="alert">
        <p>{result.error.message}</p>
        {hint ? <p className="q-ev-note">{hint}</p> : null}
        <Button
          icon={RotateCw}
          variant="default"
          size="compact"
          onClick={result.retry}
        >
          Try again
        </Button>
      </div>
    );
  }
  const d = result.data;
  return (
    <div className="q-stats">
      <section className="q-stats-block" aria-labelledby="q-reg-now">
        <h3 id="q-reg-now" className="q-stats-heading">
          At the last bar
        </h3>
        <ul className="q-insight-summary" aria-label="Current labels">
          {sentences(d.current, d.min_history, precision, d.bars).map((s) => (
            <li key={s.id}>{s.text}</li>
          ))}
        </ul>
        <p className="q-ev-note">
          Labels describe the past, not what follows. Each dimension is read on
          its own.
        </p>
      </section>
      {DIMENSIONS.map((dim) => (
        <DimensionBlock
          key={dim.id}
          dim={dim}
          rows={d.summary.filter((r) => r.dimension === dim.id)}
          runs={d.segments[dim.id] ?? []}
          tf={tf}
        />
      ))}
      <section className="q-stats-block" aria-labelledby="q-reg-how">
        <h3 id="q-reg-how" className="q-stats-heading">
          How this was calculated
        </h3>
        <ul className="q-stats-notes">
          {d.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      </section>
    </div>
  );
}

function DimensionBlock({
  dim,
  rows,
  runs,
  tf,
}: {
  dim: { id: Dimension; name: string };
  rows: RegimesResponse["summary"];
  runs: readonly Segment[];
  tf: Timeframe;
}) {
  const latest = runs.slice(-LATEST_RUNS).reverse();
  return (
    <section className="q-stats-block" aria-labelledby={`q-reg-${dim.id}`}>
      <h3 id={`q-reg-${dim.id}`} className="q-stats-heading">
        {dim.name}
      </h3>
      {rows.length > 0 ? (
        <div
          className="q-struct-scroll"
          tabIndex={0}
          role="region"
          aria-label={`${dim.name} summary, scrollable`}
        >
          <table
            className="q-stats-table q-struct-table q-stacked q-workspace-table"
            aria-label={`${dim.name} summary`}
          >
            <thead>
              <tr>
                <th scope="col">Label</th>
                <th scope="col">Share of labelled bars</th>
                <th scope="col">Runs</th>
                <th scope="col">Mean run (bars)</th>
                <th scope="col">Mean return per bar</th>
                <th scope="col">Stdev of returns</th>
                <th scope="col">Returns</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.label}>
                  <th scope="row">{word(r.label)}</th>
                  <td>{`${String(Number((r.share * 100).toFixed(1)))}%`}</td>
                  <td>{formatCount(r.segments)}</td>
                  <td>{fixed(r.mean_duration_bars, 1)}</td>
                  <td>{returnPct(r.mean_return)}</td>
                  <td>
                    {finite(r.stdev_return)
                      ? `${(r.stdev_return * 100).toFixed(3)}%`
                      : NA}
                  </td>
                  <td>{formatCount(r.n)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="q-ev-empty">
          No bar has a {dim.name.toLowerCase()} label.
        </p>
      )}
      <p className="q-ev-note">Latest runs of one label, newest first:</p>
      <ul className="q-insight-summary" aria-label={`Latest ${dim.id} runs`}>
        {latest.length === 0 ? (
          <li>No runs: no bar had a label.</li>
        ) : (
          latest.map((s) => (
            <li key={s.start_ts}>
              {`${word(s.label)}: ${formatBarTime(s.start_ts, tf)} to ${formatBarTime(s.end_ts, tf)}, ${plural(s.bars, "bar")}`}
            </li>
          ))
        )}
      </ul>
      {runs.length > LATEST_RUNS ? (
        <p className="q-ev-note">
          {`Showing the latest ${String(LATEST_RUNS)} of ${formatCount(runs.length)} runs${runs.length >= ENGINE_RUNS ? " (the most the engine sends)" : ""}.`}
        </p>
      ) : null}
    </section>
  );
}
