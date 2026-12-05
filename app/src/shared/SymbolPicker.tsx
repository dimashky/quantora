/**
 * The symbol search shared by Watchlists (Add a symbol) and Onboarding (First symbol): a
 * combobox over the saved symbol list (`/instruments/search`, local, so it works offline).
 * The request waits for a pause in typing; results are virtualised (TanStack Virtual);
 * the arrow keys move the active option, Enter or a click picks it.
 *
 * A picked hit may not be in the library yet: `ensureInstrument` (./symbols) adds it
 * first (`POST /instruments`) and returns its id.
 */

import "./symbolPicker.css";

import { useVirtualizer } from "@tanstack/react-virtual";
import {
  type KeyboardEvent,
  type ReactNode,
  useId,
  useRef,
  useState,
} from "react";

import { ErrorState, type StateError } from "./states";
import {
  type SymbolHit,
  assetClassLabel,
  useDebounced,
  useSymbolSearch,
} from "./symbols";

const ROW_HEIGHT = 40;
const DEBOUNCE_MS = 200;

export interface SymbolPickerProps {
  /** A hit was chosen (Enter or a click); not called for a taken hit. */
  onPick: (hit: SymbolHit) => void;
  /** Hits shown but not pickable (already in the list), with the word that says so. */
  taken?: (hit: SymbolHit) => boolean;
  takenText?: string;
  /** Shown while the field is empty. */
  prompt: string;
  /** Shown when a finished search found nothing. */
  empty: (q: string) => ReactNode;
  /** The caller's own failure (adding the hit), shown under the field. */
  error?: StateError | null;
  /** The text changed: the caller clears its notice or failure. */
  onType?: () => void;
  autoFocus?: boolean;
  listHeight: number;
  className?: string;
}

export function SymbolPicker({
  onPick,
  taken = () => false,
  takenText = "In this list",
  prompt,
  empty,
  error = null,
  onType,
  autoFocus = false,
  listHeight,
  className,
}: SymbolPickerProps) {
  const id = useId();
  const [text, setText] = useState("");
  const [active, setActive] = useState(0);
  const q = useDebounced(text.trim(), DEBOUNCE_MS);
  const search = useSymbolSearch(q);
  const scrollRef = useRef<HTMLDivElement>(null);

  // A stale answer for an earlier word is not shown as the answer for this one.
  const waiting = text.trim() !== q;
  const hits = text.trim() === "" ? [] : (search.data ?? []);
  const listId = `${id}-results`;
  const optionId = (i: number) => `${id}-hit-${String(i)}`;

  // TanStack Virtual returns fresh functions each render, so the compiler leaves this
  // component unmemoised, which is what the virtualiser needs.
  // eslint-disable-next-line react-hooks/incompatible-library
  const virtual = useVirtualizer({
    count: hits.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 6,
    initialRect: { width: 420, height: listHeight },
  });

  const pick = (hit: SymbolHit | undefined) => {
    if (hit && !taken(hit)) onPick(hit);
  };
  const move = (to: number) => {
    const next = Math.max(0, Math.min(hits.length - 1, to));
    setActive(next);
    virtual.scrollToIndex(next);
  };
  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      move(active + 1);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      move(active - 1);
    } else if (e.key === "Enter") {
      e.preventDefault();
      pick(hits[active]);
    }
  };

  const failure = error ?? (search.isError ? search.error : null);

  return (
    <div className={["q-sym", className].filter(Boolean).join(" ")}>
      <input
        className="q-sym-query"
        role="combobox"
        aria-label="Search symbols"
        aria-expanded={hits.length > 0}
        aria-controls={listId}
        aria-activedescendant={hits.length > 0 ? optionId(active) : undefined}
        aria-autocomplete="list"
        placeholder="Symbol or name"
        autoFocus={autoFocus}
        spellCheck={false}
        autoComplete="off"
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          setActive(0);
          onType?.();
        }}
        onKeyDown={onKeyDown}
      />
      {failure !== null && (
        <ErrorState
          error={failure}
          {...(error === null && search.isError
            ? {
                retry: () => {
                  void search.refetch();
                },
              }
            : {})}
        />
      )}
      {text.trim() === "" ? (
        <p className="q-sym-prompt">{prompt}</p>
      ) : hits.length === 0 && !waiting && !search.isFetching ? (
        empty(q)
      ) : (
        <div
          ref={scrollRef}
          className="q-sym-results"
          style={{ height: listHeight }}
        >
          <div
            id={listId}
            role="listbox"
            aria-label="Matching symbols"
            className="q-sym-hits"
            style={{ height: virtual.getTotalSize() }}
          >
            {virtual.getVirtualItems().map((row) => {
              const hit = hits[row.index];
              if (!hit) return null;
              const isTaken = taken(hit);
              const meta = isTaken
                ? takenText
                : assetClassLabel(hit.asset_class);
              return (
                <div
                  key={`${hit.provider}:${hit.provider_symbol}`}
                  id={optionId(row.index)}
                  role="option"
                  aria-label={[
                    hit.symbol,
                    hit.name,
                    isTaken
                      ? `already ${takenText.charAt(0).toLowerCase()}${takenText.slice(1)}`
                      : meta,
                  ]
                    .filter(Boolean)
                    .join(", ")}
                  className="q-sym-hit"
                  aria-selected={row.index === active}
                  aria-disabled={isTaken || undefined}
                  aria-posinset={row.index + 1}
                  aria-setsize={hits.length}
                  style={{
                    transform: `translateY(${String(row.start)}px)`,
                    height: ROW_HEIGHT,
                  }}
                  onMouseMove={() => {
                    if (active !== row.index) setActive(row.index);
                  }}
                  onClick={() => {
                    pick(hit);
                  }}
                >
                  <span className="q-sym-hit-symbol">{hit.symbol}</span>
                  <span className="q-sym-hit-name">{hit.name ?? ""}</span>
                  <span className="q-sym-hit-meta">{meta}</span>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
