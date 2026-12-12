import { Search, Settings2 } from "lucide-react";
import { useState } from "react";

import { Button } from "../../design/primitives";
import type { components } from "../../engine/schema";
import { EmptyState } from "../../shared/states";
import { describeConfig, runTime } from "./describe";
import { ResultsTable, type ResultsTableProps } from "./ResultsTable";

interface ScanResultsProps {
  detail: components["schemas"]["ScanRunDetail"];
  features: ResultsTableProps["features"];
  watchlists: readonly { id: number; name: string }[];
  onUseSettings: () => void;
  onOpen: ResultsTableProps["onOpen"];
}

export function ScanResults({
  detail,
  features,
  watchlists,
  onUseSettings,
  onOpen,
}: ScanResultsProps) {
  const [filter, setFilter] = useState("");
  const { run, hits, skipped, notes } = detail;
  const query = filter.trim().toUpperCase();
  const visible =
    query === ""
      ? hits
      : hits.filter((hit) => hit.symbol.toUpperCase().includes(query));

  return (
    <section className="q-scan-result" aria-label="Completed scan">
      <header className="q-scan-result-header q-workspace-header">
        <div>
          <h3>
            {run.matched} <span>of {run.scanned} matched</span>
          </h3>
          <p className="q-scan-quiet">
            Run on {runTime(run.created_at)}; values are as of then.
          </p>
        </div>
        <Button icon={Settings2} onClick={onUseSettings}>
          Use run settings
        </Button>
      </header>
      <p className="q-scan-summary">
        {describeConfig(run.config, features, watchlists)}
      </p>
      {hits.length === 0 ? (
        <EmptyState title="Nothing matched">
          {run.scanned === 0
            ? "No instruments were scanned. Check the skipped instruments for details or try another timeframe."
            : `${String(run.matched)} of ${String(run.scanned)} instruments met every condition. Adjust a threshold or try another timeframe.`}
        </EmptyState>
      ) : (
        <>
          <div className="q-scan-result-tools">
            <label className="q-scan-search">
              <Search size={15} aria-hidden="true" />
              <input
                className="q-scan-input q-input"
                type="search"
                aria-label="Filter by symbol"
                placeholder="Filter by symbol"
                value={filter}
                onChange={(event) => {
                  setFilter(event.target.value);
                }}
              />
            </label>
            {(query !== "" || hits.length < run.matched) && (
              <span className="q-scan-quiet" role="status">
                Showing {visible.length} of {hits.length} available matches
              </span>
            )}
          </div>
          {visible.length === 0 ? (
            <EmptyState title="No symbols match this filter">
              Clear the filter or enter a different symbol.
            </EmptyState>
          ) : (
            <div
              className="q-scan-table-scroll q-table-scroll q-workspace-panel"
              role="region"
              aria-label="Matched instruments"
              tabIndex={0}
            >
              <ResultsTable
                config={run.config}
                hits={visible}
                features={features}
                onOpen={onOpen}
              />
            </div>
          )}
        </>
      )}
      {skipped.length > 0 && (
        <details className="q-scan-detail">
          <summary>{skipped.length} skipped</summary>
          <ul>
            {skipped.map((s) => (
              <li key={s.instrument_id}>
                {s.symbol}: {s.reason}
              </li>
            ))}
          </ul>
        </details>
      )}
      {notes.length > 0 && (
        <details className="q-scan-detail">
          <summary>Run notes</summary>
          {notes.map((note) => (
            <p key={note} className="q-scan-quiet">
              {note}
            </p>
          ))}
        </details>
      )}
    </section>
  );
}
