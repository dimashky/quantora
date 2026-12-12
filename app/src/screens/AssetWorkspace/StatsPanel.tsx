/**
 * The Statistics tab: what the bars on the chart did, as numbers. Return distribution
 * (histogram with an expandable table of its values), key numbers,
 * volume by time of day (intraday only), and how past breakouts ended.
 *
 * Everything is calculated by the engine from the bars on screen, and says so. Breakout
 * counts describe the past; they are never presented as a signal. Colour is never the only
 * cue: every figure is also text.
 */

import { RotateCw } from "lucide-react";
import type { ReactNode } from "react";

import { LoadingStatus } from "../../shared/Activity";
import { Button } from "../../design/primitives";
import { formatCount } from "./format";
import type { StatsResponse, UseStats } from "./useStats";

export interface StatsPanelProps {
  stats: UseStats;
  /** What the volume-by-time slots are in: "ET" for equities, "UTC" for crypto. */
  zoneLabel: string;
  /** The breakout lookback the engine used, in bars. */
  breakoutN: number;
}

const NA = "n/a";

/** A per-bar log return as a percentage ("1.20%"); n/a when missing. */
function pct(v: number | null | undefined): string {
  return v === null || v === undefined || !Number.isFinite(v)
    ? NA
    : `${(v * 100).toFixed(2)}%`;
}

function num(v: number | null | undefined): string {
  return v === null || v === undefined || !Number.isFinite(v)
    ? NA
    : v.toFixed(2);
}

/** Minute of the local day as "09:30". */
function slotLabel(slot: number): string {
  const h = Math.floor(slot / 60);
  const m = slot % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
}

export function StatsPanel({ stats, zoneLabel, breakoutN }: StatsPanelProps) {
  if (stats.state === "idle")
    return <p className="q-ev-empty">No bars to calculate from.</p>;
  if (stats.state === "loading")
    return (
      <LoadingStatus
        className="q-ev-empty"
        label="Calculating statistics for the bars on the chart..."
      />
    );
  if (stats.state === "error") {
    const hint = (stats.error as { hint?: string | null }).hint;
    return (
      <div className="q-ev-error" role="alert">
        <p>{stats.error.message}</p>
        {hint ? <p className="q-ev-note">{hint}</p> : null}
        <Button
          icon={RotateCw}
          variant="default"
          size="compact"
          onClick={stats.retry}
        >
          Try again
        </Button>
      </div>
    );
  }
  const d = stats.data;
  return (
    <div className="q-stats">
      <ReturnsBlock returns={d.returns} />
      <BreakoutsBlock b={d.breakouts} n={breakoutN} />
      {d.volume_by_time ? (
        <VolumeByTime slots={d.volume_by_time} zoneLabel={zoneLabel} />
      ) : null}
      <section className="q-stats-block" aria-labelledby="q-stats-evidence">
        <h3 id="q-stats-evidence" className="q-stats-heading">
          How this was calculated
        </h3>
        <ul className="q-stats-notes">
          {(d.evidence.notes ?? []).map((note) => (
            <li key={note}>{note}</li>
          ))}
          <li>
            Calculated from open, high, low, close and volume only; there is no
            order-book data.
          </li>
        </ul>
      </section>
    </div>
  );
}

function Stat({ term, value }: { term: string; value: string }) {
  return (
    <div className="q-stats-fact">
      <dt>{term}</dt>
      <dd data-na={value === NA ? "" : undefined}>{value}</dd>
    </div>
  );
}

function ReturnsBlock({ returns }: { returns: StatsResponse["returns"] }) {
  const h = returns.histogram;
  return (
    <section className="q-stats-block" aria-labelledby="q-stats-returns">
      <h3 id="q-stats-returns" className="q-stats-heading">
        Returns
      </h3>
      <p className="q-ev-note">
        {formatCount(returns.count)} per-bar log returns on the chart.
      </p>
      <dl className="q-stats-facts" aria-label="Return statistics">
        <Stat term="Mean" value={pct(returns.mean)} />
        <Stat term="Standard deviation" value={pct(returns.stdev)} />
        <Stat term="Skew" value={num(returns.skew)} />
        <Stat term="Excess kurtosis" value={num(returns.excess_kurtosis)} />
        <Stat term="VaR 95%" value={pct(returns.var95)} />
        <Stat term="Expected shortfall 95%" value={pct(returns.es95)} />
      </dl>
      {h ? (
        <>
          <Histogram edges={h.edges} counts={h.counts} />
          <details className="q-histogram-details">
            <summary>Histogram values</summary>
            <HistogramTable edges={h.edges} counts={h.counts} />
          </details>
        </>
      ) : (
        <p className="q-ev-empty">
          Too few returns, or no spread in them, to draw a histogram.
        </p>
      )}
    </section>
  );
}

const W = 280;
const H = 96;

