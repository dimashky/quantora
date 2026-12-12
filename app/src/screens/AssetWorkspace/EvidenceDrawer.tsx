/**
 * The Evidence drawer: where the bars on the chart came from and what is known to be
 * wrong with them. Source (and the other sources for this timeframe), evidence kind,
 * volume scope, coverage, the marks drawn on the chart, corporate actions, and the most
 * recent issues (virtualised; choosing one brings its bar into view).
 *
 * It slides in on the drawer spring and never covers the chart: its column opens first,
 * and closes only after it has slid out. Choosing a source here makes it the primary for
 * the timeframe (what the chart and the rest of Quantora read by default); its left edge is
 * a splitter that sets the drawer's width.
 */

import { useVirtualizer } from "@tanstack/react-virtual";
import {
  type KeyboardEvent,
  type ReactNode,
  useId,
  useMemo,
  useEffect,
  useRef,
} from "react";

import { Button } from "../../design/primitives";
import { type DrawerTab as TabId, useDrawerTab } from "./drawerTab";
import { useStackedTables } from "./stackLabels";
import { DRAWER_MAX, DRAWER_MIN, DRAWER_STEP } from "./layout";
import { Splitter } from "./Splitter";
import { Chevron, Close } from "../../shared/icons";
import { RadioMenu } from "../../shared/RadioMenu";
import {
  FLAG_GAP,
  FLAG_MISSING_VOLUME,
  FLAG_OHLC_INVALID,
  FLAG_OUTLIER,
  FLAG_REVISED,
  type Timeframe,
} from "../../engine/bars";
import {
  type IndicatorDef,
  type IndicatorEvidence,
  type IndicatorSpec,
  columnPrefixFor,
} from "../../engine/indicators";
import { formatInZone } from "../../shared/time";
import type {
  CorporateAction,
  Coverage,
  DatasetSel,
  Instrument,
  Issue,
  Sessions,
} from "./data";
import { RegimesPanel } from "./RegimesPanel";
import { chosenComparisons } from "./comparisons";
import { RelationshipsPanel } from "./RelationshipsPanel";
import { StatsPanel } from "./StatsPanel";
import { StructurePanel, type StructurePanelProps } from "./StructurePanel";
import { TimeframesPanel } from "./TimeframesPanel";
import type { UseLevels } from "./useLevels";
import { useMtf } from "./useMtf";
import { useRegimes } from "./useRegimes";
import { useRelationships } from "./useRelationships";
import { useStats } from "./useStats";
import { instanceLabel } from "./indicatorSeries";
import { specKey } from "./layout";
import type { BarWindow } from "./window";
import {
  corporateActionLabel,
  evidenceKind,
  formatBarTime,
  formatCount,
  formatDate,
  formatDateTime,
  issueLabel,
  plural,
  pricePrecision,
  volumeScope,
} from "./format";
import { MarkGlyph } from "./icons";

export interface Loadable<T> {
  data: T | undefined;
  error: { message: string; hint?: string | null } | null;
}

