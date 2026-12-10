import { LogIn, LogOut } from "lucide-react";
/** Sign in with ChatGPT: the sign-in page opens in the system browser, Quantora hears back on
 *  a loopback address, and the tokens stay in the Keychain. Shows the account, never a token. */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { useState } from "react";

import { Button } from "../../design/primitives";
import { api } from "../../engine/client";
import { ConfirmDialog } from "../../shared/ConfirmDialog";
import { useEngineStatus } from "../../state/engineStatus";
import { researchKeys } from "../Research/research";

const statusKey = () => ["llm", "chatgpt"] as const;

export function ChatGptPanel() {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  const qc = useQueryClient();
  const [url, setUrl] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [confirmOut, setConfirmOut] = useState(false);
  const status = useQuery({
    queryKey: statusKey(),
    queryFn: ({ signal }) => api("get", "/llm/chatgpt/status", { signal }),
    enabled: ready,
    refetchInterval: (q) => (q.state.data?.signing_in === true ? 1000 : false),
  });
  const refresh = () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: statusKey() }),
      qc.invalidateQueries({ queryKey: researchKeys.llm() }),
    ]);
  const login = useMutation({
    mutationFn: () => api("post", "/llm/chatgpt/login"),
    onSuccess: async ({ authorize_url }) => {
      setNote(null);
      if (isTauri()) {
        try {
          await invoke("open_sign_in", { url: authorize_url });
          setUrl(null);
        } catch {
          setUrl(authorize_url);
          setNote(
            "The browser could not be opened. Open this address yourself.",
          );
        }
      } else {
        setUrl(authorize_url);
      }
      await refresh();
    },
    onError: (e) => {
      setNote(e.message);
    },
  });
  const s = status.data;
  return (
    <div className="q-key-form q-ai-sign-in" aria-label="ChatGPT sign-in">
      <p className="q-key-status" aria-live="polite">
        {s === undefined
          ? "Checking the sign-in"
          : s.signed_in
            ? `Signed in${s.email ? ` as ${s.email}` : ""}${s.plan ? ` (${s.plan})` : ""}`
            : s.signing_in
              ? "Waiting for you to finish in the browser"
              : "Not signed in"}
      </p>
      <p className="q-key-note">
        Uses your ChatGPT plan, not an API key: usage counts against the
        plan&apos;s limits and is capped here by requests and tokens. Needs the
        Hybrid network mode.
      </p>
      <div className="q-key-actions">
        {s?.signed_in !== true && (
          <Button
            icon={LogIn}
            variant="primary"
            disabled={login.isPending}
            onClick={() => {
              login.mutate();
            }}
            aria-busy={login.isPending}
          >
            Sign in with ChatGPT
          </Button>
        )}
        {s?.signed_in === true && (
          <Button
            icon={LogOut}
            onClick={() => {
              setConfirmOut(true);
            }}
          >
            Sign out
          </Button>
        )}
      </div>
      {url !== null && <p className="q-key-note">{url}</p>}
      {(note ?? s?.error) != null && (
        <p className="q-key-error" role="alert">
          {note ?? s?.error}
        </p>
      )}
      <ConfirmDialog
        open={confirmOut}
        onOpenChange={setConfirmOut}
        title="Sign out of ChatGPT?"
        body="Quantora forgets the session and deletes it from the Keychain. Research then uses local analysis only until you sign in again."
        confirmLabel="Sign out"
        destructive
        onConfirm={async () => {
          await api("post", "/llm/chatgpt/logout");
          await refresh();
        }}
      />
    </div>
  );
}
