/**
 * The lists down the left: select, create, rename in place, delete (after a confirmation)
 * and reorder, by dragging or with Alt+Up / Alt+Down on a focused list (focus stays on the
 * list that moved). Up and Down alone move focus between lists.
 */

import { List } from "lucide-react";
import { type KeyboardEvent, useLayoutEffect, useRef, useState } from "react";

import { Button } from "../../design/primitives";
import { EngineApiError, EngineUnavailable } from "../../engine/errors";
import { ErrorState, type StateError } from "../../shared/states";
import { Pencil, Plus, Trash } from "./icons";
import { type Watchlist, moveId, moveTo } from "./data";

export interface ListColumnProps {
  lists: readonly Watchlist[];
  selectedId: number | null;
  onSelect: (id: number) => void;
  /** Resolves with the new list's id, rejects with the engine's error. */
  onCreate: (name: string) => Promise<number>;
  onRename: (id: number, name: string) => Promise<void>;
  onDelete: (list: Watchlist) => void;
  onReorder: (ids: number[]) => void;
  /** Open the new-list field (the empty state's "Create a list" does the same). */
  creating: boolean;
  onCreatingChange: (creating: boolean) => void;
}

export function ListColumn({
  lists,
  selectedId,
  onSelect,
  onCreate,
  onRename,
  onDelete,
  onReorder,
  creating,
  onCreatingChange,
}: ListColumnProps) {
  const [renaming, setRenaming] = useState<number | null>(null);
  const [dragId, setDragId] = useState<number | null>(null);
  const [overId, setOverId] = useState<number | null>(null);
  const refocus = useRef<number | null>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const ids = lists.map((l) => l.id);

  // Moving a node can drop its focus: put it back on the list that moved.
  useLayoutEffect(() => {
    const id = refocus.current;
    if (id === null) return;
    refocus.current = null;
    listRef.current
      ?.querySelector<HTMLElement>(`[data-list-id="${String(id)}"] .q-wl-pick`)
      ?.focus();
  });

  const focusNeighbour = (id: number, delta: number) => {
    const next = ids[ids.indexOf(id) + delta];
    if (next === undefined) return;
    listRef.current
      ?.querySelector<HTMLElement>(
        `[data-list-id="${String(next)}"] .q-wl-pick`,
      )
      ?.focus();
  };

  const onKeyDown = (e: KeyboardEvent<HTMLButtonElement>, list: Watchlist) => {
    if (e.key === "ArrowUp" || e.key === "ArrowDown") {
      e.preventDefault();
      const delta = e.key === "ArrowUp" ? -1 : 1;
      if (e.altKey) {
        const next = moveId(ids, list.id, delta);
        if (next.join() === ids.join()) return;
        refocus.current = list.id;
        onReorder(next);
      } else {
        focusNeighbour(list.id, delta);
      }
    } else if (e.key === "F2") {
      e.preventDefault();
      setRenaming(list.id);
    } else if (e.key === "Delete") {
      e.preventDefault();
      onDelete(list);
    }
  };

  const drop = (targetId: number) => {
    if (dragId !== null && dragId !== targetId) {
      refocus.current = dragId;
      onReorder(moveTo(ids, dragId, ids.indexOf(targetId)));
    }
    setDragId(null);
    setOverId(null);
  };

  const tabStop = lists.some((l) => l.id === selectedId)
    ? selectedId
    : (lists[0]?.id ?? null);

  return (
    <nav className="q-wl-side" aria-label="Watchlist lists">
      <div className="q-wl-side-head">
        <h2 className="q-wl-side-title" tabIndex={-1}>
          Lists
        </h2>
        <Button
          size="compact"
          onClick={() => {
            onCreatingChange(true);
          }}
        >
          <Plus />
          New list
        </Button>
      </div>
      <ul ref={listRef} className="q-wl-lists" aria-label="Watchlists">
        {lists.map((list) => (
          <li
            key={list.id}
            className="q-wl-list q-current-row"
            data-list-id={list.id}
            data-selected={list.id === selectedId ? "true" : undefined}
            data-over={
              overId === list.id && dragId !== null && dragId !== list.id
                ? "true"
                : undefined
            }
            data-dragging={dragId === list.id ? "true" : undefined}
            draggable={renaming !== list.id}
            onDragStart={(e) => {
              e.dataTransfer.effectAllowed = "move";
              e.dataTransfer.setData("text/plain", String(list.id));
              setDragId(list.id);
            }}
            onDragOver={(e) => {
              if (dragId === null) return;
              e.preventDefault();
              e.dataTransfer.dropEffect = "move";
              if (overId !== list.id) setOverId(list.id);
            }}
            onDrop={(e) => {
              e.preventDefault();
              drop(list.id);
            }}
            onDragEnd={() => {
              setDragId(null);
              setOverId(null);
            }}
          >
            {renaming === list.id ? (
              <NameField
                label="List name"
                initial={list.name}
                onCancel={() => {
                  setRenaming(null);
                  refocus.current = list.id;
                }}
                onCommit={async (name) => {
                  if (name !== list.name) await onRename(list.id, name);
                  setRenaming(null);
                  refocus.current = list.id;
                }}
              />
            ) : (
              <>
                <button
                  type="button"
                  className="q-wl-pick q-press"
                  aria-current={list.id === selectedId ? "true" : undefined}
                  tabIndex={list.id === tabStop ? 0 : -1}
                  onClick={() => {
                    onSelect(list.id);
                  }}
                  onDoubleClick={() => {
                    setRenaming(list.id);
                  }}
                  onKeyDown={(e) => {
                    onKeyDown(e, list);
                  }}
                >
                  <List size={16} strokeWidth={1.75} aria-hidden="true" />
                  <span title={list.name}>{list.name}</span>
                </button>
                <span
                  className="q-wl-count"
                  title={`${String(list.items.length)} symbols`}
                >
                  {list.items.length}
                </span>
                <span className="q-wl-actions">
                  <Button
                    variant="quiet"
                    className="q-icon-button"
                    aria-label={`Rename list ${list.name}`}
                    title={`Rename list ${list.name}`}
                    onClick={() => {
                      setRenaming(list.id);
                    }}
                  >
                    <Pencil />
                  </Button>
                  <Button
                    variant="quiet"
                    className="q-icon-button"
                    aria-label={`Delete list ${list.name}`}
                    title={`Delete list ${list.name}`}
                    onClick={() => {
                      onDelete(list);
                    }}
                  >
                    <Trash />
                  </Button>
                </span>
              </>
            )}
          </li>
        ))}
        {creating && (
          <li className="q-wl-list q-current-row">
            <NameField
              label="New list name"
              initial=""
              autoFocus
              onCancel={() => {
                onCreatingChange(false);
              }}
              onCommit={async (name) => {
                if (name === "") {
                  onCreatingChange(false);
                  return;
                }
                const id = await onCreate(name);
                onCreatingChange(false);
                onSelect(id);
                refocus.current = id;
              }}
            />
          </li>
        )}
      </ul>
    </nav>
  );
}

