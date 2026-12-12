/**
 * The Structure tab: the support and resistance levels drawn on the chart, as text. Each
 * level has its price, its band, how many pivots touched it, which side of price it is on,
 * how often price tested it and what happened, and when it was first and last touched.
 *
 * Levels are calculated from past pivots. The history column describes this instrument's
 * past and is never presented as a forecast. Colour is never the only cue: the side is
 * written out. A missing number reads "n/a".
 */

import { RotateCw } from "lucide-react";
import type { ReactNode } from "react";

import { LoadingStatus } from "../../shared/Activity";
import { Button } from "../../design/primitives";
import type { Timeframe } from "../../engine/bars";
import {
  formatBarTime,
  formatCount,
  formatDate,
  formatPrice,
  plural,
} from "./format";
import { PatternKinds, type PatternKindsProps } from "./PatternKinds";
import { KIND_NAMES } from "./patternLines";
import type { LevelsResponse, UseLevels } from "./useLevels";
import {
  PATTERN_HORIZON,
  type PatternsResponse,
  type UsePatterns,
} from "./usePatterns";

export interface StructurePanelProps {
  /** Whether the toolbar's Structure toggle is on for this dataset. */
  on: boolean;
  levels: UseLevels;
  /** Decimal places for prices; sized from the levels when absent. */
  precision?: number;
  /** The Patterns section: whether its toolbar toggle is on, and what it asked for. */
  patterns?: {
    on: boolean;
    result: UsePatterns;
    /** The dataset's timeframe, for the times of intraday patterns. */
    tf?: Timeframe;
    /** The kind switches. Without them every kind is looked for and no switches show. */
    kinds?: PatternKindsProps;
  };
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
  return `tested ${count(l.tests)} ${l.tests === 1 ? "time" : "times"}, held ${count(l.held)}, broke ${count(l.broke)}`;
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

function LevelsBlock({
  levels,
  precision,
}: {
  levels: UseLevels;
  precision: number | undefined;
}) {
  if (levels.state === "idle")
    return <p className="q-ev-empty">No bars to calculate from.</p>;
  if (levels.state === "loading")
    return (
      <LoadingStatus
        className="q-ev-empty"
        label="Calculating support and resistance for the bars on the chart..."
      />
    );
  if (levels.state === "error") {
    const hint = (levels.error as { hint?: string | null }).hint;
    return (
      <div className="q-ev-error" role="alert">
        <p>{levels.error.message}</p>
        {hint ? <p className="q-ev-note">{hint}</p> : null}
        <Button
          icon={RotateCw}
          variant="default"
          size="compact"
          onClick={levels.retry}
        >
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
    <>
      <section className="q-stats-block" aria-labelledby="q-structure-levels">
        <h3 id="q-structure-levels" className="q-stats-heading">
          Levels
        </h3>
        <p className="q-ev-note">
          {plural(d.pivots.highs, "pivot high")} and{" "}
          {plural(d.pivots.lows, "pivot low")} confirmed in this range.
        </p>
        {d.levels.length > 0 && (
          <p className="q-ev-note">
            Bands are drawn with hindsight. History describes how each band held
            up on this instrument.
          </p>
        )}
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
              className="q-stats-table q-struct-table q-stacked q-workspace-table"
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
                    <th scope="row">{price(l.price, places)}</th>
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
    </>
  );
}

type Detection = PatternsResponse["detections"][number];
type HistoryRow = PatternsResponse["history"][number];

const KIND_ORDER = Object.keys(KIND_NAMES);

/** `Double top`: the kind's name with a capital. */
function kindName(kind: string): string {
  const name = (KIND_NAMES as Record<string, string | undefined>)[kind] ?? kind;
  return name.charAt(0).toUpperCase() + name.slice(1);
}

const STATUS: Record<string, string> = {
  confirmed: "Confirmed",
  unconfirmed: "Unconfirmed",
  pending: "Pending",
};

/** The side whose line the rule watches for a close, never what will happen. */
const DIRECTION: Record<string, string> = {
  down: "Down",
  up: "Up",
  either: "Either side",
};

function number(v: number | null | undefined, digits: number): string | null {
  return v === null || v === undefined || !Number.isFinite(v)
    ? null
    : v.toFixed(digits);
}

function atr(v: number | null | undefined): string {
  const t = number(v, 1);
  return t === null ? NA : `${t} ATR`;
}

function outcome(d: Detection): string {
  switch (d.outcome) {
    case "followed":
    case "opposed":
    case "neither":
      return `${d.outcome.charAt(0).toUpperCase()}${d.outcome.slice(1)} within ${String(PATTERN_HORIZON)} bars`;
    case "pending":
      return "Pending (the bars after confirmation are not all in yet)";
    default:
      return NA;
  }
}

/**
 * The numbers a detection carries, in words. The engine's `detail` is a bag of optional
 * numbers (a double top has a height, a channel has an R-squared), so each is shown only
 * when it is there.
 */
function detail(d: Detection, places: number): string {
  const parts: string[] = [];
  if (d.neckline) {
    const a = price(d.neckline.price0, places);
    const b = price(d.neckline.price1, places);
    parts.push(a === b ? `neckline ${a}` : `neckline ${a} to ${b}`);
  }
  const x = d.detail as Record<string, number | null | undefined>;
  const n = x.n;
  if (n !== null && n !== undefined && Number.isFinite(n))
    parts.push(plural(n, "bar"));
  const height = number(x.height_atr, 1);
  if (height !== null) parts.push(`height ${height} ATR`);
  const r2 = number(x.r2, 2);
  if (r2 !== null) parts.push(`R² ${r2}`);
  const slope = number(x.slope_atr_per_bar, 2);
  if (slope !== null) parts.push(`slope ${slope} ATR per bar`);
  const start = number(x.start_width_atr, 1);
  const end = number(x.end_width_atr, 1);
  if (start !== null && end !== null)
    parts.push(`${start} ATR wide at the start, ${end} at the end`);
  const pole = number(x.pole_atr, 1);
  if (pole !== null) parts.push(`pole ${pole} ATR`);
  if (x.breakout === 1) parts.push("broke out up");
  else if (x.breakout === -1) parts.push("broke out down");
  return parts.length === 0 ? NA : parts.join("; ");
}

function patternPlaces(detections: readonly Detection[]): number {
  const prices = detections.flatMap((d) =>
    d.neckline
      ? [{ price: d.neckline.price0 }, { price: d.neckline.price1 }]
      : [],
  );
  return sizePrecision(prices as unknown as readonly Level[]);
}

function PatternsBlock({
  result,
  tf,
  kinds,
}: {
  result: UsePatterns;
  tf: Timeframe | undefined;
  /** The kinds that are on: anything else in the answer is not listed. */
  kinds: readonly string[] | undefined;
}) {
  if (result.state === "idle")
    return <p className="q-ev-empty">No bars to look for patterns in.</p>;
  if (result.state === "loading")
    return (
      <LoadingStatus
        className="q-ev-empty"
        label="Looking for chart patterns in the bars on the chart..."
      />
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
  const on = kinds === undefined ? null : new Set(kinds);
  const d = on
    ? {
        ...result.data,
        detections: result.data.detections.filter((p) => on.has(p.kind)),
        history: result.data.history.filter((h) => on.has(h.kind)),
        rules: Object.fromEntries(
          Object.entries(result.data.rules).filter(([k]) => on.has(k)),
        ),
      }
    : result.data;
  const when = (ts: number | null | undefined) =>
    ts === null || ts === undefined || !Number.isFinite(ts)
      ? NA
      : tf
        ? formatBarTime(ts, tf)
        : formatDate(ts);
  const places = patternPlaces(d.detections);
  const seen = d.history.filter((h) => h.count > 0);
  const ruleKinds = [
    ...KIND_ORDER.filter((k) => k in d.rules),
    ...Object.keys(d.rules).filter((k) => !KIND_ORDER.includes(k)),
  ];
  const notes: ReactNode[] = (d.evidence.notes ?? []).map((n) => (
    <li key={n}>{n}</li>
  ));
  const horizon = String(PATTERN_HORIZON);
  return (
    <>
      <section className="q-stats-block" aria-labelledby="q-structure-patterns">
        <h3 id="q-structure-patterns" className="q-stats-heading">
          Patterns
        </h3>
        {d.detections.length === 0 ? (
          <p className="q-ev-empty">
            No chart patterns met the rules in this range
          </p>
        ) : (
          <>
            <p className="q-ev-note">
              {plural(d.detections.length, "pattern")} in this range, most
              recent first
              {d.detections.length >= 40 ? " (the 40 most recent)" : ""}. The
              side is the one each rule watches for a close through its line; it
              is not a forecast.
            </p>
            <div
              className="q-struct-scroll"
              tabIndex={0}
              role="region"
              aria-label="Chart patterns found, scrollable"
            >
              <table
                className="q-stats-table q-struct-table q-stacked q-workspace-table"
                aria-label="Chart patterns found"
              >
                <thead>
                  <tr>
                    <th scope="col">Pattern</th>
                    <th scope="col">Status</th>
                    <th scope="col">Side the rule watches</th>
                    <th scope="col">From</th>
                    <th scope="col">To</th>
                    <th scope="col">Confirmed</th>
                    <th scope="col">Outcome</th>
                    <th scope="col">Favourable move</th>
                    <th scope="col">Adverse move</th>
                    <th scope="col">Detail</th>
                  </tr>
                </thead>
                <tbody>
                  {d.detections.map((p) => (
                    <tr key={p.id}>
                      <td>{kindName(p.kind)}</td>
                      <td>{STATUS[p.status] ?? p.status}</td>
                      <td>{DIRECTION[p.direction] ?? p.direction}</td>
                      <td>{when(p.start_ts)}</td>
                      <td>{when(p.end_ts)}</td>
                      <td>{when(p.confirmed_ts)}</td>
                      <td className="q-struct-history">{outcome(p)}</td>
                      <td>{atr(p.favourable_atr)}</td>
                      <td>{atr(p.adverse_atr)}</td>
                      <td className="q-struct-history">{detail(p, places)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
        {seen.length > 0 ? (
          <>
            <p className="q-ev-note">
              Patterns of each kind in this range: followed / opposed / neither
              within {horizon} bars on this instrument (measured history, not a
              forecast). Followed means the close moved 1 ATR the way the rule
              names (for ranges, channels and symmetrical triangles, the
              breakout side) before it moved 1 ATR the other way, counted from
              the close that confirmed the pattern. A triangle, wedge, flag or
              pennant whose other line broke first is never confirmed; it is
              counted in the last column, not in the outcomes.
            </p>
            <div
              className="q-struct-scroll"
              tabIndex={0}
              role="region"
              aria-label="Pattern history on this instrument, scrollable"
            >
              <table
                className="q-stats-table q-struct-table q-stacked q-workspace-table"
                aria-label="Pattern history on this instrument"
              >
                <thead>
                  <tr>
                    <th scope="col">Pattern</th>
                    <th scope="col">Seen</th>
                    <th scope="col">{`Outcome within ${horizon} bars`}</th>
                    <th scope="col">Pending</th>
                    <th scope="col">Broke the other way</th>
                    <th scope="col">Median moves</th>
                  </tr>
                </thead>
                <tbody>
                  {seen.map((h: HistoryRow) => (
                    <tr key={h.kind}>
                      <td>
                        {kindName(h.kind)}
                        {h.small_sample ? (
                          <span className="q-ev-note q-struct-warn">
                            {`Small sample: ${count(h.classified)} classified, fewer than 20. Read the counts with care.`}
                          </span>
                        ) : null}
                        {h.kind === "channel" ? (
                          <span className="q-ev-note q-struct-warn">
                            On a random walk the channel rule still fits about
                            12% of the bars at k=5 and 23% at k=2, so read this
                            row as a base rate, not as an edge.
                          </span>
                        ) : null}
                      </td>
                      <td>{count(h.count)}</td>
                      <td className="q-struct-history">{`followed ${count(h.followed)}, opposed ${count(h.opposed)}, neither ${count(h.neither)} (of ${count(h.classified)} classified)`}</td>
                      <td>{`${count(h.pending)} pending`}</td>
                      <td>{`${count(h.broke_other_way)} broke the other line first`}</td>
                      <td className="q-struct-history">{`favourable ${atr(h.median_favourable_atr)}, adverse ${atr(h.median_adverse_atr)}`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        ) : null}
      </section>
      <section className="q-stats-block" aria-labelledby="q-structure-rules">
        <h3 id="q-structure-rules" className="q-stats-heading">
          How patterns are found
        </h3>
        <dl className="q-struct-rules">
          {ruleKinds.map((k) => (
            <div key={k}>
              <dt>{kindName(k)}</dt>
              <dd>{d.rules[k]}</dd>
            </div>
          ))}
        </dl>
        <ul className="q-stats-notes">
          {notes}
          <li>
            A pattern is a description of past price drawn by a fixed numeric
            rule. Its name does not say what price does next.
          </li>
        </ul>
      </section>
    </>
  );
}

export function StructurePanel({
  on,
  levels,
  precision,
  patterns,
}: StructurePanelProps) {
  const patternsOn = patterns?.on ?? false;
  if (!on && !patternsOn)
    return (
      <p className="q-ev-empty">
        Structure is off. Turn on Structure in the toolbar to calculate support
        and resistance levels for this dataset, or Patterns to list chart
        patterns.
      </p>
    );
  return (
    <div className="q-stats">
      {on ? <LevelsBlock levels={levels} precision={precision} /> : null}
      {patterns && patternsOn && patterns.kinds ? (
        <section className="q-stats-block" aria-labelledby="q-structure-kinds">
          <h3 id="q-structure-kinds" className="q-stats-heading">
            Pattern kinds
          </h3>
          <p className="q-ev-note">
            Choose which kinds of chart pattern are looked for, listed and drawn
            on this instrument.
          </p>
          <PatternKinds {...patterns.kinds} />
        </section>
      ) : null}
      {patterns && patternsOn ? (
        patterns.kinds?.enabled.length === 0 ? (
          <p className="q-ev-empty">
            No pattern kinds are switched on. Switch one on above to look for
            patterns.
          </p>
        ) : (
          <PatternsBlock
            result={patterns.result}
            tf={patterns.tf}
            kinds={patterns.kinds?.enabled}
          />
        )
      ) : null}
    </div>
  );
}
