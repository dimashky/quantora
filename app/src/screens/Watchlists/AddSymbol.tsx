/**
 * Add a symbol to the open list: search the saved symbol list (local, so it works offline),
 * pick with the arrow keys and Enter or with the pointer. Picking a symbol that is not in
 * the library yet adds it first (`POST /instruments`). The dialog stays open so several
 * symbols can be added in a row; a symbol already in the list is shown but cannot be
 * picked again. The search itself is the shared `SymbolPicker`.
 */

import { useEffect, useRef, useState } from "react";

import { Button, Dialog, DialogContent } from "../../design/primitives";
import { useDataTab } from "../../state/dataTab";
import { useUi } from "../../state/ui";
import { EmptyState } from "../../shared/states";
import { SymbolPicker } from "../../shared/SymbolPicker";
import type { SymbolHit } from "../../shared/symbols";
import { type Watchlist, useAddSymbol } from "./data";

const LIST_HEIGHT = 280;

export interface AddSymbolProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  list: Watchlist;
  onCloseAutoFocus: (event: Event) => void;
}

export function AddSymbol({
  open,
  onOpenChange,
  list,
  onCloseAutoFocus,
}: AddSymbolProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        title="Add a symbol"
        description={
          <>
            Add symbols to <strong>{list.name}</strong>.
          </>
        }
        className="q-wl-add"
        onCloseAutoFocus={onCloseAutoFocus}
      >
        {/* Mounted only while open, so each opening starts with an empty search. */}
        {open && (
          <Search
            list={list}
            close={() => {
              onOpenChange(false);
            }}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

function Search({ list, close }: { list: Watchlist; close: () => void }) {
  const [added, setAdded] = useState<ReadonlySet<string>>(new Set());
  const [notice, setNotice] = useState("");
  const add = useAddSymbol();
  const setScreen = useUi((s) => s.setScreen);
  const openData = useDataTab((s) => s.open);
  const current = useRef(list);
  useEffect(() => {
    current.current = list;
  });

  const inList = new Set(list.items.map((i) => i.instrument_id));
  const taken = (h: SymbolHit) =>
    (h.instrument_id !== null &&
      h.instrument_id !== undefined &&
      inList.has(h.instrument_id)) ||
    added.has(`${h.provider}:${h.provider_symbol}`);

  const pick = (hit: SymbolHit) => {
    if (add.isPending) return;
    const key = `${hit.provider}:${hit.provider_symbol}`;
    add.mutate(
      {
        listId: list.id,
        current: current.current.items.map((i) => i.instrument_id),
        hit,
      },
      {
        onSuccess: () => {
          setAdded((s) => new Set(s).add(key));
          setNotice(`Added ${hit.symbol} to ${current.current.name}.`);
        },
      },
    );
  };

  return (
    <div className="q-wl-search">
      <SymbolPicker
        autoFocus
        listHeight={LIST_HEIGHT}
        taken={taken}
        takenText="In this list"
        error={add.error}
        onPick={pick}
        onType={() => {
          setNotice("");
          add.reset();
        }}
        prompt="Search by ticker or company name."
        empty={(q) => (
          <EmptyState
            title={`No saved symbol matches “${q}”`}
            action={{
              label: "Refresh the symbol list",
              onClick: () => {
                close();
                setScreen("data");
                openData("providers");
              },
            }}
          >
            The saved list only holds symbols you have fetched from a provider.
          </EmptyState>
        )}
      />
      <div className="q-wl-add-foot">
        <span className="q-wl-notice" role="status">
          {add.isPending ? "Adding symbol…" : notice}
        </span>
        <Button onClick={close}>Done</Button>
      </div>
    </div>
  );
}
