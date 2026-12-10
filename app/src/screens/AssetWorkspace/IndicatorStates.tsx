/**
 * The indicators' status row: loading and failure (the engine's refusals in plain
 * language). The other states (calculating, provisional, no volume, flagged bars) are in
 * the chart's indicator legend, so none of them moves the chart.
 */

import { RotateCw } from "lucide-react";
import { useEffect, useState } from "react";

import { LoadingStatus } from "../../shared/Activity";
import { Button } from "../../design/primitives";
import { indicatorErrorText } from "./deriveStates";
import type { IndicatorStatus } from "./useIndicators";

/** True once `on` has held for `ms`. */
function useAfter(on: boolean, ms: number): boolean {
  const [late, setLate] = useState(false);
  useEffect(() => {
    if (!on) return;
    const t = setTimeout(() => {
      setLate(true);
    }, ms);
    return () => {
      clearTimeout(t);
      setLate(false);
    };
  }, [on, ms]);
  return on && late;
}

/**
 * Loading and failure, in a row under the toolbar. Calculating is not here: its chip sits
 * in the chart's indicator legend, so it never moves the chart.
 */
export function IndicatorStatusLine({
  status,
  error,
  onRetry,
}: {
  status: IndicatorStatus;
  error: Error | null;
  onRetry: () => void;
}) {
  // A short load is not worth a row: it would push the chart down and back.
  const slow = useAfter(status === "loading", 250);
  if (status === "error" || status === "out_of_step") {
    const { message, hint } = indicatorErrorText(error);
    return (
      <div className="q-ind-status" data-tone="error" role="alert">
        <span>{message}</span>
        {hint && <span className="q-ind-status-hint">{hint}</span>}
        <Button
          icon={RotateCw}
          variant="default"
          size="compact"
          onClick={onRetry}
        >
          Try again
        </Button>
      </div>
    );
  }
  if (status !== "loading" || !slow) return null;
  return <LoadingStatus className="q-ind-status" label="Loading indicators…" />;
}
