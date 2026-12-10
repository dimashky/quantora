/**
 * Dashboard: one reading column (the first watchlist, the ETFs you follow) and a status
 * column (data that needs a sync, the latest tasks, memory pressure), each section a card. Rows open the asset;
 * hovering one warms its first chart page. Stale means older than twice the dataset's
 * timeframe (the Watchlists rule); imported datasets are never stale by sync time; the words say so and amber only marks the dot.
 */

import { LoadingStatus } from "../../shared/Activity";
import { RefreshCw } from "lucide-react";
import "./dashboard.css";

import { useQueryClient } from "@tanstack/react-query";
import { type CSSProperties, useMemo, useState } from "react";

import { Button } from "../../design/primitives";
import { useInstruments } from "../../shared/instruments";
import { isOfflineBlocked } from "../../shared/offline";
import { EmptyState, ErrorState, OfflineBlocked } from "../../shared/states";
import { PRESSURE_LABELS } from "../../shell/labels";
import { useShownPressure } from "../../shell/livePressure";
import { useUi } from "../../state/ui";
import { formatPrice, plural, pricePrecision } from "../AssetWorkspace/format";
import { useStartSync } from "../Data/data";
import { selectPressure, useSystemStatus } from "../SystemMonitor/data";
import {
  PREFETCH_DWELL_MS,
  type WatchlistItem,
  changeDirection,
  formatChange,
  freshness,
  prefetchBars,
  useDwell,
  useNow,
  useWatchlists,
} from "../Watchlists/data";
import {
  MARKET_ETFS,
  taskKindLabel,
  useAllCoverage,
  useRecentTasks,
} from "./data";

const PRESSURE_EFFECTS = {
  normal: "work runs within the profile's limits.",
  elevated: "background tasks run one at a time.",
  critical: "no new background work starts.",
} as const;

export function Dashboard() {
  const lists = useWatchlists();
  const setScreen = useUi((s) => s.setScreen);

  if (lists.isError && lists.data === undefined) {
    return (
      <section className="q-dash-whole" aria-label="Dashboard">
        <ErrorState
          error={lists.error}
          retry={() => {
            void lists.refetch();
          }}
        />
      </section>
    );
  }
  if (lists.data === undefined) {
    return (
      <section className="q-dash-whole" aria-label="Dashboard">
        <LoadingStatus className="q-dash-quiet" label="Loading" />
      </section>
    );
  }
  const all = lists.data;
  if (all.length === 0) {
    return (
      <section className="q-dash-whole" aria-label="Dashboard">
        <EmptyState
          title="No watchlists yet — Add a symbol"
          action={{
            label: "Add a symbol",
            onClick: () => {
              setScreen("watchlists");
            },
          }}
        >
          A watchlist keeps the symbols you follow together. This page then
          shows them, how fresh their data is and what the engine is doing.
        </EmptyState>
      </section>
    );
  }
  const first = all[0];
  const items = all.flatMap((l) => l.items);
  return (
    <div className="q-dash">
      <div className="q-dash-main">
        {first !== undefined && (
          <ListSummary name={first.name} items={first.items} />
        )}
        <Markets items={items} />
      </div>
      <aside className="q-dash-side" aria-label="Status">
        <Freshness />
        <RecentTasks />
        <PressureLine />
      </aside>
    </div>
  );
}

function Heading({ id, children }: { id: string; children: string }) {
  return (
    <h2 id={id} className="q-dash-heading">
      {children}
    </h2>
  );
}

function ChangeText({ pct }: { pct: number | null }) {
  return (
    <span
      className="q-dash-change"
      data-dir={changeDirection(pct) ?? undefined}
    >
      {pct === null ? "—" : formatChange(pct)}
    </span>
  );
}

/** The rows' symbol column: as wide as the list's longest symbol plus one character of air. */
function symbolColumn(symbols: string[]): CSSProperties {
  const longest = Math.max(5, ...symbols.map((s) => s.length));
  return { "--q-dash-symbol-w": `${String(longest + 1)}ch` } as CSSProperties;
}

