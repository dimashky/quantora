/** The scan request: preset, universe, timeframe, conditions, sort, benchmark, Run. */

import { ChevronDown, ScanSearch } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

import { Button } from "../../design/primitives";
import type { Timeframe } from "../../engine/bars";
import type { components } from "../../engine/schema";
import { ConditionsEditor } from "./ConditionsEditor";
import {
  type Draft,
  draftFrom,
  problems as findProblems,
  toConditions,
  usesBenchmark,
} from "./drafts";
import { PRESETS } from "./presets";

type FeatureDef = components["schemas"]["FeatureDef"];
type ScanBody = components["schemas"]["ScanBody"];

const TIMEFRAMES: readonly Timeframe[] = [
  "1m",
  "5m",
  "15m",
  "30m",
  "1h",
  "4h",
  "1D",
  "1W",
  "1M",
];

export interface ScanFormProps {
  features: readonly FeatureDef[];
  watchlists: readonly { id: number; name: string }[];
  instruments: readonly { id: number; symbol: string }[];
  /** A scan is active (or being sent): Run waits. */
  busy: boolean;
  initialConfig?: ScanBody | undefined;
  onRun: (body: ScanBody) => void;
}

export function ScanForm({
  features,
  watchlists,
  instruments,
  busy,
  initialConfig,
  onRun,
}: ScanFormProps) {
  const helpId = useId();
  const presetField = useRef<HTMLSelectElement>(null);
  const [preset, setPreset] = useState("");
  const [universe, setUniverse] = useState(
    initialConfig?.universe.kind === "watchlist"
      ? String(initialConfig.universe.id)
      : "all",
  );
  const [tf, setTf] = useState<Timeframe>(initialConfig?.tf ?? "1D");
  const [adjust, setAdjust] = useState<ScanBody["adjust"]>(
    initialConfig?.adjust ?? "split",
  );
  const [sessions, setSessions] = useState<ScanBody["sessions"]>(
    initialConfig?.sessions ?? "all",
  );
  const [drafts, setDrafts] = useState<Draft[]>(
    () =>
      initialConfig?.conditions.map(draftFrom) ?? [
        draftFrom({ feature: "rel_volume", op: ">=" }),
      ],
  );
  const [sort, setSort] = useState(initialConfig?.sort ?? "");
  const [sortDir, setSortDir] = useState<"asc" | "desc" | "">(
    initialConfig?.sort_dir ?? "",
  );
  const [benchmark, setBenchmark] = useState<number | null>(
    initialConfig?.benchmark_id ?? null,
  );

  const needsBenchmark = usesBenchmark(drafts, sort);
  const problems = findProblems(drafts, sort, benchmark);
  const missingWatchlist =
    universe !== "all" && !watchlists.some((w) => String(w.id) === universe);
  if (missingWatchlist) problems.push("Choose an available universe.");
  const missingBenchmark =
    needsBenchmark &&
    benchmark !== null &&
    !instruments.some((i) => i.id === benchmark);
  if (missingBenchmark) problems.push("Choose an available benchmark.");
  const canRun = !busy && problems.length === 0;
  useEffect(() => {
    if (initialConfig) presetField.current?.focus();
  }, [initialConfig]);

  const submit = () => {
    if (!canRun) return;
    onRun({
      universe:
        universe === "all"
          ? { kind: "all", id: null }
          : { kind: "watchlist", id: Number(universe) },
      tf,
      adjust,
      sessions,
      conditions: toConditions(drafts),
      sort: sort === "" ? null : sort,
      ...(sortDir !== "" ? { sort_dir: sortDir } : {}),
      benchmark_id: needsBenchmark ? benchmark : null,
    });
  };

  return (
    <form
      className="q-scan-form"
      aria-label="Scan settings"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <div className="q-scan-form-title">
        <h2 className="q-scan-heading q-workspace-heading">Scan setup</h2>
        <p className="q-scan-quiet">Screen your local market data.</p>
      </div>
      <label className="q-scan-field">
        <span className="q-scan-label">Preset</span>
        <select
          className="q-scan-input q-input"
          ref={presetField}
          value={preset}
          onChange={(e) => {
            setPreset(e.target.value);
            const p = PRESETS.find((x) => x.id === e.target.value);
            if (p) setDrafts(p.conditions.map((c) => draftFrom(c)));
          }}
        >
          <option value="">Custom</option>
          {PRESETS.map((p) => (
            <option key={p.id} value={p.id}>
              {p.label}
            </option>
          ))}
        </select>
      </label>
      <div className="q-scan-fields">
        <label className="q-scan-field">
          <span className="q-scan-label">Universe</span>
          <select
            className="q-scan-input q-input"
            value={universe}
            aria-invalid={missingWatchlist || undefined}
            onChange={(e) => {
              setUniverse(e.target.value);
            }}
          >
            <option value="all">All instruments with bars</option>
            {missingWatchlist && (
              <option value={universe}>Unavailable watchlist</option>
            )}
            {watchlists.map((w) => (
              <option key={w.id} value={String(w.id)}>
                Watchlist {w.name}
              </option>
            ))}
          </select>
        </label>
        <label className="q-scan-field">
          <span className="q-scan-label">Timeframe</span>
          <select
            className="q-scan-input q-input"
            value={tf}
            onChange={(e) => {
              setTf(e.target.value as Timeframe);
            }}
          >
            {TIMEFRAMES.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>
      </div>
      <ConditionsEditor
        features={features}
        drafts={drafts}
        onChange={(d) => {
          setDrafts(d);
          setPreset("");
        }}
      />
      <details className="q-scan-options">
        <summary>
          <ChevronDown size={15} aria-hidden="true" />
          Advanced settings
          {(adjust !== "split" ||
            sessions !== "all" ||
            sort !== "" ||
            sortDir !== "") && <span className="q-scan-quiet">Customized</span>}
        </summary>
        <div className="q-scan-fields">
          <label className="q-scan-field">
            <span className="q-scan-label">Prices</span>
            <select
              className="q-scan-input q-input"
              value={adjust}
              onChange={(e) => {
                setAdjust(e.target.value as ScanBody["adjust"]);
              }}
            >
              <option value="split">Split-adjusted</option>
              <option value="raw">Raw</option>
            </select>
          </label>
          <label className="q-scan-field">
            <span className="q-scan-label">Sessions</span>
            <select
              className="q-scan-input q-input"
              value={sessions}
              onChange={(e) => {
                setSessions(e.target.value as ScanBody["sessions"]);
              }}
            >
              <option value="all">All sessions</option>
              <option value="regular">Regular hours</option>
            </select>
          </label>
          <label className="q-scan-field">
            <span className="q-scan-label">Sort by</span>
            <select
              className="q-scan-input q-input"
              value={sort}
              onChange={(e) => {
                setSort(e.target.value);
              }}
            >
              <option value="">First condition</option>
              {features
                .filter((f) => !f.caveat)
                .map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.label}
                  </option>
                ))}
            </select>
          </label>
          <label className="q-scan-field">
            <span className="q-scan-label">Sort order</span>
            <select
              className="q-scan-input q-input"
              value={sortDir}
              onChange={(e) => {
                const value = e.target.value;
                setSortDir(value === "asc" || value === "desc" ? value : "");
              }}
            >
              <option value="">Default</option>
              <option value="desc">Highest first</option>
              <option value="asc">Lowest first</option>
            </select>
          </label>
        </div>
      </details>
      {needsBenchmark && (
        <label className="q-scan-field">
          <span className="q-scan-label">Benchmark</span>
          <select
            className="q-scan-input q-input"
            value={benchmark === null ? "" : String(benchmark)}
            aria-invalid={missingBenchmark || undefined}
            onChange={(e) => {
              setBenchmark(
                e.target.value === "" ? null : Number(e.target.value),
              );
            }}
          >
            <option value="">Choose an instrument</option>
            {missingBenchmark && (
              <option value={String(benchmark)}>Unavailable benchmark</option>
            )}
            {instruments.map((i) => (
              <option key={i.id} value={String(i.id)}>
                {i.symbol}
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="q-scan-submit">
        {problems.length > 0 && (
          <ul className="q-scan-problems" id={helpId}>
            {problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        )}
        <Button
          icon={ScanSearch}
          variant="primary"
          type="submit"
          disabled={!canRun}
          aria-describedby={problems.length > 0 ? helpId : undefined}
        >
          Run scan
        </Button>
      </div>
    </form>
  );
}
