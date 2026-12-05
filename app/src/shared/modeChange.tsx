/**
 * Switching the network mode the way a person does it: going offline with network tasks
 * running asks first ("Stop network tasks and go offline"). Settings and the command
 * palette share this one flow; the caller renders `dialog` and shows `error`.
 */

import { useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";

import type { EngineApiError } from "../engine/errors";
import type { NetworkMode } from "../shell/labels";
import { ConfirmDialog } from "./ConfirmDialog";
import { fetchRunningNetworkTasks, useSwitchNetworkMode } from "./networkMode";
import type { StateError } from "./states";

export interface ModeChange {
  /** Resolves with the error when the engine or the task lookup refused, else null. */
  choose: (next: NetworkMode) => Promise<StateError | null>;
  dialog: ReactNode;
  error: StateError | null;
  pending: boolean;
}

/** `onClosed` runs when the confirm dialog closes (for returning focus). */
export function useModeChange(onClosed?: () => void): ModeChange {
  const qc = useQueryClient();
  const switchMode = useSwitchNetworkMode();
  const [confirm, setConfirm] = useState(false);
  const [count, setCount] = useState(0);
  const [lookup, setLookup] = useState<StateError | null>(null);

  const choose = async (next: NetworkMode): Promise<StateError | null> => {
    setLookup(null);
    if (next === "offline") {
      try {
        const running = await fetchRunningNetworkTasks(qc);
        if (running.length > 0) {
          setCount(running.length);
          setConfirm(true);
          return null;
        }
      } catch (err) {
        setLookup(err as EngineApiError);
        return err as EngineApiError;
      }
    }
    try {
      await switchMode.mutateAsync(next);
    } catch (err) {
      return err as EngineApiError;
    }
    return null;
  };

  const dialog = (
    <ConfirmDialog
      open={confirm}
      onOpenChange={(open) => {
        setConfirm(open);
        if (!open) onClosed?.();
      }}
      title="Go offline?"
      body={`${String(count)} network ${count === 1 ? "task is" : "tasks are"} running or waiting. They stop now and show as interrupted; you can resume them after switching back to Sync.`}
      confirmLabel="Stop network tasks and go offline"
      onConfirm={async () => {
        await switchMode.mutateAsync("offline");
      }}
    />
  );

  return {
    choose,
    dialog,
    error: switchMode.error ?? lookup,
    pending: switchMode.isPending,
  };
}
