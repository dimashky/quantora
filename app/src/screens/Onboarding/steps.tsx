/**
 * The five onboarding steps (design §7 order). Each is a body under the heading `index.tsx`
 * renders; the wizard owns the choices (chosen symbol, planned import, key saved).
 *
 * The Alpaca key never passes through here: `AlpacaKeyForm` reads and clears its own inputs.
 */

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Button } from "../../design/primitives";
import { api } from "../../engine/client";
import type { EngineApiError } from "../../engine/errors";
import { queryKeys } from "../../engine/queries";
import { AlpacaKeyForm } from "../../shared/AlpacaKeyForm";
import { useSwitchNetworkMode } from "../../shared/networkMode";
import { isOfflineBlocked } from "../../shared/offline";
import { ProfileControl } from "../../shared/ProfileControl";
import { useSettings } from "../../shared/settings";
import { EmptyState, ErrorState, OfflineBlocked } from "../../shared/states";
import { SymbolPicker } from "../../shared/SymbolPicker";
import { type SymbolHit, ensureInstrument } from "../../shared/symbols";
import {
  type NetworkMode,
  MODE_LABELS,
  PROFILE_LABELS,
} from "../../shell/labels";
import { useHardware } from "../SystemMonitor/data";

export interface ChosenSymbol {
  id: number;
  symbol: string;
}

const MODE_CHOICES: readonly {
  value: NetworkMode;
  note: string;
}[] = [
  {
    value: "offline",
    note: "Sends nothing. Data already on this Mac stays usable.",
  },
  {
    value: "sync",
    note: "Fetches data from providers when you ask or a sync runs.",
  },
  {
    value: "hybrid",
    note: "Same as Sync in this phase; cloud features join it later.",
  },
];

// ---- 1. Welcome --------------------------------------------------------------------------

export function WelcomeStep() {
  return (
    <>
      <p className="q-ob-lead">
        Quantora is a private research terminal. Your data stays on this Mac,
        and nothing reaches the internet unless you allow it. It is for
        research, education and simulation only.
      </p>
      <p className="q-ob-text">
        The network mode decides what Quantora may send:
      </p>
      <dl className="q-ob-modes">
        {MODE_CHOICES.map((m) => (
          <div key={m.value} className="q-ob-mode-row">
            <dt>{MODE_LABELS[m.value]}</dt>
            <dd>{m.note}</dd>
          </div>
        ))}
      </dl>
      <p className="q-ob-text">
        Quantora starts in Offline mode. You can change the mode here or later
        in Settings.
      </p>
    </>
  );
}

// ---- 2. Network mode ---------------------------------------------------------------------

export function ModeStep() {
  const settings = useSettings();
  const change = useSwitchNetworkMode();
  const mode = change.isPending
    ? change.variables
    : (settings.data?.network_mode ?? "offline");
  return (
    <>
      <p className="q-ob-text">
        Offline is the default and sends nothing. Choose Sync to fetch market
        data from providers.
      </p>
      <div role="radiogroup" aria-label="Network mode" className="q-ob-choices">
        {MODE_CHOICES.map((m) => {
          const id = `q-ob-mode-${m.value}`;
          return (
            <label key={m.value} className="q-ob-choice" htmlFor={id}>
              <input
                id={id}
                type="radio"
                name="q-ob-mode"
                aria-label={MODE_LABELS[m.value]}
                aria-describedby={`${id}-note`}
                checked={mode === m.value}
                onChange={() => {
                  change.mutate(m.value);
                }}
              />
              <span className="q-ob-choice-label">{MODE_LABELS[m.value]}</span>
              <span id={`${id}-note`} className="q-ob-choice-note">
                {m.note}
              </span>
            </label>
          );
        })}
      </div>
      {change.error !== null && <ErrorState error={change.error} />}
    </>
  );
}

// ---- 3. Alpaca key -----------------------------------------------------------------------

export function KeyStep({ onSaved }: { onSaved: () => void }) {
  return (
    <>
      <p className="q-ob-text">
        Alpaca supplies US stock and ETF data. A key is optional: crypto data
        from Binance needs none. The key is kept in the macOS Keychain and never
        written to disk.
      </p>
      <AlpacaKeyForm onSaved={onSaved} />
    </>
  );
}

// ---- 4. Profile --------------------------------------------------------------------------

const GB = 1024 ** 3;

