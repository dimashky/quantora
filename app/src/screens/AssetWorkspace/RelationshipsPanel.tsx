/**
 * The Relationships tab: how the open instrument's returns moved with up to five others the
 * user chose, as text first. Each pair is a sentence ("X and Y: correlation 0.82 over 1,420
 * aligned daily returns"), then the matrix as a table (Pearson, and the rank form), the bars
 * each instrument gave, the pair block (the open instrument against the first one chosen:
 * beta, R², how the correlation was lately against before, with intervals), a rolling line
 * with its values as a table, and the engine's notes.
 *
 * Correlation here is association in this sample and timeframe: it is never written as one
 * thing moving another, and nothing is said about what follows. Colour is never a cue: every
 * number is written. A missing number reads "n/a".
 */

import { RotateCw } from "lucide-react";
import { useEffect, useId, useRef } from "react";

import { LoadingStatus } from "../../shared/Activity";
import { Button } from "../../design/primitives";
import type { Timeframe } from "../../engine/bars";
import type { Instrument } from "./data";
import { formatCount } from "./format";
import { chosenComparisons } from "./comparisons";
import { MAX_COMPARE } from "./layout";
import { RollingCorrChart } from "./RollingCorrChart";
import type {
  RelationshipsResponse,
  UseRelationships,
} from "./useRelationships";

export interface RelationshipsPanelProps {
  result: UseRelationships;
  /** The open instrument. */
  base: Instrument | undefined;
  /** The instruments that can be chosen (the open one is left out here). */
  candidates: readonly Instrument[];
  /** The chosen instrument ids, in the order chosen (the first is the benchmark). */
  selected: readonly number[];
  onSelected: (ids: number[]) => void;
  tf: Timeframe;
}

const NA = "n/a";

type Pair = RelationshipsResponse["pair"];
type WindowCorr = Pair["recent"];

function num(v: number | null | undefined, digits = 2): string {
  return v === null || v === undefined || !Number.isFinite(v)
    ? NA
    : v.toFixed(digits);
}

function signed(v: number | null | undefined): string {
  return v === null || v === undefined || !Number.isFinite(v)
    ? NA
    : `${v >= 0 ? "+" : "-"}${Math.abs(v).toFixed(2)}`;
}

/** A per-bar log return, in percent. */
function pct(v: number | null | undefined, digits = 3): string {
  return v === null || v === undefined || !Number.isFinite(v)
    ? NA
    : `${(v * 100).toFixed(digits)}%`;
}

/** What one return is, in words: "daily", "weekly", "monthly" or the timeframe itself. */
function returnWord(tf: Timeframe): string {
  if (tf === "1D") return "daily";
  if (tf === "1W") return "weekly";
  if (tf === "1M") return "monthly";
  return tf;
}

function interval(w: WindowCorr): string {
  return w.lo === null || w.hi === null ? NA : `${num(w.lo)} to ${num(w.hi)}`;
}

export function RelationshipsPanel(props: RelationshipsPanelProps) {
  const { result, base, candidates, selected, onSelected, tf } = props;
  const chosen = chosenComparisons(selected, candidates, base?.id);
  return (
    <div className="q-stats">
      <PickerBlock
        base={base}
        candidates={candidates}
        chosen={chosen}
        onSelected={onSelected}
      />
      <Body {...props} chosen={chosen} result={result} tf={tf} />
    </div>
  );
}

