/**
 * Watchlists: your lists down the left, the open list's symbols on the right. Rows show
 * the last close, the change and how fresh the data is; Enter on a row opens that asset.
 * "Sync list" fetches the whole list (refused, with a way out, in Offline mode).
 */

import { LoadingStatus } from "../../shared/Activity";
import { ListPlus, ListTree, RefreshCw } from "lucide-react";
import "./watchlists.css";

import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useRef, useState } from "react";

import { Button } from "../../design/primitives";
import { EngineApiError, EngineUnavailable } from "../../engine/errors";
import { useInstruments } from "../../shared/instruments";
import { isOfflineBlocked } from "../../shared/offline";
import { ConfirmDialog } from "../../shared/ConfirmDialog";
import {
  EmptyState,
  ErrorState,
  OfflineBlocked,
  type StateError,
} from "../../shared/states";
import { useUi } from "../../state/ui";
import type { Instrument } from "../AssetWorkspace/data";
import { plural } from "../AssetWorkspace/format";
import { AddSymbol } from "./AddSymbol";
import {
  type Watchlist,
  type WatchlistItem,
  changeDirection,
  prefetchBars,
  useCreateList,
  useDeleteList,
  useNow,
  useRenameList,
  useReorderLists,
  useSetItems,
  useSyncList,
  useWatchlists,
} from "./data";
import { Plus } from "./icons";
import { ListColumn } from "./ListColumn";
import { WatchlistTable } from "./WatchlistTable";

export function Watchlists() {
  const lists = useWatchlists();
  const selectedId = useUi((s) => s.watchlistId);
  const setWatchlistId = useUi((s) => s.setWatchlistId);
  const [creating, setCreating] = useState(false);
  const [deleting, setDeleting] = useState<Watchlist | null>(null);
  // After deleting the selected list, focus goes to the list that took its place, or the
  // one before it; the lists heading when none is left. After deleting another list, it
  // goes back to the selected one.
  const neighbour = useRef<number | null>(null);
  const sectionRef = useRef<HTMLElement>(null);

  const create = useCreateList();
  const rename = useRenameList();
  const del = useDeleteList();
  const reorder = useReorderLists();

  const data = lists.data;
  const selected = data?.find((l) => l.id === selectedId) ?? data?.[0];

  if (lists.isError && data === undefined) {
    return (
      <section className="q-wl-whole" aria-label="Watchlists">
        <ErrorState
          error={lists.error}
          retry={() => {
            void lists.refetch();
          }}
        />
      </section>
    );
  }
  if (data === undefined) {
    return (
      <section className="q-wl-whole" aria-label="Watchlists">
        <LoadingStatus className="q-wl-prompt" label="Loading watchlists" />
      </section>
    );
  }

  return (
    <section ref={sectionRef} className="q-wl" aria-label="Watchlists">
      <ListColumn
        lists={data}
        selectedId={selected?.id ?? null}
        onSelect={(id) => {
          // A failed reorder's message belongs to the moment it failed.
          reorder.reset();
          setWatchlistId(id);
        }}
        creating={creating}
        onCreatingChange={setCreating}
        onCreate={async (name) => (await create.mutateAsync(name)).id}
        onRename={async (id, name) => {
          await rename.mutateAsync({ id, name });
        }}
        onDelete={setDeleting}
        onReorder={(ids) => {
          reorder.mutate(ids);
        }}
      />
      <div className="q-wl-main">
        {reorder.error !== null && (
          <div className="q-wl-banner">
            <ErrorState error={reorder.error} />
          </div>
        )}
        {selected === undefined ? (
          <div className="q-wl-empty">
            <EmptyState
              title="No watchlists yet — Create a list"
              art={<ListTree className="q-wl-empty-icon" aria-hidden="true" />}
              action={{
                label: "Create a list",
                onClick: () => {
                  setCreating(true);
                },
              }}
            >
              Group the symbols you follow and track their last close, change,
              and data freshness in one place.
            </EmptyState>
          </div>
        ) : (
          <ListPane key={selected.id} list={selected} />
        )}
      </div>
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => {
          if (!open) setDeleting(null);
        }}
        title={`Delete the list ${deleting?.name ?? ""}?`}
        body={
          <p>
            The list is removed. Its{" "}
            {plural(deleting?.items.length ?? 0, "symbol")} stay in your
            library, with their bars. This can’t be undone.
          </p>
        }
        confirmLabel={`Delete ${deleting?.name ?? ""}`}
        destructive
        onConfirm={async () => {
          if (!deleting) return;
          const ids = data.map((l) => l.id);
          const at = ids.indexOf(deleting.id);
          const next = ids[at + 1] ?? ids[at - 1] ?? null;
          const wasSelected = selected?.id === deleting.id;
          await del.mutateAsync(deleting.id);
          // Focus stays on the roving tab stop: the selected list, or its replacement.
          neighbour.current = wasSelected ? next : (selected?.id ?? next);
          if (next !== null && wasSelected) setWatchlistId(next);
        }}
        focusAfterConfirm={() => {
          const root = sectionRef.current;
          const next = neighbour.current;
          return next === null
            ? root?.querySelector<HTMLElement>(".q-wl-side-title")
            : root?.querySelector<HTMLElement>(
                `[data-list-id="${String(next)}"] .q-wl-pick`,
              );
        }}
      />
    </section>
  );
}

