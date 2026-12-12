import { type PointerEvent, useState } from "react";
import { ArrowUpRight } from "lucide-react";

import { Button } from "../../design/primitives";
import { LoadingStatus } from "../../shared/Activity";
import { useInstruments } from "../../shared/instruments";
import { ErrorState } from "../../shared/states";
import { keyZone } from "../../shared/time";
import { useUi } from "../../state/ui";
import { formatPrice, plural, pricePrecision } from "../AssetWorkspace/format";
import {
  changeDirection,
  formatChange,
  type WatchlistItem,
} from "../Watchlists/data";
import {
  TREND_RANGES,
  type TrendRange,
  trendWindow,
  useTrendBars,
} from "./trendData";

export function TrendExplorer({ items }: { items: WatchlistItem[] }) {
  const [id, setId] = useState<number>();
  const [range, setRange] = useState<TrendRange>(20);
  const openAsset = useUi((state) => state.openAsset);
  const item =
    items.find((entry) => entry.instrument_id === id) ??
    items.find((entry) => entry.symbol === "SPY" && entry.timeframe === "1D") ??
    items.find((entry) => entry.timeframe === "1D") ??
    items[0];
  if (item === undefined) return null;

  return (
    <section
      className="q-dash-section q-dash-trend q-workspace-panel"
      aria-labelledby="dash-trend"
    >
      <div className="q-dash-section-head q-workspace-header">
        <div>
          <h2 id="dash-trend" className="q-dash-heading q-workspace-heading">
            Trend explorer
          </h2>
          <p className="q-dash-sub">Saved daily closes, split-adjusted</p>
        </div>
        <div className="q-dash-head-actions q-workspace-actions">
          <select
            className="q-dash-select"
            aria-label="Chart symbol"
            value={item.instrument_id}
            onChange={(event) => {
              setId(Number(event.target.value));
            }}
          >
            {items.map((entry) => (
              <option key={entry.instrument_id} value={entry.instrument_id}>
                {entry.symbol}
              </option>
            ))}
          </select>
          {item.timeframe === "1D" && (
            <Button
              icon={ArrowUpRight}
              onClick={() => {
                openAsset({ instrumentId: item.instrument_id, tf: "1D" });
              }}
            >
              Open chart
            </Button>
          )}
        </div>
      </div>
      <div className="q-dash-trend-toolbar">
        <span className="q-dash-trend-name">{item.name ?? item.symbol}</span>
        <div className="q-dash-range">
          <span aria-hidden="true">Sessions</span>
          <div
            className="q-dash-market-switch"
            role="group"
            aria-label="Chart range"
          >
            {TREND_RANGES.map((value) => (
              <button
                type="button"
                key={value}
                aria-pressed={range === value}
                aria-label={`${String(value)} sessions`}
                onClick={() => {
                  setRange(value);
                }}
              >
                {value}
              </button>
            ))}
          </div>
        </div>
      </div>
      <TrendResult key={item.instrument_id} item={item} range={range} />
    </section>
  );
}

function TrendResult({
  item,
  range,
}: {
  item: WatchlistItem;
  range: TrendRange;
}) {
  const read = useTrendBars(item);
  const instruments = useInstruments();
  const instrument = instruments.data?.find(
    ({ id }) => id === item.instrument_id,
  );

  if (item.timeframe !== "1D") {
    return (
      <p className="q-dash-trend-state">
        Sync or import daily bars for {item.symbol} to see its trend.
      </p>
    );
  }
  if (!read.data) {
    return read.isError ? (
      <ErrorState
        error={read.error}
        retry={() => {
          void read.refetch();
        }}
      />
    ) : (
      <LoadingStatus
        className="q-dash-trend-state"
        label="Loading daily closes…"
      />
    );
  }

  const bars = trendWindow(read.data.ts, read.data.close, range);
  const first = bars[0];
  const last = bars.at(-1);
  if (!first || !last || bars.length < 2) {
    return (
      <p className="q-dash-trend-state">
        At least two usable daily closes are needed to plot {item.symbol}.
      </p>
    );
  }
  const precision = pricePrecision(instrument, last.price);
  const assetZone = keyZone(item.asset_class);
  const change = (last.price / first.price - 1) * 100;
  const direction = changeDirection(change) ?? undefined;
  return (
    <>
      <div className="q-dash-trend-quote">
        <strong>{formatPrice(last.price, precision)}</strong>
        <span className="q-dash-change" data-dir={direction}>
          {formatChange(change)}
        </span>
        <span className="q-dash-period">
          over {plural(bars.length - 1, "session")}
        </span>
      </div>
      <ClosePlot
        key={`${String(range)}-${String(last.date)}`}
        bars={bars}
        precision={precision}
        zone={assetZone}
      />
      {read.isError && (
        <p className="q-dash-sub" role="status">
          Refresh failed. Showing the previously loaded closes.
        </p>
      )}
    </>
  );
}

