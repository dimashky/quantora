/**
 * Data -> Providers: for each provider, whether a key is saved (never the key), what it
 * serves, its last error and its rate-limit use, with "Test connection" and "Fetch symbol
 * list" (the cached list symbol search uses, offline too). The Alpaca key form sits under
 * Alpaca.
 */

import { useRef, type ReactNode } from "react";

import { Button } from "../../design/primitives";
import { EngineApiError } from "../../engine/errors";
import { AlpacaKeyForm } from "../../shared/AlpacaKeyForm";
import { isOfflineBlocked } from "../../shared/offline";
import {
  PROVIDER_LABELS,
  type ProviderStatus,
  useProviders,
} from "../../shared/providers";
import { ErrorState, OfflineBlocked } from "../../shared/states";
import { formatWhen } from "../SystemMonitor/data";
import {
  assetClasses,
  count,
  delay,
  formatDay,
  useFetchSymbols,
  useSymbolFetch,
  useTestConnection,
  volumeScope,
} from "./data";

const MISSING_KEY = "provider.missing_credentials";

export function Providers() {
  const providers = useProviders();
  const formRef = useRef<HTMLFormElement>(null);

  if (providers.data === undefined) {
    return providers.isError ? (
      <div className="q-data-pad">
        <ErrorState
          error={providers.error}
          retry={() => {
            void providers.refetch();
          }}
        />
      </div>
    ) : (
      <p className="q-data-pad q-data-quiet" aria-busy="true">
        Loading providers
      </p>
    );
  }

  const goToKeyForm = () => {
    const form = formRef.current;
    if (form === null) return;
    form.scrollIntoView({ block: "nearest" });
    form.focus();
  };

  return (
    <div className="q-providers">
      {providers.data.map((p) => (
        <ProviderSection
          key={p.id}
          provider={p}
          onGoToKeyForm={p.needs_key ? goToKeyForm : undefined}
        >
          {p.id === "alpaca" && (
            <div className="q-provider-key">
              <h3 className="q-provider-subhead">Key</h3>
              <AlpacaKeyForm ref={formRef} />
            </div>
          )}
        </ProviderSection>
      ))}
    </div>
  );
}