export function ProfileStep() {
  const hardware = useHardware();
  const hw = hardware.data;
  return (
    <>
      <p className="q-ob-text">
        The profile sets how much memory and how many threads Quantora may use.
        It follows this Mac unless you choose one.
      </p>
      {hardware.isError ? (
        <ErrorState
          error={hardware.error}
          retry={() => {
            void hardware.refetch();
          }}
        />
      ) : hw ? (
        <p className="q-ob-text">
          {`${hw.chip}, ${String(Math.round(hw.memsize_bytes / GB))} GB memory, ${String(hw.p_cores)} performance and ${String(hw.e_cores)} efficiency cores. `}
          {`Suggested for this Mac: ${PROFILE_LABELS[hw.suggested_profile] ?? hw.suggested_profile}.`}
        </p>
      ) : (
        <p className="q-ob-text">Reading this Mac’s hardware.</p>
      )}
      <div className="q-ob-control">
        <ProfileControl />
      </div>
    </>
  );
}

// ---- 5. First symbol ---------------------------------------------------------------------

const LIST_HEIGHT = 200;

export interface SymbolStepProps {
  chosen: ChosenSymbol | null;
  onChoose: (symbol: ChosenSymbol) => void;
  importPlanned: boolean;
  onImportPlanned: (planned: boolean) => void;
}

export function SymbolStep(props: SymbolStepProps) {
  const settings = useSettings();
  const mode = settings.data?.network_mode ?? "offline";
  return mode === "offline" ? (
    <OfflineSymbol {...props} />
  ) : (
    <SyncSymbol {...props} />
  );
}

function OfflineSymbol({ importPlanned, onImportPlanned }: SymbolStepProps) {
  return (
    <>
      <p className="q-ob-text">
        You are in Offline mode, so there is nothing to fetch. If you have a
        file of bars, you can import it once setup ends. Otherwise finish now
        and add data later from Data.
      </p>
      <div className="q-ob-control">
        <Button
          aria-pressed={importPlanned}
          onClick={() => {
            onImportPlanned(!importPlanned);
          }}
        >
          Import a file
        </Button>
      </div>
      <p className="q-ob-note" role="status">
        {importPlanned
          ? "Finish opens Data, then Import."
          : "Choose this to open the import wizard after setup."}
      </p>
    </>
  );
}

function SyncSymbol({ chosen, onChoose }: SymbolStepProps) {
  const qc = useQueryClient();
  const [synced, setSynced] = useState(false);

  const add = useMutation<number, EngineApiError, SymbolHit>({
    mutationFn: ensureInstrument,
    onSuccess: async (id, hit) => {
      setSynced(false);
      onChoose({ id, symbol: hit.symbol });
      await qc.invalidateQueries({ queryKey: queryKeys.instruments.all() });
    },
  });
  const sync = useMutation<unknown, EngineApiError, number>({
    mutationFn: (id) =>
      api("post", "/sync", {
        body: { instrument_ids: [id], timeframes: ["1D"] },
      }),
    onSuccess: () => {
      setSynced(true);
    },
  });

  return (
    <>
      <p className="q-ob-text">
        Search the saved symbol list and pick one to start with. You can sync
        its daily bars now, or skip this and add symbols later from Watchlists.
      </p>
      <SymbolPicker
        className="q-ob-picker"
        listHeight={LIST_HEIGHT}
        error={add.error}
        onPick={(hit) => {
          if (!add.isPending) add.mutate(hit);
        }}
        onType={() => {
          add.reset();
        }}
        prompt="Type a symbol or a name to search."
        empty={(q) => (
          <EmptyState title={`No saved symbol matches “${q}”`}>
            The saved list only holds symbols fetched from a provider. Refresh
            it from Data, then Providers.
          </EmptyState>
        )}
      />
      <p className="q-ob-note" role="status">
        {chosen
          ? synced
            ? `${chosen.symbol} chosen. Syncing daily bars; progress shows under Data, then Sync jobs.`
            : `${chosen.symbol} chosen. Finish opens it in Asset.`
          : ""}
      </p>
      {chosen && (
        <div className="q-ob-control">
          <Button
            disabled={sync.isPending || synced}
            aria-busy={sync.isPending}
            onClick={() => {
              sync.mutate(chosen.id);
            }}
          >
            Sync 1D now
          </Button>
        </div>
      )}
      {sync.error !== null &&
        (isOfflineBlocked(sync.error) ? (
          <OfflineBlocked
            error={sync.error}
            onSwitched={() => {
              if (chosen) sync.mutate(chosen.id);
            }}
          />
        ) : (
          <ErrorState error={sync.error} />
        ))}
    </>
  );
}
