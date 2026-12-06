/**
 * Indicator series for the chart: `POST /analysis/series` answers 200 with an Arrow IPC
 * stream (decoded in the bars worker) or 202 `{task_id}` when the engine has to calculate
 * in the background. The fetch runs here (it needs the token); typed arrays come back from
 * the worker transferred, like bars.
 */

import { useQuery } from "@tanstack/react-query";

import { useEngineStatus } from "../state/engineStatus";
import { zoneFor } from "../shared/time";
import { type BarsDeps, type BarsDisplay, defaultBarsDeps } from "./bars";
import { api, createApi } from "./client";
import { EngineUnavailable } from "./errors";
import type {
  DecodedIndicators,
  IndicatorColumn,
  IndicatorEvidence,
} from "./indicators.decode";
import { queryKeys } from "./queries";
import type { components } from "./schema";

export type { IndicatorColumn, IndicatorEvidence };
export type IndicatorDef = components["schemas"]["IndicatorDef"];

export interface IndicatorSpec {
  id: string;
  params: Record<string, number>;
}

export interface IndicatorResult {
  ts: Float64Array;
  /** `ts` shifted into the display zone, as for bars. */
  tsDisplay: Float64Array;
  /** The bar's own data flags (same bits as bars). */
  flags: Uint8Array;
  /** Float columns hold NaN for null; flag columns hold 0 or 1. */
  columns: IndicatorColumn[];
  evidence: IndicatorEvidence;
  provisional: boolean;
}

export type SeriesOutcome =
  | { kind: "ready"; result: IndicatorResult }
  | { kind: "queued"; taskId: string };

type ParamKind = "int" | "float";

function pyFormat(value: number, kind: ParamKind | undefined): string {
  // Python: str(int) for ints, repr(float) for floats ("2.0", "0.5").
  const isFloat =
    kind === undefined ? !Number.isInteger(value) : kind === "float";
  if (!isFloat) return String(value);
  return Number.isInteger(value) ? `${String(value)}.0` : String(value);
}

/**
 * The column prefix the engine gives an instance (`registry.py` `_resolve`): the id, then
 * each parameter in registry order (an int plainly, a float as Python `repr`), joined with
 * `_`, with `.` written as `p`. A parameter's kind cannot be told from a JS number (2.0 is
 * 2), so pass `kinds` (from the registry's `ParamSpec.kind`); without it, whole numbers
 * count as ints.
 */
export function columnPrefix(
  id: string,
  params: Record<string, number>,
  order: string[],
  kinds: Record<string, ParamKind> = {},
): string {
  const parts = order.map((name) => {
    const value = params[name];
    if (value === undefined)
      throw new TypeError(`Missing parameter "${name}" for ${id}.`);
    return pyFormat(value, kinds[name]).replace(".", "p");
  });
  return [id, ...parts].join("_");
}

/** `columnPrefix` for a registry entry, with its parameter order and kinds. */
export function columnPrefixFor(
  def: IndicatorDef,
  params: Record<string, number>,
): string {
  const resolved = { ...params };
  for (const p of def.params) resolved[p.name] ??= p.default;
  return columnPrefix(
    def.id,
    resolved,
    def.params.map((p) => p.name),
    Object.fromEntries(def.params.map((p) => [p.name, p.kind])),
  );
}

export interface FetchIndicatorsArgs {
  instrumentId: number;
  tf: components["schemas"]["SeriesBody"]["tf"];
  source: string | null;
  sessions: "regular" | "all";
  start: number;
  end: number;
  specs: readonly IndicatorSpec[];
  signal?: AbortSignal;
}

export async function fetchIndicators(
  args: FetchIndicatorsArgs,
  display: BarsDisplay,
  deps: BarsDeps = defaultBarsDeps,
): Promise<SeriesOutcome> {
  let headers: Headers | undefined;
  const client = createApi({
    getConnection: deps.getConnection,
    fetch: async (url, init) => {
      const response = await deps.fetch(url, init);
      headers = response.headers;
      return response;
    },
  });
  const reply: unknown = await client("post", "/analysis/series", {
    body: {
      instrument_id: args.instrumentId,
      tf: args.tf,
      source: args.source,
      adjust: "split",
      sessions: args.sessions,
      start: args.start,
      end: args.end,
      specs: args.specs.map((s) => ({ id: s.id, params: s.params })),
    },
    ...(args.signal ? { signal: args.signal } : {}),
  });
  // 202 is JSON, 200 is the Arrow stream (bytes).
  if (!(reply instanceof ArrayBuffer)) {
    const taskId = (reply as { task_id?: unknown } | undefined)?.task_id;
    if (typeof taskId !== "string") throw unreadable();
    return { kind: "queued", taskId };
  }
  if (args.signal?.aborted) {
    throw new DOMException(
      "The indicators request was cancelled.",
      "AbortError",
    );
  }
  let decoded: DecodedIndicators;
  try {
    if (!deps.decoder.decodeIndicators) throw new Error("no decoder");
    decoded = await deps.decoder.decodeIndicators(
      reply,
      zoneFor(display.tz, display.assetClass, display.instrumentTz, args.tf),
    );
  } catch {
    throw unreadable();
  }
  const provisional =
    decoded.evidence.provisional.active ||
    headers?.get("X-Provisional") === "true";
  return { kind: "ready", result: { ...decoded, provisional } };
}

function unreadable(): EngineUnavailable {
  return new EngineUnavailable(
    "The app could not read the indicator data the engine sent.",
    "Try again. If it keeps happening, restart the engine.",
  );
}

/** The indicator registry (`GET /analysis/indicators`): fixed for the engine's lifetime. */
export function useIndicatorRegistry() {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  return useQuery({
    queryKey: queryKeys.analysis.indicators(),
    queryFn: ({ signal }) => api("get", "/analysis/indicators", { signal }),
    staleTime: Infinity,
    enabled: ready,
  });
}

export { onAnalysisUpdated } from "./events";
