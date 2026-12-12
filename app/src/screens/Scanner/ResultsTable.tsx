/** A run's matches as a table: values, caveats as words, and Open per row. */

import { Button } from "../../design/primitives";
import type { components } from "../../engine/schema";
import { formatBarTime } from "../AssetWorkspace/format";
import { caveatText, formatValue } from "./describe";

type FeatureDef = components["schemas"]["FeatureDef"];
type ScanHit = components["schemas"]["ScanHit"];
type ScanBody = components["schemas"]["ScanBody"];

export interface ResultsTableProps {
  config: ScanBody;
  hits: readonly ScanHit[];
  features: readonly FeatureDef[];
  onOpen: (hit: ScanHit) => void;
}

export function ResultsTable({
  config,
  hits,
  features,
  onOpen,
}: ResultsTableProps) {
  const byId = new Map(features.map((f) => [f.id, f]));
  // The sorted feature first, then each condition's feature once.
  const ids = [
    ...new Set([
      ...(config.sort ? [config.sort] : []),
      ...config.conditions.map((c) => c.feature),
    ]),
  ].filter((id) => id !== "last_ts");
  const tf = config.tf;
  return (
    <table className="q-scan-table q-workspace-table" aria-label="Scan results">
      <thead>
        <tr>
          <th scope="col">Symbol</th>
          <th scope="col">Last bar</th>
          {ids.map((id) => (
            <th key={id} scope="col" className="q-scan-num">
              {byId.get(id)?.label ?? id}
            </th>
          ))}
          <th scope="col">Notes</th>
          <th scope="col">Open</th>
        </tr>
      </thead>
      <tbody>
        {hits.map((h) => (
          <tr key={h.instrument_id}>
            <th scope="row">{h.symbol}</th>
            <td>{formatBarTime(h.caveats.last_ts, tf)}</td>
            {ids.map((id) => (
              <td key={id} className="q-scan-num">
                {formatValue(byId.get(id), h.features[id] ?? null)}
              </td>
            ))}
            <td>{caveatText(h.caveats)}</td>
            <td>
              <Button
                aria-label={`Open ${h.symbol}`}
                onClick={() => {
                  onOpen(h);
                }}
              >
                Open
              </Button>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
