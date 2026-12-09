/** OpenAI use today and this month against the caps, calls by model, and the last refusal. */

import { useQuery } from "@tanstack/react-query";

import { api } from "../../engine/client";
import { ErrorState } from "../../shared/states";
import { useEngineStatus } from "../../state/engineStatus";
import { researchKeys, useLlmStatus } from "../Research/research";

const usd = (micros: number) => `$${(micros / 1_000_000).toFixed(2)}`;

function usePeriod(period: "day" | "month") {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  return useQuery({
    queryKey: researchKeys.usage(period),
    queryFn: ({ signal }) =>
      api("get", "/llm/usage", { query: { period }, signal }),
    enabled: ready,
    refetchInterval: 15_000,
  });
}

export function UsagePanel() {
  const day = usePeriod("day");
  const month = usePeriod("month");
  const status = useLlmStatus();
  if (day.isError)
    return <ErrorState error={day.error} retry={() => void day.refetch()} />;
  if (!day.data || !month.data)
    return (
      <p className="q-later" aria-busy="true">
        Loading AI usage
      </p>
    );
  const chatgpt = status.data?.backend === "chatgpt";
  const refusal = month.data.last_refusal;
  const byModel = Object.entries(month.data.by_model);
  return (
    <section aria-label="AI usage" className="q-usage">
      <h3>AI usage</h3>
      {status.data?.blocked_by === "llm.needs_hybrid" && (
        <p className="q-later">AI needs the Hybrid network mode.</p>
      )}
      <p className="q-later">
        Today:{" "}
        {chatgpt
          ? `${String(day.data.tokens)} tokens in ${String(day.data.calls)} requests`
          : `${usd(day.data.cost_usd_micros)} of ${usd(day.data.caps.day_usd * 1_000_000)}`}
        . This month:{" "}
        {chatgpt
          ? `${String(month.data.tokens)} tokens`
          : `${usd(month.data.cost_usd_micros)} of ${usd(month.data.caps.month_usd * 1_000_000)}`}
        .
      </p>
      {byModel.length > 0 && (
        <ul className="q-later">
          {byModel.map(([model, n]) => (
            <li key={model}>
              {model}: {n} calls
            </li>
          ))}
        </ul>
      )}
      {refusal && (
        <p className="q-later">
          Last refusal: {refusal.code ?? "unknown"} ({refusal.model}).
        </p>
      )}
    </section>
  );
}
