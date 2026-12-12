/**
 * The rolling correlation of the pair as a small line from -1 to 1, with its values in a
 * table beside it. The line is a convenience: the label of the figure gives the latest,
 * lowest and highest values and the table gives every point, so nothing depends on seeing
 * the line. One series, so colour carries nothing; the axis and the latest value are text.
 * A missing value breaks the line and reads "n/a" in the table.
 */

import type { Timeframe } from "../../engine/bars";
import { formatBarTime } from "./format";
import type { RelationshipsResponse } from "./useRelationships";

type Point = RelationshipsResponse["pair"]["rolling"][number];

export interface RollingCorrChartProps {
  points: readonly Point[];
  /** The rolling length in returns. */
  window: number;
  tf: Timeframe;
  /** "BTCUSDT and ETHUSDT": what the line is about. */
  pairLabel: string;
}

const W = 300;
const H = 110;
const PAD_L = 22;
const PAD_R = 34;
const PAD_T = 6;
const PAD_B = 6;

const two = (v: number): string => v.toFixed(2);

function finite(v: number | null): v is number {
  return v !== null && Number.isFinite(v);
}

export function RollingCorrChart({
  points,
  window: length,
  tf,
  pairLabel,
}: RollingCorrChartProps) {
  if (points.length === 0)
    return (
      <p className="q-ev-empty">
        No rolling correlation: there are fewer aligned returns than the{" "}
        {length} it needs for one value.
      </p>
    );

  const values = points.map((p) => p.corr).filter(finite);
  const lastValue = points[points.length - 1]?.corr ?? null;
  const summary =
    values.length === 0
      ? "no values"
      : `${finite(lastValue) ? `latest ${two(lastValue)}, ` : ""}lowest ${two(Math.min(...values))}, highest ${two(Math.max(...values))}`;
  const label = `Rolling correlation of ${pairLabel} over ${String(length)} returns, ${String(points.length)} points from ${formatBarTime(points[0]?.ts ?? 0, tf)} to ${formatBarTime(points[points.length - 1]?.ts ?? 0, tf)}: ${summary}. The same values are in the table below.`;

  const innerW = W - PAD_L - PAD_R;
  const innerH = H - PAD_T - PAD_B;
  const x = (i: number) =>
    PAD_L +
    (points.length === 1 ? innerW / 2 : (i / (points.length - 1)) * innerW);
  const y = (v: number) => PAD_T + ((1 - v) / 2) * innerH;

  // Runs of consecutive values: a missing value starts a new run.
  let d = "";
  let open = false;
  points.forEach((p, i) => {
    if (!finite(p.corr)) {
      open = false;
      return;
    }
    d += `${open ? "L" : "M"}${x(i).toFixed(1)} ${y(p.corr).toFixed(1)}`;
    open = true;
  });
  const lastIndex = points.length - 1;

  return (
    <>
      <svg
        className="q-rolling"
        viewBox={`0 0 ${String(W)} ${String(H)}`}
        role="img"
        aria-label={label}
      >
        {[1, 0, -1].map((t) => (
          <g key={t}>
            <line
              className={t === 0 ? "q-rolling-zero" : "q-rolling-grid"}
              x1={PAD_L}
              x2={W - PAD_R}
              y1={y(t)}
              y2={y(t)}
            />
            <text
              className="q-stats-tick"
              x={PAD_L - 4}
              y={y(t) + 3}
              textAnchor="end"
            >
              {String(t)}
            </text>
          </g>
        ))}
        <path className="q-rolling-line" d={d} fill="none" />
        {finite(lastValue) ? (
          <>
            <circle
              className="q-rolling-dot"
              cx={x(lastIndex)}
              cy={y(lastValue)}
              r={2.5}
            />
            <text
              className="q-stats-tick"
              x={x(lastIndex) + 5}
              y={y(lastValue) + 3}
            >
              {two(lastValue)}
            </text>
          </>
        ) : null}
      </svg>
      <div
        className="q-struct-scroll q-rolling-values"
        tabIndex={0}
        role="region"
        aria-label="Rolling correlation values, scrollable"
      >
        <table
          className="q-stats-table q-workspace-table"
          aria-label="Rolling correlation values"
        >
          <thead>
            <tr>
              <th scope="col">Bar</th>
              <th scope="col">Correlation</th>
            </tr>
          </thead>
          <tbody>
            {points.map((p) => (
              <tr key={p.ts}>
                <th scope="row">{formatBarTime(p.ts, tf)}</th>
                <td>{finite(p.corr) ? two(p.corr) : "n/a"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
