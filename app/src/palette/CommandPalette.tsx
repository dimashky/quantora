/**
 * The command palette: ⌘K opens it from anywhere, Esc closes it and focus goes back to
 * where it was. Built on cmdk inside the design system's Dialog, so focus is trapped while
 * it is open.
 *
 * Symbols come from the engine's saved symbol list (`/instruments/search`, after a 120 ms
 * pause in typing). A command that fails keeps the palette open and shows the engine's
 * message and hint; one the offline mode refused offers "Switch to Sync mode".
 */

import "./palette.css";

import { useQueryClient } from "@tanstack/react-query";
import { defaultRangeExtractor, useVirtualizer } from "@tanstack/react-virtual";
import { Command } from "cmdk";
import { type RefObject, useLayoutEffect, useRef, useState } from "react";

import { Dialog, DialogContent } from "../design/primitives";
import { api } from "../engine/client";
import { EngineApiError, EngineUnavailable } from "../engine/errors";
import { queryKeys } from "../engine/queries";
import { useSyncDataset } from "../screens/AssetWorkspace/data";
import { useDebounced, useSymbolSearch } from "../shared/symbols";
import { useChangeAppearance } from "../shared/changeAppearance";
import { type ModeChange, useModeChange } from "../shared/modeChange";
import { isOfflineBlocked } from "../shared/offline";
import { useSettings } from "../shared/settings";
import { ErrorState, OfflineBlocked, type StateError } from "../shared/states";
import { useDataTab } from "../state/dataTab";
import { useUi } from "../state/ui";
import {
  type Command as PaletteCommand,
  GROUPS,
  commands,
  type PaletteContext,
} from "./commands";
import { usePalette } from "./store";

const SEARCH_DEBOUNCE_MS = 120;
const FIRST_RUN_GROUPS: ReadonlySet<string> = new Set(["Mode", "Appearance"]);

function toStateError(err: unknown): StateError {
  if (err instanceof ModeFailed) return err.state;
  if (err instanceof EngineApiError || err instanceof EngineUnavailable) {
    return err;
  }
  return { message: "The action did not complete.", hint: null };
}

function focusReturn() {
  const target = usePalette.getState().returnTo;
  if (target?.isConnected) target.focus();
}

/** A failed mode switch, carrying the error to show. */
class ModeFailed extends Error {
  constructor(readonly state: StateError) {
    super("mode switch failed");
  }
}

export function CommandPalette() {
  const open = usePalette((s) => s.open);
  const show = usePalette((s) => s.show);
  const hide = usePalette((s) => s.hide);
  const modeChange = useModeChange(focusReturn);
  return (
    <>
      <Dialog
        open={open}
        onOpenChange={(next) => {
          if (next) show();
          else hide();
        }}
      >
        <DialogContent
          title="Command palette"
          className="q-palette"
          onCloseAutoFocus={(e) => {
            e.preventDefault();
            focusReturn();
          }}
        >
          {/* Mounted only while open, so each opening starts with an empty search. */}
          {open && <Body choose={modeChange.choose} />}
        </DialogContent>
      </Dialog>
      {modeChange.dialog}
    </>
  );
}

