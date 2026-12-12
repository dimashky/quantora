/**
 * Data -> Coverage: every dataset the engine holds, one row each (instrument, timeframe,
 * source with its Primary badge, evidence kind, range, bar count, last sync, last error),
 * read 500 at a time into a virtual grid. A row opens Asset on that very dataset: its source
 * is viewed, never made primary by opening it.
 *
 * Evidence kind is computed from the source (a `derived:` source is calculated); times are
 * in the display-time-zone setting, and daily and longer ranges are session dates.
 */

import { api } from "../../engine/client";
import { queryKeys } from "../../engine/queries";
import type { components } from "../../engine/schema";
import { useInstruments } from "../../shared/instruments";
import { useSettings } from "../../shared/settings";
import { EmptyState } from "../../shared/states";
import { useDataTab } from "../../state/dataTab";
import { useEngineStatus } from "../../state/engineStatus";
import { useUi } from "../../state/ui";
import { isTimeframe } from "../AssetWorkspace/data";
import { count } from "./data";
import { GRID_PAGE, type GridColumn, VirtualGrid } from "./VirtualGrid";
import { evidenceOf, formatSpan, formatWhenIn, zonesFor } from "./when";

export type CoverageRow = components["schemas"]["CoverageRow"];

const COLUMNS: readonly GridColumn[] = [
  { label: "Instrument" },
  { label: "Timeframe" },
  { label: "Source" },
  { label: "Evidence" },
  { label: "Range" },
  { label: "Bars", numeric: true },
  { label: "Last synced" },
  { label: "Last error" },
];

const coveragePage = (offset: number) => {
  const query = { limit: GRID_PAGE, offset };
  return {
    queryKey: queryKeys.coverageList(query),
    queryFn: ({ signal }: { signal: AbortSignal }) =>
      api("get", "/coverage", { query, signal }),
  };
};

export function Coverage() {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  const openTab = useDataTab((s) => s.open);
  const openAsset = useUi((s) => s.openAsset);
  const settings = useSettings();
  const instruments = useInstruments();
  const zoneOf = zonesFor(settings.data?.display_tz, instruments.data);

  const label = (r: CoverageRow) =>
    [
      `${r.symbol} ${r.timeframe} ${r.source}${r.is_primary ? ", primary" : ""}`,
      evidenceOf(r.source),
      `${count(r.bar_count)} bars`,
    ].join(", ");

  return (
    <section className="q-grid-panel" aria-labelledby="coverage-title">
      <header className="q-grid-panel-head">
        <h2 id="coverage-title" className="q-data-heading q-workspace-heading">
          Coverage
        </h2>
      </header>
      <VirtualGrid<CoverageRow>
        label="Coverage"
        className="q-coverage-grid"
        columns={COLUMNS}
        page={coveragePage}
        enabled={ready}
        rowLabel={label}
        loadingText="Loading coverage"
        hint="Enter opens the dataset in Asset."
        onOpen={(r) => {
          if (!isTimeframe(r.timeframe)) return;
          openAsset({
            instrumentId: r.instrument_id,
            tf: r.timeframe,
            source: r.source,
          });
        }}
        cells={(r) => {
          const zone = zoneOf(r.instrument_id, r.asset_class);
          return [
            <span className="q-grid-strong">{r.symbol}</span>,
            r.timeframe,
            <span className="q-cov-source">
              <span className="q-grid-ellipsis" title={r.source}>
                {r.source}
              </span>
              {r.is_primary && <span className="q-cov-primary">Primary</span>}
            </span>,
            evidenceOf(r.source),
            r.start_ts !== null && r.end_ts !== null ? (
              <span className="q-grid-ellipsis">
                {formatSpan(
                  r.start_ts,
                  r.end_ts,
                  r.timeframe,
                  zoneOf(r.instrument_id, r.asset_class, r.timeframe),
                )}
              </span>
            ) : (
              "—"
            ),
            count(r.bar_count),
            r.last_synced_at === null
              ? "Never"
              : formatWhenIn(r.last_synced_at, zone),
            r.last_error === null ? (
              <span className="q-data-quiet">—</span>
            ) : (
              <span
                className="q-grid-ellipsis q-cov-error"
                title={r.last_error}
              >
                {r.last_error}
              </span>
            ),
          ];
        }}
        empty={
          <div className="q-data-pad">
            <EmptyState
              title="No datasets yet"
              action={{
                label: "Sync a dataset",
                onClick: () => {
                  openTab("sync");
                },
              }}
              secondary={{
                label: "Import a file",
                onClick: () => {
                  openTab("import");
                },
              }}
            >
              Sync bars from a provider, or import a file of bars. Each dataset
              is listed here with its range and checks.
            </EmptyState>
          </div>
        }
      />
    </section>
  );
}
