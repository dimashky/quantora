/** The recent runs, newest first; opening one shows it read-only. */

import { Button } from "../../design/primitives";
import type { components } from "../../engine/schema";
import { describeUniverse, runTime } from "./describe";

type ScanRun = components["schemas"]["ScanRun"];

export interface RunsListProps {
  runs: readonly ScanRun[];
  watchlists: readonly { id: number; name: string }[];
  openId: number | null;
  onOpen: (id: number) => void;
}

export function RunsList({ runs, watchlists, openId, onOpen }: RunsListProps) {
  return (
    <ul className="q-scan-runs" aria-label="Recent runs">
      {runs.map((r) => (
        <li key={r.id}>
          <Button
            variant="quiet"
            className="q-current-row"
            aria-label={`Open run of ${runTime(r.created_at)}`}
            aria-current={r.id === openId ? "true" : undefined}
            onClick={() => {
              onOpen(r.id);
            }}
          >
            <span>{runTime(r.created_at)}</span>
            <span className="q-scan-quiet">
              {describeUniverse(r.config.universe, watchlists)}, {r.config.tf}:{" "}
              {r.matched} of {r.scanned} matched
            </span>
          </Button>
        </li>
      ))}
    </ul>
  );
}
