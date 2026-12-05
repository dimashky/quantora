/**
 * The memory pressure banner (design §3): shown at the top of the screen while pressure is
 * critical, when the engine takes no new background leases and holds running ones. Only a
 * live value shows it; a critical pressure that is only last known does not.
 */

import { useQuery } from "@tanstack/react-query";

import { api } from "../engine/client";
import { queryKeys } from "../engine/queries";
import { useEngineStatus } from "../state/engineStatus";
import { useShownPressure } from "./livePressure";

export function PressureBanner() {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  const status = useQuery({
    queryKey: queryKeys.systemStatus(),
    queryFn: ({ signal }) => api("get", "/system/status", { signal }),
    enabled: ready,
  });
  const shown = useShownPressure(
    status.data?.pressure.state,
    status.dataUpdatedAt,
  );
  if (!ready || !shown.live || shown.state !== "critical") return null;
  return (
    <div className="q-gate-banner" role="status">
      <span className="q-gate-banner-mark" aria-hidden="true" />
      <span>Memory is tight. Background work is on hold until it eases.</span>
    </div>
  );
}
