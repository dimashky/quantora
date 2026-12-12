/**
 * The Asset workspace (mockup for the M5b design gate): one instrument's chart, with its
 * provenance marks, and the Evidence drawer beside it.
 *
 * It opens the first instrument (by symbol) that has bars, on the settings' default
 * timeframe when that dataset exists (else 1h, else the shortest), reading the primary
 * source. The latest 5,000 bars load first; scrolling back loads older pages into a window
 * of up to 20,000 bars, and ranges the engine reports as changed are re-read in place.
 *
 * Switching symbol or timeframe is a transition: the old chart stays up (dimmed) until the
 * new first page has decoded. The loading message shows only before the first chart.
 */

import "./asset.css";

import { ActivityMark, LoadingStatus } from "../../shared/Activity";

import {
  type CSSProperties,
  useEffect,
  useId,
  useRef,
  useState,
  useTransition,
} from "react";

import { Button } from "../../design/primitives";
import { MOTION } from "../../design/tokens";
import { EngineApiError } from "../../engine/errors";
import { onDataUpdated } from "../../engine/events";
import { useIndicatorRegistry } from "../../engine/indicators";
import type { Timeframe } from "../../engine/bars";
import { Chart, type ChartFocus } from "./Chart";
import {
  type DatasetSel,
  type Instrument,
  type Sessions,
  datasetTimeframes,
  defaultInstrument,
  dataBlocker,
  isEquity,
  isIntraday,
  pickTimeframe,
  sortInstruments,
  defaultSessions,
  sourcesFor,
  useBarWindow,
  useBars,
  useCorporateActions,
  useCoverage,
  useInstrumentsWithBars,
  useIssues,
  useSetPrimary,
  useSyncDataset,
} from "./data";
import { useFollowChart } from "./follow";
import { useLiveCandle } from "./liveCandle";
import { useInstruments } from "../../shared/instruments";
import { isOfflineBlocked } from "../../shared/offline";
import { useSettings } from "../../shared/settings";
import { EmptyState, ErrorState, OfflineBlocked } from "../../shared/states";
import { zoneFor } from "../../shared/time";
import { useDataTab } from "../../state/dataTab";
import { useUi } from "../../state/ui";
import { EvidenceDrawer } from "./EvidenceDrawer";
import { pricePrecision } from "./format";
import { MAX_INDICATORS, specKey, useAssetLayout } from "./layout";
import { PATTERN_KINDS, type PatternKind } from "./patternLines";
import { IndicatorStatusLine } from "./IndicatorStates";
import { useIndicators } from "./useIndicators";
import { useLevels } from "./useLevels";
import { usePatterns } from "./usePatterns";
import { ForecastBar } from "./ForecastOverlay";
import { useForecastOverlay } from "./useForecastOverlay";
import { defaultSpec } from "./indicatorParams";
import {
  analysisDrawings,
  type RetestSetup,
  analysisScope,
  useChartAnalysis,
} from "./assistant/analysis";
import { AssistantPanel } from "./assistant/AssistantPanel";
import { useDrawings } from "./assistant/useAssistant";
import { Toolbar } from "./Toolbar";
import { DrawingLabelDialog } from "./DrawingLabelDialog";
import { useManualDrawings } from "./useManualDrawings";
import { holdsTs, requestKey } from "./window";

/** The pivot distance in bars when no swing instance sets one (the engine's default). */
const DEFAULT_PIVOT_K = 5;
const CRYPTO_HOURS =
  "Crypto trades around the clock, so there are no extended hours.";
const DAILY_HOURS = "Daily and longer bars hold one bar per session.";

