/**
 * A long engine list as a virtual, keyboard-operable grid (Coverage and Issues).
 *
 * Rows are read a page at a time: the first page gives the total, and only the pages under
 * the rows in view are read, so the table can be thousands of rows long while the DOM holds
 * a few dozen. Rows are a roving-focus grid, as in Watchlists: Up and Down move (Page Up,
 * Page Down, Home and End too), Enter or a click opens the row.
 */

import { type QueryKey, useQueries, useQuery } from "@tanstack/react-query";
import { useVirtualizer } from "@tanstack/react-virtual";
import {
  type KeyboardEvent,
  type ReactNode,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import { ErrorState } from "../../shared/states";

/** Rows per engine read. */
export const GRID_PAGE = 500;
const ROW_HEIGHT = 32;
const PAGE_ROWS = 10;

export interface GridPage<T> {
  items: T[];
  total: number;
}

export interface GridColumn {
  label: string;
  /** Right-aligned figures. */
  numeric?: boolean;
}

export interface PageQuery<T> {
  queryKey: QueryKey;
  queryFn: (ctx: { signal: AbortSignal }) => Promise<GridPage<T>>;
}

export interface VirtualGridProps<T> {
  label: string;
  /** Sets the column template (see data.css). */
  className: string;
  columns: readonly GridColumn[];
  /** The read for the page starting at `offset` (`GRID_PAGE` rows). */
  page: (offset: number) => PageQuery<T>;
  enabled: boolean;
  /** The whole row, read as one sentence. */
  rowLabel: (row: T) => string;
  cells: (row: T) => ReactNode[];
  onOpen: (row: T) => void;
  /** Shown when the engine has no rows. */
  empty: ReactNode;
  loadingText: string;
  hint: string;
}

export function VirtualGrid<T>({
  label,
  className,
  columns,
  page,
  enabled,
  rowLabel,
  cells,
  onOpen,
  empty,
  loadingText,
  hint,
}: VirtualGridProps<T>) {
  const head = useQuery({ ...page(0), enabled });
  const total = head.data?.total ?? 0;
  const scrollRef = useRef<HTMLDivElement>(null);
  const [active, setActive] = useState(0);
  const pendingFocus = useRef<number | null>(null);

  // TanStack Virtual returns fresh functions each render, so the compiler leaves this
  // component unmemoised, which is what the virtualiser needs.
  // eslint-disable-next-line react-hooks/incompatible-library
  const virtual = useVirtualizer({
    count: total,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 10,
    initialRect: { width: 800, height: 600 },
  });
  const shown = virtual.getVirtualItems();
  const pageIndexes = [
    ...new Set(shown.map((v) => Math.floor(v.index / GRID_PAGE))),
  ];
  const pages = useQueries({
    queries: pageIndexes.map((p) => ({
      ...page(p * GRID_PAGE),
      enabled,
    })),
  });
  const rowAt = (i: number): T | undefined => {
    const at = pageIndexes.indexOf(Math.floor(i / GRID_PAGE));
    return pages[at]?.data?.items[i % GRID_PAGE];
  };
  const pageError = pages.find((p) => p.error !== null)?.error ?? null;

  // A row moved to by keyboard may be drawn only after the scroll: focus it once it is.
  useLayoutEffect(() => {
    const to = pendingFocus.current;
    if (to === null) return;
    const el = scrollRef.current?.querySelector<HTMLElement>(
      `[data-index="${String(to)}"]`,
    );
    if (el) {
      pendingFocus.current = null;
      el.focus();
    }
  });

  if (head.data === undefined) {
    return head.error !== null ? (
      <ErrorState
        error={head.error}
        retry={() => {
          void head.refetch();
        }}
      />
    ) : (
      <p className="q-data-pad q-data-quiet" aria-busy="true">
        {loadingText}
      </p>
    );
  }
  if (total === 0) return <>{empty}</>;

  const tabStop = Math.min(active, total - 1);
  const move = (to: number) => {
    const next = Math.max(0, Math.min(total - 1, to));
    setActive(next);
    pendingFocus.current = next;
    virtual.scrollToIndex(next, { align: "auto" });
  };
  const onKeyDown = (e: KeyboardEvent<HTMLElement>, i: number) => {
    const keys: Record<string, (() => void) | undefined> = {
      ArrowDown: () => {
        move(i + 1);
      },
      ArrowUp: () => {
        move(i - 1);
      },
      PageDown: () => {
        move(i + PAGE_ROWS);
      },
      PageUp: () => {
        move(i - PAGE_ROWS);
      },
      Home: () => {
        move(0);
      },
      End: () => {
        move(total - 1);
      },
      Enter: () => {
        const row = rowAt(i);
        if (row !== undefined) onOpen(row);
      },
    };
    const run = keys[e.key];
    if (!run) return;
    e.preventDefault();
    run();
  };

  return (
    <>
      {pageError !== null && <ErrorState error={pageError} />}
      <div
        className={`q-grid ${className}`}
        role="grid"
        aria-label={label}
        aria-rowcount={total + 1}
      >
        <div role="rowgroup" className="q-grid-headgroup">
          <div
            className="q-grid-row q-grid-head q-table-heading"
            role="row"
            aria-rowindex={1}
          >
            {columns.map((c) => (
              <span
                key={c.label}
                role="columnheader"
                className={c.numeric ? "q-grid-num" : undefined}
              >
                {c.label}
              </span>
            ))}
          </div>
        </div>
        <div ref={scrollRef} className="q-grid-scroll" role="rowgroup">
          <div
            className="q-grid-body"
            style={{ height: virtual.getTotalSize() }}
          >
            {shown.map((v) => {
              const row = rowAt(v.index);
              const common = {
                role: "row",
                "aria-rowindex": v.index + 2,
                "data-index": v.index,
                tabIndex: v.index === tabStop ? 0 : -1,
                style: {
                  transform: `translateY(${String(v.start)}px)`,
                  height: ROW_HEIGHT,
                },
                onFocus: () => {
                  setActive(v.index);
                },
                onKeyDown: (e: KeyboardEvent<HTMLElement>) => {
                  onKeyDown(e, v.index);
                },
              } as const;
              if (row === undefined) {
                return (
                  <div
                    key={v.key}
                    className="q-grid-row q-grid-pending"
                    aria-busy="true"
                    {...common}
                  >
                    <span role="gridcell" className="q-data-quiet">
                      Loading
                    </span>
                  </div>
                );
              }
              return (
                <div
                  key={v.key}
                  className="q-grid-row q-grid-body-row"
                  aria-label={rowLabel(row)}
                  onClick={() => {
                    onOpen(row);
                  }}
                  {...common}
                >
                  {cells(row).map((cell, n) => (
                    <span
                      // Cells keep their column's place; their order never changes.
                      key={n}
                      role="gridcell"
                      className={
                        columns[n]?.numeric ? "q-grid-num" : "q-grid-cell"
                      }
                    >
                      {cell}
                    </span>
                  ))}
                </div>
              );
            })}
          </div>
        </div>
      </div>
      <p className="q-grid-hint">{hint}</p>
    </>
  );
}