function Histogram({ edges, counts }: { edges: number[]; counts: number[] }) {
  const max = Math.max(1, ...counts);
  const lo = edges[0] ?? 0;
  const hi = edges[edges.length - 1] ?? 1;
  const span = hi - lo || 1;
  const x = (v: number) => ((v - lo) / span) * W;
  const total = counts.reduce((a, b) => a + b, 0);
  const peak = counts.indexOf(Math.max(...counts));
  return (
    <svg
      className="q-stats-hist"
      viewBox={`0 0 ${String(W)} ${String(H + 14)}`}
      role="img"
      aria-label={`Histogram of returns from ${pct(lo)} to ${pct(hi)} in ${String(counts.length)} bins, ${formatCount(total)} returns. Fullest bin ${pct(edges[peak])} to ${pct(edges[peak + 1])}. Open Histogram values to read the table.`}
    >
      {counts.map((c, i) => {
        const x0 = x(edges[i] ?? lo);
        const x1 = x(edges[i + 1] ?? hi);
        const hgt = (c / max) * H;
        return (
          <rect
            key={i}
            className="q-stats-bar"
            x={x0 + 0.5}
            y={H - hgt}
            width={Math.max(0, x1 - x0 - 1)}
            height={hgt}
          />
        );
      })}
      {lo < 0 && hi > 0 ? (
        <line
          className="q-stats-zero"
          x1={x(0)}
          x2={x(0)}
          y1={0}
          y2={H}
          strokeDasharray="3 3"
        />
      ) : null}
      <line className="q-stats-axis" x1={0} x2={W} y1={H} y2={H} />
      <text className="q-stats-tick" x={0} y={H + 11}>
        {pct(lo)}
      </text>
      <text className="q-stats-tick" x={W} y={H + 11} textAnchor="end">
        {pct(hi)}
      </text>
    </svg>
  );
}

function HistogramTable({
  edges,
  counts,
}: {
  edges: number[];
  counts: number[];
}) {
  return (
    <table
      className="q-stats-table q-workspace-table"
      aria-label="Histogram of returns, as a table"
    >
      <thead>
        <tr>
          <th scope="col">Return from</th>
          <th scope="col">to</th>
          <th scope="col">Bars</th>
        </tr>
      </thead>
      <tbody>
        {counts.map((c, i) => (
          <tr key={i}>
            <td>
              {pct(edges[i])}
              {i === 0 && " or lower"}
            </td>
            <td>
              {pct(edges[i + 1])}
              {i === counts.length - 1 && " or higher"}
            </td>
            <td>{formatCount(c)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function VolumeByTime({
  slots,
  zoneLabel,
}: {
  slots: NonNullable<StatsResponse["volume_by_time"]>;
  zoneLabel: string;
}) {
  return (
    <section className="q-stats-block" aria-labelledby="q-stats-volume">
      <h3 id="q-stats-volume" className="q-stats-heading">
        Volume by time of day
      </h3>
      <p className="q-ev-note">
        Mean volume in each slot, relative to the mean over the whole range
        (1.00 is typical). Times are {zoneLabel}.
      </p>
      {slots.length === 0 ? (
        <p className="q-ev-empty">No volume to compare.</p>
      ) : (
        <table
          className="q-stats-table q-workspace-table"
          aria-label="Volume by time of day"
        >
          <thead>
            <tr>
              <th scope="col">Time</th>
              <th scope="col">Relative volume</th>
              <th scope="col">Bars</th>
            </tr>
          </thead>
          <tbody>
            {slots.map((s) => (
              <tr key={s.slot}>
                <td>{`${slotLabel(s.slot)} ${zoneLabel}`}</td>
                <td>{num(s.mean_rel_volume)}</td>
                <td>{formatCount(s.bars)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function BreakoutsBlock({
  b,
  n,
}: {
  b: StatsResponse["breakouts"];
  n: number;
}): ReactNode {
  const total = b.count_up + b.count_down;
  const reversed = b.reversed_up + b.reversed_down;
  return (
    <section className="q-stats-block" aria-labelledby="q-stats-breakouts">
      <h3 id="q-stats-breakouts" className="q-stats-heading">
        Breakouts
      </h3>
      <p className="q-stats-breakout-line">
        {`${formatCount(total)} breakouts; ${formatCount(reversed)} reversed within ${formatCount(n)} bars (evidence of past behaviour, not a forecast)`}
      </p>
      <dl className="q-stats-facts" aria-label="Breakout details">
        <Stat
          term="Up"
          value={`${formatCount(b.count_up)} (${formatCount(b.reversed_up)} reversed)`}
        />
        <Stat
          term="Down"
          value={`${formatCount(b.count_down)} (${formatCount(b.reversed_down)} reversed)`}
        />
        <Stat
          term="Relative volume, held"
          value={num(b.median_rel_volume_held)}
        />
        <Stat
          term="Relative volume, reversed"
          value={num(b.median_rel_volume_reversed)}
        />
      </dl>
      <p className="q-ev-note">
        A breakout is a close beyond the previous {formatCount(n)} bars&apos;
        high or low. Breakouts with fewer than {formatCount(n)} bars after them
        are counted, but not as held or reversed. Relative volume is the median
        across them.
      </p>
    </section>
  );
}