function reducedMotion(): boolean {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function AssetWorkspace() {
  const drawerId = useId();
  // The selection lives in the UI store: it survives leaving the screen.
  const instrumentChoice = useUi((s) => s.assetInstrumentId);
  const tfChoice = useUi((s) => s.assetTf);
  const setAssetInstrument = useUi((s) => s.setAssetInstrument);
  const setAssetTf = useUi((s) => s.setAssetTf);
  // A source chosen for viewing (Data's Coverage and Issues open one); null: the primary.
  const sourceChoice = useUi((s) => s.assetSource);
  const setSourceChoice = useUi((s) => s.setAssetSource);
  // A bar asked for (an issue, here or in Data), until the chart has been moved to it.
  const focusRequest = useUi((s) => s.assetFocus);
  const focusAsset = useUi((s) => s.focusAsset);
  const clearAssetFocus = useUi((s) => s.clearAssetFocus);
  const [sessionsChoice, setSessionsChoice] = useState<Sessions | null>(null);
  // The drawer's column stays open until the drawer has slid out.
  const [closing, setClosing] = useState(false);
  const [assistantOpen, setAssistantOpen] = useState(false);
  const [focus, setFocus] = useState<ChartFocus | null>(null);
  const collapseTimer = useRef<number | undefined>(undefined);
  const [switching, startSwitch] = useTransition();

  const instruments = useInstruments();
  const withBars = useInstrumentsWithBars();
  const settings = useSettings();

  const list = sortInstruments(instruments.data ?? []);
  const instrument =
    list.find((i) => i.id === instrumentChoice) ??
    (withBars.data ? defaultInstrument(list, withBars.data) : undefined);

  const layout = useAssetLayout(instrument?.id);
  const { drawerOpen, drawerWidth, volumeRatio } = layout;
  const slotOpen = drawerOpen || assistantOpen || closing;

  const coverage = useCoverage(instrument?.id);
  const timeframes = datasetTimeframes(coverage.data ?? []);
  // A timeframe picked although it has no data yet: shown (with its sync) for that symbol
  // only, so it does not follow to the next symbol.
  const [unsynced, setUnsynced] = useState<{
    instrumentId: number;
    tf: Timeframe;
  } | null>(null);
  const tf =
    instrument !== undefined &&
    unsynced?.instrumentId === instrument.id &&
    unsynced.tf === tfChoice
      ? tfChoice
      : pickTimeframe(timeframes, tfChoice, settings.data?.default_tf);
  const sources = sourcesFor(coverage.data ?? [], tf);
  const source =
    sources.find((s) => s.source === sourceChoice)?.source ??
    sources[0]?.source;
  const dataset: DatasetSel | null =
    instrument && source !== undefined
      ? { instrumentId: instrument.id, tf, source }
      : null;

  const equity = isEquity(instrument);
  const fixedReason = !equity
    ? CRYPTO_HOURS
    : !isIntraday(tf)
      ? DAILY_HOURS
      : null;
  const sessions: Sessions =
    fixedReason !== null
      ? "all"
      : (sessionsChoice ??
        defaultSessions(instrument, tf, settings.data?.sessions));

  const displayTz = settings.data?.display_tz ?? "exchange";
  const assetClass = instrument?.asset_class ?? "";
  const display = {
    tz: displayTz,
    assetClass,
    instrumentTz: instrument?.tz,
  };
  const zone = zoneFor(displayTz, assetClass, instrument?.tz, tf);
  const key = dataset ? requestKey(dataset, sessions, zone) : null;
  const bars = useBars(dataset, sessions, display);
  const issues = useIssues(dataset);
  const actions = useCorporateActions(instrument?.id);

  // Only a page read for the current request counts: a placeholder (the previous read,
  // kept on screen) carries that read's lock and sessions, which say nothing about this one.
  const current = dataset && bars.data?.key === key ? bars.data : undefined;
  const lockedReason = fixedReason ?? current?.rthOnlyHint ?? null;
  // The chart's window: the previous request's until this one's first page arrives.
  const {
    win,
    loadEdge,
    loadAround,
    reload: rebuildWindow,
  } = useBarWindow(dataset ? bars.data : undefined, key, display);
  const shown = win && win.ts.length > 0 ? win : null;
  const stale = switching || (shown !== null && shown.key !== key);
  const live = useLiveCandle(
    dataset,
    current?.sessions ?? sessions,
    settings.data?.network_mode,
  );
  const following = useFollowChart(
    dataset,
    settings.data?.network_mode,
    live?.feed === "binance" ? live.closed_ts : null,
    shown?.key === key && !shown.hasMoreAfter ? shown.ts.at(-1) : undefined,
  );

  // The engine stored bars for the dataset that is open but has none on screen (a sync or
  // an import finished): read its first page now, rather than on the next focus.
  const reload = useRef<{
    dataset: DatasetSel | null;
    empty: boolean;
    go: () => void;
  }>({ dataset: null, empty: false, go: () => undefined });
  useEffect(() => {
    reload.current = {
      dataset,
      empty: shown === null,
      go: () => {
        void bars.refetch();
      },
    };
  });
  useEffect(
    () =>
      onDataUpdated((event) => {
        const r = reload.current;
        if (
          r.empty &&
          r.dataset?.instrumentId === event.instrument_id &&
          r.dataset.tf === event.tf &&
          r.dataset.source === event.source
        )
          r.go();
      }),
    [],
  );

  // A bar asked for: centred at once when the window holds it, else after a read around it.
  // Only for the request on screen; another dataset's window waits for its own first page.
  const shownKey = shown?.key ?? null;
  const aroundAsked = useRef<number | null>(null);
  useEffect(() => {
    if (!focusRequest || !shown || shownKey !== key) return;
    const { ts, nonce } = focusRequest;
    const settle = () => {
      setFocus({ ts, nonce });
      clearAssetFocus(nonce);
    };
    if (holdsTs(shown, ts)) {
      settle();
      return;
    }
    if (aroundAsked.current === nonce) return;
    aroundAsked.current = nonce;
    void loadAround(ts).then(() => {
      // Settled once, whatever the read brought: the chart centres on the nearest bar.
      // The new window may still not hold the ts (no bars of these sessions between the
      // read's start and it, as across a weekend before a Monday-open gap), and a failed
      // or empty read leaves the old window. Unless another request has been made since.
      if (useUi.getState().assetFocus?.nonce === nonce) settle();
    });
  }, [focusRequest, shown, shownKey, key, loadAround, clearAssetFocus]);

  const setPrimary = useSetPrimary(setSourceChoice);

  // Indicators: the saved selection (minus any that need an intraday timeframe, on a
  // daily one), calculated for the window on screen once it belongs to this request.
  const registry = useIndicatorRegistry();
  const defs = registry.data;
  const chartSessions = current?.sessions ?? sessions;
  const scope = analysisScope(instrument?.id, tf, source, chartSessions);
  const analysis = useChartAnalysis(scope).data;
  const analysisKey = scope ? JSON.stringify(scope) : "";
  const [hiddenOverlays, setHiddenOverlays] = useState<Record<string, boolean>>(
    {},
  );
  const overlayHidden = hiddenOverlays[analysisKey] === true;
  const [viewport, setViewport] = useState<{
    key: string;
    from: number;
    to: number;
  } | null>(null);
  const range = !stale && viewport?.key === key ? viewport : null;
  const [plotted, setPlotted] = useState<{
    key: string;
    setup: RetestSetup;
  } | null>(null);
  const plotKey = range
    ? JSON.stringify([analysisKey, range.from, range.to])
    : "";
  if (plotted && plotted.key !== plotKey) setPlotted(null);
  const selections = [...layout.indicators];
  if (analysis && !overlayHidden && defs) {
    const canonical = (spec: (typeof selections)[number]) => {
      const def = defs.find((item) => item.id === spec.id);
      return specKey(
        def
          ? {
              id: spec.id,
              params: { ...defaultSpec(def).params, ...spec.params },
            }
          : spec,
      );
    };
    const keys = new Set(selections.map(canonical));
    for (const indicator of analysis.indicators) {
      const spec = { id: indicator.id, params: indicator.params ?? {} };
      const id = canonical(spec);
      if (keys.has(id)) continue;
      keys.add(id);
      selections.push(spec);
    }
  }
  const selected = selections
    .filter((spec) => {
      const def = defs?.find((d) => d.id === spec.id);
      return (
        !(def?.intraday_only === true && !isIntraday(tf)) &&
        dataBlocker(spec.id, tf, instrument?.asset_class) === null
      );
    })
    .slice(0, MAX_INDICATORS);
  const indicators = useIndicators({
    dataset,
    sessions: current?.sessions ?? sessions,
    display,
    win: shown,
    selection: selected,
    ready: defs !== undefined && current !== undefined && shown?.key === key,
    defs,
  });

  // Structure: support and resistance lines, per dataset, asked for only while it is on.
  // The pivot distance is the swing instance's `k` when one is on the chart.
  const structureKey = dataset ? `${dataset.tf}:${dataset.source}` : null;
  const structureOn =
    structureKey !== null && layout.structure.includes(structureKey);
  const swingSpec = layout.indicators.find((spec) => spec.id === "swing");
  const pivotK =
    swingSpec?.params.k ??
    defs?.find((d) => d.id === "swing")?.params.find((p) => p.name === "k")
      ?.default ??
    DEFAULT_PIVOT_K;
  const levels = useLevels({
    dataset,
    sessions: current?.sessions ?? sessions,
    win: shown,
    enabled: structureOn && current !== undefined && shown?.key === key,
    k: pivotK,
  });
  const setStructure = (on: boolean) => {
    if (structureKey === null) return;
    const rest = layout.structure.filter((k) => k !== structureKey);
    layout.set({ structure: on ? [...rest, structureKey] : rest });
  };
  // Patterns: chart patterns, per dataset, with their own toggle, same pivot distance.
  const patternsOn =
    structureKey !== null && layout.patterns.includes(structureKey);
  // The kinds switched on for this instrument (all of them until the user turns some off).
  const patternKinds: readonly PatternKind[] =
    layout.patternKinds === null
      ? PATTERN_KINDS
      : PATTERN_KINDS.filter((kind) => layout.patternKinds?.includes(kind));
  const patterns = usePatterns({
    dataset,
    sessions: current?.sessions ?? sessions,
    win: shown,
    enabled: patternsOn && current !== undefined && shown?.key === key,
    k: pivotK,
    kinds: patternKinds,
  });
  const setPatternKinds = (next: readonly PatternKind[]) => {
    layout.set({ patternKinds: [...next] });
  };
  const setPatterns = (on: boolean) => {
    if (structureKey === null) return;
    const rest = layout.patterns.filter((k) => k !== structureKey);
    layout.set({ patterns: on ? [...rest, structureKey] : rest });
  };
  const forecastOn = useUi((s) => key !== null && s.assetForecastKey === key);
  const forecastPick =
    layout.forecastPick.find((row) => row.key === structureKey)?.id ?? null;
  const setForecast = (on: boolean) => {
    const ui = useUi.getState();
    const previous = key !== null && ui.assetForecastKey === key;
    if (key !== null) ui.setAssetForecastKey(on ? key : null);
    return previous;
  };
  const lastBar = shown && shown.ts.length > 0 ? shown.ts.length - 1 : -1;
  const overlay = useForecastOverlay({
    enabled: forecastOn,
    instrumentId: dataset?.instrumentId,
    tf: dataset?.tf,
    source: dataset?.source,
    zone: shown?.zone ?? "UTC",
    lastTs: lastBar >= 0 ? shown?.ts[lastBar] : undefined,
    lastDisplay: lastBar >= 0 ? shown?.tsDisplay[lastBar] : undefined,
    pickedId: forecastPick,
  });
  const pickForecast = (id: string) => {
    if (structureKey === null) return;
    const rest = layout.forecastPick.filter((row) => row.key !== structureKey);
    layout.set({ forecastPick: [...rest, { key: structureKey, id }] });
  };

  useEffect(
    () => () => {
      window.clearTimeout(collapseTimer.current);
    },
    [],
  );

  // Tell the command palette what is on screen, defaults included.
  const setAssetShown = useUi((s) => s.setAssetShown);
  const shownId = instrument?.id;
  const shownSymbol = instrument?.symbol;
  const shownTfs = timeframes.join(",");
  useEffect(() => {
    if (shownId === undefined || shownSymbol === undefined) {
      setAssetShown(null);
      return;
    }
    setAssetShown({
      instrumentId: shownId,
      symbol: shownSymbol,
      tf,
      timeframes: shownTfs === "" ? [] : (shownTfs.split(",") as Timeframe[]),
    });
  }, [setAssetShown, shownId, shownSymbol, tf, shownTfs]);
  useEffect(
    () => () => {
      const ui = useUi.getState();
      ui.setAssetShown(null);
      ui.setAssetForecastKey(null);
    },
    [],
  );

  const focusDrawer = () => {
    requestAnimationFrame(() => {
      document.getElementById(drawerId)?.focus({ preventScroll: true });
    });
  };
  const toggleAssistant = () => {
    setAssistantOpen(!assistantOpen);
    if (assistantOpen)
      document.querySelector<HTMLElement>(".q-ai-toggle")?.focus();
    else focusDrawer();
  };
  const openDrawer = (open: boolean) => {
    setAssistantOpen(false);
    window.clearTimeout(collapseTimer.current);
    if (open) {
      setClosing(false);
      layout.set({ drawerOpen: true });
      focusDrawer();
    } else {
      layout.set({ drawerOpen: false });
      setClosing(true);
      document
        .querySelector<HTMLElement>(
          `.q-evidence-toggle:not(.q-ai-toggle)[aria-controls="${CSS.escape(drawerId)}"]`,
        )
        ?.focus();
      collapseTimer.current = window.setTimeout(
        () => {
          setClosing(false);
        },
        reducedMotion() ? 0 : MOTION.slowMs,
      );
    }
  };

  const chooseInstrument = (id: number) => {
    startSwitch(() => {
      setAssetInstrument(id); // the source and any asked-for bar go with it
      setFocus(null);
    });
  };

  const listsLoaded =
    instruments.data !== undefined && withBars.data !== undefined;
  const ready =
    listsLoaded && (instrument === undefined || coverage.data !== undefined);

  const manualDrawings = useManualDrawings(
    instrument?.id,
    tf,
    key,
    !stale &&
      dataset !== null &&
      shown !== null &&
      shown.key === key &&
      (!bars.error || current !== undefined),
  );
  const aiDrawings = useDrawings(instrument?.id, tf);
  const combinedDrawings = [
    ...(aiDrawings.data ?? []),
    ...analysisDrawings(
      overlayHidden ? null : analysis,
      instrument?.id,
      tf,
      range?.to,
      plotted?.key === plotKey ? plotted.setup : undefined,
    ),
  ];

  const chart = (w: NonNullable<typeof shown>) => (
    <Chart
      win={w}
      live={w.key === key && !stale ? live : null}
      precision={pricePrecision(
        list.find((i) => i.id === w.instrumentId) ?? instrument,
        w.c[w.c.length - 1],
      )}
      focus={w.key === key ? focus : null}
      onEdge={loadEdge}
      onViewport={(chartKey, next) => {
        setViewport((previous) => {
          if (!next) return previous?.key === chartKey ? null : previous;
          if (
            previous?.key === chartKey &&
            previous.from === next.from &&
            previous.to === next.to
          )
            return previous;
          return { key: chartKey, ...next };
        });
      }}
      onPin={(pin) => {
        useUi.getState().setAssetPin(pin);
      }}
      onLatest={() => {
        // The window was scrolled or trimmed away from the end: read the latest bars.
        rebuildWindow();
        void bars.refetch();
      }}
      volumeRatio={volumeRatio}
      onVolumeRatio={(ratio) => {
        layout.set({ volumeRatio: ratio });
      }}
      {...(defs !== undefined && indicators.items.length > 0
        ? {
            indicators: {
              items: indicators.items,
              result: indicators.result,
              defs,
              status: indicators.status,
            },
          }
        : {})}
      onIndicatorsMisaligned={indicators.onMisaligned}
      levels={
        levels.state === "ready"
          ? { key: w.key, items: levels.data.levels }
          : null
      }
      patterns={
        patterns.state === "ready"
          ? { key: w.key, items: patterns.data.detections }
          : null
      }
      forecast={
        w.key === key && forecastOn && overlay.lines.length > 0
          ? { key: w.key, lines: overlay.lines }
          : null
      }
      manualDrawings={
        manualDrawings.ready && w.key === key ? manualDrawings : undefined
      }
      drawings={
        w.key === key && combinedDrawings.length > 0
          ? { key: w.key, items: combinedDrawings }
          : null
      }
    />
  );

  let stage;
  if (instruments.error ?? withBars.error ?? coverage.error) {
    stage = (
      <StageError
        error={instruments.error ?? withBars.error ?? coverage.error}
      />
    );
  } else if (!ready) {
    // Another instrument's coverage is on its way: the old chart stays meanwhile.
    stage = shown ? chart(shown) : <StageLoading />;
  } else if (!instrument) {
    stage = <NoInstruments />;
  } else if (
    !dataset ||
    current?.page.ts.length === 0 ||
    (bars.error instanceof EngineApiError && bars.error.code === "bars.no_data")
  ) {
    stage = (
      <NoBars
        key={`${String(instrument.id)}:${tf}`}
        instrument={instrument}
        tf={tf}
      />
    );
  } else if (bars.error && !current) {
    stage = (
      <StageError
        error={bars.error}
        onRetry={() => {
          void bars.refetch();
        }}
      />
    );
  } else if (!shown) {
    stage = <StageLoading />;
  } else {
    stage = chart(shown);
  }

  return (
    <div className="q-asset">
      <Toolbar
        instruments={list}
        instrument={instrument}
        onInstrument={chooseInstrument}
        timeframes={timeframes}
        tf={tf}
        onTimeframe={(t) => {
          setUnsynced(
            instrument && !timeframes.includes(t)
              ? { instrumentId: instrument.id, tf: t }
              : null,
          );
          startSwitch(() => {
            setAssetTf(t); // the source and any asked-for bar go with it
            setFocus(null);
          });
        }}
        sessions={current?.sessions ?? sessions}
        onSessions={setSessionsChoice}
        sessionsLockedReason={lockedReason}
        drawerOpen={drawerOpen && !assistantOpen}
        assistantOpen={assistantOpen}
        onAssistant={toggleAssistant}
        onDrawer={openDrawer}
        drawerId={drawerId}
        following={following}
        live={stale ? null : live}
        onReload={
          dataset
            ? () => {
                // Local data only: the chart, its coverage and its issues read again.
                rebuildWindow();
                void coverage.refetch();
                void bars.refetch();
                void issues.refetch();
                void actions.refetch();
              }
            : undefined
        }
        reloading={bars.isFetching}
        manualDrawings={manualDrawings}
        structure={
          dataset ? { on: structureOn, onChange: setStructure } : undefined
        }
        patterns={
          dataset ? { on: patternsOn, onChange: setPatterns } : undefined
        }
        forecast={
          dataset ? { on: forecastOn, onChange: setForecast } : undefined
        }
        indicatorPicker={
          defs !== undefined
            ? {
                defs,
                selection: layout.indicators,
                tf,
                assetClass: instrument?.asset_class,
                onChange: (next) => {
                  layout.set({ indicators: next });
                },
              }
            : undefined
        }
      />
      {manualDrawings.labelDrawing && (
        <DrawingLabelDialog
          key={manualDrawings.labelDrawing.id}
          drawing={manualDrawings}
          item={manualDrawings.labelDrawing}
        />
      )}
      {manualDrawings.error && (
        <div className="q-drawing-error" role="alert">
          {manualDrawings.error}
          <Button
            size="compact"
            disabled={manualDrawings.saving}
            onClick={manualDrawings.retry}
          >
            Retry
          </Button>
          {manualDrawings.dismissFailure && (
            <Button
              size="compact"
              disabled={manualDrawings.saving}
              onClick={manualDrawings.dismissFailure}
            >
              Reload drawings
            </Button>
          )}
        </div>
      )}
      {forecastOn && dataset ? (
        <ForecastBar
          matches={overlay.matches}
          id={overlay.id}
          onPick={pickForecast}
        />
      ) : null}
      <IndicatorStatusLine
        status={indicators.status}
        error={indicators.error}
        onRetry={indicators.refetch}
      />
      <div
        className="q-asset-body"
        data-drawer={slotOpen ? "open" : undefined}
        style={{ "--q-drawer-w": `${String(drawerWidth)}px` } as CSSProperties}
      >
        <div className="q-asset-stage" data-stale={stale ? "" : undefined}>
          {stage}
          {shown && dataset && (stale || bars.isFetching) && (
            <LoadingStatus
              className="q-chart-fetch"
              label={stale ? "Fetching bars" : "Refreshing bars"}
            />
          )}
        </div>
        <div className="q-drawer-slot">
          <EvidenceDrawer
            assistantOpen={assistantOpen}
            assistant={
              <AssistantPanel
                key={analysisKey}
                instrumentId={instrument?.id}
                symbol={instrument?.symbol}
                tf={tf}
                source={source}
                datasetKey={structureKey}
                layout={layout}
                onShowInsights={() => {
                  const wasOpen = assistantOpen;
                  setAssistantOpen(false);
                  return () => {
                    setAssistantOpen(wasOpen);
                  };
                }}
                forecastOn={forecastOn}
                setForecast={setForecast}
                sessions={chartSessions}
                range={range}
                precision={pricePrecision(instrument, shown?.c.at(-1))}
                overlayHidden={overlayHidden}
                plottedSetup={
                  plotted?.key === plotKey ? plotted.setup : undefined
                }
                onPlotSetup={(setup) => {
                  setPlotted(setup && plotKey ? { key: plotKey, setup } : null);
                }}
                onToggleOverlay={() => {
                  setHiddenOverlays((previous) => ({
                    ...previous,
                    [analysisKey]: !overlayHidden,
                  }));
                }}
                onForecastStarted={() => {
                  setForecast(true);
                }}
              />
            }
            id={drawerId}
            open={drawerOpen || assistantOpen}
            onClose={() => {
              if (assistantOpen) toggleAssistant();
              else openDrawer(false);
            }}
            instrument={instrument}
            tf={tf}
            sources={sources}
            source={source}
            onSource={(next) => {
              if (instrument && next !== source)
                setPrimary.mutate({
                  instrumentId: instrument.id,
                  tf,
                  source: next,
                });
            }}
            sourceBusy={setPrimary.isPending}
            sourceError={setPrimary.error}
            width={drawerWidth}
            onWidth={(width) => {
              layout.set({ drawerWidth: width });
            }}
            win={shown ?? undefined}
            issues={{
              data: dataset ? issues.data : undefined,
              error: issues.error,
            }}
            corporateActions={{ data: actions.data, error: actions.error }}
            indicators={
              indicators.items.length > 0
                ? {
                    evidence: indicators.result?.evidence ?? null,
                    selection: indicators.items.map((i) => i.spec),
                    ...(defs ? { defs } : {}),
                    zone,
                  }
                : null
            }
            stats={{
              dataset,
              sessions: current?.sessions ?? sessions,
              ready: current !== undefined && shown?.key === key,
              zoneLabel: instrument?.asset_class === "crypto" ? "UTC" : "ET",
            }}
            structure={{
              on: structureOn,
              levels,
              patterns: {
                on: patternsOn,
                result: patterns,
                tf,
                kinds: { enabled: patternKinds, onChange: setPatternKinds },
              },
              ...(instrument?.price_precision != null
                ? { precision: pricePrecision(instrument, undefined) }
                : {}),
            }}
            relationships={{
              candidates: list,
              selected: layout.compare,
              onSelected: (ids) => {
                layout.set({ compare: ids });
              },
            }}
            onFocusIssue={focusAsset}
          />
        </div>
      </div>
    </div>
  );
}

/** Faux candles for the skeleton: [centre, half body, half wick, volume], fixed. */
const SKELETON_BARS = Array.from({ length: 48 }, (_, i) => {
  const wave = Math.sin(i / 5) * 18 + Math.sin(i / 2.3) * 6;
  return {
    mid: 50 - wave,
    body: 3 + ((i * 7) % 5),
    wick: 7 + ((i * 5) % 6),
    vol: 30 + ((i * 37) % 60),
  };
});

/**
 * The first load only: the chart's shape (candles over a volume strip, the price gutter on
 * the right) in hairline tones, still. Later switches keep the previous chart up instead.
 */
function StageLoading() {
  const step = 100 / SKELETON_BARS.length;
  return (
    <div
      className="q-chart-skeleton"
      role="status"
      aria-label="Loading bars"
      data-testid="chart-skeleton"
    >
      <span className="q-chart-wait-label q-activity-line">
        <ActivityMark />
        Loading bars…
      </span>
      <svg
        className="q-skeleton-price"
        viewBox="0 0 100 100"
        preserveAspectRatio="none"
        aria-hidden="true"
      >
        {SKELETON_BARS.map((b, i) => {
          const x = i * step + step / 2;
          return (
            <g key={x}>
              <line
                x1={x}
                x2={x}
                y1={b.mid - b.wick}
                y2={b.mid + b.wick}
                vectorEffect="non-scaling-stroke"
              />
              <rect
                x={x - step * 0.3}
                width={step * 0.6}
                y={b.mid - b.body}
                height={b.body * 2}
              />
            </g>
          );
        })}
      </svg>
      <svg
        className="q-skeleton-volume"
        viewBox="0 0 100 100"
        preserveAspectRatio="none"
        aria-hidden="true"
      >
        {SKELETON_BARS.map((b, i) => (
          <rect
            key={i}
            x={i * step + step * 0.2}
            width={step * 0.6}
            y={100 - b.vol}
            height={b.vol}
          />
        ))}
      </svg>
      <div className="q-skeleton-gutter" aria-hidden="true" />
    </div>
  );
}

function StageError({
  error,
  onRetry,
}: {
  error: Error | null;
  onRetry?: () => void;
}) {
  const hint =
    error && "hint" in error && typeof error.hint === "string"
      ? error.hint
      : null;
  return (
    <div className="q-stage-message" role="alert">
      <div className="q-stage-failure">
        <p className="q-stage-title">{error?.message}</p>
        {hint && <p className="q-stage-hint">{hint}</p>}
        {onRetry && (
          <Button onClick={onRetry} className="q-stage-action">
            Try again
          </Button>
        )}
      </div>
    </div>
  );
}

function NoInstruments() {
  const setScreen = useUi((s) => s.setScreen);
  const openData = useDataTab((s) => s.open);
  return (
    <div className="q-stage-message">
      <EmptyState
        title="No instruments yet"
        art={<EmptyChartArt />}
        action={{
          label: "Add a symbol",
          onClick: () => {
            setScreen("watchlists");
          },
        }}
        secondary={{
          label: "Import a file",
          onClick: () => {
            setScreen("data");
            openData("import");
          },
        }}
      >
        Add a symbol to a watchlist, or import a file of bars.
      </EmptyState>
    </div>
  );
}

/** The dataset on screen has no bars: sync it, or import a file for this instrument. */
function NoBars({ instrument, tf }: { instrument: Instrument; tf: Timeframe }) {
  const setScreen = useUi((s) => s.setScreen);
  // A bar asked for (an issue, a search) has nothing to centre on here; left pending, it
  // would jump the chart when a sync or an import later fills the dataset.
  useEffect(() => {
    const pending = useUi.getState().assetFocus;
    if (pending) useUi.getState().clearAssetFocus(pending.nonce);
  }, []);
  const openData = useDataTab((s) => s.open);
  const sync = useSyncDataset();
  const { mutate } = sync;
  const start = () => {
    mutate({ instrumentId: instrument.id, tf });
  };
  const importFile = () => {
    setScreen("data");
    openData("import", { instrumentId: instrument.id });
  };
  return (
    <div className="q-stage-message">
      {isOfflineBlocked(sync.error) ? (
        <OfflineBlocked error={sync.error} onSwitched={start} />
      ) : (
        <>
          <EmptyState
            title={`No bars yet — Sync ${tf} for ${instrument.symbol} or Import a file`}
            art={<EmptyChartArt />}
            action={{
              label: `Sync ${tf} for ${instrument.symbol}`,
              onClick: start,
              // Enabled again once the request is answered: a queued sync that yields no bars can be retried.
              disabled: sync.isPending,
            }}
            secondary={{ label: "Import a file", onClick: importFile }}
          >
            {sync.isSuccess ? (
              <p role="status">
                Sync queued for {tf}. Bars appear here as they arrive.
              </p>
            ) : undefined}
          </EmptyState>
          {sync.error && <ErrorState error={sync.error} retry={start} />}
        </>
      )}
    </div>
  );
}

/** A faint axis with a few hollow candles: the shape of what will be here. */
function EmptyChartArt() {
  const candles = [
    [10, 30, 16],
    [26, 22, 14],
    [42, 26, 20],
    [58, 14, 18],
    [74, 18, 12],
    [90, 8, 16],
  ] as const;
  return (
    <svg
      className="q-empty-art"
      width="112"
      height="64"
      viewBox="0 0 112 64"
      aria-hidden="true"
    >
      <path d="M2 60.5h108" stroke="currentColor" strokeWidth="1" />
      {candles.map(([x, y, h]) => (
        <g key={x}>
          <path
            d={`M${String(x + 3.5)} ${String(y - 5)}v${String(h + 10)}`}
            stroke="currentColor"
          />
          <rect
            x={x}
            y={y}
            width="7"
            height={h}
            rx="1"
            fill="none"
            stroke="currentColor"
            strokeDasharray="2 2"
          />
        </g>
      ))}
    </svg>
  );
}
