/**
 * The shell's Alpaca key commands. The key goes from the form's inputs straight into
 * `saveAlpacaKey` and on to the shell, which keeps it in the Keychain: it is never held in
 * a store, the query cache, a mutation's variables, a log or an error. The shell answers
 * with presence and type only.
 *
 * Only the desktop app has the shell: under the browser harness (`isTauri()` false) the
 * commands are not called at all.
 */

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { useCallback } from "react";

import { queryKeys } from "../engine/queries";

export type KeyType = "paper" | "live";

/** What the shell may say about the key. */
export interface KeyStatus {
  present: boolean;
  key_type: KeyType | null;
}

function toStatus(value: unknown): KeyStatus {
  if (typeof value !== "object" || value === null) {
    return { present: false, key_type: null };
  }
  const v = value as Record<string, unknown>;
  const type =
    v.key_type === "live" || v.key_type === "paper" ? v.key_type : null;
  return { present: v.present === true, key_type: type };
}

/**
 * Hand the key to the shell. The values are passed through and not kept: the caller reads
 * them from its inputs in the call itself and clears the inputs straight after.
 */
export function saveAlpacaKey(
  keyId: string,
  secret: string,
  keyType: KeyType,
): Promise<KeyStatus> {
  return invoke<unknown>("set_alpaca_key", { keyId, secret, keyType }).then(
    toStatus,
  );
}

export function removeAlpacaKey(): Promise<KeyStatus> {
  return invoke<unknown>("remove_alpaca_key").then(toStatus);
}

/**
 * The shell's own sentence for a failed command (it never contains the values); anything
 * else becomes a plain fallback.
 */
export function shellMessage(err: unknown, fallback: string): string {
  return typeof err === "string" && err.length > 0 && err.length <= 200
    ? err
    : fallback;
}

/** Presence and type of the saved key, from the shell. Off in the browser harness. */
export function useAlpacaKeyStatus() {
  return useQuery({
    queryKey: queryKeys.alpacaKey(),
    queryFn: () => invoke<unknown>("alpaca_key_status").then(toStatus),
    enabled: isTauri(),
    retry: false,
  });
}

/** Re-read the key's presence from the shell and the engine's provider status. */
export function useRefreshKeyStatus(): () => Promise<void> {
  const qc = useQueryClient();
  return useCallback(async () => {
    await Promise.all([
      qc.invalidateQueries({ queryKey: queryKeys.alpacaKey() }),
      qc.invalidateQueries({ queryKey: queryKeys.providers() }),
    ]);
  }, [qc]);
}
