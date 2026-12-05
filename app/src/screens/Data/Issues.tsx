/**
 * Data -> Issues: every data-quality issue the engine flagged, newest first, read 500 at a
 * time into a virtual grid, filtered by instrument, timeframe, source and kind (each filter
 * goes to the engine). Each kind carries the chart's own amber glyph. A row opens Asset on
 * that dataset (its source viewed, never made primary), centred on the issue's first bar.
 *
 * Opened with a preset (the import wizard's result: an instrument and source), the filters
 * start from it.
 */

import { useState } from "react";

import { Button } from "../../design/primitives";
import { api } from "../../engine/client";
import { queryKeys } from "../../engine/queries";
import type { components } from "../../engine/schema";
import { useInstruments } from "../../shared/instruments";
import { useSettings } from "../../shared/settings";
import { EmptyState } from "../../shared/states";
import { type DataPreset, useDataTab } from "../../state/dataTab";
import { useEngineStatus } from "../../state/engineStatus";
import { useUi } from "../../state/ui";
import {
  TIMEFRAMES,
  isTimeframe,
  sortInstruments,
  useCoverage,
} from "../AssetWorkspace/data";
import { ISSUE_LABELS, issueLabel } from "../AssetWorkspace/format";
import { MarkGlyph } from "../AssetWorkspace/icons";
import { GRID_PAGE, type GridColumn, VirtualGrid } from "./VirtualGrid";
import { formatSpan, zonesFor } from "./when";

export type Issue = components["schemas"]["IssueOut"];

interface Filters {
  instrumentId?: number | undefined;
  tf?: string | undefined;
  source?: string | undefined;
  kind?: string | undefined;
}

const COLUMNS: readonly GridColumn[] = [
  { label: "Kind" },
  { label: "Instrument" },
  { label: "Timeframe" },
  { label: "Source" },
  { label: "When" },
  { label: "Detail" },
];

function issuesPage(f: Filters) {
  return (offset: number) => {
    const query = {
      ...(f.instrumentId !== undefined && { instrument_id: f.instrumentId }),
      ...(f.tf !== undefined && { tf: f.tf }),
      ...(f.source !== undefined && { source: f.source }),
      ...(f.kind !== undefined && { kind: f.kind }),
      limit: GRID_PAGE,
      offset,
    };
    return {
      queryKey: queryKeys.issues(query),
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        api("get", "/issues", { query, signal }),
    };
  };
}

function fromPreset(preset: DataPreset | undefined): Filters {
  return { instrumentId: preset?.instrumentId, source: preset?.source };
}

const orUndefined = (v: string) => (v === "" ? undefined : v);