function ListPane({ list }: { list: Watchlist }) {
  const qc = useQueryClient();
  const instruments = useInstruments();
  const now = useNow();
  const setItems = useSetItems();
  const sync = useSyncList();
  const [adding, setAdding] = useState(false);
  const addButton = useRef<HTMLButtonElement>(null);
  const empty = useRef<HTMLDivElement>(null);
  const setScreen = useUi((s) => s.setScreen);
  const setAssetInstrument = useUi((s) => s.setAssetInstrument);

  const byId = useMemo(
    () =>
      new Map<number, Instrument>(
        (instruments.data ?? []).map((i) => [i.id, i]),
      ),
    [instruments.data],
  );

  const open = (item: WatchlistItem) => {
    setAssetInstrument(item.instrument_id);
    setScreen("asset");
  };
  const remove = (item: WatchlistItem) => {
    setItems.mutate({
      listId: list.id,
      ids: list.items
        .map((i) => i.instrument_id)
        .filter((id) => id !== item.instrument_id),
    });
  };
  const runSync = () => {
    sync.mutate(list.id);
  };

  const result = sync.data;
  const syncError = sync.error;
  const hasSymbols = list.items.length > 0;

  const openAdd = () => {
    setAdding(true);
  };

  return (
    <>
      <header className="q-wl-head-row q-workspace-header">
        <div className="q-wl-heading">
          <h2 className="q-wl-title q-workspace-heading">{list.name}</h2>
          <p className="q-wl-meta q-workspace-note">
            {plural(list.items.length, "symbol")}
          </p>
        </div>
        {hasSymbols && (
          <div className="q-wl-toolbar q-workspace-actions">
            <Button
              icon={RefreshCw}
              disabled={sync.isPending}
              aria-busy={sync.isPending}
              onClick={runSync}
            >
              Sync list
            </Button>
            <Button ref={addButton} variant="primary" onClick={openAdd}>
              <Plus />
              Add a symbol
            </Button>
          </div>
        )}
      </header>
      {syncError !== null &&
        (isOfflineBlocked(syncError) ? (
          <div className="q-wl-banner">
            <OfflineBlocked error={syncError} onSwitched={runSync} />
          </div>
        ) : (
          <div className="q-wl-banner">
            <ErrorState error={syncError} retry={runSync} />
          </div>
        ))}
      {result !== undefined && (
        <p className="q-wl-status" role="status">
          {result.task_ids.length === 0
            ? "Nothing needed syncing."
            : `Syncing ${plural(result.task_ids.length, "dataset")}.`}
          {(result.skipped?.length ?? 0) > 0 &&
            ` ${plural(result.skipped?.length ?? 0, "symbol")} without a provider connection ${result.skipped?.length === 1 ? "was" : "were"} skipped.`}
        </p>
      )}
      {setItems.error !== null && (
        // The removal shown ahead of the engine has been put back: say why, whatever failed.
        <div className="q-wl-banner">
          <ErrorState error={asStateError(setItems.error)} />
        </div>
      )}
      {!hasSymbols ? (
        <div ref={empty} className="q-wl-empty">
          <EmptyState
            title="This list is empty — Add a symbol"
            art={<ListPlus className="q-wl-empty-icon" aria-hidden="true" />}
            action={{
              label: "Add a symbol",
              onClick: openAdd,
            }}
          >
            Search by ticker or company name to add your first symbol.
          </EmptyState>
        </div>
      ) : (
        <>
          <ChangeSummary items={list.items} />
          <WatchlistTable
            list={list}
            instruments={byId}
            now={now}
            onOpen={open}
            onRemove={remove}
            onDwell={(item) => {
              void prefetchBars(qc, item.instrument_id);
            }}
          />
        </>
      )}
      <AddSymbol
        open={adding}
        onOpenChange={setAdding}
        list={list}
        onCloseAutoFocus={(event) => {
          const target =
            addButton.current ?? empty.current?.querySelector("button");
          if (target) {
            event.preventDefault();
            target.focus();
          }
        }}
      />
    </>
  );
}

function ChangeSummary({ items }: { items: readonly WatchlistItem[] }) {
  const counts = { rise: 0, fall: 0, flat: 0, missing: 0 };
  for (const { change_pct } of items) {
    if (change_pct === null) counts.missing += 1;
    else counts[changeDirection(change_pct) ?? "flat"] += 1;
  }

  const moves = [
    { key: "rise", label: "Up", count: counts.rise },
    { key: "fall", label: "Down", count: counts.fall },
    { key: "flat", label: "Flat", count: counts.flat },
    { key: "missing", label: "No change data", count: counts.missing },
  ];

  return (
    <section className="q-wl-summary" aria-label="Last close moves">
      <h3 className="q-wl-summary-title">Last close moves</h3>
      <div className="q-wl-move-bar" aria-hidden="true">
        {moves
          .filter(({ count }) => count > 0)
          .map(({ key, count }) => (
            <span key={key} data-move={key} style={{ flexGrow: count }} />
          ))}
      </div>
      <ul className="q-wl-moves" role="list">
        {moves.map(({ key, label, count }) => (
          <li key={key} data-move={key}>
            <span className="q-wl-move-key" aria-hidden="true" />
            <strong>{count}</strong> {label}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Engine errors as they are; anything else as a plain sentence (its text may quote data). */
function asStateError(err: unknown): StateError {
  if (err instanceof EngineApiError || err instanceof EngineUnavailable)
    return err;
  return { message: "The change did not complete.", hint: null };
}
