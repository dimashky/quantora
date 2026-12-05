/** Recognising the engine's refusal of network work while Offline mode is on. */

import { EngineApiError } from "../engine/errors";

/** Whether `e` is the engine refusing network work because Offline mode is on. */
export function isOfflineBlocked(e: unknown): e is EngineApiError {
  return e instanceof EngineApiError && e.code === "network.blocked";
}