function Body({
  result,
  base,
  chosen,
  tf,
}: RelationshipsPanelProps & { chosen: readonly Instrument[] }) {
  if (result.state === "idle" || chosen.length === 0) return null;
  if (result.state === "loading")
    return (
      <LoadingStatus
        className="q-ev-empty q-stats-block"
        label="Comparing returns..."
      />
    );
  if (result.state === "error") {
    const hint = (result.error as { hint?: string | null }).hint;
    return (
      <div className="q-ev-error q-stats-block" role="alert">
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
  return (
    <Result
      d={result.data}
      tf={tf}
      baseSymbol={base?.symbol ?? "This instrument"}
    />
  );
}

function Result({
  d,
  tf,
  baseSymbol,
}: {
  d: RelationshipsResponse;
  tf: Timeframe;
  baseSymbol: string;
}) {
  const names = d.per_instrument.map((p) => p.symbol);
  const nameAt = (i: number) => names[i] ?? (i === 0 ? baseSymbol : NA);
  const word = returnWord(tf);
  const row0 = d.matrix[0] ?? [];
  const benchmark =
    d.per_instrument.find((p) => p.instrument_id === d.pair.benchmark_id)
      ?.symbol ?? NA;
  const pairLabel = `${nameAt(0)} against ${benchmark}`;
  return (
    <>
      <section className="q-stats-block" aria-labelledby="q-rel-read">
        <h3 id="q-rel-read" className="q-stats-heading">
          Correlation with each
        </h3>
        <ul className="q-insight-summary" aria-label="Correlation by pair">
          {d.per_instrument.slice(1).map((p, j) => (
            <li key={p.instrument_id}>
              {`${nameAt(0)} and ${p.symbol}: correlation ${num(row0[j + 1])} over ${formatCount(d.n)} aligned ${word} returns`}
            </li>
          ))}
        </ul>
        <p className="q-ev-note">
          Log returns of the bars the instruments share, between consecutive
          shared bars; {formatCount(d.aligned_bars)} shared bars in all.
        </p>
      </section>

      <section className="q-stats-block" aria-labelledby="q-rel-matrix">
        <h3 id="q-rel-matrix" className="q-stats-heading">
          Matrix
        </h3>
        <Matrix label="Correlation matrix" names={names} values={d.matrix} />
        <Matrix
          label="Rank correlation matrix"
          names={names}
          values={d.spearman}
        />
        <table
          className="q-stats-table q-workspace-table"
          aria-label="Bars used"
        >
          <thead>
            <tr>
              <th scope="col">Instrument</th>
              <th scope="col">Bars read</th>
              <th scope="col">Not shared by all</th>
            </tr>
          </thead>
          <tbody>
            {d.per_instrument.map((p) => (
              <tr key={p.instrument_id}>
                <th scope="row">{p.symbol}</th>
                <td>{formatCount(p.bars)}</td>
                <td>{formatCount(p.dropped)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <PairBlock pair={d.pair} label={pairLabel} />

      <section className="q-stats-block" aria-labelledby="q-rel-rolling">
        <h3 id="q-rel-rolling" className="q-stats-heading">
          Rolling correlation
        </h3>
        <RollingCorrChart
          points={d.pair.rolling}
          window={d.pair.window}
          tf={tf}
          pairLabel={`${nameAt(0)} and ${benchmark}`}
        />
      </section>

      <section className="q-stats-block" aria-labelledby="q-rel-how">
        <h3 id="q-rel-how" className="q-stats-heading">
          How this was calculated
        </h3>
        <ul className="q-stats-notes">
          {d.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
          <li>
            Correlations differ by timeframe and by date range; this is the
            range of the bars on the chart, at {tf}.
          </li>
        </ul>
      </section>
    </>
  );
}

function Matrix({
  label,
  names,
  values,
}: {
  label: string;
  names: readonly string[];
  values: readonly (readonly (number | null)[])[];
}) {
  return (
    <div
      className="q-struct-scroll"
      tabIndex={0}
      role="region"
      aria-label={`${label}, scrollable`}
    >
      <table
        className="q-stats-table q-struct-table q-workspace-table"
        aria-label={label}
      >
        <thead>
          <tr>
            <th scope="col">
              <span className="q-visually-hidden">Instrument</span>
            </th>
            {names.map((n) => (
              <th key={n} scope="col">
                {n}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {names.map((n, i) => (
            <tr key={n}>
              <th scope="row">{n}</th>
              {names.map((m, j) => (
                <td key={m}>{num(values[i]?.[j])}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Fact({ term, value }: { term: string; value: string }) {
  return (
    <div className="q-stats-fact">
      <dt>{term}</dt>
      <dd data-na={value === NA ? "" : undefined}>{value}</dd>
    </div>
  );
}

function PairBlock({ pair, label }: { pair: Pair; label: string }) {
  const id = useId();
  const rows: [string, WindowCorr][] = [
    [`Recent (latest ${String(pair.window)} returns)`, pair.recent],
    [`Before (the ${String(pair.window)} returns earlier)`, pair.prior],
    ["Whole range", pair.full],
  ];
  return (
    <section className="q-stats-block" aria-labelledby={id}>
      <h3 id={id} className="q-stats-heading">
        {label}
      </h3>
      <dl className="q-stats-facts">
        <Fact term="Correlation" value={num(pair.corr)} />
        <Fact term="Beta" value={num(pair.beta)} />
        <Fact term="R²" value={num(pair.r2)} />
        <Fact term="Alpha per bar" value={pct(pair.alpha_per_bar)} />
        <Fact term="Residual stdev per bar" value={pct(pair.residual_stdev)} />
      </dl>
      <p className="q-ev-note">
        Beta is the slope of the first instrument's returns on the second's in
        this sample. These numbers describe how returns moved together in the
        past; it is not causation.
      </p>
      <div
        className="q-struct-scroll"
        tabIndex={0}
        role="region"
        aria-label="Correlation, recent and before, scrollable"
      >
        <table
          className="q-stats-table q-struct-table q-stacked q-workspace-table"
          aria-label="Correlation, recent and before"
        >
          <thead>
            <tr>
              <th scope="col">Period</th>
              <th scope="col">Correlation</th>
              <th scope="col">95% interval</th>
              <th scope="col">Returns</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(([name, w]) => (
              <tr key={name}>
                <th scope="row">{name}</th>
                <td>{num(w.corr)}</td>
                <td>{interval(w)}</td>
                <td>{formatCount(w.n)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="q-stats-breakout-line">
        Recent minus before: {signed(pair.change)}
      </p>
      <p className="q-ev-note">
        The intervals assume independent returns, which returns often are not,
        so they overstate certainty. A window with too few returns shows n/a.
      </p>
    </section>
  );
}

function PickerBlock({
  base,
  candidates,
  chosen,
  onSelected,
}: {
  base: Instrument | undefined;
  candidates: readonly Instrument[];
  chosen: readonly Instrument[];
  onSelected: (ids: number[]) => void;
}) {
  const selectId = useId();
  const selectRef = useRef<HTMLSelectElement>(null);
  const lastRemove = useRef<HTMLButtonElement>(null);
  const focusAfter = useRef<"select" | "remove" | null>(null);
  const name = base?.symbol ?? "this instrument";
  const ids = chosen.map((i) => i.id);
  const options = candidates
    .filter((i) => i.id !== base?.id && !ids.includes(i.id))
    .sort((a, b) => a.symbol.localeCompare(b.symbol));
  const full = chosen.length >= MAX_COMPARE;
  const nothingElse =
    chosen.length === 0 && candidates.every((i) => i.id === base?.id);

  // Keep the keyboard where it was: on the picker for the next choice, on a button when
  // the picker closes at the limit, and back on the picker once one is removed.
  useEffect(() => {
    const where = focusAfter.current;
    focusAfter.current = null;
    if (where === "select") selectRef.current?.focus();
    else if (where === "remove") lastRemove.current?.focus();
  }, [chosen.length]);

  return (
    <section className="q-stats-block" aria-labelledby={`${selectId}-h`}>
      <h3 id={`${selectId}-h`} className="q-stats-heading">
        Compare with
      </h3>
      {chosen.length === 0 ? (
        nothingElse ? (
          <p className="q-ev-empty">
            There are no other instruments to compare {name} with. Add a symbol
            to a watchlist first.
          </p>
        ) : (
          <p className="q-ev-empty">
            {`Choose up to ${String(MAX_COMPARE)} other instruments to compare ${name} with. Nothing is calculated until you choose one.`}
          </p>
        )
      ) : (
        <ul
          className="q-compare-list"
          aria-label={`Instruments compared with ${name}`}
        >
          {chosen.map((i, at) => (
            <li key={i.id} className="q-compare-item">
              <span>{i.symbol}</span>
              <button
                ref={at === chosen.length - 1 ? lastRemove : undefined}
                type="button"
                className="q-compare-remove q-press"
                aria-label={`Remove ${i.symbol}`}
                onClick={() => {
                  focusAfter.current = "select";
                  onSelected(ids.filter((id) => id !== i.id));
                }}
              >
                <span aria-hidden="true">×</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {nothingElse ? null : (
        <div className="q-compare-add">
          <label htmlFor={selectId} className="q-compare-label">
            Add an instrument to compare
          </label>
          <select
            id={selectId}
            ref={selectRef}
            className="q-compare-select"
            value=""
            disabled={full}
            onChange={(e) => {
              const id = Number(e.target.value);
              if (!Number.isInteger(id) || ids.includes(id) || full) return;
              focusAfter.current =
                ids.length + 1 >= MAX_COMPARE ? "remove" : "select";
              onSelected([...ids, id]);
            }}
          >
            <option value="">Choose an instrument</option>
            {options.map((i) => (
              <option key={i.id} value={String(i.id)}>
                {i.symbol}
              </option>
            ))}
          </select>
        </div>
      )}
      {full ? (
        <p className="q-ev-note">
          {`${String(MAX_COMPARE)} instruments is the most that can be compared at once. Remove one to choose another.`}
        </p>
      ) : null}
    </section>
  );
}
