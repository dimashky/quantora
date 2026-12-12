/** Forecast Lab starting values. The numbers match `LAB_DEFAULTS` in the engine (ruling R2). */

import type { Timeframe } from "../engine/bars";

export const LAB_TIMEFRAMES = [
  "1m",
  "5m",
  "15m",
  "30m",
  "1h",
  "4h",
  "1D",
  "1W",
  "1M",
] as const satisfies readonly Timeframe[];

export const LAB_DEFAULTS: Readonly<
  Record<Timeframe, { context: number; horizon: number }>
> = {
  "1m": { context: 256, horizon: 12 },
  "5m": { context: 256, horizon: 12 },
  "15m": { context: 256, horizon: 12 },
  "30m": { context: 256, horizon: 12 },
  "1h": { context: 512, horizon: 24 },
  "4h": { context: 512, horizon: 24 },
  "1D": { context: 256, horizon: 20 },
  "1W": { context: 400, horizon: 12 },
  "1M": { context: 400, horizon: 12 },
};

export const SAMPLE_BY_PROFILE: Readonly<Record<string, number>> = {
  economy: 10,
  balanced: 20,
  performance: 50,
};

export const MAX_SAMPLES = 100;

export interface CapModel {
  id: string;
  name: string;
  max_context: number;
  max_horizon: number;
  uses_volume: boolean;
  unavailable?: string | undefined;
  outputs: "sample_paths" | "quantiles";
}

export const BASELINES: readonly CapModel[] = [
  {
    id: "baseline:last",
    name: "Last close",
    max_context: 512,
    max_horizon: 120,
    uses_volume: true,
    outputs: "sample_paths",
  },
  {
    id: "baseline:drift",
    name: "Drift random walk",
    max_context: 512,
    max_horizon: 120,
    uses_volume: false,
    outputs: "sample_paths",
  },
  {
    id: "baseline:ma",
    name: "Moving average",
    max_context: 512,
    max_horizon: 120,
    uses_volume: true,
    outputs: "sample_paths",
  },
  {
    id: "baseline:seasonal",
    name: "Seasonal naive",
    max_context: 512,
    max_horizon: 120,
    uses_volume: true,
    outputs: "sample_paths",
  },
];

export function samplesForProfile(name: string | undefined): number {
  return SAMPLE_BY_PROFILE[name ?? ""] ?? 20;
}

export interface Caps {
  context: number;
  horizon: number;
  contextModel: string;
  horizonModel: string;
}

/** The smaller context and the smaller horizon, each named by the model that sets it. */
export function stricterCap(models: readonly CapModel[]): Caps | null {
  const first = models[0];
  if (first === undefined) return null;
  let context = first.max_context;
  let horizon = first.max_horizon;
  let contextModel = first.name;
  let horizonModel = first.name;
  for (const model of models.slice(1)) {
    if (model.max_context < context) {
      context = model.max_context;
      contextModel = model.name;
    }
    if (model.max_horizon < horizon) {
      horizon = model.max_horizon;
      horizonModel = model.name;
    }
  }
  return { context, horizon, contextModel, horizonModel };
}

export function clampToCap(
  tf: Timeframe,
  caps: Caps | null,
): { context: number; horizon: number } {
  const start = LAB_DEFAULTS[tf];
  if (caps === null) return { ...start };
  return {
    context: Math.min(start.context, caps.context),
    horizon: Math.min(start.horizon, caps.horizon),
  };
}

const STEP_MINUTES: Record<Timeframe, number> = {
  "1m": 1,
  "5m": 5,
  "15m": 15,
  "30m": 30,
  "1h": 60,
  "4h": 240,
  "1D": 1440,
  "1W": 10080,
  "1M": 43200,
};

function clockPhrase(tf: Timeframe, bars: number): string {
  if (tf === "1M") return bars === 1 ? "1 month" : `${String(bars)} months`;
  if (tf === "1W") return bars === 1 ? "1 week" : `${String(bars)} weeks`;
  if (tf === "1D") return bars === 1 ? "1 day" : `${String(bars)} days`;
  const minutes = STEP_MINUTES[tf] * bars;
  if (minutes % 1440 === 0) {
    const days = minutes / 1440;
    return days === 1 ? "1 day" : `${String(days)} days`;
  }
  if (minutes % 60 === 0) {
    const hours = minutes / 60;
    return hours === 1 ? "1 hour" : `${String(hours)} hours`;
  }
  return minutes === 1 ? "1 minute" : `${String(minutes)} minutes`;
}

/** Bars, then the same span on a market that trades all day. */
export function horizonReading(tf: Timeframe, bars: number): string {
  const barsWord = bars === 1 ? "1 bar" : `${String(bars)} bars`;
  return `${barsWord}. On a market that trades all day, that is ${clockPhrase(tf, bars)}.`;
}

export function volumeAllowed(models: readonly CapModel[]): boolean {
  return models.length > 0 && models.every((model) => model.uses_volume);
}
