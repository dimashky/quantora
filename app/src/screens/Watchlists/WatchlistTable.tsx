/**
 * One list's rows: symbol, name, last close, change and freshness, set in condensed
 * tabular figures. Rows are a roving-focus grid: Up and Down move, Enter opens the asset,
 * Delete takes the symbol out of the list. Resting on a row for 150 ms (pointer or focus)
 * warms the cache with its bars, so opening it is instant.
 */

import { ArrowUpRight } from "lucide-react";
import { type KeyboardEvent, useLayoutEffect, useRef, useState } from "react";

import { Button } from "../../design/primitives";
import { Close } from "../../shared/icons";
import {
  formatPrice,
  instrumentName,
  pricePrecision,
} from "../AssetWorkspace/format";
import type { Instrument } from "../AssetWorkspace/data";
import {
  PREFETCH_DWELL_MS,
  type Watchlist,
  type WatchlistItem,
  changeDirection,
  formatChange,
  freshness,
  useDwell,
} from "./data";

export interface WatchlistTableProps {
  list: Watchlist;
  instruments: ReadonlyMap<number, Instrument>;
  now: number;
  onOpen: (item: WatchlistItem) => void;
  onRemove: (item: WatchlistItem) => void;
  onDwell: (item: WatchlistItem) => void;
}

