import { Search } from "lucide-react";
import { useRef, useState } from "react";

import {
  Button,
  Menu,
  MenuContent,
  MenuItem,
  MenuTrigger,
} from "../../design/primitives";
import { Check, Chevron } from "../../shared/icons";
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
  const [query, setQuery] = useState("");
  const [descending, setDescending] = useState(false);
  const searchRef = useRef<HTMLInputElement>(null);
  const sortRef = useRef<HTMLButtonElement>(null);
  const resultsRef = useRef<HTMLDivElement>(null);
  const terms = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const items = sortInstruments(instruments)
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
              aria-label="Search instruments"
              placeholder="Search instruments"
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
          aria-label="Instruments"
        >
          {items.map(({ item, name }) => (
            <MenuItem
              key={item.id}
              aria-current={item.id === instrument?.id || undefined}
              onSelect={() => {
                onInstrument(item.id);
              }}
            >
              <span className="q-instrument-item-symbol">{item.symbol}</span>
              <span className="q-instrument-item-name" title={name}>
                {name}
              </span>
              <span className="q-instrument-item-check" aria-hidden="true">
                {item.id === instrument?.id && <Check />}
              </span>
            </MenuItem>
          ))}
        </div>
        {items.length === 0 && (
          <div className="q-menu-label" role="status">
            {instruments.length === 0
              ? "No instruments available"
              : "No instruments match your search"}
          </div>
        )}
      </MenuContent>
    </Menu>
  );
}
