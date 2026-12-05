/**
 * The status bar: network mode, active profile, memory pressure and running tasks.
 *
 * Settings, profile and the task count come from engine queries (asked only while the
 * engine is ready); pressure comes from the live `system.pressure` events in the metrics
 * store, falling back to `/system/status` until the first event arrives (`useShownPressure`).
 * Amber marks elevated pressure (attention), Fall marks critical, both only while the value
 * is live: a pressure fetched before the current socket opened is marked last known. While
 * the engine is not ready the bar keeps the last values, marked "Last known" and without
 * live colour.
 */

import { useQuery } from "@tanstack/react-query";

import { api } from "../engine/client";
import { queryKeys } from "../engine/queries";
import { useEngineStatus } from "../state/engineStatus";
import { MODE_LABELS, PRESSURE_LABELS, PROFILE_LABELS } from "./labels";
import { useShownPressure } from "./livePressure";

const RUNNING = { state: ["running"], limit: 1 };

function runningLabel(count: number): string {
  if (count === 0) return "No running tasks";
  return count === 1 ? "1 running task" : `${String(count)} running tasks`;
}

export function StatusBar() {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  const settings = useQuery({
    queryKey: queryKeys.settings(),
    queryFn: ({ signal }) => api("get", "/settings", { signal }),
    enabled: ready,
  });
  const status = useQuery({
    queryKey: queryKeys.systemStatus(),
    queryFn: ({ signal }) => api("get", "/system/status", { signal }),
    enabled: ready,
  });
  const running = useQuery({
    queryKey: queryKeys.tasks.list(RUNNING),
    queryFn: ({ signal }) => api("get", "/tasks", { query: RUNNING, signal }),
    enabled: ready,
  });
  const shown = useShownPressure(
    status.data?.pressure.state,
    status.dataUpdatedAt,
  );

  const mode = settings.data?.network_mode;
  const profile = status.data?.profile;
  const pressure = shown.state;
  const count = running.data?.total;

  const known =
    mode !== undefined ||
    profile !== undefined ||
    pressure !== undefined ||
    count !== undefined;
  // While the engine is not ready these are the last engine's values: shown for reference,
  // marked "Last known", in Mist with no live colour.
  const stale = !ready && known;
  const live = ready || undefined;
  // Ready, but the pressure predates the current socket: shown, marked, not coloured.
  const pressureStale = ready && !shown.live;

  // An item shows only once its value is known: an empty bar while the engine first starts.
  return (
    <footer
      className="q-statusbar"
      aria-label="Status"
      data-stale={stale || undefined}
      title={
        stale
          ? "The engine is not running. These are its last known values."
          : undefined
      }
    >
      {stale && <span className="q-status-stale">Last known</span>}
      {mode && (
        <span className="q-status-item" data-mode={mode} data-live={live}>
          <span className="q-status-dot" aria-hidden="true" />
          <span>{MODE_LABELS[mode]}</span>
        </span>
      )}
      {profile && (
        <span
          className="q-status-item"
          title={profile.override ? "Profile chosen in Settings" : undefined}
        >
          {PROFILE_LABELS[profile.name] ?? profile.name}
        </span>
      )}
      {pressure && (
        <span
          className="q-status-item"
          data-pressure={pressure}
          data-live={shown.live || undefined}
          data-stale={pressureStale || undefined}
          title={
            pressureStale
              ? "Last known. Waiting for the engine's current value."
              : undefined
          }
        >
          {PRESSURE_LABELS[pressure]}
        </span>
      )}
      {count !== undefined && (
        <span className="q-status-item">{runningLabel(count)}</span>
      )}
    </footer>
  );
}