export function WatchlistTable({
  list,
  instruments,
  now,
  onOpen,
  onRemove,
  onDwell,
}: WatchlistTableProps) {
  const [active, setActive] = useState<number | null>(null);
  const gridRef = useRef<HTMLDivElement>(null);
  const refocus = useRef<number | null>(null);
  const ids = list.items.map((i) => i.instrument_id);
  const dwell = useDwell((id) => {
    const found = list.items.find((i) => i.instrument_id === id);
    if (found) onDwell(found);
  }, PREFETCH_DWELL_MS);

  const rowOf = (id: number) =>
    gridRef.current?.querySelector<HTMLElement>(
      `[data-instrument-id="${String(id)}"]`,
    );

  // After a removal, focus goes to the neighbour that took its place.
  useLayoutEffect(() => {
    const id = refocus.current;
    if (id === null) return;
    refocus.current = null;
    rowOf(id)?.focus();
  });

  const tabStop = ids.includes(active ?? -1) ? active : (ids[0] ?? null);

  const onKeyDown = (e: KeyboardEvent<HTMLElement>, item: WatchlistItem) => {
    if (e.target !== e.currentTarget) return; // keys typed in a row's button stay there
    const at = ids.indexOf(item.instrument_id);
    const go = (to: number | undefined) => {
      if (to === undefined) return;
      e.preventDefault();
      rowOf(to)?.focus();
    };
    switch (e.key) {
      case "ArrowDown":
        go(ids[at + 1]);
        break;
      case "ArrowUp":
        go(ids[at - 1]);
        break;
      case "Home":
        go(ids[0]);
        break;
      case "End":
        go(ids[ids.length - 1]);
        break;
      case "Enter":
        e.preventDefault();
        onOpen(item);
        break;
      case "Delete":
      case "Backspace":
        e.preventDefault();
        refocus.current = ids[at + 1] ?? ids[at - 1] ?? null;
        onRemove(item);
        break;
    }
  };

  return (
    <>
      <div
        ref={gridRef}
        className="q-wl-grid"
        role="grid"
        aria-label={list.name}
        aria-rowcount={list.items.length + 1}
      >
        <div className="q-wl-row q-wl-head q-table-heading" role="row">
          <span role="columnheader">Symbol</span>
          <span role="columnheader" className="q-wl-num">
            Last close
          </span>
          <span role="columnheader" className="q-wl-num">
            Change
          </span>
          <span role="columnheader" className="q-wl-fresh-cell">
            Freshness
          </span>
          <span role="columnheader" aria-label="Actions" />
        </div>
        {list.items.map((item, n) => {
          const instrument = instruments.get(item.instrument_id);
          const fresh = freshness(item, now);
          const dir = changeDirection(item.change_pct);
          const close = item.last_close;
          const closeText =
            close === null
              ? "—"
              : formatPrice(close, pricePrecision(instrument, close));
          const nameText =
            item.name ?? (instrument ? instrumentName(instrument) : null);
          // A row reads as one sentence, starting with the symbol.
          const label = [
            item.symbol,
            nameText,
            `last close ${closeText}`,
            item.change_pct === null
              ? "no change yet"
              : `change ${formatChange(item.change_pct)}`,
            `${fresh.text}${fresh.stale ? ", stale" : ""}`,
          ]
            .filter(Boolean)
            .join(", ");
          return (
            <div
              key={item.instrument_id}
              className="q-wl-row q-wl-body"
              role="row"
              aria-label={label}
              aria-rowindex={n + 2}
              data-instrument-id={item.instrument_id}
              tabIndex={item.instrument_id === tabStop ? 0 : -1}
              onKeyDown={(e) => {
                onKeyDown(e, item);
              }}
              onFocus={() => {
                setActive(item.instrument_id);
                dwell.start(item.instrument_id);
              }}
              onBlur={() => {
                dwell.cancel(item.instrument_id);
              }}
              onMouseEnter={() => {
                dwell.start(item.instrument_id);
              }}
              onMouseLeave={() => {
                dwell.cancel(item.instrument_id);
              }}
              onDoubleClick={() => {
                onOpen(item);
              }}
            >
              <div role="gridcell" className="q-wl-identity">
                <button
                  type="button"
                  className="q-wl-symbol"
                  tabIndex={-1}
                  aria-label={`Open ${item.symbol}`}
                  onClick={() => {
                    onOpen(item);
                  }}
                  onDoubleClick={(event) => {
                    event.stopPropagation();
                  }}
                >
                  <span>{item.symbol}</span>
                  <ArrowUpRight size={14} aria-hidden="true" />
                </button>
                {nameText && (
                  <span className="q-wl-name-cell" title={nameText}>
                    {nameText}
                  </span>
                )}
              </div>
              <span role="gridcell" className="q-wl-num q-wl-close">
                {closeText}
              </span>
              <span role="gridcell" className="q-wl-num">
                {item.change_pct === null ? (
                  "—"
                ) : (
                  <span className="q-wl-change" data-dir={dir ?? undefined}>
                    {formatChange(item.change_pct)}
                  </span>
                )}
              </span>
              <span role="gridcell" className="q-wl-fresh-cell">
                <span
                  className="q-wl-fresh"
                  data-stale={fresh.stale ? "true" : "false"}
                  title={
                    fresh.stale && item.last_synced_at !== null
                      ? `Older than twice the ${item.timeframe ?? "1D"} timeframe`
                      : undefined
                  }
                >
                  <span className="q-wl-dot" aria-hidden="true" />
                  {fresh.text}
                  {fresh.stale && item.last_synced_at !== null && (
                    <span className="q-wl-stale">· stale</span>
                  )}
                </span>
              </span>
              <span role="gridcell" className="q-wl-row-actions">
                <Button
                  variant="quiet"
                  className="q-icon-button q-press"
                  tabIndex={-1}
                  aria-label={`Remove ${item.symbol} from ${list.name}`}
                  title={`Remove ${item.symbol} from ${list.name}`}
                  onDoubleClick={(event) => {
                    event.stopPropagation();
                  }}
                  onClick={() => {
                    refocus.current =
                      ids[ids.indexOf(item.instrument_id) + 1] ??
                      ids[ids.indexOf(item.instrument_id) - 1] ??
                      null;
                    onRemove(item);
                  }}
                >
                  <Close />
                </Button>
              </span>
            </div>
          );
        })}
      </div>
      <p className="q-wl-hint">
        Enter opens the asset. Delete takes the symbol out of this list.
      </p>
    </>
  );
}
