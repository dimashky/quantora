/**
 * The Lab's request: asset, timeframe, models, context, horizon and samples.
 * The field starts at the timeframe default and stops at the stricter model's cap.
 * A context longer than the stored bars is not submitted.
 */

import { ChartNoAxesCombined, Play } from "lucide-react";
import { useMemo, useState } from "react";

import { Button } from "../../design/primitives";
import type { Timeframe } from "../../engine/bars";
import type { components } from "../../engine/schema";
import { SymbolPicker } from "../../shared/SymbolPicker";
import { COPY } from "../forecastCopy";
import {
  BASELINES,
  LAB_DEFAULTS,
  LAB_TIMEFRAMES,
  MAX_SAMPLES,
  type CapModel,
  clampToCap,
  horizonReading,
  samplesForProfile,
  stricterCap,
  volumeAllowed,
} from "../labDefaults";

type Instrument = components["schemas"]["Instrument"];
type Coverage = components["schemas"]["Coverage"];
type ForecastRequest = components["schemas"]["ForecastRequest"];

export interface LabFormProps {
  instruments: readonly Instrument[];
  coverage: readonly Coverage[];
  models: readonly CapModel[];
  profile: string | undefined;
  initialInstrumentId?: number | null;
  initialTf?: Timeframe | null;
  initialSource?: string | null;
  busy: boolean;
  /** Which action is in flight. Run and Compare both stay locked either way. */
  pending?: "run" | "compare" | null;
  coveragePending?: boolean;
  onInstrument: (id: number | null) => void;
  onPickSymbol: (hit: components["schemas"]["SymbolHit"]) => Promise<number>;
  onRun: (bodies: ForecastRequest[]) => void;
  onCompare: (body: ForecastRequest) => void;
}

function isTimeframe(value: string): value is Timeframe {
  return (LAB_TIMEFRAMES as readonly string[]).includes(value);
}

