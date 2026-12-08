/** The open dataset's stored-forecast picker, shown only while the overlay is on. */

import { Button } from "../../design/primitives";
import type { components } from "../../engine/schema";
import { useUi } from "../../state/ui";
import { COPY } from "../forecastCopy";

export function ForecastBar({
  matches,
  id,
  onPick,
}: {
  matches: readonly components["schemas"]["ForecastSummary"][];
  id: string | null;
  onPick: (id: string) => void;
}) {
  const setScreen = useUi((s) => s.setScreen);
  return (
    <div className="q-asset-forecast">
      {matches.length === 0 ? (
        <p className="q-asset-forecast-note">{COPY.noneForDataset}</p>
      ) : (
        <label className="q-asset-forecast-field">
          <span className="q-visually-hidden">{COPY.history}</span>
          <select
            aria-label={COPY.history}
            value={id ?? ""}
            onChange={(event) => {
              onPick(event.target.value);
            }}
          >
            {matches.map((row) => (
              <option key={row.id} value={row.id}>
                {row.model_name}
              </option>
            ))}
          </select>
        </label>
      )}
      <Button
        type="button"
        variant="quiet"
        onClick={() => {
          setScreen("lab");
        }}
      >
        {COPY.openLab}
      </Button>
    </div>
  );
}
