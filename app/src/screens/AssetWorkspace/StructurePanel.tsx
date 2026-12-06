/**
 * The Structure tab: the support and resistance levels drawn on the chart, as text. Each
 * level has its price, its band, how many pivots touched it, which side of price it is on,
 * how often price tested it and what happened, and when it was first and last touched.
 *
 * Levels are calculated from past pivots. The history column describes this instrument's
 * past and is never presented as a forecast. Colour is never the only cue: the side is
 * written out. A missing number reads "n/a".
 */

import type { ReactNode } from "react";

import { Button } from "../../design/primitives";
import { formatCount, formatDate, formatPrice, plural } from "./format";
import type { LevelsResponse, UseLevels } from "./useLevels";

export interface StructurePanelProps {
  /** Whether the toolbar's Structure toggle is on for this dataset. */
  on: boolean;
  levels: UseLevels;
  /** Decimal places for prices; sized from the levels when absent. */
  precision?: number;
}

const NA = "n/a";

type Level = LevelsResponse["levels"][number];

const SIDE: Record<string, string> = {
  support: "Support",
  resistance: "Resistance",
  at: "At price",
};

function price(v: number | null | undefined, precision: number): string {
  return v === null || v === undefined || !Number.isFinite(v)
    ? NA
    : formatPrice(v, precision);
}

function day(ts: number | null | undefined): string {
  return ts === null || ts === undefined || !Number.isFinite(ts)
    ? NA
    : formatDate(ts);
}

function count(v: number | null | undefined): string {
  return v === null || v === undefined || !Number.isFinite(v)
    ? NA
    : formatCount(v);
}

function history(l: Level): string {
  return `tested ${count(l.tests)} ${l.tests === 1 ? "time" : "times"}; held ${count(l.held)}, broke ${count(l.broke)} (history on this instrument, band drawn with hindsight; not a forecast)`;
}

/** Enough decimals for the smallest level price. */
function sizePrecision(levels: readonly Level[]): number {
  const sample = levels
    .map((l) => l.price)
    .filter((p) => Number.isFinite(p) && p !== 0)
    .reduce<number | undefined>(
      (m, p) => (m === undefined ? Math.abs(p) : Math.min(m, Math.abs(p))),
      undefined,
    );
  if (sample === undefined || sample >= 1) return 2;
  return Math.min(8, Math.max(2, 1 - Math.floor(Math.log10(sample)) + 2));
}

export function StructurePanel({ on, levels, precision }: StructurePanelProps) {
  if (!on)
    return (
      <p className="q-ev-empty">
        Structure is off. Turn on Structure in the toolbar to calculate support
        and resistance levels for this dataset.
      </p>
    );
  if (levels.state === "idle")
    return <p className="q-ev-empty">No bars to calculate from.</p>;
  if (levels.state === "loading")
    return (
      <p className="q-ev-empty" role="status">
        Calculating support and resistance for the bars on the chart...
      </p>
    );
  if (levels.state === "error") {
    const hint = (levels.error as { hint?: string | null }).hint;
    return (
      <div className="q-ev-error" role="alert">
        <p>{levels.error.message}</p>
        {hint ? <p className="q-ev-note">{hint}</p> : null}
        <Button variant="quiet" onClick={levels.retry}>
          Try again
        </Button>
      </div>
    );
  }
  const d = levels.data;
  const places = precision ?? sizePrecision(d.levels);
  const notes: ReactNode[] = (d.evidence.notes ?? []).map((n) => (
    <li key={n}>{n}</li>
  ));
  return (
    <div className="q-stats">
      <section className="q-stats-block" aria-labelledby="q-structure-levels">
        <h3 id="q-structure-levels" className="q-stats-heading">
          Levels
        </h3>
        <p className="q-ev-note">
          {plural(d.pivots.highs, "pivot high")} and{" "}
          {plural(d.pivots.lows, "pivot low")} confirmed in this range.
        </p>
        {d.levels.length === 0 ? (
          <p className="q-ev-empty">
            No levels met the touch rule in this range
          </p>
        ) : (
          <div
            className="q-struct-scroll"
            tabIndex={0}
            role="region"
            aria-label="Support and resistance levels, scrollable"
          >
            <table
              className="q-stats-table q-struct-table"
              aria-label="Support and resistance levels"
            >
              <thead>
                <tr>
                  <th scope="col">Level</th>
                  <th scope="col">Band</th>
                  <th scope="col">Touches</th>
                  <th scope="col">Side</th>
                  <th scope="col">History</th>
                  <th scope="col">First touch</th>
                  <th scope="col">Last touch</th>
                </tr>
              </thead>
              <tbody>
                {d.levels.map((l) => (
                  <tr key={`${String(l.price)}-${String(l.first_ts)}`}>
                    <td>{price(l.price, places)}</td>
                    <td>{`${price(l.band_low, places)} to ${price(l.band_high, places)}`}</td>
                    <td>{count(l.touches)}</td>
                    <td>{SIDE[l.side] ?? l.side}</td>
                    <td className="q-struct-history">{history(l)}</td>
                    <td>{day(l.first_ts)}</td>
                    <td>{day(l.last_ts)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <section className="q-stats-block" aria-labelledby="q-structure-how">
        <h3 id="q-structure-how" className="q-stats-heading">
          How this was calculated
        </h3>
        <ul className="q-stats-notes">
          {notes}
          <li>
            Calculated from open, high, low, close and volume only; there is no
            order-book data.
          </li>
        </ul>
      </section>
    </div>
  );
}
