import { useEffect, useState } from "react";

import { getConnection } from "../../engine/connection";
import { reconnectDelay, WS_PROTOCOL } from "../../engine/events";
import { useEngineStatus } from "../../state/engineStatus";
import type { DatasetSel, Sessions } from "./data";

type Feed = "binance" | "alpaca_iex" | "alpaca_delayed_sip";
type Status =
  | "connecting"
  | "live"
  | "market_closed"
  | "session_closed"
  | "feed_closed"
  | "waiting"
  | "reconnecting"
  | "unavailable";

export interface FormingCandle {
  ts: number;
  end_ts: number;
  open: number;
  high: number;
  low: number;
  close: number;
}

export interface LiveCandleFrame {
  feed: Feed;
  status: Status;
  observed_at: number;
  price: number | null;
  price_ts: number | null;
  closed_ts: number | null;
  candle: FormingCandle | null;
}

export const FEED_LABEL: Record<Feed, string> = {
  binance: "Binance",
  alpaca_iex: "IEX",
  alpaca_delayed_sip: "Delayed SIP",
};

function feedFor(source: string | undefined): Feed | null {
  if (source === "binance") return "binance";
  if (source === "alpaca" || source === "derived:alpaca-30m")
    return "alpaca_iex";
  return null;
}

function pending(feed: Feed, status: Status): LiveCandleFrame {
  return {
    feed,
    status,
    observed_at: Date.now(),
    price: null,
    price_ts: null,
    closed_ts: null,
    candle: null,
  };
}

function isNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function decodeFrame(raw: unknown, feed: Feed): LiveCandleFrame | null {
  if (typeof raw !== "string") return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof parsed !== "object" || parsed === null) return null;
  const row = parsed as Record<string, unknown>;
  const { status, candle } = row;
  if (
    (row.feed !== feed &&
      !(feed === "alpaca_iex" && row.feed === "alpaca_delayed_sip")) ||
    (status !== "live" &&
      status !== "connecting" &&
      status !== "market_closed" &&
      status !== "session_closed" &&
      status !== "feed_closed" &&
      status !== "waiting" &&
      status !== "reconnecting" &&
      status !== "unavailable") ||
    !isNumber(row.observed_at) ||
    [row.price, row.price_ts, row.closed_ts].some(
      (v) => v !== null && !isNumber(v),
    )
  )
    return null;
  if (candle !== null) {
    if (typeof candle !== "object") return null;
    const point = candle as Record<string, unknown>;
    if (
      ["ts", "end_ts", "open", "high", "low", "close"].some(
        (k) => !isNumber(point[k]),
      )
    )
      return null;
  }
  return parsed as LiveCandleFrame;
}

export function useLiveCandle(
  dataset: DatasetSel | null,
  sessions: Sessions,
  mode: string | undefined,
): LiveCandleFrame | null {
  const port = useEngineStatus((s) =>
    s.status.kind === "ready" ? s.status.port : null,
  );
  const id = dataset?.instrumentId;
  const tf = dataset?.tf;
  const source = dataset?.source;
  const feed = feedFor(source);
  const key =
    feed && port !== null && (mode === "sync" || mode === "hybrid")
      ? `${String(port)}|${String(id)}|${String(tf)}|${String(source)}|${sessions}`
      : null;
  const [state, setState] = useState<{
    key: string;
    frame: LiveCandleFrame | null;
  } | null>(null);

  useEffect(() => {
    if (key === null || feed === null || id === undefined || !tf || !source)
      return;
    let generation = 0;
    let socket: WebSocket | null = null;
    let retryTimer: number | undefined;
    let staleTimer: number | undefined;
    let attempts = 0;
    let lastFeed: Feed = feed;
    const show = (frame: LiveCandleFrame | null) => {
      setState({ key, frame });
    };
    const stop = () => {
      generation++;
      window.clearTimeout(retryTimer);
      window.clearTimeout(staleTimer);
      socket?.close();
      socket = null;
    };
    const retry = () => {
      show(pending(lastFeed, "reconnecting"));
      retryTimer = window.setTimeout(
        () => void connect(),
        reconnectDelay(attempts++, Math.random),
      );
    };
    const connect = async () => {
      const version = ++generation;
      const current = () =>
        version === generation && document.visibilityState !== "hidden";
      try {
        const connection = await getConnection();
        if (!current()) return;
        const url = new URL(connection.wsUrl);
        url.pathname = "/live-candle";
        url.search = new URLSearchParams({
          instrument_id: String(id),
          tf,
          source,
          sessions,
        }).toString();
        const ws = new WebSocket(url, [
          WS_PROTOCOL,
          `token.${connection.token}`,
        ]);
        socket = ws;
        let unavailable = false;
        ws.onmessage = (event: MessageEvent<unknown>) => {
          if (!current() || ws !== socket) return;
          const frame = decodeFrame(event.data, feed);
          if (!frame) return;
          lastFeed = frame.feed;
          show(frame);
          attempts = 0;
          unavailable = frame.status === "unavailable";
          window.clearTimeout(staleTimer);
          if (frame.status === "live") {
            staleTimer = window.setTimeout(() => {
              show(pending(frame.feed, "reconnecting"));
            }, 12_000);
          }
        };
        ws.onclose = (event) => {
          if (!current() || ws !== socket) return;
          socket = null;
          window.clearTimeout(staleTimer);
          if (unavailable) return;
          if ([1008, 4401, 4403].includes(event.code)) {
            show(pending(lastFeed, "unavailable"));
          } else {
            retry();
          }
        };
      } catch {
        if (current()) retry();
      }
    };
    const visibility = () => {
      stop();
      show(null);
      if (document.visibilityState !== "hidden") void connect();
    };
    if (document.visibilityState !== "hidden") void connect();
    document.addEventListener("visibilitychange", visibility);
    return () => {
      document.removeEventListener("visibilitychange", visibility);
      stop();
      setState((previous) => (previous?.key === key ? null : previous));
    };
  }, [key, feed, id, tf, source, sessions]);

  return key !== null && state?.key === key ? state.frame : null;
}