export interface EvidenceDrawerProps {
  id: string;
  /** The Assistant tab's content (the chat); the tab is empty without it. */
  assistant?: ReactNode;
  assistantOpen?: boolean;
  open: boolean;
  onClose: () => void;
  instrument: Instrument | undefined;
  tf: Timeframe;
  sources: readonly Coverage[];
  source: string | undefined;
  /** Make `source` the primary for this timeframe. */
  onSource: (source: string) => void;
  sourceBusy: boolean;
  sourceError: { message: string; hint?: string | null } | null;
  width: number;
  onWidth: (width: number) => void;
  win: BarWindow | undefined;
  issues: Loadable<{ items: Issue[]; total: number }>;
  corporateActions: Loadable<CorporateAction[]>;
  onFocusIssue: (ts: number) => void;
  /** The indicators on the chart and what the engine said about them. */
  indicators?: {
    evidence: IndicatorEvidence | null;
    selection: IndicatorSpec[];
    defs?: IndicatorDef[];
    /** The display zone for times; UTC when absent. */
    zone?: string;
  } | null;
  /** What the Statistics tab calculates over: the bars window above, for this dataset. */
  stats?: {
    dataset: DatasetSel | null;
    sessions: Sessions;
    /** The chart's bars are the ones asked about. */
    ready: boolean;
    /** What volume-by-time slots are in ("ET" or "UTC"). */
    zoneLabel: string;
  } | null;
  /**
   * The Structure tab: whether the toolbar toggle is on, and the levels it asked for; and
   * the Patterns toggle with what it asked for.
   */
  structure?: {
    on: boolean;
    levels: UseLevels;
    /** Decimal places for prices. */
    precision?: number;
    patterns?: StructurePanelProps["patterns"];
  } | null;
  /**
   * The Relationships tab's picker: the instruments that can be chosen, the ids chosen to
   * compare the open one with (in the order chosen) and how to change them.
   */
  relationships?: {
    candidates: readonly Instrument[];
    selected: readonly number[];
    onSelected: (ids: number[]) => void;
  } | null;
}

const TABS: readonly { id: TabId; label: string }[] = [
  { id: "evidence", label: "Evidence" },
  { id: "statistics", label: "Statistics" },
  { id: "structure", label: "Structure" },
  { id: "timeframes", label: "Timeframes" },
  { id: "relationships", label: "Relationships" },
  { id: "regimes", label: "Regimes" },
];

const ROW_HEIGHT = 64;
/** The breakout lookback the statistics ask for (the engine default). */
const BREAKOUT_N = 20;

const MARK_KEY: readonly {
  kind: string;
  bit: number;
  label: string;
  note: string;
}[] = [
  {
    kind: "gap",
    bit: FLAG_GAP,
    label: "Gap",
    note: "Shaded; the dashed edge is where bars are missing",
  },
  {
    kind: "missing_volume",
    bit: FLAG_MISSING_VOLUME,
    label: "Missing volume",
    note: "Shaded",
  },
  {
    kind: "outlier",
    bit: FLAG_OUTLIER,
    label: "Outlier",
    note: "Ring above the bar",
  },
  {
    kind: "ohlc_invalid",
    bit: FLAG_OHLC_INVALID,
    label: "OHLC invalid",
    note: "Diamond above the bar",
  },
  {
    kind: "revised",
    bit: FLAG_REVISED,
    label: "Revised",
    note: "Dot above the bar",
  },
];

