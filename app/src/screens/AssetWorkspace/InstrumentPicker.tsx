import { Search } from "lucide-react";
import { useId, useRef, useState } from "react";

import {
  Button,
  Menu,
  MenuContent,
  MenuGroup,
  MenuItem,
  MenuLabel,
  MenuTrigger,
} from "../../design/primitives";
import { Check, Chevron } from "../../shared/icons";
import { useWatchlists } from "../Watchlists/data";
import { type Instrument, sortInstruments } from "./data";
import { instrumentName } from "./format";

export function InstrumentPicker({
  instruments,
  instrument,
  onInstrument,
}: {
  instruments: readonly Instrument[];
  instrument: Instrument | undefined;
  onInstrument: (id: number) => void;
}) {
  const watchlists = useWatchlists();
  const groupId = useId();
  const [query, setQuery] = useState("");
  const [descending, setDescending] = useState(false);
  const searchRef = useRef<HTMLInputElement>(null);
  const sortRef = useRef<HTMLButtonElement>(null);
  const resultsRef = useRef<HTMLDivElement>(null);
  const terms = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const byId = new Map(instruments.map((item) => [item.id, item]));
  const groups = (watchlists.data ?? []).flatMap((list) => {
    const members = list.items.flatMap(
      ({ instrument_id }) => byId.get(instrument_id) ?? [],
    );
    const items = sortInstruments(members)
      .map((item) => ({ item, name: instrumentName(item) }))
      .filter(({ item, name }) => {
        const pair =
          item.base_asset && item.quote_asset
            ? `${item.base_asset}/${item.quote_asset}`
            : "";
        const text =
          `${item.symbol} ${name} ${item.provider_symbol} ${pair}`.toLowerCase();
        return terms.every((term) => text.includes(term));
      });
    if (descending) items.reverse();
    return items.length === 0 ? [] : [{ id: list.id, name: list.name, items }];
  });

  const firstResult = () =>
    resultsRef.current?.querySelector<HTMLElement>("[role=menuitem]");

  return (
    <Menu
      onOpenChange={(open) => {
        if (!open) setQuery("");
      }}
    >
      <MenuTrigger asChild>
        <button
          type="button"
          className="q-instrument-trigger"
          aria-label={`Instrument: ${instrument?.symbol ?? "none"}`}
          aria-haspopup="dialog"
        >
          <span className="q-instrument-symbol">
            {instrument?.symbol ?? "No instrument"}
          </span>
          <Chevron />
        </button>
      </MenuTrigger>
      <MenuContent
        className="q-instrument-menu"
        role="dialog"
        aria-label="Select a watchlist symbol"
        aria-modal="true"
        aria-orientation={undefined}
        onFocus={(event) => {
          if (event.target === event.currentTarget) {
            event.preventDefault();
            searchRef.current?.focus();
          }
        }}
        onKeyDown={(event) => {
          if (event.key !== "Tab") return;
          event.preventDefault();
          const search = searchRef.current;
          const sort = sortRef.current;
          const result = firstResult();
          if (event.target === search) {
            (event.shiftKey ? (result ?? sort) : sort)?.focus();
          } else if (event.target === sort) {
            (event.shiftKey ? search : (result ?? search))?.focus();
          } else {
            (event.shiftKey ? sort : search)?.focus();
          }
        }}
      >
        <div
          className="q-instrument-controls"
          onKeyDown={(event) => {
            if (event.key === "Tab" || event.key === "Escape") return;
            // Keep the search field and sort button out of menu typeahead.
            event.stopPropagation();
            if (event.key === "ArrowDown") {
              event.preventDefault();
              firstResult()?.focus();
            }
          }}
        >
          <div className="q-picker-search">
            <Search size={14} aria-hidden="true" />
            <input
              ref={searchRef}
              type="search"
              aria-label="Search watchlist symbols"
              placeholder="Search watchlist symbols"
              value={query}
              onChange={(event) => {
                setQuery(event.target.value);
              }}
            />
          </div>
          <Button
            ref={sortRef}
            size="compact"
            className="q-instrument-sort"
            aria-label={
              descending ? "Sort symbols A to Z" : "Sort symbols Z to A"
            }
            title={descending ? "Sort symbols A to Z" : "Sort symbols Z to A"}
            onClick={() => {
              setDescending(!descending);
            }}
          >
            {descending ? "Z–A" : "A–Z"}
          </Button>
        </div>
        <div
          ref={resultsRef}
          className="q-instrument-results"
          role="menu"
          aria-label="Watchlist symbols"
        >
          {groups.map((group) => {
            const labelId = `${groupId}-${String(group.id)}`;
            return (
              <MenuGroup key={group.id} aria-labelledby={labelId}>
                <MenuLabel id={labelId}>{group.name}</MenuLabel>
                {group.items.map(({ item, name }) => (
                  <MenuItem
                    key={item.id}
                    aria-current={item.id === instrument?.id || undefined}
                    onSelect={() => {
                      onInstrument(item.id);
                    }}
                  >
                    <span className="q-instrument-item-symbol">
                      {item.symbol}
                    </span>
                    <span className="q-instrument-item-name" title={name}>
                      {name}
                    </span>
                    <span
                      className="q-instrument-item-check"
                      aria-hidden="true"
                    >
                      {item.id === instrument?.id && <Check />}
                    </span>
                  </MenuItem>
                ))}
              </MenuGroup>
            );
          })}
        </div>
        {groups.length === 0 && (
          <div className="q-menu-label" role="status">
            {watchlists.data === undefined
              ? watchlists.isError
                ? "Could not load watchlists"
                : "Loading watchlists…"
              : terms.length > 0
                ? "No watchlist symbols match your search"
                : "Add a symbol to a watchlist to select it here"}
          </div>
        )}
      </MenuContent>
    </Menu>
  );
}
