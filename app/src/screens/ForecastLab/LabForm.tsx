/**
 * The Lab's request: asset, timeframe, models, context, horizon and samples.
 * The field starts at the timeframe default and stops at the stricter model's cap.
 * A context longer than the stored bars is not submitted.
 */

import { ChartNoAxesCombined, Play } from "lucide-react";
import { useId, useMemo, useState } from "react";

import { Button } from "../../design/primitives";
import type { Timeframe } from "../../engine/bars";
import type { components } from "../../engine/schema";
import { ErrorState, type StateError } from "../../shared/states";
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
  disabled?: boolean;
  /** Which action is in flight. Run and Compare both stay locked either way. */
  pending?: "run" | "compare" | null;
  coveragePending?: boolean;
  coverageError?: StateError | null;
  onRetryCoverage?: () => void;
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
  disabled = false,
  pending = null,
  coveragePending = false,
  coverageError = null,
  onRetryCoverage,
  onInstrument,
  onPickSymbol,
  onRun,
  onCompare,
}: LabFormProps) {
  const helpId = useId();
  const [instrumentId, setInstrumentId] = useState<number | null>(
    initialInstrumentId ?? null,
  );
  const [tf, setTf] = useState<Timeframe>(initialTf ?? "1h");
  const [source, setSource] = useState<string>(initialSource ?? "");
  const [chosen, setChosen] = useState<string[]>([]);
  const [context, setContext] = useState(
    LAB_DEFAULTS[initialTf ?? "1h"].context,
  );
  const [horizon, setHorizon] = useState(
    LAB_DEFAULTS[initialTf ?? "1h"].horizon,
  );
  const [sampleOverride, setSampleOverride] = useState<number | null>(null);
  const samples = sampleOverride ?? samplesForProfile(profile);
  const [volume, setVolume] = useState<"auto" | "omit">("auto");
  const [backend, setBackend] = useState<"auto" | "cpu">("auto");
  const [asOf, setAsOf] = useState<{ text: string; time: number | null }>({
    text: "",
    time: null,
  });
  const [adding, setAdding] = useState(false);
  const [addError, setAddError] = useState<Error | null>(null);

  const catalog = useMemo(() => [...models, ...BASELINES], [models]);
  const selected = catalog.filter(
    (model) => chosen.includes(model.id) && !model.unavailable,
  );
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
  const locked = disabled || busy || pending !== null;
  const invalidAsOf = asOf.text !== "" && asOf.time === null;
  const compareTooShort = barCount !== null && context + horizon > barCount;
  const runBusy = pending === "run" || (busy && pending !== "compare");
  const compareBusy = pending === "compare";
  const canSubmit =
    instrument !== undefined &&
    activeSource !== "" &&
    selected.length > 0 &&
    !tooLong &&
    !coveragePending &&
    coverageError === null &&
    !adding &&
    !locked;
  const canRun = canSubmit && !invalidAsOf;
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
    const nextSelected = catalog.filter(
      (model) => nextIds.includes(model.id) && !model.unavailable,
    );
    const nextCaps = stricterCap(nextSelected);
    if (nextCaps === null) return;
    setContext((value) => Math.min(value, nextCaps.context));
    setHorizon((value) => Math.min(value, nextCaps.horizon));
  };

  const bodyFor = (
    modelId: string,
    cutoff: number | null,
  ): ForecastRequest => ({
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
    ...(cutoff === null ? {} : { as_of: cutoff }),
  });

  return (
    <form
      className="q-lab-form"
      onSubmit={(event) => {
        event.preventDefault();
        if (!canRun) return;
        onRun(selected.map((model) => bodyFor(model.id, asOf.time)));
      }}
    >
      <h2 className="q-lab-heading q-lab-setup-heading q-workspace-heading">
        {COPY.setup}
      </h2>
      <fieldset className="q-lab-fields" disabled={locked || adding}>
        <div className="q-lab-group">
          <h3 className="q-lab-group-title">{COPY.dataset}</h3>
          <label className="q-lab-field">
            <span className="q-lab-label">{COPY.asset}</span>
            <select
              className="q-lab-input q-input"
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
          <details
            className="q-lab-expand"
            open={instrumentId === null || undefined}
          >
            <summary>{COPY.addSymbol}</summary>
            <div className="q-lab-expand-body" aria-busy={adding}>
              <SymbolPicker
                prompt={COPY.addSymbol}
                listHeight={128}
                error={addError}
                onType={() => {
                  setAddError(null);
                }}
                empty={() => <span>{COPY.noSymbol}</span>}
                onPick={(hit) => {
                  if (adding || locked) return;
                  setAdding(true);
                  setAddError(null);
                  void onPickSymbol(hit)
                    .then((id) => {
                      setInstrumentId(id);
                      setSource("");
                      onInstrument(id);
                    })
                    .catch((err: unknown) => {
                      setAddError(
                        err instanceof Error ? err : new Error(COPY.addFailed),
                      );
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
          </details>

          <div className="q-lab-pair q-lab-dataset-pair">
            <label className="q-lab-field">
              <span className="q-lab-label">{COPY.timeframe}</span>
              <select
                className="q-lab-input q-input"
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
                className="q-lab-input q-input"
                aria-label={COPY.source}
                title={activeSource || undefined}
                value={activeSource}
                onChange={(event) => {
                  setSource(event.target.value);
                }}
              >
                {rows.length === 0 ? (
                  <option value="">
                    {coveragePending
                      ? COPY.loadingCoverage
                      : instrumentId === null
                        ? COPY.noAssetSource
                        : COPY.noSource}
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
          </div>
          {coverageError ? (
            <ErrorState
              error={coverageError}
              {...(onRetryCoverage ? { retry: onRetryCoverage } : {})}
            />
          ) : coveragePending ? (
            <p className="q-lab-note" role="status">
              {COPY.loadingCoverage}
            </p>
          ) : barCount !== null ? (
            <p className="q-lab-note">
              {barCount.toLocaleString()} {COPY.barsAvailable}
            </p>
          ) : instrumentId !== null ? (
            <p className="q-lab-note">{COPY.tryTimeframe}</p>
          ) : null}
        </div>

        <fieldset className="q-lab-models">
          <legend className="q-lab-group-title">{COPY.modelsField}</legend>
          <div className="q-lab-model-list">
            {catalog.map((model) => (
              <label
                key={model.id}
                className="q-lab-check"
                data-on={
                  chosen.includes(model.id) && !model.unavailable
                    ? ""
                    : undefined
                }
              >
                <input
                  type="checkbox"
                  checked={chosen.includes(model.id) && !model.unavailable}
                  disabled={Boolean(model.unavailable)}
                  onChange={() => {
                    toggleModel(model.id);
                  }}
                />
                <span className="q-lab-model-name">{model.name}</span>
                <span className="q-lab-note">
                  {model.unavailable ??
                    (model.id.startsWith("baseline:")
                      ? COPY.baseline
                      : model.outputs === "quantiles"
                        ? COPY.quantileLevels
                        : COPY.samplePaths)}
                </span>
              </label>
            ))}
          </div>
          {closeOnly ? (
            <p className="q-lab-note">{COPY.volumeSelection}</p>
          ) : null}
        </fieldset>

        <div className="q-lab-group">
          <h3 className="q-lab-group-title">{COPY.parameters}</h3>
          <div className="q-lab-pair">
            <label className="q-lab-field">
              <span className="q-lab-label">{COPY.context}</span>
              <span id={`${helpId}-context`} className="q-visually-hidden">
                {COPY.contextHint}
              </span>
              <input
                className="q-lab-input q-input"
                aria-label={COPY.context}
                aria-describedby={`${helpId}-context`}
                type="number"
                min={1}
                max={caps?.context}
                value={context}
                onChange={(event) => {
                  const next = Math.trunc(event.target.valueAsNumber);
                  if (!Number.isFinite(next)) return;
                  setContext(
                    Math.max(1, caps ? Math.min(next, caps.context) : next),
                  );
                }}
              />
            </label>
            <label className="q-lab-field">
              <span className="q-lab-label">{COPY.horizon}</span>
              <span id={`${helpId}-horizon`} className="q-visually-hidden">
                {COPY.horizonHint}
              </span>
              <input
                className="q-lab-input q-input"
                aria-label={COPY.horizon}
                aria-describedby={`${helpId}-horizon`}
                type="number"
                min={1}
                max={caps?.horizon}
                value={horizon}
                onChange={(event) => {
                  const next = Math.trunc(event.target.valueAsNumber);
                  if (!Number.isFinite(next)) return;
                  setHorizon(
                    Math.max(1, caps ? Math.min(next, caps.horizon) : next),
                  );
                }}
              />
            </label>
          </div>
          <p className="q-lab-note">{horizonReading(tf, horizon)}</p>
          {caps ? (
            <p className="q-lab-note">
              {caps.contextModel} {COPY.capContext} {caps.context}.{" "}
              {caps.horizonModel} {COPY.capHorizon} {caps.horizon}.
            </p>
          ) : null}
          {tooLong ? (
            <div className="q-lab-inline-warning">
              <p className="q-lab-note" role="status">
                {COPY.only} {barCount} {COPY.barsAvailable}
              </p>
              {barCount > 0 ? (
                <Button
                  size="compact"
                  onClick={() => {
                    setContext(barCount);
                  }}
                >
                  {COPY.adjustContext}
                </Button>
              ) : null}
            </div>
          ) : null}

          <label className="q-lab-field">
            <span className="q-lab-label">{COPY.asOf}</span>
            <input
              className="q-lab-input q-input"
              aria-label={COPY.asOf}
              type="datetime-local"
              aria-invalid={invalidAsOf || undefined}
              aria-describedby={`${helpId}-asof`}
              value={asOf.text}
              onChange={(event) => {
                const text = event.target.value;
                const time = Date.parse(text);
                setAsOf({
                  text,
                  time:
                    Number.isFinite(time) && time < Date.now() ? time : null,
                });
              }}
            />
          </label>
          <p id={`${helpId}-asof`} className="q-lab-note">
            {invalidAsOf ? COPY.invalidAsOf : COPY.localAsOf}
          </p>
        </div>
        <details className="q-lab-expand q-lab-group">
          <summary className="q-lab-group-title">{COPY.advanced}</summary>
          <div className="q-lab-expand-body">
            <label className="q-lab-field">
              <span className="q-lab-label">{COPY.samples}</span>
              <input
                className="q-lab-input q-input"
                aria-label={COPY.samples}
                type="number"
                min={1}
                max={MAX_SAMPLES}
                value={samples}
                onChange={(event) => {
                  const next = Math.trunc(event.target.valueAsNumber);
                  if (!Number.isFinite(next)) return;
                  setSampleOverride(Math.max(1, Math.min(MAX_SAMPLES, next)));
                }}
              />
            </label>

            {showVolume ? (
              <label className="q-lab-field">
                <span className="q-lab-label">{COPY.volume}</span>
                <select
                  className="q-lab-input q-input"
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
            <label className="q-lab-field">
              <span className="q-lab-label">{COPY.backend}</span>
              <select
                className="q-lab-input q-input"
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
          </div>
        </details>
      </fieldset>

      <div className="q-lab-actions">
        {!locked && instrumentId !== null && selected.length === 0 ? (
          <p className="q-lab-note">{COPY.chooseModel}</p>
        ) : null}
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
          disabled={!canSubmit || selected.length !== 1 || compareTooShort}
          onClick={() => {
            const model = selected[0];
            if (model) onCompare(bodyFor(model.id, null));
          }}
        >
          {compareBusy ? COPY.comparing : COPY.compare}
        </Button>
        {!locked && selected.length > 0 ? (
          <p className="q-lab-note">
            {selected.length !== 1
              ? COPY.compareHint
              : compareTooShort
                ? COPY.compareBars
                : COPY.compareWindow}
          </p>
        ) : null}
      </div>
    </form>
  );
}
