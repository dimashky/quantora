/**
 * The Alpaca key form, shared by Data -> Providers, Settings and Onboarding.
 *
 * The key ID and secret are uncontrolled inputs read once, at submit, straight into the
 * shell's `set_alpaca_key`; both inputs are cleared as soon as the call is issued, whether
 * it then succeeds or fails. Nothing else sees the values: no state, store, cache, log or
 * error. Afterwards the key's presence is re-read from the shell and the engine.
 *
 * Under the browser harness there is no shell, so the form is disabled and says why.
 */

import "./keyForm.css";

import { isTauri } from "@tauri-apps/api/core";
import { type SubmitEvent, type Ref, useId, useRef, useState } from "react";

import { Button } from "../design/primitives";
import {
  type KeyType,
  removeAlpacaKey,
  saveAlpacaKey,
  shellMessage,
  useAlpacaKeyStatus,
  useRefreshKeyStatus,
} from "./alpacaKey";
import { ConfirmDialog } from "./ConfirmDialog";
import { useProviders } from "./providers";

export interface AlpacaKeyFormProps {
  /** Called after the shell has saved the key. */
  onSaved?: () => void;
  /** The form element, focusable, for "Go to the key form" jumps. */
  ref?: Ref<HTMLFormElement>;
}

const KEY_TYPES: readonly { value: KeyType; label: string }[] = [
  { value: "paper", label: "Paper" },
  { value: "live", label: "Live" },
];

export function AlpacaKeyForm({ onSaved, ref }: AlpacaKeyFormProps) {
  const desktop = isTauri();
  const id = useId();
  const keyIdRef = useRef<HTMLInputElement>(null);
  const secretRef = useRef<HTMLInputElement>(null);
  const [keyType, setKeyType] = useState<KeyType>("paper");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const shell = useAlpacaKeyStatus();
  const providers = useProviders();
  const refresh = useRefreshKeyStatus();

  // The shell knows best; the harness has only the engine's view.
  const engineRow = providers.data?.find((p) => p.id === "alpaca");
  const status = desktop
    ? shell.data
    : engineRow && {
        present: engineRow.key_present,
        key_type: engineRow.key_type,
      };

  const onSubmit = (e: SubmitEvent) => {
    e.preventDefault();
    const idInput = keyIdRef.current;
    const secretInput = secretRef.current;
    if (!desktop || saving || idInput === null || secretInput === null) return;
    const problem =
      idInput.value.trim() === ""
        ? "Enter the key ID."
        : secretInput.value.trim() === ""
          ? "Enter the secret key."
          : null;
    // Read the values inside the call only, so this handler keeps no copy of them.
    const pending =
      problem === null
        ? saveAlpacaKey(idInput.value, secretInput.value, keyType)
        : null;
    idInput.value = "";
    secretInput.value = "";
    if (pending === null) {
      setError(problem);
      idInput.focus();
      return;
    }
    setError(null);
    setSaving(true);
    pending
      .then(
        () => {
          onSaved?.();
        },
        (err: unknown) => {
          setError(shellMessage(err, "The key could not be saved."));
        },
      )
      .finally(() => {
        setSaving(false);
        // After a failure too: a failed replace may have changed what is stored.
        void refresh();
      });
  };

  const remove = async () => {
    try {
      await removeAlpacaKey();
    } finally {
      void refresh();
    }
  };

  return (
    <form
      ref={ref}
      className="q-key-form"
      aria-label="Alpaca key"
      tabIndex={-1}
      onSubmit={onSubmit}
      autoComplete="off"
    >
      <p className="q-key-status" aria-live="polite">
        {status === undefined
          ? desktop && shell.isError
            ? "The Keychain could not be read."
            : "Checking for a saved key"
          : status.present
            ? `A ${status.key_type ?? "paper"} key is saved in the Keychain`
            : "No key saved"}
      </p>
      <fieldset className="q-key-fields" disabled={!desktop || saving}>
        <legend className="q-visually-hidden">Alpaca key</legend>
        <label className="q-key-field" htmlFor={`${id}-key-id`}>
          <span className="q-key-label">Key ID</span>
          <input
            ref={keyIdRef}
            id={`${id}-key-id`}
            className="q-input"
            type="text"
            autoComplete="off"
            autoCapitalize="off"
            autoCorrect="off"
            spellCheck={false}
          />
        </label>
        <label className="q-key-field" htmlFor={`${id}-secret`}>
          <span className="q-key-label">Secret key</span>
          <input
            ref={secretRef}
            id={`${id}-secret`}
            className="q-input"
            type="password"
            autoComplete="off"
            spellCheck={false}
          />
        </label>
        <div className="q-key-type" role="radiogroup" aria-label="Key type">
          {KEY_TYPES.map((t) => (
            <label key={t.value} className="q-key-radio">
              <input
                type="radio"
                name={`${id}-key-type`}
                value={t.value}
                checked={keyType === t.value}
                onChange={() => {
                  setKeyType(t.value);
                }}
              />
              {t.label}
            </label>
          ))}
        </div>
        <div className="q-key-actions">
          <Button type="submit" aria-busy={saving}>
            Save key
          </Button>
          {status?.present === true && (
            <Button
              variant="destructive"
              onClick={() => {
                setConfirmRemove(true);
              }}
            >
              Remove key
            </Button>
          )}
        </div>
      </fieldset>
      {!desktop && (
        <p className="q-key-note">Keys are saved by the desktop app</p>
      )}
      {error !== null && (
        <p className="q-key-error" role="alert">
          {error}
        </p>
      )}
      <ConfirmDialog
        open={confirmRemove}
        onOpenChange={setConfirmRemove}
        title="Remove the Alpaca key?"
        body="Quantora deletes the key from the Keychain. Alpaca syncs stop until you save a key again."
        confirmLabel="Remove the key"
        destructive
        onConfirm={remove}
      />
    </form>
  );
}