/** A one-line name field: Enter keeps it, Escape drops it, leaving it keeps a changed name. */
function NameField({
  label,
  initial,
  autoFocus = false,
  onCommit,
  onCancel,
}: {
  label: string;
  initial: string;
  autoFocus?: boolean;
  onCommit: (name: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [value, setValue] = useState(initial);
  const [error, setError] = useState<StateError | null>(null);
  const busy = useRef(false);
  const ref = useRef<HTMLInputElement>(null);

  useLayoutEffect(() => {
    ref.current?.focus();
    if (!autoFocus) ref.current?.select();
  }, [autoFocus]);

  const commit = async () => {
    if (busy.current) return;
    busy.current = true;
    setError(null);
    try {
      await onCommit(value.trim());
    } catch (err) {
      busy.current = false;
      setError(toStateError(err));
      ref.current?.focus();
    }
  };

  return (
    <div className="q-wl-name">
      <input
        ref={ref}
        className="q-wl-input q-input"
        aria-label={label}
        value={value}
        maxLength={80}
        spellCheck={false}
        placeholder={label}
        aria-invalid={error !== null}
        onChange={(e) => {
          setValue(e.target.value);
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            void commit();
          } else if (e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            busy.current = true; // the blur that follows must not commit
            onCancel();
          }
        }}
        onBlur={() => {
          if (error === null) void commit();
        }}
      />
      {error !== null && <ErrorState error={error} />}
    </div>
  );
}

/** Engine errors as they are; anything else as a plain sentence (its text may quote data). */
function toStateError(err: unknown): StateError {
  if (err instanceof EngineApiError || err instanceof EngineUnavailable)
    return err;
  return { message: "The change did not complete.", hint: null };
}
