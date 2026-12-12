import { Button } from "../../../design/primitives";
import type { Timeframe } from "../../../engine/bars";
import { formatBarTime, formatPrice } from "../format";
import { ResultEvidence } from "./ComparisonCard";
import type { AnalysisSnapshot, RetestSetup } from "./analysis";

interface Props {
  snapshot: AnalysisSnapshot;
  tf: Timeframe;
  precision: number;
  historical: boolean;
  hidden: boolean;
  undoDisabled: boolean;
  refreshDisabled: boolean;
  onUndo?: () => void;
  onApply?: () => void;
  applyDisabled?: boolean;
  onPlot?: ((setup: RetestSetup | null) => void) | undefined;
  plottedSetup?: RetestSetup | undefined;
  onToggle?: () => void;
  onRefresh?: () => void;
}

export function AnalysisCard({
  snapshot,
  tf,
  precision,
  historical,
  hidden,
  undoDisabled,
  refreshDisabled,
  onUndo,
  onApply,
  applyDisabled,
  onPlot,
  plottedSetup,
  onToggle,
  onRefresh,
}: Props) {
  const setup = snapshot.setup;
  const upward = snapshot.bias === "upward";
  const price = (value: number) => formatPrice(value, precision);
  return (
    <section
      className="q-asst-card q-analysis-card"
      aria-label="Chart analysis"
    >
      <p className="q-asst-note">
        {tf} · Through {formatBarTime(snapshot.visible_through_ms, tf)}
        {historical && " · Historical view"}
      </p>
      <strong className="q-analysis-bias">{snapshot.bias} bias</strong>
      <p>{snapshot.reason}</p>
      {snapshot.summary && snapshot.summary !== snapshot.reason && (
        <p>{snapshot.summary}</p>
      )}
      {setup && !historical ? (
        <>
          <strong>Hypothetical retest setup</strong>
          <dl className="q-analysis-levels">
            <dt>Entry reference</dt>
            <dd>
              {price(setup.entry)} · Wait for a test and a close{" "}
              {upward ? "above" : "below"}
            </dd>
            <dt>Take-profit reference</dt>
            <dd>{price(setup.take_profit)}</dd>
            <dt>Invalidation</dt>
            <dd>{price(setup.invalidation)}</dd>
            <dt>Potential move</dt>
            <dd>
              {formatPrice(setup.potential_move_pct, 2)}% ·{" "}
              {formatPrice(setup.reward_risk_ratio, 2)}:1 reward to risk
            </dd>
          </dl>
          <p className="q-asst-note">
            Before costs, assuming entry and exit at the reference prices.
            {setup.evidence_ids.length > 0 &&
              ` Evidence ${setup.evidence_ids.join(", ")}.`}
          </p>
        </>
      ) : !setup ? (
        <p>
          <strong>No clear setup</strong>
          {snapshot.no_setup_reason ? ` · ${snapshot.no_setup_reason}` : ""}
        </p>
      ) : null}
      {snapshot.notes.map((note) => (
        <p className="q-asst-note" key={note}>
          {note}
        </p>
      ))}
      {(snapshot.indicators.length > 0 || snapshot.drawings.length > 0) && (
        <div>
          <strong>Chart overlay</strong>
          <ul>
            {snapshot.indicators.map((item) => (
              <li key={JSON.stringify(item)}>
                {item.id.toUpperCase()}{" "}
                {Object.values(item.params ?? {}).join(", ")}
              </li>
            ))}
            {snapshot.drawings.map((item) => (
              <li key={item.id}>
                {item.label} · {item.evidence_ids.join(", ")}
              </li>
            ))}
          </ul>
        </div>
      )}
      <ResultEvidence evidence={snapshot.evidence} tf={tf} />
      <div className="q-analysis-controls">
        {onApply && (
          <Button size="compact" disabled={applyDisabled} onClick={onApply}>
            Apply overlay
          </Button>
        )}
        {onPlot && setup && !historical && (
          <Button
            size="compact"
            variant="quiet"
            onClick={() => {
              onPlot(plottedSetup === setup ? null : setup);
            }}
          >
            {plottedSetup === setup ? "Clear plotted setup" : "Plot setup"}
          </Button>
        )}
        {onUndo && snapshot.can_undo && (
          <Button
            size="compact"
            variant="quiet"
            disabled={undoDisabled}
            onClick={onUndo}
          >
            Undo analysis
          </Button>
        )}
        {onToggle && (
          <Button size="compact" variant="quiet" onClick={onToggle}>
            {hidden ? "Show AI overlay" : "Hide AI overlay"}
          </Button>
        )}
        {onRefresh && historical && (
          <Button size="compact" disabled={refreshDisabled} onClick={onRefresh}>
            Reanalyze
          </Button>
        )}
      </div>
    </section>
  );
}
