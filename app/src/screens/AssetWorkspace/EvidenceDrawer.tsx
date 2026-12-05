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
import { type KeyboardEvent, type ReactNode, useMemo, useRef } from "react";

import { Button } from "../../design/primitives";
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
import type { CorporateAction, Coverage, Instrument, Issue } from "./data";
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
  volumeScope,
} from "./format";
import { MarkGlyph } from "./icons";

export interface Loadable<T> {
  data: T | undefined;
  error: { message: string; hint?: string | null } | null;
}

export interface EvidenceDrawerProps {
  id: string;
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
}

const ROW_HEIGHT = 52;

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

  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape" && !e.defaultPrevented) {
      e.stopPropagation();
      props.onClose();
    }
  };

  return (
    <aside
      id={id}
      className="q-drawer"
      data-state={open ? "open" : "closed"}
      aria-label="Evidence"
      tabIndex={-1}
      inert={!open}
      style={{ width: props.width }}
      onKeyDown={onKeyDown}
    >
      <Splitter
        label="Resize evidence drawer"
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
      <header className="q-drawer-head">
        <h2 className="q-drawer-title">Evidence</h2>
        <button
          type="button"
          className="q-icon-button q-press"
          aria-label="Close evidence"
          onClick={props.onClose}
        >
          <Close />
        </button>
      </header>

      <div className="q-drawer-body">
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
        <CorporateActionsSection
          instrument={instrument}
          actions={props.corporateActions}
        />
      </div>
    </aside>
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
    <Section title="Source">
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
              {sources.length > 1
                ? `${String(sources.length)} sources`
                : "Only source"}
            </span>
            <Chevron />
          </button>
        }
      />
      {sourceError && <ErrorText error={sourceError} />}
      <p className="q-ev-note">
        Choosing a source makes it the primary for this timeframe.
      </p>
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
      <p className="q-ev-range">
        {formatDate(start)} – {formatDate(end)}
      </p>
      <p className="q-ev-count">{plural(current.bar_count, "bar")}</p>
      <div className="q-strip" aria-hidden="true">
        <div className="q-strip-track" />
        <div
          className="q-strip-window"
          style={{
            left: pos(winFrom),
            width: `calc(${pos(winTo)} - ${pos(winFrom)})`,
          }}
        />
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
      <div className="q-strip-legend">
        <span>
          On the chart: {formatBarTime(winFrom, tf)}
          {win?.hasMoreAfter ? ` to ${formatBarTime(winTo, tf)}` : " onwards"}
        </span>
      </div>
      {win?.hasMoreBefore && (
        <p className="q-ev-note">
          {formatCount(n)} bars loaded. Scroll the chart back for older ones.
        </p>
      )}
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