/** Rows that open an asset on click, and warm its bars after a short hover. */
function useRowHandlers() {
  const qc = useQueryClient();
  const setScreen = useUi((s) => s.setScreen);
  const setAssetInstrument = useUi((s) => s.setAssetInstrument);
  const dwell = useDwell((id) => {
    void prefetchBars(qc, id);
  }, PREFETCH_DWELL_MS);
  return (id: number) => ({
    onClick: () => {
      setAssetInstrument(id);
      setScreen("asset");
    },
    onPointerEnter: () => {
      dwell.start(id);
    },
    onPointerLeave: () => {
      dwell.cancel(id);
    },
    onFocus: () => {
      dwell.start(id);
    },
    onBlur: () => {
      dwell.cancel(id);
    },
  });
}

function ListSummary({
  name,
  items,
}: {
  name: string;
  items: WatchlistItem[];
}) {
  const instruments = useInstruments();
  const byId = useMemo(
    () => new Map((instruments.data ?? []).map((i) => [i.id, i])),
    [instruments.data],
  );
  const rowProps = useRowHandlers();
  return (
    <section className="q-dash-section" aria-label={name}>
      <Heading id="dash-list">{name}</Heading>
      {items.length === 0 ? (
        <p className="q-dash-quiet">
          This list is empty. Add a symbol in Watchlists.
        </p>
      ) : (
        <ul
          className="q-dash-rows"
          style={symbolColumn(items.map((i) => i.symbol))}
        >
          {items.map((item) => {
            const close = item.last_close;
            const text =
              close === null
                ? "—"
                : formatPrice(
                    close,
                    pricePrecision(byId.get(item.instrument_id), close),
                  );
            return (
              <li key={item.instrument_id}>
                <button
                  type="button"
                  className="q-dash-row q-press"
                  {...rowProps(item.instrument_id)}
                >
                  <span className="q-dash-symbol">{item.symbol}</span>
                  <span className="q-dash-name">{item.name}</span>
                  <span className="q-dash-num">{text}</span>
                  <ChangeText pct={item.change_pct} />
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

function Markets({ items }: { items: WatchlistItem[] }) {
  const instruments = useInstruments();
  const rowProps = useRowHandlers();
  const followed = useMemo(() => {
    const stats = new Map(items.map((i) => [i.instrument_id, i]));
    const found = (instruments.data ?? []).filter(
      (i) => i.asset_class === "etf" && MARKET_ETFS.includes(i.symbol),
    );
    return MARKET_ETFS.flatMap((symbol) => {
      const hit = found.find((i) => i.symbol === symbol);
      return hit ? [{ instrument: hit, stats: stats.get(hit.id) }] : [];
    });
  }, [instruments.data, items]);
  return (
    <section className="q-dash-section" aria-label="Markets you follow">
      <Heading id="dash-markets">Markets you follow</Heading>
      <p className="q-dash-sub">ETFs you follow (SPY, QQQ, sector SPDRs)</p>
      {instruments.isError && instruments.data === undefined ? (
        <ErrorState
          error={instruments.error}
          retry={() => {
            void instruments.refetch();
          }}
        />
      ) : instruments.data === undefined ? (
        <p className="q-dash-quiet">Loading</p>
      ) : followed.length === 0 ? (
        <p className="q-dash-quiet">
          Add SPY or a sector ETF to see markets here
        </p>
      ) : (
        <ul
          className="q-dash-rows"
          style={symbolColumn(followed.map((f) => f.instrument.symbol))}
        >
          {followed.map(({ instrument, stats }) => {
            const close = stats?.last_close ?? null;
            return (
              <li key={instrument.id}>
                <button
                  type="button"
                  className="q-dash-row q-press"
                  {...rowProps(instrument.id)}
                >
                  <span className="q-dash-symbol">{instrument.symbol}</span>
                  <span className="q-dash-name">{instrument.name}</span>
                  <span className="q-dash-num">
                    {close === null
                      ? "—"
                      : formatPrice(close, pricePrecision(instrument, close))}
                  </span>
                  <ChangeText pct={stats?.change_pct ?? null} />
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

function Freshness() {
  const coverage = useAllCoverage();
  const instruments = useInstruments();
  const sync = useStartSync();
  const now = useNow();
  const [last, setLast] = useState<{ id: number; tf: string } | null>(null);
  const symbols = useMemo(
    () => new Map((instruments.data ?? []).map((i) => [i.id, i.symbol])),
    [instruments.data],
  );
  const stale = (coverage.data?.items ?? [])
    // Imported data (and bars derived from it) has no provider to sync from.
    .filter(
      (c) =>
        c.is_primary &&
        !c.source.startsWith("import:") &&
        !c.source.startsWith("derived:import:"),
    )
    .flatMap((c) => {
      const f = freshness(
        { last_synced_at: c.last_synced_at, timeframe: c.timeframe },
        now,
      );
      return f.stale ? [{ c, f }] : [];
    });
  const run = (id: number, tf: string) => {
    setLast({ id, tf });
    sync.mutate({ instrument_ids: [id], timeframes: [tf] });
  };
  const error = sync.error;
  return (
    <section className="q-dash-section" aria-label="Data freshness">
      <Heading id="dash-fresh">Data freshness</Heading>
      {coverage.isError && coverage.data === undefined ? (
        <ErrorState
          error={coverage.error}
          retry={() => {
            void coverage.refetch();
          }}
        />
      ) : coverage.data === undefined ? (
        <p className="q-dash-quiet">Loading</p>
      ) : stale.length === 0 ? (
        <p className="q-dash-quiet">All datasets are up to date.</p>
      ) : (
        <ul className="q-dash-rows">
          {stale.map(({ c, f }) => (
            <li
              key={`${String(c.instrument_id)}-${c.timeframe}`}
              className="q-dash-stale"
            >
              <span className="q-dash-symbol">
                {symbols.get(c.instrument_id) ?? `#${String(c.instrument_id)}`}
              </span>
              <span className="q-dash-tf">{c.timeframe}</span>
              <Button
                icon={RefreshCw}
                size="compact"
                disabled={sync.isPending}
                onClick={() => {
                  run(c.instrument_id, c.timeframe);
                }}
              >
                Sync now
              </Button>
              <span className="q-dash-fresh" data-stale="true">
                <span className="q-dash-dot" aria-hidden="true" />
                {f.text}
                {c.last_synced_at !== null && " · stale"}
              </span>
            </li>
          ))}
        </ul>
      )}
      {error !== null &&
        (isOfflineBlocked(error) ? (
          <OfflineBlocked
            error={error}
            onSwitched={() => {
              if (last) run(last.id, last.tf);
            }}
          />
        ) : (
          <ErrorState error={error} />
        ))}
    </section>
  );
}

function RecentTasks() {
  const tasks = useRecentTasks();
  const items = tasks.data?.items ?? [];
  return (
    <section className="q-dash-section" aria-label="Recent tasks">
      <Heading id="dash-tasks">Recent tasks</Heading>
      {tasks.isError && tasks.data === undefined ? (
        <ErrorState
          error={tasks.error}
          retry={() => {
            void tasks.refetch();
          }}
        />
      ) : tasks.data === undefined ? (
        <p className="q-dash-quiet">Loading</p>
      ) : items.length === 0 ? (
        <p className="q-dash-quiet">Sync or import data to see tasks here.</p>
      ) : (
        <ul className="q-dash-rows">
          {items.slice(0, 5).map((t) => (
            <li key={t.id} className="q-dash-task">
              <span className="q-dash-symbol">{taskKindLabel(t.type)}</span>
              <span className="q-dash-quiet">
                {t.state.replace(/_/g, " ")}
                {t.state === "running" &&
                  `, ${String(Math.round(t.progress * 100))}%`}
              </span>
            </li>
          ))}
        </ul>
      )}
      {tasks.data !== undefined && (
        <p className="q-dash-foot">{plural(tasks.data.total, "task")} in all</p>
      )}
    </section>
  );
}

function PressureLine() {
  const status = useSystemStatus(selectPressure);
  const { state } = useShownPressure(status.data?.state, status.dataUpdatedAt);
  return (
    <section className="q-dash-section" aria-label="Memory pressure">
      <Heading id="dash-pressure">Memory pressure</Heading>
      <p className="q-dash-quiet">
        {state === undefined
          ? "Not reported yet."
          : `${PRESSURE_LABELS[state].replace("Pressure:", "Memory pressure is")}; ${PRESSURE_EFFECTS[state]}`}
      </p>
    </section>
  );
}