function Body({ choose }: { choose: ModeChange["choose"] }) {
  const hide = usePalette((s) => s.hide);
  const qc = useQueryClient();
  const settings = useSettings().data;
  const sync = useSyncDataset();
  const appearance = useChangeAppearance();
  const screen = useUi((s) => s.screen);
  const asset = useUi((s) => s.assetShown);
  const [text, setText] = useState("");
  const [failure, setFailure] = useState<StateError | null>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const q = useDebounced(text.trim(), SEARCH_DEBOUNCE_MS);
  const search = useSymbolSearch(q);
  const symbols = text.trim() === "" ? [] : (search.data ?? []);

  const ctx: PaletteContext = {
    screen,
    asset,
    symbols,
    networkMode: settings?.network_mode,
    theme: settings?.theme === "daylight" ? "daylight" : "dark",
    updown: settings?.updown === "colorblind" ? "colorblind" : "standard",
    goTo: (next) => {
      useUi.getState().setScreen(next);
    },
    openSymbol: async (hit) => {
      let id = hit.instrument_id ?? null;
      if (id === null) {
        const added = await api("post", "/instruments", {
          body: {
            provider: hit.provider,
            provider_symbol: hit.provider_symbol,
          },
        });
        id = added.id;
        await qc.invalidateQueries({ queryKey: queryKeys.instruments.all() });
      }
      const ui = useUi.getState();
      ui.setAssetInstrument(id);
      ui.setScreen("asset");
    },
    setTimeframe: (tf) => {
      useUi.getState().setAssetTf(tf);
    },
    sync: async (a) => {
      await sync.mutateAsync({ instrumentId: a.instrumentId, tf: a.tf });
    },
    openData: (tab, instrumentId) => {
      useUi.getState().setScreen("data");
      useDataTab
        .getState()
        .open(tab, instrumentId === undefined ? undefined : { instrumentId });
    },
    setMode: async (mode) => {
      const error = await choose(mode);
      if (error !== null) throw new ModeFailed(toStateError(error));
    },
    setTheme: (theme) => {
      appearance.change({ theme });
    },
    setUpdown: (updown) => {
      appearance.change({ updown });
    },
  };

  // Before onboarding ends (or before the settings say it has) only the look and the
  // network mode can change: the screens and data the other commands reach are not shown.
  const firstRun = settings?.onboarded !== true;
  const all = commands(firstRun ? { ...ctx, symbols: [] } : ctx).filter(
    (c) => !firstRun || FIRST_RUN_GROUPS.has(c.group),
  );
  const execute = async (cmd: PaletteCommand) => {
    setFailure(null);
    try {
      await cmd.run();
      hide();
    } catch (err) {
      setFailure(toStateError(err));
    }
  };

  return (
    <Command label="Command palette" loop className="q-palette-root">
      <Command.Input
        className="q-palette-input"
        placeholder="Search symbols, screens and actions"
        value={text}
        onValueChange={setText}
        spellCheck={false}
        autoComplete="off"
      />
      {failure !== null &&
        (isOfflineBlocked(failure) ? (
          <OfflineBlocked
            error={failure}
            onSwitched={() => {
              setFailure(null);
            }}
          />
        ) : (
          <ErrorState error={failure} />
        ))}
      <Command.List ref={listRef} className="q-palette-list">
        <Command.Empty className="q-palette-empty">
          {search.isFetching || text.trim() !== q
            ? "Searching…"
            : "Nothing matches. Try a symbol, a screen or an action."}
        </Command.Empty>
        {GROUPS.map((group) => {
          const items = all.filter((c) => c.group === group);
          if (items.length === 0) return null;
          return (
            <Command.Group
              key={group}
              heading={group}
              {...(group === "Symbols" ? { forceMount: true } : {})}
              className="q-palette-group"
            >
              {group === "Symbols" ? (
                <SymbolItems
                  items={items}
                  scrollRef={listRef}
                  onSelect={(c) => {
                    void execute(c);
                  }}
                />
              ) : (
                items.map((c) => (
                  <Command.Item
                    key={c.id}
                    value={c.id}
                    keywords={[c.label, ...(c.keywords ?? [])]}
                    className="q-palette-item"
                    onSelect={() => {
                      void execute(c);
                    }}
                  >
                    <span>{c.label}</span>
                    {c.hint !== undefined && (
                      <span className="q-palette-hint">{c.hint}</span>
                    )}
                  </Command.Item>
                ))
              )}
            </Command.Group>
          );
        })}
      </Command.List>
      <div className="q-palette-shortcuts" aria-hidden="true">
        <span>
          <kbd>↑</kbd> <kbd>↓</kbd> Navigate
        </span>
        <span>
          <kbd>↵</kbd> Open
        </span>
        <span>
          <kbd>Esc</kbd> Close
        </span>
      </div>
    </Command>
  );
}

/** A palette row's height (`.q-palette-item`). */
const ROW_HEIGHT = 32;

/**
 * The Symbols group, virtualised (TanStack Virtual) inside the palette's scrolling list:
 * a search can return a hundred hits. The engine has already matched them, so they are
 * always mounted for cmdk's filter (`forceMount`). cmdk moves its selection through the
 * rows in the document; the selected row is scrolled into view and the overscan keeps
 * the rows either side of it rendered. The first and last rows stay mounted too, so Home
 * and End reach the real ends of the list.
 */
function SymbolItems({
  items,
  scrollRef,
  onSelect,
}: {
  items: readonly PaletteCommand[];
  scrollRef: RefObject<HTMLDivElement | null>;
  onSelect: (c: PaletteCommand) => void;
}) {
  const wrapRef = useRef<HTMLDivElement>(null);
  // Where the group's rows start inside the scrolling list (the groups above move it).
  const [margin, setMargin] = useState(0);
  useLayoutEffect(() => {
    const wrap = wrapRef.current;
    const list = scrollRef.current;
    if (!wrap || !list) return;
    const top =
      wrap.getBoundingClientRect().top -
      list.getBoundingClientRect().top +
      list.scrollTop;
    if (top !== margin) setMargin(top);
  }, [items, scrollRef, margin]);
  // TanStack Virtual returns fresh functions each render, so the compiler leaves this
  // component unmemoised, which is what the virtualiser needs.
  // eslint-disable-next-line react-hooks/incompatible-library
  const virtual = useVirtualizer({
    count: items.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 8,
    rangeExtractor: (range) => {
      const rows = defaultRangeExtractor(range);
      const last = range.count - 1;
      if (range.count > 0 && rows[0] !== 0) rows.unshift(0);
      if (last > 0 && rows[rows.length - 1] !== last) rows.push(last);
      return rows;
    },
    scrollMargin: margin,
    initialRect: { width: 560, height: 380 },
  });
  return (
    <div
      ref={wrapRef}
      className="q-palette-rows"
      style={{ height: virtual.getTotalSize() }}
    >
      {virtual.getVirtualItems().map((row) => {
        const c = items[row.index];
        if (!c) return null;
        return (
          <Command.Item
            key={c.id}
            value={c.id}
            keywords={[c.label, ...(c.keywords ?? [])]}
            forceMount
            className="q-palette-item q-palette-row"
            aria-setsize={items.length}
            aria-posinset={row.index + 1}
            style={{ transform: `translateY(${String(row.start - margin)}px)` }}
            onSelect={() => {
              onSelect(c);
            }}
          >
            <span>{c.label}</span>
          </Command.Item>
        );
      })}
    </div>
  );
}
