/**
 * Settings -> AI: the key, the model per tier, prices, caps and the run options.
 * Prices are typed in by the owner from OpenAI's price page and are never fetched.
 */

import { KeyRound, Plug, RefreshCw, Trash2 } from "lucide-react";
import { isTauri } from "@tauri-apps/api/core";
import { type SubmitEvent, useId, useRef, useState } from "react";

import { Button } from "../../design/primitives";
import { api, type ApiResponse } from "../../engine/client";
import { ConfirmDialog } from "../../shared/ConfirmDialog";
import { shellMessage } from "../../shared/alpacaKey";
import {
  removeOpenAiKey,
  saveOpenAiKey,
  useOpenAiKeyStatus,
  useRefreshOpenAiKey,
} from "../../shared/openAiKey";
import {
  type Settings,
  type SettingsPatch,
  useUpdateSettings,
} from "../../shared/settings";
import { ErrorState } from "../../shared/states";
import { useLlmStatus } from "../Research/research";
import { ChatGptPanel } from "./ChatGptPanel";
import { McpSources } from "./McpSources";

type Prices = NonNullable<Settings["llm_prices"]>;

type ConnectionTest = ApiResponse<"/llm/test", "post">;

function modelsOf(settings: Settings, backend: "chatgpt" | "api_key") {
  return settings.llm_models?.[backend] ?? { light: "", reasoning: "" };
}

function budgetOf(settings: Settings) {
  return {
    month_usd: 20,
    day_usd: 2,
    run_usd: 0.5,
    call_usd: 0.1,
    chatgpt_day_requests: 200,
    chatgpt_day_tokens: 2_000_000,
    ...settings.budget,
  };
}

