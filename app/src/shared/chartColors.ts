/**
 * The chart's colours, read from the live CSS tokens so appearance changes repaint
 * charts without a reload.
 */

import { useSyncExternalStore } from "react";

import {
  type ColorToken,
  type ColorTokens,
  cssVarName,
} from "../design/tokens";

const TOKENS: readonly ColorToken[] = [
  "night",
  "deepSlate",
  "raised",
  "hover",
  "hairline",
  "mist",
  "snow",
  "rise",
  "fall",
  "riseText",
  "fallText",
  "amber",
  "primary",
  "accent",
  "series1",
  "series2",
  "series3",
  "series4",
  "series5",
  "series6",
  "series7",
  "series8",
];

function read(): ColorTokens {
  const style = getComputedStyle(document.documentElement);
  const out = {} as ColorTokens;
  for (const t of TOKENS) out[t] = style.getPropertyValue(cssVarName(t)).trim();
  return out;
}

let cached: ColorTokens | null = null;
let cachedKey = "";

const APPEARANCE_ATTRIBUTES = [
  "data-theme",
  "data-updown",
  "data-accent-color",
  "data-rise-color",
];

function snapshot(): ColorTokens {
  const root = document.documentElement;
  const key = APPEARANCE_ATTRIBUTES.map((name) => root.getAttribute(name)).join(
    "|",
  );
  if (!cached || key !== cachedKey) {
    cached = read();
    cachedKey = key;
  }
  return cached;
}

function subscribe(onChange: () => void): () => void {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, {
    attributes: true,
    attributeFilter: APPEARANCE_ATTRIBUTES,
  });
  return () => {
    observer.disconnect();
  };
}

export function useChartColors(): ColorTokens {
  return useSyncExternalStore(subscribe, snapshot);
}

/** `#rrggbb` or `#rgb` at `alpha`, as rgba() for the canvas. */
export function withAlpha(hex: string, alpha: number): string {
  let h = hex.trim().replace(/^#/, "");
  if (h.length === 3) h = h.replace(/./g, "$&$&");
  const n = Number.parseInt(h.slice(0, 6), 16);
  if (h.length < 6 || Number.isNaN(n)) return hex;
  return `rgba(${String((n >> 16) & 255)}, ${String((n >> 8) & 255)}, ${String(n & 255)}, ${String(alpha)})`;
}