export function LabForm({
  instruments,
  coverage,
  models,
  profile,
  initialInstrumentId,
  initialTf,
  initialSource,
  busy,
  pending = null,
  coveragePending = false,
  onInstrument,
  onPickSymbol,
  onRun,
  onCompare,
}: LabFormProps) {
  const [instrumentId, setInstrumentId] = useState<number | null>(
    initialInstrumentId ?? null,
  );
  const [tf, setTf] = useState<Timeframe>(initialTf ?? "1h");
  const [source, setSource] = useState<string>(initialSource ?? "");
  const [chosen, setChosen] = useState<string[]>([]);
  const [context, setContext] = useState(LAB_DEFAULTS["1h"].context);
  const [horizon, setHorizon] = useState(LAB_DEFAULTS["1h"].horizon);
  const [sampleOverride, setSampleOverride] = useState<number | null>(null);
  const samples = sampleOverride ?? samplesForProfile(profile);
  const [volume, setVolume] = useState<"auto" | "omit">("auto");
  const [backend, setBackend] = useState<"auto" | "cpu">("auto");
  const [asOf, setAsOf] = useState("");
  const [adding, setAdding] = useState(false);

  const catalog = useMemo(() => [...models, ...BASELINES], [models]);
  const selected = catalog.filter((model) => chosen.includes(model.id));
  const caps = stricterCap(selected);
  const instrument = instruments.find((item) => item.id === instrumentId);
  const rows = coverage.filter(
    (row) => row.instrument_id === instrumentId && row.timeframe === tf,
  );
  const activeSource =
    rows.find((row) => row.source === source)?.source ??
    rows.find((row) => row.is_primary)?.source ??
    rows[0]?.source ??
    "";
  const barCount =
    rows.find((row) => row.source === activeSource)?.bar_count ?? null;
  const tooLong = barCount !== null && context > barCount;
  const locked = busy || pending !== null;
  const runBusy = pending === "run" || (busy && pending !== "compare");
  const compareBusy = pending === "compare";
  const canRun =
    instrumentId !== null &&
    activeSource !== "" &&
    selected.length > 0 &&
    !tooLong &&
    !locked;
  const asOfMs = asOf === "" ? null : Date.parse(asOf);
  const asOfOk = asOfMs !== null && Number.isFinite(asOfMs);
  const showVolume = volumeAllowed(selected);
  const closeOnly = selected.some((model) => !model.uses_volume);

  const applyTf = (next: Timeframe, nextCaps: typeof caps) => {
    const clamped = clampToCap(next, nextCaps);
    setTf(next);
    setContext(clamped.context);
    setHorizon(clamped.horizon);
    setSource("");
  };

  const toggleModel = (id: string) => {
    const nextIds = chosen.includes(id)
      ? chosen.filter((item) => item !== id)
      : [...chosen, id];
    setChosen(nextIds);
    const nextSelected = catalog.filter((model) => nextIds.includes(model.id));
    const nextCaps = stricterCap(nextSelected);
    if (nextCaps === null) return;
    setContext((value) => Math.min(value, nextCaps.context));
    setHorizon((value) => Math.min(value, nextCaps.horizon));
  };

  const bodyFor = (modelId: string): ForecastRequest => ({
    model_id: modelId,
    instrument_id: instrumentId ?? 0,
    tf,
    source: activeSource,
    adjust: "split",
    sessions: instrument?.asset_class === "crypto" ? "all" : "regular",
    context_bars: context,
    horizon,
    samples,
    volume: showVolume ? volume : "auto",
    backend,
    ...(asOfOk ? { as_of: asOfMs } : {}),
  });

  return (
    <form
      className="q-lab-form"
      onSubmit={(event) => {
        event.preventDefault();
        if (!canRun) return;
        onRun(selected.map((model) => bodyFor(model.id)));
      }}
    >
      <fieldset className="q-lab-fields" disabled={locked}>
        <div className="q-lab-group">
          <label className="q-lab-field">
            <span className="q-lab-label">{COPY.asset}</span>
            <select
              className="q-lab-input"
              value={instrumentId ?? ""}
              onChange={(event) => {
                const id = Number(event.target.value);
                const next = Number.isFinite(id) && id > 0 ? id : null;
                setInstrumentId(next);
                setSource("");
                onInstrument(next);
              }}
            >
              <option value="">{COPY.chooseAsset}</option>
              {instruments.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.symbol}
                </option>
              ))}
            </select>
          </label>
          <div aria-busy={adding}>
            <SymbolPicker
              prompt={COPY.addSymbol}
              listHeight={160}
              empty={() => <span>{COPY.noSymbol}</span>}
              onPick={(hit) => {
                setAdding(true);
                void onPickSymbol(hit)
                  .then((id) => {
                    setInstrumentId(id);
                    setSource("");
                    onInstrument(id);
                  })
                  .finally(() => {
                    setAdding(false);
                  });
              }}
            />
            {adding ? (
              <p className="q-lab-note" role="status">
                {COPY.addingSymbol}
              </p>
            ) : null}
          </div>

          <label className="q-lab-field">
            <span className="q-lab-label">{COPY.timeframe}</span>
            <select
              className="q-lab-input"
              aria-label={COPY.timeframe}
              value={tf}
              onChange={(event) => {
                if (isTimeframe(event.target.value))
                  applyTf(event.target.value, caps);
              }}
            >
              {LAB_TIMEFRAMES.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
          </label>

          <label className="q-lab-field">
            <span className="q-lab-label">{COPY.source}</span>
            <select
              className="q-lab-input"
              aria-label={COPY.source}
              value={activeSource}
              onChange={(event) => {
                setSource(event.target.value);
              }}
            >
              {rows.length === 0 ? (
                <option value="">
                  {coveragePending ? COPY.loadingCoverage : COPY.noSource}
                </option>
              ) : (
                rows.map((row) => (
                  <option key={row.source} value={row.source}>
                    {row.source}
                  </option>
                ))
              )}
            </select>
          </label>
          {coveragePending ? (
            <p className="q-lab-note" role="status">
              {COPY.loadingCoverage}
            </p>
          ) : null}
        </div>

        <fieldset className="q-lab-models">
          <legend className="q-lab-label">{COPY.modelsField}</legend>
          {catalog.map((model) => (
            <label
              key={model.id}
              className="q-lab-check"
              data-on={chosen.includes(model.id) ? "" : undefined}
            >
              <input
                type="checkbox"
                checked={chosen.includes(model.id)}
                onChange={() => {
                  toggleModel(model.id);
                }}
              />
              <span>{model.name}</span>
              {model.id.startsWith("baseline:") ? (
                <span className="q-lab-note">{COPY.statistical}</span>
              ) : null}
            </label>
          ))}
        </fieldset>

        <div className="q-lab-group">
          <label className="q-lab-field">
            <span className="q-lab-label">{COPY.context}</span>
            <span id="lab-context-help" className="q-field-hint">
              {COPY.contextHint}
            </span>
            <input
              className="q-lab-input"
              aria-label={COPY.context}
              aria-describedby="lab-context-help"
              type="number"
              min={1}
              max={caps?.context}
              value={context}
              onChange={(event) => {
                const next = Number(event.target.value);
                if (!Number.isFinite(next)) return;
                setContext(
                  Math.max(1, caps ? Math.min(next, caps.context) : next),
                );
              }}
            />
          </label>
          <label className="q-lab-field">
            <span className="q-lab-label">{COPY.horizon}</span>
            <span id="lab-horizon-help" className="q-field-hint">
              {COPY.horizonHint}
            </span>
            <input
              className="q-lab-input"
              aria-label={COPY.horizon}
              aria-describedby="lab-horizon-help"
              type="number"
              min={1}
              max={caps?.horizon}
              value={horizon}
              onChange={(event) => {
                const next = Number(event.target.value);
                if (!Number.isFinite(next)) return;
                setHorizon(
                  Math.max(1, caps ? Math.min(next, caps.horizon) : next),
                );
              }}
            />
          </label>
          <p className="q-lab-note">{horizonReading(tf, horizon)}</p>
          {caps ? (
            <p className="q-lab-note">
              {caps.contextModel} {COPY.capContext} {caps.context}.{" "}
              {caps.horizonModel} {COPY.capHorizon} {caps.horizon}.
            </p>
          ) : null}
          {tooLong ? (
            <p className="q-lab-note" role="status">
              {COPY.only} {barCount} {COPY.barsAvailable} {COPY.lowerContext}
            </p>
          ) : null}
          {rows.length === 0 && instrumentId !== null && !coveragePending ? (
            <p className="q-lab-note">{COPY.noSource}</p>
          ) : null}

          <label className="q-lab-field">
            <span className="q-lab-label">{COPY.samples}</span>
            <input
              className="q-lab-input"
              aria-label={COPY.samples}
              type="number"
              min={1}
              max={MAX_SAMPLES}
              value={samples}
              onChange={(event) => {
                const next = Number(event.target.value);
                if (!Number.isFinite(next)) return;
                setSampleOverride(Math.max(1, Math.min(MAX_SAMPLES, next)));
              }}
            />
          </label>

          {showVolume ? (
            <label className="q-lab-field">
              <span className="q-lab-label">{COPY.volume}</span>
              <select
                className="q-lab-input"
                aria-label={COPY.volume}
                value={volume}
                onChange={(event) => {
                  setVolume(event.target.value === "omit" ? "omit" : "auto");
                }}
              >
                <option value="auto">{COPY.volumeAuto}</option>
                <option value="omit">{COPY.volumeOmit}</option>
              </select>
            </label>
          ) : null}
          {closeOnly ? <p className="q-lab-note">{COPY.closeOnly}</p> : null}

          <label className="q-lab-field">
            <span className="q-lab-label">{COPY.backend}</span>
            <select
              className="q-lab-input"
              aria-label={COPY.backend}
              value={backend}
              onChange={(event) => {
                setBackend(event.target.value === "cpu" ? "cpu" : "auto");
              }}
            >
              <option value="auto">auto</option>
              <option value="cpu">cpu</option>
            </select>
          </label>

          <label className="q-lab-field">
            <span className="q-lab-label">{COPY.asOf}</span>
            <input
              className="q-lab-input"
              aria-label={COPY.asOf}
              type="datetime-local"
              value={asOf}
              onChange={(event) => {
                setAsOf(event.target.value);
              }}
            />
          </label>
          <p className="q-lab-note">{COPY.asOfHint}</p>
        </div>
      </fieldset>

      <div className="q-lab-actions">
        <Button
          icon={Play}
          variant="primary"
          type="submit"
          disabled={!canRun}
          aria-busy={runBusy}
        >
          {runBusy ? COPY.runningForecast : COPY.run}
        </Button>
        <Button
          type="button"
          icon={ChartNoAxesCombined}
          aria-busy={compareBusy}
          disabled={!canRun || selected.length !== 1 || !asOfOk}
          onClick={() => {
            const model = selected[0];
            if (model) onCompare(bodyFor(model.id));
          }}
        >
          {compareBusy ? COPY.comparing : COPY.compare}
        </Button>
      </div>
    </form>
  );
}