function ProviderSection({
  provider: p,
  onGoToKeyForm,
  children,
}: {
  provider: ProviderStatus;
  onGoToKeyForm: (() => void) | undefined;
  children?: ReactNode;
}) {
  const headingId = `provider-${p.id}`;
  const caps = p.capabilities;
  return (
    <section
      className="q-provider q-workspace-panel"
      aria-labelledby={headingId}
    >
      <header className="q-workspace-header">
        <h2 id={headingId} className="q-provider-name q-workspace-heading">
          {PROVIDER_LABELS[p.id]}
        </h2>
        <span className="q-data-quiet">{assetClasses(caps.asset_classes)}</span>
      </header>
      <div className="q-provider-body">
        <dl className="q-data-facts">
          <Fact term="Key">
            {!p.needs_key
              ? "Not needed"
              : p.key_present
                ? `Key saved, ${p.key_type ?? "paper"}`
                : "No key saved"}
          </Fact>
          <Fact term="Timeframes">
            <span className="q-data-figures">{caps.timeframes.join("  ")}</span>
          </Fact>
          <Fact term="History from">{formatDay(caps.earliest)}</Fact>
          <Fact term="Volume">
            <span>{volumeScope(caps.volume_scope)}</span>
            {caps.has_turnover && (
              <span className="q-data-quiet">, with quote turnover</span>
            )}
          </Fact>
          <Fact term="Delay">{delay(caps.delay_ms)}</Fact>
          <Fact term="Symbols">
            {p.symbols.count === 0 ? (
              "Not fetched yet"
            ) : (
              <>
                <span className="q-data-figures">{count(p.symbols.count)}</span>
                {p.symbols.fetched_at_ms !== null && (
                  <span className="q-data-quiet">
                    , fetched {formatWhen(p.symbols.fetched_at_ms)}
                  </span>
                )}
              </>
            )}
          </Fact>
          <Fact term="Rate limit">
            <span className="q-data-figures">
              {count(p.rate.used)} of {count(p.rate.limit)}
            </span>
            <span className="q-data-quiet">
              {p.rate.kind === "weight"
                ? " request weight used"
                : " requests used"}
            </span>
          </Fact>
          <Fact term="Last error">
            {p.last_error === null ? (
              "None"
            ) : (
              <span className="q-provider-error">
                <span>{p.last_error.message}</span>
                <span className="q-data-quiet q-data-figures">
                  {p.last_error.code}
                  {p.last_error.at_ms !== null &&
                    ` · ${formatWhen(p.last_error.at_ms)}`}
                </span>
              </span>
            )}
          </Fact>
        </dl>
        <div className="q-provider-actions">
          <TestConnection provider={p} onGoToKeyForm={onGoToKeyForm} />
          <FetchSymbols provider={p} />
        </div>
      </div>
      {children}
    </section>
  );
}

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="q-data-fact">
      <dt>{term}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function TestConnection({
  provider,
  onGoToKeyForm,
}: {
  provider: ProviderStatus;
  onGoToKeyForm: (() => void) | undefined;
}) {
  const test = useTestConnection(provider.id);
  const run = () => {
    test.mutate();
  };
  const error = test.error;
  const missingKey =
    error instanceof EngineApiError && error.code === MISSING_KEY
      ? error
      : null;
  return (
    <div className="q-provider-test">
      <div className="q-provider-test-row">
        <Button
          disabled={test.isPending}
          aria-busy={test.isPending}
          onClick={run}
        >
          Test connection
        </Button>
        <span className="q-data-quiet" aria-live="polite">
          {test.isPending
            ? "Testing"
            : test.data
              ? `Connected, ${String(test.data.latency_ms)} ms`
              : ""}
        </span>
      </div>
      {error !== null &&
        (missingKey !== null && onGoToKeyForm !== undefined ? (
          <div className="q-state q-state--failure">
            <div role="alert">
              <p className="q-state-message">{missingKey.message}</p>
              {missingKey.hint && (
                <p className="q-state-hint">{missingKey.hint}</p>
              )}
            </div>
            <div className="q-state-actions">
              <Button onClick={onGoToKeyForm}>Go to the key form</Button>
            </div>
          </div>
        ) : isOfflineBlocked(error) ? (
          <OfflineBlocked error={error} onSwitched={run} />
        ) : (
          <ErrorState error={error} retry={run} />
        ))}
    </div>
  );
}

/**
 * "Fetch symbol list" ("Refresh" once there is one): queues the provider's symbol-list
 * task. While a fetch is in progress, whoever started it, the button waits and says so.
 * Alpaca needs its key first. Offline, the engine refuses and OfflineBlocked offers Sync.
 */
function FetchSymbols({ provider }: { provider: ProviderStatus }) {
  const fetch = useFetchSymbols(provider.id);
  const inProgress = useSymbolFetch(provider.id);
  const needsKey = provider.needs_key && !provider.key_present;
  const run = () => {
    fetch.mutate();
  };
  const busy = fetch.isPending || inProgress !== undefined;
  const error = fetch.error;
  return (
    <div className="q-provider-test">
      <div className="q-provider-test-row">
        <Button disabled={busy || needsKey} aria-busy={busy} onClick={run}>
          {provider.symbols.count === 0
            ? "Fetch symbol list"
            : "Refresh symbol list"}
        </Button>
        <span className="q-data-quiet" aria-live="polite">
          {busy
            ? "Fetching the symbol list"
            : needsKey
              ? `Save your ${PROVIDER_LABELS[provider.id]} key to fetch its symbols.`
              : ""}
        </span>
      </div>
      {error !== null &&
        !busy &&
        (isOfflineBlocked(error) ? (
          <OfflineBlocked error={error} onSwitched={run} />
        ) : (
          <ErrorState error={error} retry={run} />
        ))}
    </div>
  );
}
