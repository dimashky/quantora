/**
 * Support and resistance levels as price lines on the candles: the title in words, and
 * the line's colour and dash (solid for support and "at", dashed for resistance, so colour
 * is not the only cue).
 */

import type { CreatePriceLineOptions, LineStyle } from "lightweight-charts";

import type { components } from "../../engine/schema";
import { formatPrice, plural } from "./format";

export type Level = components["schemas"]["Level"];

/** The most lines drawn; the engine already returns at most this many, nearest first. */
export const MAX_LEVEL_LINES = 12;

/** The colours a level line uses (the rise and fall tokens, and the quiet text colour). */
export interface LevelTokens {
  rise: string;
  fall: string;
  mist: string;
}

/** `support 118.20 · 4 touches`. */
export function levelTitle(
  level: Pick<Level, "price" | "touches" | "side">,
  precision: number,
): string {
  return `${level.side} ${formatPrice(level.price, precision)} · ${plural(level.touches, "touch", "touches")}`;
}

/** The options of one level's price line; `dashed` and `solid` are the library's styles. */
export function levelLineOptions(
  level: Pick<Level, "price" | "touches" | "side">,
  tokens: LevelTokens,
  precision: number,
  dashed: LineStyle,
  solid: LineStyle,
): CreatePriceLineOptions {
  const resistance = level.side === "resistance";
  return {
    price: level.price,
    color:
      level.side === "support"
        ? tokens.rise
        : resistance
          ? tokens.fall
          : tokens.mist,
    lineWidth: 1,
    lineStyle: resistance ? dashed : solid,
    axisLabelVisible: false,
    title: levelTitle(level, precision),
  };
}
