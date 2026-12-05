/**
 * Wires the shell's engine lifecycle to the UI: `engine://state` feeds `engineStatus`, and
 * every Ready drops the cached connection (a restarted engine has a new port and token) and
 * reconnects the event stream, which refetches every query once it is open again. Every
 * other state clears the live telemetry (`system` store) the old engine sent.
 * Under the dev-web harness the engine is taken as ready at once.
 */

import { invoke, isTauri } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

import {
  parseShellState,
  type ShellStatus,
  useEngineStatus,
} from "../state/engineStatus";
import { useSystem } from "../state/system";
import { markLaunch } from "../shell/launchTiming";
import { getConnection, invalidateConnection } from "./connection";

export const STATE_EVENT = "engine://state";

export interface StreamControl {
  connect: () => void;
  disconnect: () => void;
}

export interface LifecycleDeps {
  /** The event stream; it refetches every query when it reopens after a restart. */
  stream: StreamControl;
}

/** Start following the engine. Resolves to a function that stops following it. */
export async function startEngineLifecycle({
  stream,
}: LifecycleDeps): Promise<() => void> {
  const store = useEngineStatus.getState();
  if (!isTauri()) {
    invalidateConnection();
    let port: number;
    try {
      port = Number(new URL((await getConnection()).baseUrl).port);
    } catch (err) {
      store.setFatal(
        err instanceof Error
          ? err.message
          : "The engine connection is unusable.",
      );
      return () => undefined;
    }
    store.applyShellState({ kind: "ready", port });
    markLaunch("engine-ready");
    stream.connect();
    return () => {
      stream.disconnect();
    };
  }

  // The initial `engine_state` reply and `engine://state` events travel different paths, so
  // their order is not guaranteed. Every state change emits an event, so once one has been
  // applied the reply can only be the same or older: it is then ignored.
  const seen = { event: false }; // an object: the listener sets it
  const handle = (raw: unknown): boolean => {
    const status = parseShellState(raw);
    if (status === null) return false;
    apply(status);
    return true;
  };
  const apply = (status: ShellStatus) => {
    useEngineStatus.getState().applyShellState(status);
    // Every Ready may be a new engine (a restart can reuse the port with a new token), so
    // always re-resolve and reconnect; a duplicate Ready costs one reconnect.
    invalidateConnection();
    if (status.kind === "ready") {
      markLaunch("engine-ready");
      stream.connect();
    } else {
      stream.disconnect();
      // Live telemetry belonged to the engine that is gone. Pressure in particular is
      // published only on change, so a dead engine's "critical" would otherwise outlive it.
      useSystem.getState().reset();
    }
  };

  const unlisten = await listen<unknown>(STATE_EVENT, (event) => {
    if (handle(event.payload)) seen.event = true;
  });
  try {
    const reply = await invoke<unknown>("engine_state");
    if (!seen.event) handle(reply);
  } catch {
    // The next `engine://state` event brings the state.
  }
  return () => {
    unlisten();
    stream.disconnect();
  };
}
