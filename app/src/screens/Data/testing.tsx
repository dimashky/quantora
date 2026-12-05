/**
 * Fixtures for the Data screen tests: provider rows, instruments and tasks shaped like the
 * engine's, and a render wrapper with a fresh query client.
 */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";

import { TooltipProvider } from "../../design/primitives";
import type { TaskRecord } from "../../engine/queries";
import type { components } from "../../engine/schema";

type ProviderStatus = components["schemas"]["ProviderStatus"];
type Instrument = components["schemas"]["Instrument"];

export const NOW = Date.UTC(2026, 11, 4, 12, 0, 0);

export function alpacaRow(extra: Partial<ProviderStatus> = {}): ProviderStatus {
  return {
    id: "alpaca",
    needs_key: true,
    key_present: false,
    key_type: null,
    capabilities: {
      timeframes: ["1m", "5m", "15m", "30m", "1D", "1W", "1M"],
      asset_classes: ["equity", "etf"],
      earliest: "2016-01-01",
      volume_scope: "consolidated",
      has_turnover: false,
      delay_ms: 900_000,
    },
    symbols: { count: 0, fetched_at_ms: null },
    last_error: null,
    rate: { kind: "token_bucket", used: 0, limit: 200 },
    ...extra,
  };
}

export function binanceRow(
  extra: Partial<ProviderStatus> = {},
): ProviderStatus {
  return {
    id: "binance",
    needs_key: false,
    key_present: false,
    key_type: null,
    capabilities: {
      timeframes: ["1m", "5m", "15m", "30m", "1h", "4h", "1D", "1W", "1M"],
      asset_classes: ["crypto"],
      earliest: "2017-07-14",
      volume_scope: "single_venue",
      has_turnover: true,
      delay_ms: 0,
    },
    symbols: { count: 2100, fetched_at_ms: NOW - 3_600_000 },
    last_error: {
      code: "provider.rate_limited",
      message: "Binance asked Quantora to slow down.",
      at_ms: NOW - 600_000,
    },
    rate: { kind: "weight", used: 120, limit: 6000 },
    ...extra,
  };
}

export function instrument(
  id: number,
  symbol: string,
  provider: string,
  asset_class: Instrument["asset_class"],
): Instrument {
  return {
    id,
    symbol,
    name: null,
    asset_class,
    base_asset: null,
    quote_asset: null,
    currency: "USD",
    exchange: null,
    price_precision: 2,
    provider,
    provider_symbol: symbol,
    status: "active",
    tz: asset_class === "crypto" ? "UTC" : "America/New_York",
    added_at: NOW,
  };
}

export function task(
  id: string,
  extra: Partial<TaskRecord> & { params?: Record<string, unknown> } = {},
): TaskRecord {
  return {
    id,
    type: "sync_bars",
    params: { instrument_id: 1, tf: "1h", provider: "binance" },
    state: "running",
    priority: "background",
    progress: 0.1,
    notes: [],
    error: null,
    created_at: NOW - 60_000,
    started_at: NOW - 50_000,
    finished_at: null,
    result: null,
    ...extra,
  };
}

export function newClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: Infinity },
      mutations: { retry: false },
    },
  });
}

export function renderWith(qc: QueryClient, ui: ReactElement) {
  return render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>,
  );
}

/** jsdom has no layout: give the virtual list a viewport. */
export function stubLayout(): void {
  globalThis.ResizeObserver = class {
    observe() {
      /* no layout in jsdom */
    }
    unobserve() {
      /* no layout in jsdom */
    }
    disconnect() {
      /* no layout in jsdom */
    }
  };
  window.matchMedia = (query: string) =>
    ({ matches: false, media: query }) as MediaQueryList;
  Element.prototype.scrollIntoView = () => undefined;
  Object.defineProperty(HTMLElement.prototype, "clientHeight", {
    configurable: true,
    get: () => 600,
  });
  Object.defineProperty(HTMLElement.prototype, "clientWidth", {
    configurable: true,
    get: () => 800,
  });
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", {
    configurable: true,
    get: () => 600,
  });
  Object.defineProperty(HTMLElement.prototype, "offsetWidth", {
    configurable: true,
    get: () => 800,
  });
}