export function EvidenceDrawer(props: EvidenceDrawerProps) {
  const { id, open, instrument, tf, sources, source, win, issues } = props;
  const current = sources.find((s) => s.source === source);
  const { tab, setTab } = useDrawerTab();
  const rootRef = useRef<HTMLElement>(null);
  useStackedTables(rootRef);
  // The drawer starts on Evidence each time it is mounted.
  useEffect(
    () => () => {
      useDrawerTab.getState().setTab("evidence");
    },
    [],
  );
  const tabsId = useId();
  const tabRefs = useRef<Record<TabId, HTMLButtonElement | null>>({
    evidence: null,
    statistics: null,
    structure: null,
    timeframes: null,
    relationships: null,
    regimes: null,
  });

  /** Arrow keys, Home and End move between tabs (and select them). */
  const onTabKey = (e: KeyboardEvent, at: number) => {
    let to = -1;
    if (e.key === "ArrowRight") to = (at + 1) % TABS.length;
    else if (e.key === "ArrowLeft") to = (at - 1 + TABS.length) % TABS.length;
    else if (e.key === "Home") to = 0;
    else if (e.key === "End") to = TABS.length - 1;
    const next = TABS[to];
    if (!next) return;
    e.preventDefault();
    setTab(next.id);
    tabRefs.current[next.id]?.focus();
  };

  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape" && !e.defaultPrevented) {
      e.stopPropagation();
      props.onClose();
    }
  };

  return (
    <aside
      ref={rootRef}
      id={id}
      className="q-drawer"
      data-state={open ? "open" : "closed"}
      aria-label={props.assistantOpen ? "AI Assistant" : "Insights"}
      tabIndex={-1}
      inert={!open}
      style={{ width: props.width }}
      onKeyDown={onKeyDown}
    >
      <Splitter
        label={
          props.assistantOpen ? "Resize AI Assistant" : "Resize insights panel"
        }
        orientation="vertical"
        className="q-drawer-splitter"
        value={props.width}
        min={DRAWER_MIN}
        max={DRAWER_MAX}
        step={DRAWER_STEP}
        grow="ArrowLeft"
        shrink="ArrowRight"
        valueText={`${String(props.width)} pixels wide`}
        controls={id}
        onChange={props.onWidth}
        fromPointer={(point, el) => {
          const body = el.closest(".q-asset-body")?.getBoundingClientRect();
          return body ? body.right - point.clientX : props.width;
        }}
      />
      <header className="q-drawer-head q-workspace-header">
        <h2 className="q-drawer-title q-workspace-heading">
          {props.assistantOpen ? "AI Assistant" : "Insights"}
        </h2>
        <button
          type="button"
          className="q-icon-button q-press"
          aria-label={
            props.assistantOpen ? "Close AI Assistant" : "Close insights"
          }
          title={props.assistantOpen ? "Close AI Assistant" : "Close insights"}
          onClick={props.onClose}
        >
          <Close />
        </button>
      </header>

      <div
        className="q-drawer-tabs"
        hidden={props.assistantOpen}
        role="tablist"
        aria-label="Insight views"
      >
        {TABS.map((t, i) => (
          <button
            key={t.id}
            ref={(el) => {
              tabRefs.current[t.id] = el;
            }}
            type="button"
            role="tab"
            id={`${tabsId}-tab-${t.id}`}
            aria-selected={tab === t.id}
            aria-controls={`${tabsId}-panel-${t.id}`}
            tabIndex={tab === t.id ? 0 : -1}
            className="q-drawer-tab q-press"
            onClick={() => {
              setTab(t.id);
            }}
            onKeyDown={(e) => {
              onTabKey(e, i);
            }}
          >
            {t.label}
          </button>
        ))}
      </div>

      <div
        className="q-drawer-body"
        role="tabpanel"
        id={`${tabsId}-panel-evidence`}
        aria-labelledby={`${tabsId}-tab-evidence`}
        hidden={props.assistantOpen === true || tab !== "evidence"}
        tabIndex={0}
      >
        <SourceSection {...props} current={current} />
        <CoverageSection
          current={current}
          win={win}
          issues={issues.data?.items}
          tf={tf}
        />
        <IssuesSection
          tf={tf}
          issues={issues}
          onFocusIssue={props.onFocusIssue}
        />
        <MarksSection win={win} />
        <IndicatorsSection indicators={props.indicators ?? null} />
        <CorporateActionsSection
          instrument={instrument}
          actions={props.corporateActions}
        />
      </div>
      <div
        className="q-drawer-body"
        role="tabpanel"
        id={`${tabsId}-panel-statistics`}
        aria-labelledby={`${tabsId}-tab-statistics`}
        hidden={props.assistantOpen === true || tab !== "statistics"}
        tabIndex={0}
      >
        <StatisticsTab
          active={tab === "statistics" && open && !props.assistantOpen}
          stats={props.stats ?? null}
          win={win}
        />
      </div>
      <div
        className="q-drawer-body"
        role="tabpanel"
        id={`${tabsId}-panel-structure`}
        aria-labelledby={`${tabsId}-tab-structure`}
        hidden={props.assistantOpen === true || tab !== "structure"}
        tabIndex={0}
      >
        <StructurePanel
          on={props.structure?.on ?? false}
          levels={props.structure?.levels ?? { state: "idle" }}
          {...(props.structure?.precision !== undefined
            ? { precision: props.structure.precision }
            : {})}
          {...(props.structure?.patterns
            ? { patterns: props.structure.patterns }
            : {})}
        />
      </div>
      <div
        className="q-drawer-body"
        role="tabpanel"
        id={`${tabsId}-panel-timeframes`}
        aria-labelledby={`${tabsId}-tab-timeframes`}
        hidden={props.assistantOpen === true || tab !== "timeframes"}
        tabIndex={0}
      >
        <TimeframesTab
          active={tab === "timeframes" && open && !props.assistantOpen}
          stats={props.stats ?? null}
        />
      </div>
      <div
        className="q-drawer-body"
        role="tabpanel"
        id={`${tabsId}-panel-relationships`}
        aria-labelledby={`${tabsId}-tab-relationships`}
        hidden={props.assistantOpen === true || tab !== "relationships"}
        tabIndex={0}
      >
        <RelationshipsTab
          active={tab === "relationships" && open && !props.assistantOpen}
          instrument={instrument}
          tf={tf}
          stats={props.stats ?? null}
          win={win}
          relationships={props.relationships ?? null}
        />
      </div>
      <div
        className="q-drawer-body"
        role="tabpanel"
        id={`${tabsId}-panel-regimes`}
        aria-labelledby={`${tabsId}-tab-regimes`}
        hidden={props.assistantOpen === true || tab !== "regimes"}
        tabIndex={0}
      >
        <RegimesTab
          active={tab === "regimes" && open && !props.assistantOpen}
          instrument={instrument}
          tf={tf}
          stats={props.stats ?? null}
          win={win}
        />
      </div>
      <div className="q-drawer-body" hidden={!props.assistantOpen}>
        {props.assistant}
      </div>
    </aside>
  );
}

