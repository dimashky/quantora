import { LoadingStatus } from "../../shared/Activity";
import { ArrowUpRight, RefreshCw } from "lucide-react";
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
  type Watchlist,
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
  PULSE_MARKETS,
  type PulseMarket,
  watchlistPulse,
  taskKindLabel,
  useAllCoverage,
  useRecentTasks,
} from "./data";

import { TrendExplorer } from "./TrendExplorer";

const PRESSURE_EFFECTS = {
  normal: "Work runs within the profile's limits.",
  elevated: "Background tasks run one at a time.",
  critical: "No new background work starts.",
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
  const items = [
    ...new Map(
      all
        .flatMap((list) => list.items)
        .map((item) => [item.instrument_id, item]),
    ).values(),
  ];
  return (
    <div className="q-dash" aria-label="Dashboard">
      <div className="q-dash-main">
        <TrendExplorer items={items} />
        {items.length > 0 && <MarketPulse items={items} />}
        <ListSummary lists={all} />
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
    <h2 id={id} className="q-dash-heading q-workspace-heading">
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

function MarketPulse({ items }: { items: WatchlistItem[] }) {
  const [selection, setSelection] = useState<PulseMarket>(PULSE_MARKETS[0]);
  const rowProps = useRowHandlers();
  const pulses = useMemo(
    () =>
      PULSE_MARKETS.map((market) => ({
        market,
        ...watchlistPulse(items, market),
      })).filter((pulse) => pulse.tracked > 0),
    [items],
  );
  const pulse = pulses.find(({ market }) => market === selection) ?? pulses[0];
  if (pulse === undefined) return null;

  const { rise, flat, fall } = pulse.breadth;
  const scale = Math.abs(pulse.movers[0]?.pct ?? 1);
  const segments = [
    { label: "Advancing", count: rise, direction: "rise" },
    { label: "Unchanged", count: flat, direction: "flat" },
    { label: "Declining", count: fall, direction: "fall" },
  ];
  return (
    <section
      className="q-dash-section q-dash-pulse q-workspace-panel"
      aria-labelledby="dash-pulse"
    >
      <div className="q-dash-section-head q-workspace-header">
        <div>
          <Heading id="dash-pulse">Watchlist pulse</Heading>
          <p className="q-dash-sub">
            {pulse.date === null
              ? "Latest saved daily bars"
              : `Saved daily bars for ${pulse.date}`}
            {" / All watchlists"}
          </p>
        </div>
        {pulses.length > 1 ? (
          <div
            className="q-dash-market-switch"
            role="group"
            aria-label="Market"
          >
            {pulses.map(({ market }) => (
              <button
                type="button"
                key={market}
                aria-pressed={pulse.market === market}
                onClick={() => {
                  setSelection(market);
                }}
              >
                {market}
              </button>
            ))}
          </div>
        ) : (
          <span className="q-dash-market-label">{pulse.market}</span>
        )}
      </div>
      {pulse.comparable === 0 ? (
        <p className="q-dash-pulse-empty">
          Sync daily bars for your watchlist symbols to see how they moved.
        </p>
      ) : (
        <div className="q-dash-pulse-grid">
          <div className="q-dash-breadth">
            <h3>Watchlist breadth</h3>
            <p className="q-dash-pulse-coverage">
              <strong>{pulse.comparable}</strong> of{" "}
              {plural(pulse.tracked, "symbol")}
              {" with a daily change"}
            </p>
            <div className="q-dash-breadth-bar" aria-hidden="true">
              {segments
                .filter(({ count }) => count > 0)
                .map(({ count, direction }) => (
                  <span
                    key={direction}
                    data-dir={direction}
                    style={{ flexGrow: count }}
                  />
                ))}
            </div>
            <dl className="q-dash-breadth-key">
              {segments.map(({ label, count, direction }) => (
                <div key={direction}>
                  <dt>
                    <span data-dir={direction} aria-hidden="true" />
                    {label}
                  </dt>
                  <dd>{count}</dd>
                </div>
              ))}
            </dl>
          </div>
          <div className="q-dash-movers">
            <h3>Biggest moves</h3>
            {pulse.movers.length === 0 ? (
              <p className="q-dash-quiet">
                All available changes round to 0.00%.
              </p>
            ) : (
              <ol
                className="q-dash-mover-list"
                style={symbolColumn(
                  pulse.movers.map(({ item }) => item.symbol),
                )}
              >
                {pulse.movers.map(({ item, pct, direction }) => (
                  <li key={item.instrument_id}>
                    <button
                      type="button"
                      {...rowProps(item.instrument_id)}
                      title={item.name ?? item.symbol}
                    >
                      <span className="q-dash-symbol">{item.symbol}</span>
                      <span
                        className="q-dash-mover-track"
                        data-dir={direction}
                        aria-hidden="true"
                      >
                        <span
                          style={{
                            width: `${String((Math.abs(pct) / scale) * 50)}%`,
                          }}
                        />
                      </span>
                      <ChangeText pct={pct} />
                    </button>
                  </li>
                ))}
              </ol>
            )}
          </div>
        </div>
      )}
    </section>
  );
}

function ListSummary({ lists }: { lists: Watchlist[] }) {
  const [selectedId, setSelectedId] = useState<number>();
  const setScreen = useUi((s) => s.setScreen);
  const setWatchlistId = useUi((s) => s.setWatchlistId);
  const list = lists.find((entry) => entry.id === selectedId) ?? lists[0];
  const instruments = useInstruments();
  const byId = useMemo(
    () => new Map((instruments.data ?? []).map((i) => [i.id, i])),
    [instruments.data],
  );
  const rowProps = useRowHandlers();
  if (list === undefined) return null;
  const { id, name, items } = list;
  return (
    <section className="q-dash-section q-workspace-panel" aria-label={name}>
      <div className="q-dash-section-head q-workspace-header">
        <div>
          <Heading id="dash-list">Watchlist</Heading>
          <p className="q-dash-sub">
            {plural(items.length, "symbol")} / Saved prices
          </p>
        </div>
        <div className="q-dash-head-actions q-workspace-actions">
          <select
            aria-label="Watchlist"
            className="q-dash-select"
            value={id}
            onChange={(event) => {
              setSelectedId(Number(event.target.value));
            }}
          >
            {lists.map((entry) => (
              <option key={entry.id} value={entry.id}>
                {entry.name}
              </option>
            ))}
          </select>
          <Button
            icon={ArrowUpRight}
            onClick={() => {
              setWatchlistId(id);
              setScreen("watchlists");
            }}
          >
            Open list
          </Button>
        </div>
      </div>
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
                  <span className="q-dash-quote">
                    <ChangeText pct={item.change_pct} />
                    {item.change_pct !== null && (
                      <span className="q-dash-period">
                        {changePeriod(item)}
                      </span>
                    )}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

function changePeriod(item: WatchlistItem) {
  switch (item.timeframe) {
    case "1W":
      return "Weekly";
    case "1M":
      return "Monthly";
    default:
      return "Daily";
  }
}

function Markets({ items }: { items: WatchlistItem[] }) {
  const instruments = useInstruments();
  const rowProps = useRowHandlers();
  const followed = useMemo(() => {
    const stats = new Map(items.map((i) => [i.instrument_id, i]));
    const found = (instruments.data ?? []).filter(
      (i) => i.asset_class === "etf" && stats.has(i.id),
    );
    return MARKET_ETFS.flatMap((symbol) => {
      const hit = found.find((i) => i.symbol === symbol);
      return hit ? [{ instrument: hit, stats: stats.get(hit.id) }] : [];
    });
  }, [instruments.data, items]);
  return (
    <section
      className="q-dash-section q-workspace-panel"
      aria-label="Markets you follow"
    >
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
        <ul className="q-dash-etfs">
          {followed.map(({ instrument, stats }) => {
            const close = stats?.last_close ?? null;
            return (
              <li key={instrument.id}>
                <button
                  type="button"
                  title={instrument.name ?? instrument.symbol}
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
                  <span className="q-dash-etf-period">
                    {stats?.change_pct != null
                      ? changePeriod(stats)
                      : "No change data"}
                  </span>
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
  const [expanded, setExpanded] = useState(false);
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
    <section
      className="q-dash-section q-workspace-panel"
      aria-label="Data freshness"
    >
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
        <p className="q-dash-quiet">
          {coverage.data.total === 0
            ? "Sync or import data to build your library."
            : "No datasets need a sync."}
        </p>
      ) : (
        <>
          <p className="q-dash-sub">
            {plural(stale.length, "dataset")} to refresh
          </p>
          <ul className="q-dash-rows">
            {(expanded ? stale : stale.slice(0, 3)).map(({ c, f }) => (
              <li
                key={`${String(c.instrument_id)}-${c.timeframe}`}
                className="q-dash-stale"
              >
                <span className="q-dash-symbol">
                  {symbols.get(c.instrument_id) ??
                    `#${String(c.instrument_id)}`}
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
          {stale.length > 3 && (
            <Button
              size="compact"
              aria-expanded={expanded}
              onClick={() => {
                setExpanded(!expanded);
              }}
            >
              {expanded ? "Show fewer" : `Show all ${String(stale.length)}`}
            </Button>
          )}
        </>
      )}
      {coverage.data && coverage.data.total > coverage.data.items.length && (
        <p className="q-dash-foot">
          Checked {coverage.data.items.length} of{" "}
          {plural(coverage.data.total, "dataset")}.
        </p>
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
    <section
      className="q-dash-section q-workspace-panel"
      aria-label="Recent tasks"
    >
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
    <section
      className="q-dash-section q-workspace-panel"
      aria-label="Memory pressure"
    >
      <Heading id="dash-pressure">Memory pressure</Heading>
      <p className="q-dash-quiet">
        {state === undefined
          ? "Not reported yet."
          : `${PRESSURE_LABELS[state].replace("Pressure:", "Memory pressure is")}. ${PRESSURE_EFFECTS[state]}`}
      </p>
    </section>
  );
}
