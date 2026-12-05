/** Plain-language labels for engine states, shared by the status bar and the screens. */

export type NetworkMode = "offline" | "sync" | "hybrid";
export type PressureState = "normal" | "elevated" | "critical";

export const MODE_LABELS: Record<NetworkMode, string> = {
  offline: "Offline",
  sync: "Sync",
  hybrid: "Hybrid",
};

export const PROFILE_LABELS: Record<string, string> = {
  economy: "Economy",
  balanced: "Balanced",
  performance: "Performance",
};

export const PRESSURE_LABELS: Record<PressureState, string> = {
  normal: "Pressure: normal",
  elevated: "Pressure: elevated",
  critical: "Pressure: critical",
};

export function isPressureState(value: unknown): value is PressureState {
  return value === "normal" || value === "elevated" || value === "critical";
}
