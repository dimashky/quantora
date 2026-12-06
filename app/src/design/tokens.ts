/**
 * Quantora design tokens: Steady's palette (restyle design, 2026-12-05), which amends
 * design §7. The colour-blind-safe pair and the text-safe variants are derived and
 * pinned by contrast.test.ts.
 *
 * theme.css declares the same values as CSS custom properties (`--q-<token>`);
 * a test keeps the two in step.
 */

export const THEMES = ["dark", "daylight"] as const;
export type ThemeName = (typeof THEMES)[number];

/** "standard" is teal/red; "cb" swaps rise and fall for a blue/orange pair. */
export type UpDown = "standard" | "cb";

export interface ColorTokens {
  /** App background, and the chart background. */
  night: string;
  /** Panels. */
  deepSlate: string;
  /** Raised surfaces: hovered rows, pressed toggles, menus and popovers. */
  raised: string;
  /** Hover fill on controls and rows. */
  hover: string;
  /** Dividers. Decorative structure, so not held to a contrast minimum. */
  hairline: string;
  /** Secondary text. */
  mist: string;
  /** Primary text. */
  snow: string;
  /** Up moves. */
  rise: string;
  /** Down moves. */
  fall: string;
  /**
   * Rise and Fall as small text: the same hue, moved only as far as needed for 4.5:1 on
   * every surface that carries text. Candles, bars and marks use `rise` and `fall`.
   */
  riseText: string;
  fallText: string;
  /** Signal amber: only evidence, attention and focus. */
  amber: string;
  /**
   * Amber as text: the same hue, moved only as far as needed for 4.5:1 on every surface
   * that carries text. The focus ring, dots and other marks use `amber`.
   */
  amberText: string;
  /** Mint: the main button's fill and the active rail item. Never text, never "up". */
  primary: string;
  /** Text and icons on `primary`. */
  onPrimary: string;
  /** Mint as text: the focus ring, links and selected text. */
  accent: string;
  /** Fill behind a selected row or an active pill. */
  accentSoft: string;
  /**
   * Categorical line colours for chart indicators (Okabe-Ito-derived hues, kept clear of
   * rise, fall and amber). They do not change under data-updown="cb".
   */
  series1: string;
  series2: string;
  series3: string;
  series4: string;
  series5: string;
  series6: string;
  series7: string;
  series8: string;
}

/** The series tokens in order. */
export const SERIES_TOKENS = [
  "series1",
  "series2",
  "series3",
  "series4",
  "series5",
  "series6",
  "series7",
  "series8",
] as const;

export type ColorToken = keyof ColorTokens;

export const tokens: Readonly<Record<ThemeName, Readonly<ColorTokens>>> = {
  // Steady graphite. Rise, fall and amber are Steady's buy, sell and hold.
  dark: {
    night: "#101011",
    deepSlate: "#151516",
    raised: "#1d1d1f",
    hover: "#242427",
    hairline: "#2a2a2d",
    mist: "#a3a3a3",
    snow: "#fafafa",
    rise: "#4ade80",
    fall: "#ff6b6b",
    riseText: "#4ade80",
    fallText: "#ff6b6b",
    amber: "#ff9f0a",
    amberText: "#ff9f0a",
    primary: "#0ddd8d",
    onPrimary: "#06281b",
    accent: "#31d495",
    accentSoft: "#0f2a22",
    series1: "#D4B629",
    series2: "#A8C64E",
    series3: "#1DD3BF",
    series4: "#22CDE5",
    series5: "#9CB4FE",
    series6: "#C0A6FE",
    series7: "#E694ED",
    series8: "#FE8DC3",
  },
  // Same token names, read as roles: "night" is the app background, "snow" the
  // primary text. Steady's light palette.
  daylight: {
    night: "#f6f6f7",
    deepSlate: "#ffffff",
    raised: "#efeff1",
    hover: "#ebebed",
    hairline: "#e3e3e6",
    mist: "#5f5f66",
    snow: "#111113",
    rise: "#0b7a47",
    fall: "#c0392b",
    riseText: "#0b7a47",
    fallText: "#c0392b",
    amber: "#96630a",
    amberText: "#906008",
    primary: "#0ddd8d",
    onPrimary: "#06281b",
    accent: "#0a7a50",
    accentSoft: "#e1f6ec",
    series1: "#70640C",
    series2: "#4D7002",
    series3: "#107368",
    series4: "#06707E",
    series5: "#435AB8",
    series6: "#6E4BAD",
    series7: "#8B3F93",
    series8: "#9F366E",
  },
};

/** Colour-blind-safe up/down pair (Okabe-Ito sky blue and vermilion family). */
export const cbSafe: Readonly<
  Record<
    ThemeName,
    Readonly<Pick<ColorTokens, "rise" | "fall" | "riseText" | "fallText">>
  >
> = {
  // The orange leans a little redder than Okabe-Ito's so it stays apart from Steady's
  // amber evidence marks (contrast.test.ts, "amber stays apart").
  dark: {
    rise: "#56B4E9",
    fall: "#EC642C",
    riseText: "#56B4E9",
    fallText: "#F07840",
  },
  daylight: {
    rise: "#0072B2",
    fall: "#8F300B",
    riseText: "#006AA7",
    fallText: "#B73D0B",
  },
};

/** Surfaces that carry text. */
export const TEXT_SURFACES = ["night", "deepSlate", "raised", "hover"] as const;

/** Surfaces a chart or a mark is drawn on. */
export const CHART_SURFACES = ["night", "deepSlate"] as const;

export function resolveColors(theme: ThemeName, updown: UpDown): ColorTokens {
  return updown === "cb"
    ? { ...tokens[theme], ...cbSafe[theme] }
    : { ...tokens[theme] };
}

/** `deepSlate` -> `--q-deep-slate`. */
export function cssVarName(token: ColorToken): string {
  return `--q-${token.replace(/[A-Z]|\d+/g, (c) => `-${c.toLowerCase()}`)}`;
}

/** Steady's type scale: caption, small body, body, title, display. */
export const TYPE_SCALE = [12, 14, 16, 20, 28] as const;

/** The font canvases draw with (chart axes), the same Geist the UI uses. */
export const CANVAS_FONT =
  '"Geist Variable", -apple-system, system-ui, sans-serif';

/** Steady's durations: a response to a press, panels, the drawer, sheets. */
export const MOTION = {
  fastMs: 100,
  baseMs: 160,
  slowMs: 320,
  sheetMs: 520,
} as const;