function StatisticsTab({
  active,
  stats,
  win,
}: {
  active: boolean;
  stats: EvidenceDrawerProps["stats"] | null;
  win: BarWindow | undefined;
}) {
  const result = useStats({
    dataset: stats?.dataset ?? null,
    sessions: stats?.sessions ?? "all",
    win: win ?? null,
    enabled: active && stats?.ready === true,
  });
  return (
    <StatsPanel
      stats={result}
      zoneLabel={stats?.zoneLabel ?? "UTC"}
      breakoutN={BREAKOUT_N}
    />
  );
}

function TimeframesTab({
  active,
  stats,
}: {
  active: boolean;
  stats: EvidenceDrawerProps["stats"] | null;
}) {
  const result = useMtf({
    dataset: stats?.dataset ?? null,
    sessions: stats?.sessions ?? "all",
    enabled: active && stats?.ready === true,
  });
  return <TimeframesPanel mtf={result} />;
}

function RelationshipsTab({
  active,
  instrument,
  tf,
  stats,
  win,
  relationships,
}: {
  active: boolean;
  instrument: Instrument | undefined;
  tf: Timeframe;
  stats: EvidenceDrawerProps["stats"] | null;
  win: BarWindow | undefined;
  relationships: EvidenceDrawerProps["relationships"] | null;
}) {
  const candidates = relationships?.candidates ?? [];
  const selected = relationships?.selected ?? [];
  // A saved choice that is no longer an instrument is not asked for.
  const compareIds = chosenComparisons(
    selected,
    candidates,
    instrument?.id,
  ).map((i) => i.id);
  const result = useRelationships({
    win: win ?? null,
    sessions: stats?.sessions ?? "all",
    compareIds,
    enabled: active && stats?.ready === true,
  });
  return (
    <RelationshipsPanel
      result={result}
      base={instrument}
      candidates={candidates}
      selected={selected}
      onSelected={relationships?.onSelected ?? (() => undefined)}
      tf={tf}
    />
  );
}

function RegimesTab({
  active,
  instrument,
  tf,
  stats,
  win,
}: {
  active: boolean;
  instrument: Instrument | undefined;
  tf: Timeframe;
  stats: EvidenceDrawerProps["stats"] | null;
  win: BarWindow | undefined;
}) {
  const result = useRegimes({
    win: win ?? null,
    sessions: stats?.sessions ?? "all",
    enabled: active && stats?.ready === true,
  });
  return (
    <RegimesPanel
      result={result}
      tf={tf}
      precision={pricePrecision(instrument, win?.c[win.c.length - 1])}
    />
  );
}

