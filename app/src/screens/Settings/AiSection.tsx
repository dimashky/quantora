/**
 * Settings -> AI: the key, the model per tier, prices, caps and the run options.
 * Prices are typed in by the owner from OpenAI's price page and are never fetched.
 */

import { isTauri } from "@tauri-apps/api/core";
import { type SubmitEvent, useId, useRef, useState } from "react";

import { Button } from "../../design/primitives";
import { api } from "../../engine/client";
import { ConfirmDialog } from "../../shared/ConfirmDialog";
import { shellMessage } from "../../shared/alpacaKey";
import {
  removeOpenAiKey,
  saveOpenAiKey,
  useOpenAiKeyStatus,
  useRefreshOpenAiKey,
} from "../../shared/openAiKey";
import { type Settings, useUpdateSettings } from "../../shared/settings";
import { useLlmStatus } from "../Research/research";
import { ChatGptPanel } from "./ChatGptPanel";

type Prices = NonNullable<Settings["llm_prices"]>;

export function AiSection({ data }: { data: Settings }) {
  const desktop = isTauri();
  const id = useId();
  const keyRef = useRef<HTMLInputElement>(null);
  const shell = useOpenAiKeyStatus();
  const refresh = useRefreshOpenAiKey();
  const llm = useLlmStatus();
  const update = useUpdateSettings();
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const [testNote, setTestNote] = useState<string | null>(null);
  const auto = data.llm_backend === "auto";
  const chatgpt = data.llm_backend === "chatgpt";
  const [fetched, setFetched] = useState<string[]>([]);
  const [fetchNote, setFetchNote] = useState<string | null>(null);
  const [fetching, setFetching] = useState(false);
  const fetchModels = () => {
    setFetching(true);
    setFetchNote(null);
    api("post", "/llm/chatgpt/models")
      .then((r) => {
        setFetched(r.models);
        setFetchNote(`${String(r.models.length)} models found.`);
      })
      .catch((e: unknown) => {
        setFetchNote(
          e instanceof Error ? e.message : "The list could not be fetched.",
        );
      })
      .finally(() => {
        setFetching(false);
      });
  };
  const shown = auto
    ? (["chatgpt", "api_key"] as const)
    : ([chatgpt ? "chatgpt" : "api_key"] as const);
  const modelsOf = (b: "chatgpt" | "api_key") =>
    data.llm_models?.[b] ?? { light: "", reasoning: "" };
  const prices: Prices = data.llm_prices ?? { as_of: "", models: {} };
  const budget = {
    month_usd: 20,
    day_usd: 2,
    run_usd: 0.5,
    call_usd: 0.1,
    chatgpt_day_requests: 200,
    chatgpt_day_tokens: 2_000_000,
    ...data.budget,
  };
  const keyPresent = desktop ? shell.data : llm.data?.credential_present;

  const onSave = (e: SubmitEvent) => {
    e.preventDefault();
    const input = keyRef.current;
    if (!desktop || saving || input === null) return;
    if (input.value.trim() === "") {
      setError("Enter the key.");
      return;
    }
    const pending = saveOpenAiKey(input.value.trim());
    input.value = "";
    setError(null);
    setSaving(true);
    pending
      .catch((err: unknown) => {
        setError(shellMessage(err, "The key could not be saved."));
      })
      .finally(() => {
        setSaving(false);
        void refresh();
      });
  };

  const patchModels = (
    b: "chatgpt" | "api_key",
    next: Partial<ReturnType<typeof modelsOf>>,
  ) => {
    update.mutate({
      llm_models: { ...data.llm_models, [b]: { ...modelsOf(b), ...next } },
    });
  };
  const patchPrice = (
    model: string,
    field: "input" | "cached_input" | "output",
    value: number,
  ) => {
    const row = prices.models?.[model] ?? {
      input: 0,
      cached_input: 0,
      output: 0,
    };
    update.mutate({
      llm_prices: {
        ...prices,
        as_of: new Date().toISOString().slice(0, 10),
        models: { ...prices.models, [model]: { ...row, [field]: value } },
      },
    });
  };
  const testConnection = async () => {
    setTestNote(null);
    try {
      const plan = await api("post", "/llm/test", { body: { confirm: false } });
      const ok = window.confirm(
        `Send one small test request? ${JSON.stringify(plan)}`,
      );
      if (!ok) return;
      const out = await api("post", "/llm/test", { body: { confirm: true } });
      setTestNote(`Connected: ${JSON.stringify(out)}`);
    } catch (err) {
      setTestNote(err instanceof Error ? err.message : "The test failed.");
    }
  };

  const tiers = ["light", "reasoning"] as const;
  // Starting points only: any model id your account offers can be typed instead.
  const SUGGESTED_MODELS = [
    "gpt-5",
    "gpt-5-mini",
    "gpt-5-nano",
    "gpt-4.1",
    "gpt-4.1-mini",
  ];
  const names = [
    ...new Set(Object.values(modelsOf("api_key")).filter((m) => m !== "")),
  ];
  return (
    <div className="q-ai">
      <div
        role="radiogroup"
        aria-label="How Quantora signs in to OpenAI"
        className="q-key-type"
      >
        {(
          [
            ["auto", "ChatGPT first, API key as backup"],
            ["api_key", "API key only"],
            ["chatgpt", "ChatGPT sign-in only"],
          ] as const
        ).map(([value, label]) => (
          <label key={value} className="q-key-radio">
            <input
              type="radio"
              name={`${id}-backend`}
              checked={data.llm_backend === value}
              onChange={() => {
                update.mutate({ llm_backend: value });
              }}
            />
            {label}
          </label>
        ))}
      </div>
      {(chatgpt || auto) && <ChatGptPanel />}
      {!chatgpt && (
        <form
          className="q-key-form"
          aria-label="OpenAI key"
          onSubmit={onSave}
          autoComplete="off"
        >
          <p className="q-key-status" aria-live="polite">
            {keyPresent === undefined
              ? "Checking for a saved key"
              : keyPresent
                ? "A key is saved in the Keychain"
                : "No key saved"}
          </p>
          <label className="q-key-field" htmlFor={`${id}-key`}>
            <span className="q-key-label">OpenAI API key</span>
            <input
              ref={keyRef}
              id={`${id}-key`}
              className="q-input"
              type="password"
              autoComplete="off"
              spellCheck={false}
              disabled={!desktop || saving}
            />
          </label>
          <div className="q-key-actions">
            <Button type="submit" disabled={!desktop || saving}>
              Save key
            </Button>
            {keyPresent === true && (
              <Button
                variant="quiet"
                onClick={() => {
                  setConfirmRemove(true);
                }}
              >
                Remove key
              </Button>
            )}
          </div>
          {!desktop && (
            <p className="q-key-note">Keys are saved by the desktop app</p>
          )}
          {error !== null && (
            <p className="q-key-error" role="alert">
              {error}
            </p>
          )}
        </form>
      )}
      {shown.map((b) => (
        <fieldset key={b} className="q-ai-tiers">
          <legend>
            {auto
              ? `Models, ${b === "chatgpt" ? "ChatGPT sign-in" : "API key"}`
              : "Models"}
          </legend>
          {b === "chatgpt" && (
            <div className="q-key-actions">
              <Button
                variant="quiet"
                onClick={fetchModels}
                aria-busy={fetching}
              >
                Fetch models from ChatGPT
              </Button>
              {fetchNote !== null && (
                <span className="q-key-note" role="status">
                  {fetchNote}
                </span>
              )}
            </div>
          )}
          {tiers.map((tier) => (
            <label key={tier} className="q-key-field">
              <span className="q-key-label">
                {tier === "light"
                  ? "Light model (plans)"
                  : "Reasoning model (reports)"}
              </span>
              <span className="q-model-pick">
                <select
                  className="q-input"
                  aria-label={`${tier === "light" ? "Light" : "Reasoning"} model, pick from the list`}
                  value=""
                  onChange={(e) => {
                    if (e.target.value !== "")
                      patchModels(b, { [tier]: e.target.value });
                  }}
                >
                  <option value="">Pick…</option>
                  {[
                    ...new Set([
                      ...(b === "chatgpt" ? fetched : []),
                      ...SUGGESTED_MODELS,
                      ...Object.keys(prices.models ?? {}),
                      ...(modelsOf(b)[tier] !== "" ? [modelsOf(b)[tier]] : []),
                    ]),
                  ].map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </select>
                <input
                  className="q-input"
                  aria-label={`${tier === "light" ? "Light" : "Reasoning"} model id`}
                  defaultValue={modelsOf(b)[tier]}
                  key={modelsOf(b)[tier]}
                  placeholder="Or type a model id"
                  onBlur={(e) => {
                    if (e.target.value.trim() !== modelsOf(b)[tier])
                      patchModels(b, { [tier]: e.target.value.trim() });
                  }}
                />
              </span>
            </label>
          ))}
        </fieldset>
      ))}
      {!chatgpt && (
        <fieldset className="q-ai-prices">
          <legend>
            Prices, USD per million tokens (as of {prices.as_of || "not set"})
          </legend>
          <p className="q-key-note">
            Type these from OpenAI&apos;s price page. Quantora never fetches
            them, and a model with no price cannot be used.
          </p>
          {names.map((m) => (
            <div key={m} className="q-ai-price-row">
              <span>{m}</span>
              {(["input", "cached_input", "output"] as const).map((f) => (
                <label key={f}>
                  <span className="q-visually-hidden">{`${m} ${f}`}</span>
                  <input
                    className="q-input"
                    type="number"
                    min={0}
                    step="0.01"
                    aria-label={`${m} ${f.replace("_", " ")}`}
                    defaultValue={prices.models?.[m]?.[f] ?? 0}
                    onBlur={(e) => {
                      patchPrice(m, f, Number(e.target.value));
                    }}
                  />
                </label>
              ))}
            </div>
          ))}
        </fieldset>
      )}
      <fieldset className="q-ai-caps">
        <legend>Spending caps, USD</legend>
        {(["month_usd", "day_usd", "run_usd", "call_usd"] as const).map((k) => (
          <label key={k} className="q-key-field">
            <span className="q-key-label">{k.replace("_usd", "")}</span>
            <input
              className="q-input"
              type="number"
              min={0}
              step="0.01"
              aria-label={`Cap per ${k.replace("_usd", "")}`}
              defaultValue={budget[k]}
              onBlur={(e) => {
                update.mutate({
                  budget: { ...budget, [k]: Number(e.target.value) },
                });
              }}
            />
          </label>
        ))}
      </fieldset>
      <label className="q-key-radio">
        <input
          type="checkbox"
          checked={data.llm_confirm_each_run}
          onChange={(e) => {
            update.mutate({ llm_confirm_each_run: e.target.checked });
          }}
        />
        Ask me before each run sends anything
      </label>
      <label className="q-key-field">
        <span className="q-key-label">Largest request, characters</span>
        <input
          className="q-input"
          type="number"
          min={1000}
          defaultValue={data.llm_max_input_chars}
          onBlur={(e) => {
            update.mutate({ llm_max_input_chars: Number(e.target.value) });
          }}
        />
      </label>
      <div className="q-key-actions">
        <Button variant="quiet" onClick={() => void testConnection()}>
          Test connection
        </Button>
      </div>
      {testNote !== null && <p role="status">{testNote}</p>}
      {update.isError && <p role="alert">{update.error.message}</p>}
      <ConfirmDialog
        open={confirmRemove}
        onOpenChange={setConfirmRemove}
        title="Remove the OpenAI key?"
        body="Quantora deletes the key from the Keychain. Research then uses local analysis only."
        confirmLabel="Remove the key"
        destructive
        onConfirm={async () => {
          try {
            await removeOpenAiKey();
          } finally {
            void refresh();
          }
        }}
      />
    </div>
  );
}