type Closes = ReturnType<typeof trendWindow>;
const PLOT_WIDTH = 600;
const PLOT_HEIGHT = 132;

function ClosePlot({
  bars,
  precision,
  zone,
}: {
  bars: Closes;
  precision: number;
  zone: string;
}) {
  const [cursor, setCursor] = useState<number>();
  const lastIndex = bars.length - 1;
  const index = Math.min(cursor ?? lastIndex, lastIndex);
  const prices = bars.map(({ price }) => price);
  const low = Math.min(...prices);
  const high = Math.max(...prices);
  const padding = (high - low || high * 0.02) * 0.12;
  const bottom = Math.max(0, low - padding);
  const top = high + padding;
  const points = bars.map(({ price }, i) => ({
    x: 1 + ((PLOT_WIDTH - 2) * i) / lastIndex,
    y: PLOT_HEIGHT * (1 - (price - bottom) / (top - bottom)),
  }));
  const path = points
    .map(
      ({ x, y }, i) => `${i === 0 ? "M" : "L"} ${x.toFixed(2)} ${y.toFixed(2)}`,
    )
    .join(" ");
  const point = points[index];
  const bar = bars[index];
  const first = bars[0];
  const last = bars[lastIndex];
  if (!point || !bar || !first || !last) return null;

  const dateFormat = new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: zone,
  });
  const selectedDate = dateFormat.format(bar.date);
  const selectedPrice = formatPrice(bar.price, precision);
  const inspect = (event: PointerEvent<HTMLDivElement>) => {
    const { left, width } = event.currentTarget.getBoundingClientRect();
    if (width > 0) {
      const fraction = Math.max(0, Math.min(1, (event.clientX - left) / width));
      setCursor(Math.round(lastIndex * fraction));
    }
  };

  return (
    <div className="q-dash-close-chart">
      <div className="q-dash-chart-readout">
        <span>{cursor === undefined ? "Latest close" : selectedDate}</span>
        <strong>{cursor === undefined ? selectedDate : selectedPrice}</strong>
      </div>
      <div className="q-dash-chart-grid">
        <div
          className="q-dash-chart-plot"
          onPointerMove={(event) => {
            if (event.pointerType !== "touch") inspect(event);
          }}
          onPointerDown={inspect}
          onPointerLeave={() => {
            setCursor(undefined);
          }}
        >
          <svg
            aria-hidden="true"
            viewBox={`0 0 ${String(PLOT_WIDTH)} ${String(PLOT_HEIGHT)}`}
            preserveAspectRatio="none"
          >
            <path
              className="q-dash-chart-area"
              d={`${path} L ${String(PLOT_WIDTH - 1)} ${String(PLOT_HEIGHT)} L 1 ${String(PLOT_HEIGHT)} Z`}
            />
            <path
              className="q-dash-chart-line"
              d={path}
              vectorEffect="non-scaling-stroke"
            />
          </svg>
          {cursor !== undefined && (
            <span
              aria-hidden="true"
              className="q-dash-chart-cursor"
              style={{ left: `${String((point.x / PLOT_WIDTH) * 100)}%` }}
            />
          )}
          <span
            aria-hidden="true"
            className="q-dash-chart-point"
            style={{
              left: `${String((point.x / PLOT_WIDTH) * 100)}%`,
              top: `${String((point.y / PLOT_HEIGHT) * 100)}%`,
            }}
          />
          <input
            type="range"
            min={0}
            max={lastIndex}
            value={index}
            aria-label="Inspect a daily close"
            aria-valuetext={`${selectedDate}, ${selectedPrice}`}
            onFocus={() => {
              setCursor(index);
            }}
            onBlur={() => {
              setCursor(undefined);
            }}
            onChange={(event) => {
              setCursor(event.currentTarget.valueAsNumber);
            }}
          />
        </div>
        <div className="q-dash-chart-axis" aria-hidden="true">
          {[top, (top + bottom) / 2, bottom].map((value) => (
            <span key={value}>{formatPrice(value, precision)}</span>
          ))}
        </div>
        <div className="q-dash-chart-dates">
          <span>{dateFormat.format(first.date)}</span>
          <span>{dateFormat.format(last.date)}</span>
        </div>
      </div>
    </div>
  );
}
