/**
 * The shell's OpenAI key commands. Like the Alpaca key, the value goes from the input
 * straight to the shell, which keeps it in the Keychain; the shell answers with presence
 * only. Off in the browser harness.
 */

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { useCallback } from "react";

export const openAiKeyKey = () => ["shell", "openai-key"] as const;

function present(value: unknown): boolean {
  return (
    typeof value === "object" &&
    value !== null &&
    (value as Record<string, unknown>).present === true
  );
}

export function saveOpenAiKey(key: string): Promise<boolean> {
  return invoke<unknown>("set_openai_key", { key }).then(present);
}

export function removeOpenAiKey(): Promise<boolean> {
  return invoke<unknown>("remove_openai_key").then(present);
}

export function useOpenAiKeyStatus() {
  return useQuery({
    queryKey: openAiKeyKey(),
    queryFn: () => invoke<unknown>("openai_key_status").then(present),
    enabled: isTauri(),
    retry: false,
  });
}

export function useRefreshOpenAiKey(): () => Promise<void> {
  const qc = useQueryClient();
  return useCallback(async () => {
    await Promise.all([
      qc.invalidateQueries({ queryKey: openAiKeyKey() }),
      qc.invalidateQueries({ queryKey: ["llm"] }),
    ]);
  }, [qc]);
}