function dollars(micros: number) {
  return (micros / 1_000_000).toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 6,
  });
}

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
  const [testError, setTestError] = useState<string | null>(null);
  const [planningTest, setPlanningTest] = useState(false);
  const [testPlan, setTestPlan] = useState<ConnectionTest | null>(null);
  const writes = useRef<Promise<Settings | undefined> | null>(null);
  const [inputError, setInputError] = useState<string | null>(null);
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
  const modelIds = (backend: "chatgpt" | "api_key") => modelsOf(data, backend);
  const prices: Prices = data.llm_prices ?? { as_of: "", models: {} };
  const budget = budgetOf(data);
  const hybrid = data.network_mode === "hybrid";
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

  // Nested objects are replaced by the engine. Build each update from the last
  // successful response so two edits made during one request cannot overwrite each other.
  const save = (
    patch: (current: Settings) => SettingsPatch,
    onError?: () => void,
  ) => {
    const previous = writes.current ?? Promise.resolve(data);
    const next = previous.then(async (latest) => {
      try {
        return await update.mutateAsync(patch(latest ?? data));
      } catch {
        onError?.();
        return latest;
      }
    });
    writes.current = next;
    void next.then(() => {
      if (writes.current === next) writes.current = null;
    });
  };

  const patchModels = (
    backend: "chatgpt" | "api_key",
    next: Partial<ReturnType<typeof modelsOf>>,
    onError?: () => void,
  ) => {
    save(
      (current) => ({
        llm_models: {
          ...current.llm_models,
          [backend]: { ...modelsOf(current, backend), ...next },
        },
      }),
      onError,
    );
  };
  const patchPrice = (
    model: string,
    field: "input" | "cached_input" | "output",
    value: number,
    onError: () => void,
  ) => {
    save((current) => {
      const models = current.llm_prices?.models ?? {};
      const row = models[model] ?? { input: 0, cached_input: 0, output: 0 };
      return {
        llm_prices: {
          as_of: new Date().toISOString().slice(0, 10),
          models: { ...models, [model]: { ...row, [field]: value } },
        },
      };
    }, onError);
  };
  const saveNumber = (
    field: HTMLInputElement,
    persisted: number | undefined,
    label: string,
    change: (value: number, onError: () => void) => void,
  ) => {
    const entered = field.value;
    if (persisted === undefined && entered === "" && !field.validity.badInput)
      return;
    const value = field.valueAsNumber;
    const restore = () => {
      if (field.value === entered)
        field.value = persisted === undefined ? "" : String(persisted);
    };
    if (!Number.isFinite(value) || !field.validity.valid) {
      const message =
        field.validationMessage || "Enter a number in the allowed range.";
      setInputError(`${label}. ${message}`);
      return;
    }
    setInputError(null);
    if (value !== persisted) change(value, restore);
  };
  const planConnectionTest = async () => {
    setTestNote(null);
    setTestError(null);
    setPlanningTest(true);
    try {
      setTestPlan(await api("post", "/llm/test", { body: { confirm: false } }));
    } catch (err) {
      setTestError(
        err instanceof Error ? err.message : "The test could not be prepared.",
      );
    } finally {
      setPlanningTest(false);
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
    ...new Set(Object.values(modelIds("api_key")).filter((m) => m !== "")),
  ];
  return (
    <div className="q-ai">
      {(inputError !== null || update.isError || update.isPending) && (
        <div className="q-ai-feedback">
          {inputError !== null && (
            <p className="q-key-error" role="alert">
              {inputError}
            </p>
          )}
          {update.isError && <ErrorState error={update.error} />}
          {update.isPending && (
            <p className="q-key-note" role="status">
              Saving AI settings…
            </p>
          )}
        </div>
      )}
      <div
        role="radiogroup"
        aria-label="How Quantora signs in to OpenAI"
        className="q-ai-backends"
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
                save(() => ({ llm_backend: value }));
              }}
            />
            <span>{label}</span>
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
            <Button
              icon={KeyRound}
              variant="primary"
              type="submit"
              disabled={!desktop || saving}
            >
              Save key
            </Button>
            {desktop && keyPresent === true && (
              <Button
                variant="destructive"
                icon={Trash2}
                disabled={saving}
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
        <fieldset key={b} className="q-ai-group">
          <legend className="q-ai-legend">
            {auto
              ? `Models, ${b === "chatgpt" ? "ChatGPT sign-in" : "API key"}`
              : "Models"}
          </legend>
          <div className="q-ai-group-body">
            {b === "chatgpt" && (
              <div className="q-key-actions">
                <Button
                  icon={RefreshCw}
                  onClick={fetchModels}
                  aria-busy={fetching}
                  disabled={fetching}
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
              <div key={tier} className="q-key-field">
                <label className="q-key-label" htmlFor={`${id}-${b}-${tier}`}>
                  {tier === "light"
                    ? "Light model (plans)"
                    : "Reasoning model (reports)"}
                </label>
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
                        ...(modelIds(b)[tier] !== ""
                          ? [modelIds(b)[tier]]
                          : []),
                      ]),
                    ].map((m) => (
                      <option key={m} value={m}>
                        {m}
                      </option>
                    ))}
                  </select>
                  <input
                    id={`${id}-${b}-${tier}`}
                    className="q-input"
                    aria-label={`${tier === "light" ? "Light" : "Reasoning"} model id`}
                    defaultValue={modelIds(b)[tier]}
                    key={modelIds(b)[tier]}
                    placeholder="Or type a model id"
                    maxLength={100}
                    onBlur={(e) => {
                      const input = e.currentTarget;
                      const entered = input.value;
                      const model = entered.trim();
                      const persisted = modelIds(b)[tier];
                      input.value = model;
                      if (model !== persisted)
                        patchModels(b, { [tier]: model }, () => {
                          if (input.value === model) input.value = persisted;
                        });
                    }}
                  />
                </span>
              </div>
            ))}
          </div>
        </fieldset>
      ))}
      {!chatgpt && (
        <fieldset className="q-ai-group">
          <legend className="q-ai-legend">
            Prices, USD per million tokens (as of {prices.as_of || "not set"})
          </legend>
          <div className="q-ai-group-body">
            <p className="q-key-note">
              Type these from OpenAI&apos;s price page. Quantora never fetches
              them, and a model with no price cannot be used.
            </p>
            {names.map((m) => (
              <div key={m} className="q-ai-price-row">
                <p className="q-ai-price-name">{m}</p>
                {(["input", "cached_input", "output"] as const).map((f) => (
                  <label key={f} className="q-key-field">
                    <span className="q-key-label">
                      {f === "input"
                        ? "Input"
                        : f === "cached_input"
                          ? "Cached input"
                          : "Output"}
                    </span>
                    <input
                      className="q-input"
                      type="number"
                      min={0}
                      max={10000}
                      step="any"
                      required
                      aria-label={`${m} ${f.replace("_", " ")}`}
                      defaultValue={prices.models?.[m]?.[f] ?? ""}
                      onBlur={(e) => {
                        saveNumber(
                          e.currentTarget,
                          prices.models?.[m]?.[f],
                          "Token price",
                          (value, restore) => {
                            patchPrice(m, f, value, restore);
                          },
                        );
                      }}
                    />
                  </label>
                ))}
              </div>
            ))}
          </div>
        </fieldset>
      )}
      <fieldset className="q-ai-group">
        <legend className="q-ai-legend">Spending caps, USD</legend>
        <div className="q-ai-cap-grid">
          {(
            [
              ["month_usd", "Monthly", "month"],
              ["day_usd", "Daily", "day"],
              ["run_usd", "Per run", "run"],
              ["call_usd", "Per call", "call"],
            ] as const
          ).map(([key, label, period]) => (
            <label key={key} className="q-key-field">
              <span className="q-key-label">{label}</span>
              <input
                className="q-input"
                type="number"
                min={0}
                max={100000}
                step="any"
                required
                aria-label={`Cap per ${period}`}
                defaultValue={budget[key]}
                onBlur={(e) => {
                  saveNumber(
                    e.currentTarget,
                    budget[key],
                    `${label} spending cap`,
                    (value, restore) => {
                      save(
                        (current) => ({
                          budget: { ...budgetOf(current), [key]: value },
                        }),
                        restore,
                      );
                    },
                  );
                }}
              />
            </label>
          ))}
        </div>
      </fieldset>
      <fieldset className="q-ai-group">
        <legend className="q-ai-legend">Run options</legend>
        <div className="q-ai-group-body">
          <label className="q-key-radio">
            <input
              type="checkbox"
              checked={data.llm_confirm_each_run}
              onChange={(e) => {
                const checked = e.target.checked;
                save(() => ({ llm_confirm_each_run: checked }));
              }}
            />
            <span>Ask me before each run sends anything</span>
          </label>
          <label className="q-key-field">
            <span className="q-key-label">Largest request, characters</span>
            <input
              className="q-input"
              type="number"
              min={1000}
              max={1000000}
              required
              defaultValue={data.llm_max_input_chars}
              onBlur={(e) => {
                saveNumber(
                  e.currentTarget,
                  data.llm_max_input_chars,
                  "Largest request",
                  (value, restore) => {
                    save(() => ({ llm_max_input_chars: value }), restore);
                  },
                );
              }}
            />
          </label>
          <div className="q-key-actions">
            <Button
              icon={Plug}
              disabled={!hybrid || planningTest}
              aria-busy={planningTest}
              onClick={() => void planConnectionTest()}
            >
              {planningTest ? "Preparing test…" : "Test connection"}
            </Button>
            {!hybrid && (
              <span className="q-key-note">
                Switch to Hybrid mode to test the connection.
              </span>
            )}
          </div>
          {testNote !== null && (
            <p className="q-settings-feedback" role="status">
              {testNote}
            </p>
          )}
          {testError !== null && (
            <p className="q-key-error" role="alert">
              {testError}
            </p>
          )}
        </div>
      </fieldset>
      <McpSources networkMode={data.network_mode} />
      <ConfirmDialog
        open={testPlan !== null}
        onOpenChange={(open) => {
          if (!open) setTestPlan(null);
        }}
        title="Test the AI connection?"
        body={
          testPlan === null
            ? ""
            : `Quantora will send one short request to ${testPlan.model}. Estimated cost is ${dollars(testPlan.estimated_cost_usd_micros)}.`
        }
        confirmLabel="Send test request"
        onConfirm={async () => {
          const result = await api("post", "/llm/test", {
            body: { confirm: true },
          });
          setTestNote(`Connection verified with ${result.model}.`);
        }}
      />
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
