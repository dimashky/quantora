/**
 * The memory pressure state to show, and whether it is live. The live `system.pressure`
 * event wins while its socket is open (the stream clears it on close); otherwise the state
 * from `/system/status` is used, which is live only if it was fetched since the current
 * socket opened. Anything else (a cache from before a reconnect, or from the previous
 * engine) is shown as last known, without live colour.
 */

import { selectFetchedLive, useEngineStatus } from "../state/engineStatus";
import { useSystem } from "../state/system";
import { isPressureState, type PressureState } from "./labels";

export interface ShownPressure {
  state: PressureState | undefined;
  live: boolean;
}

export function useShownPressure(
  fetched: string | undefined,
  fetchedAt: number,
): ShownPressure {
  const event = useSystem((s) => s.pressure?.state);
  const streamOpen = useEngineStatus(
    (s) => s.status.kind === "ready" && s.stream === "open",
  );
  const fetchedLive = useEngineStatus(selectFetchedLive(fetchedAt));
  if (isPressureState(event)) return { state: event, live: streamOpen };
  return {
    state: isPressureState(fetched) ? fetched : undefined,
    live: fetchedLive,
  };
}