function Section({
  title,
  aside,
  children,
  className,
}: {
  title: string;
  aside?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  const headingId = `q-ev-${title.toLowerCase().replace(/\W+/g, "-")}`;
  return (
    <section
      className={`q-ev-section ${className ?? ""}`}
      aria-labelledby={headingId}
    >
      <h3 id={headingId} className="q-ev-heading">
        {title}
        {aside}
      </h3>
      {children}
    </section>
  );
}

function Fact({
  term,
  value,
  detail,
}: {
  term: string;
  value: string;
  detail: string;
}) {
  return (
    <div className="q-ev-fact">
      <dt>{term}</dt>
      <dd>
        <span className="q-ev-value">{value}</span>
        <span className="q-ev-detail">{detail}</span>
      </dd>
    </div>
  );
}

function SourceSection({
  sources,
  source,
  onSource,
  sourceBusy,
  sourceError,
  win,
  instrument,
  current,
}: EvidenceDrawerProps & { current: Coverage | undefined }) {
  const assetClass = instrument?.asset_class ?? "";
  const kind = evidenceKind(
    win?.meta.evidenceKind ??
      (source?.startsWith("derived:") ? "calculated" : "observed"),
    current?.derived_from ?? null,
  );
  const scope = volumeScope(
    win?.meta.volumeScope ?? current?.volume_scope ?? "unknown",
    assetClass,
  );
  const equity = assetClass === "equity" || assetClass === "etf";
  return (
    <Section title="Source" className="q-ev-source">
      <RadioMenu
        label="Sources for this timeframe"
        value={source ?? ""}
        options={sources.map((s) => ({
          value: s.source,
          label: (
            <>
              {s.source}
              {s.is_primary && <span className="q-badge">Primary</span>}
            </>
          ),
        }))}
        onChange={onSource}
        emptyLabel="No sources yet"
        trigger={
          <button
            type="button"
            className="q-source-trigger"
            aria-busy={sourceBusy}
            disabled={sourceBusy}
            aria-label={`Source: ${source ?? "none"}`}
          >
            <span className="q-source-name">{source ?? "None"}</span>
            {current?.is_primary && <span className="q-badge">Primary</span>}
            <span className="q-source-count">
              {sources.length === 1
                ? "Only source"
                : `${String(sources.length)} sources`}
            </span>
            <Chevron />
          </button>
        }
      />
      {sourceError && <ErrorText error={sourceError} />}
      {sources.length > 1 && (
        <p className="q-ev-note">
          Choosing a source makes it the primary for this timeframe.
        </p>
      )}
      {(current ?? win) && (
        <dl className="q-ev-facts">
          <Fact term="Evidence" value={kind.label} detail={kind.detail} />
          <Fact term="Volume" value={scope.label} detail={scope.detail} />
          <Fact
            term="Prices"
            value={equity ? "Split-adjusted" : "As recorded"}
            detail={
              equity
                ? "Stored raw; splits are applied when the bars are read."
                : "No splits apply to this instrument."
            }
          />
        </dl>
      )}
    </Section>
  );
}

function CoverageSection({
  current,
  win,
  issues,
  tf,
}: {
  current: Coverage | undefined;
  win: BarWindow | undefined;
  issues: Issue[] | undefined;
  tf: Timeframe;
}) {
  if (current?.start_ts == null || current.end_ts === null) {
    return (
      <Section title="Coverage">
        <p className="q-ev-empty">No bars stored for this timeframe yet.</p>
      </Section>
    );
  }
  const start = current.start_ts;
  const end = current.end_ts;
  const span = Math.max(1, end - start);
  const pos = (ts: number) =>
    `${String(Math.min(100, Math.max(0, ((ts - start) / span) * 100)))}%`;
  const n = win?.ts.length ?? 0;
  const winFrom = n > 0 ? (win?.ts[0] ?? start) : start;
  const winTo = n > 0 ? (win?.ts[n - 1] ?? end) : end;
  return (
    <Section title="Coverage">
      <div className="q-ev-coverage">
        <p className="q-ev-range">
          {formatDate(start)} – {formatDate(end)}
        </p>
        <p className="q-ev-count">{plural(current.bar_count, "bar")}</p>
        <div className="q-strip" aria-hidden="true">
          <div className="q-strip-track" />
          {n > 0 && (
            <div
              className="q-strip-window"
              style={{
                left: pos(winFrom),
                width: `calc(${pos(winTo)} - ${pos(winFrom)})`,
              }}
            />
          )}
          {issues?.map(
            (i) =>
              i.ts_start !== null && (
                <span
                  key={i.id}
                  className="q-strip-tick"
                  style={{ left: pos(i.ts_start) }}
                />
              ),
          )}
        </div>
        {n > 0 && (
          <p className="q-strip-legend">
            On the chart: {formatBarTime(winFrom, tf)}
            {win?.hasMoreAfter ? ` to ${formatBarTime(winTo, tf)}` : " onwards"}
          </p>
        )}
        {win?.hasMoreBefore && (
          <p className="q-ev-note">
            {formatCount(n)} bars loaded. Scroll the chart back for older ones.
          </p>
        )}
      </div>
      <p className="q-ev-note">
        {current.last_synced_at !== null
          ? `Last synced ${formatDateTime(current.last_synced_at)} UTC`
          : current.source.startsWith("import:") ||
              current.source.startsWith("derived:import:")
            ? "Imported from a file; never synced"
            : "Not synced yet"}
      </p>
    </Section>
  );
}

function MarksSection({ win }: { win: BarWindow | undefined }) {
  const counts = useMemo(() => {
    const out = new Map<number, number>();
    const flags = win?.flags;
    if (!flags) return out;
    for (const { bit } of MARK_KEY) out.set(bit, 0);
    for (const f of flags) {
      if (f === 0) continue;
      for (const { bit } of MARK_KEY)
        if (f & bit) out.set(bit, (out.get(bit) ?? 0) + 1);
    }
    return out;
  }, [win]);
  return (
    <Section title="Marks on the chart">
      <ul className="q-marks">
        {MARK_KEY.map((m) => {
          const count = counts.get(m.bit) ?? 0;
          return (
            <li
              key={m.kind}
              className="q-mark"
              data-active={count > 0 ? "" : undefined}
            >
              <MarkGlyph kind={m.kind} />
              <span className="q-mark-label">
                {m.label}
                <span className="q-ev-detail">{m.note}</span>
              </span>
              <span className="q-mark-count" aria-label={plural(count, "bar")}>
                {formatCount(count)}
              </span>
            </li>
          );
        })}
      </ul>
    </Section>
  );
}

const ADJUST_LABEL: Record<string, string> = {
  split: "Split-adjusted",
  none: "Raw prices",
};

const NULL_REASON: Record<string, string> = {
  warmup: "warm-up",
  undefined: "undefined",
  missing_volume: "missing volume",
};

function IndicatorsSection({
  indicators,
}: {
  indicators: EvidenceDrawerProps["indicators"] | null;
}) {
  const selection = indicators?.selection ?? [];
  if (!indicators || selection.length === 0)
    return (
      <Section title="Indicators">
        <p className="q-ev-empty">No indicators on the chart.</p>
      </Section>
    );
  const { evidence, defs, zone = "UTC" } = indicators;
  if (!evidence)
    return (
      <Section title="Indicators">
        <p className="q-ev-empty">Not calculated yet.</p>
      </Section>
    );
  const scope = volumeScope(evidence.volume_scope, "");
  const time = (ms: number | null) =>
    ms === null ? "—" : formatInZone(ms, zone);
  const flagged = Object.entries(evidence.flagged_counts).filter(
    ([, n]) => n > 0,
  );
  return (
    <Section title="Indicators">
      <dl className="q-ev-facts">
        <Fact
          term="Evidence"
          value="Calculated"
          detail="Built by Quantora from the bars on the chart. Not a signal."
        />
        <Fact
          term="Source"
          value={evidence.source}
          detail={`${evidence.timeframe} bars`}
        />
        <Fact
          term="Range"
          value={`${time(evidence.range_start)} to ${time(evidence.range_end)}`}
          detail="Times in the display zone."
        />
        <Fact
          term="Adjust"
          value={ADJUST_LABEL[evidence.adjust] ?? evidence.adjust}
          detail="How prices were read for the calculation."
        />
        <Fact
          term="Sessions"
          value={
            evidence.sessions === "regular" ? "Regular hours" : "All hours"
          }
          detail="Which bars were used."
        />
        <Fact term="Volume" value={scope.label} detail={scope.detail} />
        <Fact
          term="Engine"
          value={evidence.engine_version}
          detail="Version of the calculation code."
        />
        <Fact
          term="Inputs"
          value={evidence.input_fingerprint}
          detail="Fingerprint of the bars used."
        />
      </dl>
      <ul className="q-ev-indicators">
        {selection.map((spec) => {
          const key = specKey(spec);
          const def = defs?.find((d) => d.id === spec.id);
          const prefix = def ? `${columnPrefixFor(def, spec.params)}.` : null;
          const cols = prefix
            ? Object.keys(evidence.first_valid)
                .concat(Object.keys(evidence.null_counts))
                .filter(
                  (c, i, all) => c.startsWith(prefix) && all.indexOf(c) === i,
                )
            : [];
          const firsts = cols.flatMap((c) => {
            const v = evidence.first_valid[c];
            return typeof v === "number" ? [v] : [];
          });
          const nulls = cols.flatMap((c) => {
            const parts = Object.entries(evidence.null_counts[c] ?? {})
              .filter(([, n]) => n > 0)
              .map(([r, n]) => `${NULL_REASON[r] ?? r} ${formatCount(n)}`);
            return parts.length
              ? [`${c.slice(prefix?.length ?? 0)}: ${parts.join(", ")}`]
              : [];
          });
          // The settings in the registry's order, defaults filled in.
          const params = (
            def?.params.map((p) => p.name) ?? Object.keys(spec.params)
          )
            .map((k) => {
              const v =
                spec.params[k] ??
                def?.params.find((p) => p.name === k)?.default;
              return v === undefined ? null : `${k} ${String(v)}`;
            })
            .filter((x) => x !== null)
            .join(", ");
          return (
            <li key={key}>
              <span className="q-ev-value">{instanceLabel(spec, def)}</span>
              <span className="q-ev-detail">
                {params ? `Settings: ${params}` : "No settings"}
              </span>
              <span className="q-ev-detail">
                {firsts.length
                  ? `First valid bar: ${time(Math.min(...firsts))}`
                  : "No valid bar in the series yet"}
              </span>
              {nulls.map((n) => (
                <span key={n} className="q-ev-detail">
                  Empty values, {n}
                </span>
              ))}
            </li>
          );
        })}
      </ul>
      {flagged.length > 0 && (
        <p className="q-ev-detail">
          Flagged bars in the window:{" "}
          {flagged
            .map(([k, n]) => `${issueLabel(k)} ${formatCount(n)}`)
            .join(", ")}
        </p>
      )}
      {evidence.notes
        .filter(
          (n) =>
            !evidence.provisional.active || n !== evidence.provisional.message,
        )
        .map((n) => (
          <p key={n} className="q-ev-detail">
            {n}
          </p>
        ))}
      {evidence.provisional.active && (
        <p className="q-ev-provisional">
          {evidence.provisional.message ?? "Provisional"}
        </p>
      )}
    </Section>
  );
}

function CorporateActionsSection({
  instrument,
  actions,
}: {
  instrument: Instrument | undefined;
  actions: Loadable<CorporateAction[]>;
}) {
  const equity =
    instrument?.asset_class === "equity" || instrument?.asset_class === "etf";
  let body: ReactNode;
  if (actions.error) body = <ErrorText error={actions.error} />;
  else if (!actions.data) body = <p className="q-ev-empty">Loading…</p>;
  else if (actions.data.length === 0)
    body = (
      <p className="q-ev-empty">
        {equity
          ? `None recorded for ${instrument.symbol}.`
          : "Splits and dividends apply to stocks and ETFs only."}
      </p>
    );
  else
    body = (
      <ul className="q-actions">
        {actions.data.map((a) => (
          <li key={`${a.ex_date}-${a.kind}-${a.source}`}>
            <span>{corporateActionLabel(a.kind, a.ratio)}</span>
            <span className="q-ev-detail">
              {a.ex_date} from {a.source}
            </span>
          </li>
        ))}
      </ul>
    );
  return <Section title="Corporate actions">{body}</Section>;
}

function ErrorText({
  error,
}: {
  error: { message: string; hint?: string | null };
}) {
  return (
    <div className="q-ev-error">
      <p>{error.message}</p>
      {error.hint && <p className="q-ev-detail">{error.hint}</p>}
    </div>
  );
}

function IssuesSection({
  tf,
  issues,
  onFocusIssue,
}: {
  tf: Timeframe;
  issues: Loadable<{ items: Issue[]; total: number }>;
  onFocusIssue: (ts: number) => void;
}) {
  const items = issues.data?.items ?? [];
  const total = issues.data?.total ?? 0;
  return (
    <Section
      title="Issues"
      className="q-ev-issues"
      aside={
        issues.data && (
          <span
            className="q-ev-heading-count"
            data-zero={total === 0 ? "" : undefined}
          >
            {formatCount(total)}
          </span>
        )
      }
    >
      {issues.error ? (
        <ErrorText error={issues.error} />
      ) : !issues.data ? (
        <p className="q-ev-empty">Loading…</p>
      ) : items.length === 0 ? (
        <p className="q-ev-empty">No issues found in this dataset.</p>
      ) : (
        <>
          <IssueList items={items} tf={tf} onFocusIssue={onFocusIssue} />
          {total > items.length && (
            <p className="q-ev-note">
              Showing the {formatCount(items.length)} most recent of{" "}
              {formatCount(total)}.
            </p>
          )}
        </>
      )}
    </Section>
  );
}

function IssueList({
  items,
  tf,
  onFocusIssue,
}: {
  items: Issue[];
  tf: Timeframe;
  onFocusIssue: (ts: number) => void;
}) {
  const scrollRef = useRef<HTMLDivElement>(null);
  // TanStack Virtual returns fresh functions each render, so the compiler leaves this
  // component unmemoised, which is what the virtualiser needs.
  // eslint-disable-next-line react-hooks/incompatible-library
  const virtual = useVirtualizer({
    count: items.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 6,
  });
  return (
    <div ref={scrollRef} className="q-issues-scroll">
      <ul
        className="q-issues"
        aria-label="Issues"
        style={{ height: virtual.getTotalSize() }}
      >
        {virtual.getVirtualItems().map((row) => {
          const issue = items[row.index];
          if (!issue) return null;
          const at = issue.ts_start;
          return (
            <li
              key={issue.id}
              className="q-issue"
              aria-setsize={items.length}
              aria-posinset={row.index + 1}
              style={{
                transform: `translateY(${String(row.start)}px)`,
                height: ROW_HEIGHT,
              }}
            >
              <Button
                variant="quiet"
                className="q-issue-button"
                title={issue.detail ?? undefined}
                disabled={at === null}
                onClick={() => {
                  if (at !== null) onFocusIssue(at);
                }}
              >
                <MarkGlyph kind={issue.kind} />
                <span className="q-issue-text">
                  <span className="q-issue-line">
                    <span className="q-issue-kind">
                      {issueLabel(issue.kind)}
                    </span>
                    <span className="q-issue-time">
                      {at !== null ? formatBarTime(at, tf) : "Whole dataset"}
                    </span>
                  </span>
                  {issue.detail && (
                    <span className="q-issue-detail">{issue.detail}</span>
                  )}
                </span>
              </Button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
