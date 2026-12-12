import { Button } from "../../../design/primitives";
import type { Timeframe } from "../../../engine/bars";
import type { components } from "../../../engine/schema";
import { formatBarTime, formatPrice } from "../format";
import type { RetestSetup } from "./analysis";

type Evidence = components["schemas"]["AnalysisEvidence"];

export function ResultEvidence({
  evidence,
  tf,
}: {
  evidence: Evidence[];
  tf: Timeframe;
}) {
  if (!evidence.length) return null;
  return (
    <details>
      <summary>Evidence ({evidence.length})</summary>
      <ul className="q-asst-evidence-list">
        {evidence.map((item) => (
          <li key={item.id}>
            <strong>
              {item.id} · {item.tool.replaceAll("_", " ")}
            </strong>
            <p className="q-asst-note">
              {item.kind.replaceAll("_", " ")}
              {item.source && ` · ${item.source}`}
              {item.as_of_ms !== null &&
                ` · ${formatBarTime(item.as_of_ms, tf)}`}
            </p>
            <dl className="q-analysis-levels">
              {Object.entries(item.summary).map(([key, value]) => (
                <div key={key} className="q-asst-evidence-item">
                  <dt>{key.replaceAll("_", " ")}</dt>
                  <dd>
                    {typeof value === "object" && value !== null ? (
                      <details>
                        <summary>Details</summary>
                        <pre>{JSON.stringify(value, null, 2)}</pre>
                      </details>
                    ) : value == null ? (
                      "Unavailable"
                    ) : typeof value === "string" ? (
                      value
                    ) : (
                      JSON.stringify(value)
                    )}
                  </dd>
                </div>
              ))}
            </dl>
          </li>
        ))}
      </ul>
    </details>
  );
}

export function ComparisonCard({
  result,
  tf,
  precision,
  onPlot,
  plottedSetup,
}: {
  result: components["schemas"]["AssistantComparison"];
  tf: Timeframe;
  precision: number;
  onPlot: ((setup: RetestSetup | null) => void) | undefined;
  plottedSetup: RetestSetup | undefined;
}) {
  const setup = result.mode === "setup_comparison";
  const price = (value: number) => formatPrice(value, precision);
  return (
    <section
      className="q-asst-card q-analysis-card"
      aria-label={setup ? "Setup comparison" : "Timeframe comparison"}
    >
      <strong>
        {setup ? "Hypothetical retest scenarios" : "Timeframe comparison"}
      </strong>
      <p className="q-asst-note">
        Through {formatBarTime(result.visible_through_ms, tf)}
      </p>
      <p>{result.summary}</p>
      {!setup &&
        result.evidence
          .filter((item) => item.tool === "timeframes")
          .map((item) => (
            <div className="q-asst-comparison-row" key={item.id}>
              <strong>
                {typeof item.summary.tf === "string" ? item.summary.tf : tf} ·{" "}
                {item.source}
              </strong>
              <p>
                Trend{" "}
                {typeof item.summary.trend === "string"
                  ? item.summary.trend
                  : "unavailable"}{" "}
                · RSI {metric(item.summary.rsi)} · ATR{" "}
                {metric(item.summary.atr_pct, "%")}
              </p>
              <p className="q-asst-note">
                {item.id} ·{" "}
                {item.as_of_ms !== null && formatBarTime(item.as_of_ms, tf)}
              </p>
            </div>
          ))}
      {result.scenarios.map((scenario) => (
        <div className="q-asst-comparison-row" key={scenario.direction}>
          <strong>
            {scenario.direction === "upward" ? "Upside" : "Downside"} break and
            retest
          </strong>
          <p>
            Wait for a break and a retest that closes{" "}
            {scenario.direction === "upward" ? "above" : "below"}{" "}
            {price(scenario.entry)}.
          </p>
          <dl className="q-analysis-levels">
            <dt>Entry reference</dt>
            <dd>{price(scenario.entry)}</dd>
            <dt>Target reference</dt>
            <dd>{price(scenario.take_profit)}</dd>
            <dt>Invalidation</dt>
            <dd>{price(scenario.invalidation)}</dd>
            <dt>Potential move</dt>
            <dd>
              {formatPrice(scenario.potential_move_pct, 2)}% ·{" "}
              {formatPrice(scenario.reward_risk_ratio, 2)}:1 reward to risk
            </dd>
          </dl>
          <p className="q-asst-note">
            Before costs · Evidence {scenario.evidence_ids.join(", ")}
          </p>
          <Button
            size="compact"
            variant="quiet"
            disabled={!onPlot}
            onClick={() =>
              onPlot?.(plottedSetup === scenario ? null : scenario)
            }
          >
            {plottedSetup === scenario ? "Clear plotted setup" : "Plot setup"}
          </Button>
        </div>
      ))}
      {result.notes.map((note) => (
        <p className="q-asst-note" key={note}>
          {note}
        </p>
      ))}
      <ResultEvidence evidence={result.evidence} tf={tf} />
    </section>
  );
}

function metric(value: unknown, suffix = ""): string {
  return typeof value === "number"
    ? `${value.toFixed(2)}${suffix}`
    : "unavailable";
}
