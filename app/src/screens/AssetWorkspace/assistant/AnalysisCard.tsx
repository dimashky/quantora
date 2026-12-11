import { Button } from "../../../design/primitives";
import type { Timeframe } from "../../../engine/bars";
import { formatBarTime, formatPrice } from "../format";
import type { AnalysisSnapshot } from "./analysis";

interface Props {
  snapshot: AnalysisSnapshot;
  tf: Timeframe;
  precision: number;
  historical: boolean;
  hidden: boolean;
  undoDisabled: boolean;
  refreshDisabled: boolean;
  onUndo: () => void;
  onToggle: () => void;
  onRefresh: () => void;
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
      {snapshot.evidence.length > 0 && (
        <details>
          <summary>Analysis evidence ({snapshot.evidence.length})</summary>
          <ul>
            {snapshot.evidence.map((item) => (
              <li key={item.id}>
                {item.source ?? item.tool.replaceAll("_", " ")}
                {item.as_of_ms === null
                  ? ""
                  : ` · ${formatBarTime(item.as_of_ms, tf)}`}
                <pre>{JSON.stringify(item.summary, null, 2)}</pre>
              </li>
            ))}
          </ul>
        </details>
      )}
      <div className="q-analysis-controls">
        {snapshot.can_undo && (
          <Button
            size="compact"
            variant="quiet"
            disabled={undoDisabled}
            onClick={onUndo}
          >
            Undo analysis
          </Button>
        )}
        <Button size="compact" variant="quiet" onClick={onToggle}>
          {hidden ? "Show AI overlay" : "Hide AI overlay"}
        </Button>
        {historical && (
          <Button size="compact" disabled={refreshDisabled} onClick={onRefresh}>
            Reanalyze
          </Button>
        )}
      </div>
    </section>
  );
}