export function Issues({ preset }: { preset?: DataPreset | undefined }) {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  const openTab = useDataTab((s) => s.open);
  const openAsset = useUi((s) => s.openAsset);
  const settings = useSettings();
  const instruments = useInstruments();
  const [filters, setFilters] = useState<Filters>(() => fromPreset(preset));
  const coverage = useCoverage(filters.instrumentId);

  const list = sortInstruments(instruments.data ?? []);
  const symbolOf = (id: number) =>
    list.find((i) => i.id === id)?.symbol ?? `Instrument ${String(id)}`;
  const zoneOf = zonesFor(settings.data?.display_tz, instruments.data);
  const sources = [
    ...new Set(
      (coverage.data ?? [])
        .filter((c) => filters.tf === undefined || c.timeframe === filters.tf)
        .map((c) => c.source),
    ),
  ];
  if (filters.source !== undefined && !sources.includes(filters.source))
    sources.unshift(filters.source);
  const filtered = Object.values(filters).some((v) => v !== undefined);
  const clear = () => {
    setFilters({});
  };

  const when = (i: Issue) =>
    i.ts_start === null
      ? "Whole dataset"
      : formatSpan(
          i.ts_start,
          i.ts_end ?? i.ts_start,
          i.timeframe,
          zoneOf(i.instrument_id, undefined, i.timeframe),
        );

  return (
    <section className="q-grid-panel" aria-labelledby="issues-title">
      <header className="q-grid-panel-head">
        <h2 id="issues-title" className="q-data-heading">
          Issues
        </h2>
      </header>
      <div className="q-issues-filters" role="group" aria-label="Filters">
        <label className="q-issues-filter">
          <span className="q-data-label">Instrument</span>
          <select
            className="q-input"
            value={filters.instrumentId ?? ""}
            onChange={(e) => {
              const v = e.target.value;
              setFilters((f) => ({
                ...f,
                instrumentId: v === "" ? undefined : Number(v),
                source: undefined,
              }));
            }}
          >
            <option value="">All instruments</option>
            {list.map((i) => (
              <option key={i.id} value={String(i.id)}>
                {i.symbol}
              </option>
            ))}
          </select>
        </label>
        <label className="q-issues-filter">
          <span className="q-data-label">Timeframe</span>
          <select
            className="q-input"
            value={filters.tf ?? ""}
            onChange={(e) => {
              const tf = orUndefined(e.target.value);
              setFilters((f) => ({ ...f, tf }));
            }}
          >
            <option value="">All timeframes</option>
            {TIMEFRAMES.map((tf) => (
              <option key={tf} value={tf}>
                {tf}
              </option>
            ))}
          </select>
        </label>
        <label className="q-issues-filter">
          <span className="q-data-label">Source</span>
          <select
            className="q-input"
            value={filters.source ?? ""}
            disabled={filters.instrumentId === undefined}
            onChange={(e) => {
              const source = orUndefined(e.target.value);
              setFilters((f) => ({ ...f, source }));
            }}
          >
            <option value="">
              {filters.instrumentId === undefined
                ? "Choose an instrument first"
                : "All sources"}
            </option>
            {sources.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
        <label className="q-issues-filter">
          <span className="q-data-label">Kind</span>
          <select
            className="q-input"
            value={filters.kind ?? ""}
            onChange={(e) => {
              const kind = orUndefined(e.target.value);
              setFilters((f) => ({ ...f, kind }));
            }}
          >
            <option value="">All kinds</option>
            {Object.entries(ISSUE_LABELS).map(([kind, text]) => (
              <option key={kind} value={kind}>
                {text}
              </option>
            ))}
          </select>
        </label>
        {filtered && (
          <Button variant="quiet" className="q-issues-clear" onClick={clear}>
            Clear filters
          </Button>
        )}
      </div>
      <VirtualGrid<Issue>
        // A new set of filters is a new list: focus and scroll start at the top.
        key={JSON.stringify(filters)}
        label="Issues"
        className="q-issues-grid"
        columns={COLUMNS}
        page={issuesPage(filters)}
        enabled={ready}
        loadingText="Loading issues"
        hint="Enter opens the dataset in Asset, centred on the issue."
        rowLabel={(i) =>
          [
            issueLabel(i.kind),
            `${symbolOf(i.instrument_id)} ${i.timeframe} ${i.source}`,
            when(i),
            i.detail,
          ]
            .filter(Boolean)
            .join(", ")
        }
        onOpen={(i) => {
          if (!isTimeframe(i.timeframe)) return;
          openAsset({
            instrumentId: i.instrument_id,
            tf: i.timeframe,
            source: i.source,
            ...(i.ts_start !== null && { ts: i.ts_start }),
          });
        }}
        cells={(i) => [
          <span className="q-issues-kind">
            <MarkGlyph kind={i.kind} />
            {issueLabel(i.kind)}
          </span>,
          <span className="q-grid-strong">{symbolOf(i.instrument_id)}</span>,
          i.timeframe,
          <span className="q-grid-ellipsis" title={i.source}>
            {i.source}
          </span>,
          <span className="q-grid-ellipsis">{when(i)}</span>,
          i.detail === null ? (
            <span className="q-data-quiet">—</span>
          ) : (
            <span className="q-grid-ellipsis" title={i.detail}>
              {i.detail}
            </span>
          ),
        ]}
        empty={
          <div className="q-data-pad">
            {filtered ? (
              <EmptyState
                title="No issues for these filters"
                action={{ label: "Clear filters", onClick: clear }}
              >
                Clear the filters to see every issue the checks found.
              </EmptyState>
            ) : (
              <EmptyState
                title="No issues found"
                action={{
                  label: "View coverage",
                  onClick: () => {
                    openTab("coverage");
                  },
                }}
              >
                Every stored bar passed its checks. Sync or import more data and
                it is checked as it arrives.
              </EmptyState>
            )}
          </div>
        }
      />
    </section>
  );
}
