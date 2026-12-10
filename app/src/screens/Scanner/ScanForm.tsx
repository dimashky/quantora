/** The scan request: preset, universe, timeframe, conditions, sort, benchmark, Run. */

import { ScanSearch } from "lucide-react";
import { useState } from "react";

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
  onRun: (body: ScanBody) => void;
}

export function ScanForm({
  features,
  watchlists,
  instruments,
  busy,
  onRun,
}: ScanFormProps) {
  const [preset, setPreset] = useState("");
  const [universe, setUniverse] = useState("all");
  const [tf, setTf] = useState<Timeframe>("1D");
  const [adjust, setAdjust] = useState<ScanBody["adjust"]>("split");
  const [sessions, setSessions] = useState<ScanBody["sessions"]>("all");
  const [drafts, setDrafts] = useState<Draft[]>(() => [
    draftFrom({ feature: "rel_volume", op: ">=" }),
  ]);
  const [sort, setSort] = useState("");
  const [benchmark, setBenchmark] = useState<number | null>(null);

  const needsBenchmark = usesBenchmark(drafts, sort);
  const problems = findProblems(drafts, sort, benchmark);
  const canRun = !busy && problems.length === 0;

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
      <label className="q-scan-field">
        <span className="q-scan-label">Preset</span>
        <select
          className="q-scan-input"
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
      <label className="q-scan-field">
        <span className="q-scan-label">Universe</span>
        <select
          className="q-scan-input"
          value={universe}
          onChange={(e) => {
            setUniverse(e.target.value);
          }}
        >
          <option value="all">All instruments with bars</option>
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
          className="q-scan-input"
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
      <label className="q-scan-field">
        <span className="q-scan-label">Prices</span>
        <select
          className="q-scan-input"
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
          className="q-scan-input"
          value={sessions}
          onChange={(e) => {
            setSessions(e.target.value as ScanBody["sessions"]);
          }}
        >
          <option value="all">All sessions</option>
          <option value="regular">Regular hours</option>
        </select>
      </label>
      <ConditionsEditor
        features={features}
        drafts={drafts}
        onChange={(d) => {
          setDrafts(d);
          setPreset("");
        }}
        problems={problems}
      />
      <label className="q-scan-field">
        <span className="q-scan-label">Sort by</span>
        <select
          className="q-scan-input"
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
      {needsBenchmark && (
        <label className="q-scan-field">
          <span className="q-scan-label">Benchmark</span>
          <select
            className="q-scan-input"
            value={benchmark === null ? "" : String(benchmark)}
            onChange={(e) => {
              setBenchmark(
                e.target.value === "" ? null : Number(e.target.value),
              );
            }}
          >
            <option value="">Choose an instrument</option>
            {instruments.map((i) => (
              <option key={i.id} value={String(i.id)}>
                {i.symbol}
              </option>
            ))}
          </select>
        </label>
      )}
      <Button
        icon={ScanSearch}
        variant="primary"
        type="submit"
        disabled={!canRun}
      >
        Run scan
      </Button>
    </form>
  );
}
