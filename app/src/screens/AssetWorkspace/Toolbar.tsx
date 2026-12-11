/**
 * The workspace toolbar: which instrument, which timeframe, regular or extended hours,
 * reloading the chart, whether it is kept current, the ⌘K hint, and the Evidence drawer's toggle.
 *
 * The hours toggle is disabled where it cannot change the bars, and says why: in the
 * engine's own words when the engine refused extended hours (`bars.rth_only`).
 */

import { PanelRight, RefreshCw, Search } from "lucide-react";
import { type ComponentPropsWithRef, useEffect, useId, useRef } from "react";

import {
  Button,
  Menu,
  MenuContent,
  MenuItem,
  MenuLabel,
  MenuTrigger,
  Toggle,
  Tooltip,
} from "../../design/primitives";
import type { Timeframe } from "../../engine/bars";
import { usePalette } from "../../palette/store";
import { Check, Chevron } from "../../shared/icons";
import { RadioMenu } from "../../shared/RadioMenu";
import { formatUtc } from "../../shared/time";
import { type Instrument, type Sessions, TIMEFRAMES } from "./data";
import { formatPrice, instrumentName, pricePrecision } from "./format";
import { IndicatorPicker, type IndicatorPickerProps } from "./IndicatorPicker";
import { FEED_LABEL, type LiveCandleFrame } from "./liveCandle";

export interface ToolbarProps {
  instruments: readonly Instrument[];
  instrument: Instrument | undefined;
  onInstrument: (id: number) => void;
  timeframes: readonly Timeframe[];
  tf: Timeframe;
  onTimeframe: (tf: Timeframe) => void;
  sessions: Sessions;
  onSessions: (s: Sessions) => void;
  /** Why the hours toggle is off, or null when it is available. */
  sessionsLockedReason: string | null;
  drawerOpen: boolean;
  onDrawer: (open: boolean) => void;
  drawerId: string;
  /** The chart is kept current by catch-up syncs as candles close. */
  following: boolean;
  live?: LiveCandleFrame | null;
  /** Read the chart again from local data; undefined while there is no chart. */
  onReload: (() => void) | undefined;
  reloading: boolean;
  /** The Indicators menu; absent until the registry has loaded. */
  indicatorPicker?: IndicatorPickerProps | undefined;
  /** The Structure toggle (support and resistance lines); absent while there is no dataset. */
  structure?: { on: boolean; onChange: (on: boolean) => void } | undefined;
  /** The Patterns toggle (chart patterns drawn on the candles); absent while there is no dataset. */
  patterns?: { on: boolean; onChange: (on: boolean) => void } | undefined;
  /** The forecast overlay; absent while there is no dataset. Off until the user turns it on. */
  forecast?: { on: boolean; onChange: (on: boolean) => void } | undefined;
}

function ChartToggle({
  children,
  ...props
}: ComponentPropsWithRef<typeof Toggle>) {
  return (
    <Toggle {...props} className="q-chart-toggle">
      <span className="q-chart-toggle-box" aria-hidden="true">
        {props.pressed && <Check />}
      </span>
      {children}
    </Toggle>
  );
}

export function Toolbar(props: ToolbarProps) {
  const {
    instruments,
    instrument,
    timeframes,
    tf,
    sessions,
    sessionsLockedReason,
    drawerOpen,
    following,
    live,
    onReload,
    reloading,
  } = props;
  const liveName = live ? FEED_LABEL[live.feed] : "";
  const liveLabel = live
    ? {
        live:
          live.price === null
            ? `Waiting for ${liveName} trades`
            : live.feed === "alpaca_delayed_sip"
              ? "SIP · 15m delayed"
              : `Live · ${liveName}`,
        market_closed: "Market closed",
        session_closed: "Regular session closed",
        feed_closed: `${liveName} closed`,
        waiting: `Waiting for ${liveName}`,
        unavailable: `${liveName} unavailable`,
        reconnecting: `Reconnecting to ${liveName}`,
        connecting: `Connecting to ${liveName}`,
      }[live.status]
    : "";
  const liveDetail = live
    ? {
        binance: "Forming candle from Binance.",
        alpaca_iex:
          "IEX-only forming candle. Saved SIP candles are delayed by 15 minutes.",
        alpaca_delayed_sip:
          "Overnight consolidated SIP data is delayed by 15 minutes.",
      }[live.feed]
    : "";
  const timeframeFrame = useRef<number | null>(null);
  useEffect(() => {
    return () => {
      if (timeframeFrame.current !== null) {
        cancelAnimationFrame(timeframeFrame.current);
        timeframeFrame.current = null;
      }
    };
  }, [instrument?.id]);

  const selectTimeframe = (next: Timeframe) => {
    if (timeframeFrame.current !== null)
      cancelAnimationFrame(timeframeFrame.current);
    // Give the menu its close and focus work before starting a chart update.
    timeframeFrame.current = requestAnimationFrame(() => {
      timeframeFrame.current = null;
      props.onTimeframe(next);
    });
  };

  const reasonId = useId();
  const locked = sessionsLockedReason !== null;
  // When the engine locks the toggle while it has focus (the user just asked for extended
  // hours), the disabled button drops focus; its wrapper, the locked stand-in, takes it.
  const hoursRef = useRef<HTMLSpanElement>(null);
  const hoursFocused = useRef(false);
  useEffect(() => {
    const wrap = hoursRef.current;
    if (!locked || !wrap || !hoursFocused.current) return;
    const active = document.activeElement;
    if (active === document.body || (active !== wrap && wrap.contains(active)))
      wrap.focus();
  }, [locked]);

  return (
    <div className="q-asset-toolbar" role="toolbar" aria-label="Chart">
      <div className="q-chart-control-group">
        <Menu>
          <MenuTrigger asChild>
            <button
              type="button"
              className="q-instrument-trigger"
              aria-label={`Instrument: ${instrument?.symbol ?? "none"}`}
            >
              <span className="q-instrument-symbol">
                {instrument?.symbol ?? "No instrument"}
              </span>
              <Chevron />
            </button>
          </MenuTrigger>
          <MenuContent className="q-instrument-menu">
            <MenuLabel>Instruments</MenuLabel>
            {instruments.map((i) => (
              <MenuItem
                key={i.id}
                onSelect={() => {
                  props.onInstrument(i.id);
                }}
                data-current={i.id === instrument?.id ? "" : undefined}
              >
                <span className="q-instrument-item-symbol">{i.symbol}</span>
                <span className="q-instrument-item-name">
                  {instrumentName(i)}
                </span>
              </MenuItem>
            ))}
          </MenuContent>
        </Menu>

        <RadioMenu
          label="Timeframe"
          value={tf}
          // Every timeframe: one with no data yet says so, and picking it offers its sync.
          options={TIMEFRAMES.map((t) => ({
            value: t,
            label: t,
            hint: timeframes.includes(t) ? undefined : "Not synced",
          }))}
          onChange={selectTimeframe}
          trigger={
            <Button
              size="compact"
              className="q-toolbar-menu"
              aria-label={`Timeframe: ${tf}`}
            >
              {tf}
              <Chevron />
            </Button>
          }
          emptyLabel="No datasets yet"
        />
      </div>
      <div className="q-chart-control-group q-chart-options">
        {props.indicatorPicker && (
          <IndicatorPicker {...props.indicatorPicker} />
        )}

        <Tooltip
          content={
            sessionsLockedReason ??
            "Show pre-market, post-market, and overnight bars"
          }
          describedBy={locked ? reasonId : undefined}
        >
          {/* A disabled button gets no pointer events or focus; while locked the wrapper
            carries the tooltip and stands in for it (named, unavailable, described by the
            reason, once: the tooltip repeats it on screen only), and the disabled button
            inside is hidden from assistive tech. */}
          <span
            ref={hoursRef}
            className="q-toggle-wrap"
            tabIndex={locked ? 0 : -1}
            onFocus={() => {
              hoursFocused.current = true;
            }}
            onBlur={(event) => {
              // Focus moved somewhere else (not lost to the page when the button disabled).
              const next = event.relatedTarget;
              if (next !== null && !event.currentTarget.contains(next))
                hoursFocused.current = false;
            }}
            {...(locked && {
              role: "button",
              "aria-label": "Extended hours",
              "aria-disabled": true,
              "aria-pressed": false,
            })}
          >
            <ChartToggle
              pressed={!locked && sessions === "all"}
              disabled={locked}
              onPressedChange={(on) => {
                props.onSessions(on ? "all" : "regular");
              }}
              aria-hidden={locked || undefined}
            >
              Extended hours
            </ChartToggle>
          </span>
        </Tooltip>
        {locked && (
          <span id={reasonId} className="q-visually-hidden">
            {sessionsLockedReason}
          </span>
        )}

        {props.structure && (
          <Tooltip content="Show support and resistance levels found in the bars on screen">
            <ChartToggle
              pressed={props.structure.on}
              onPressedChange={props.structure.onChange}
            >
              Structure
            </ChartToggle>
          </Tooltip>
        )}

        {props.patterns && (
          <Tooltip content="Show chart patterns found in the bars on screen: double tops and bottoms, head and shoulders, ranges and channels">
            <ChartToggle
              pressed={props.patterns.on}
              onPressedChange={props.patterns.onChange}
            >
              Patterns
            </ChartToggle>
          </Tooltip>
        )}

        {props.forecast && (
          <Tooltip content="Draw one stored forecast past the last bar on screen">
            <ChartToggle
              pressed={props.forecast.on}
              onPressedChange={props.forecast.onChange}
            >
              Forecast
            </ChartToggle>
          </Tooltip>
        )}
      </div>
      <div className="q-chart-control-group q-chart-tools">
        {onReload !== undefined && (
          <Tooltip content="Reload the chart from local data">
            <button
              type="button"
              className="q-icon-button q-press q-reload"
              aria-label="Reload chart"
              aria-busy={reloading}
              onClick={onReload}
            >
              <RefreshCw size={16} aria-hidden="true" />
            </button>
          </Tooltip>
        )}

        {live && (
          <Tooltip
            content={
              live.price_ts === null
                ? liveDetail
                : `${liveDetail} Last trade ${formatUtc(live.price_ts)}.`
            }
          >
            <span className="q-follow q-live-price" tabIndex={0}>
              {liveLabel}
              {live.status === "live" && live.price !== null && (
                <strong>
                  {formatPrice(
                    live.price,
                    pricePrecision(instrument, live.price),
                  )}
                </strong>
              )}
            </span>
          </Tooltip>
        )}
        {following && (
          <Tooltip content="New candles appear shortly after they close.">
            <span className="q-follow" tabIndex={0}>
              <span className="q-follow-dot" aria-hidden="true" />
              Auto-sync
            </span>
          </Tooltip>
        )}

        <button
          type="button"
          className="q-command-hint"
          aria-keyshortcuts="Meta+K"
          onClick={() => {
            usePalette.getState().show();
          }}
        >
          <Search size={14} aria-hidden="true" />
          Open anything
          <kbd>⌘K</kbd>
        </button>

        <Button
          size="compact"
          icon={PanelRight}
          className="q-evidence-toggle"
          aria-expanded={drawerOpen}
          aria-controls={props.drawerId}
          data-open={drawerOpen ? "" : undefined}
          onClick={() => {
            props.onDrawer(!drawerOpen);
          }}
        >
          Insights
        </Button>
      </div>
    </div>
  );
}
