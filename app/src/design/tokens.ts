/**
 * Quantora design tokens. The dark values are binding (design §7); Daylight and
 * the colour-blind-safe pair are derived and pinned by contrast.test.ts.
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
}

export type ColorToken = keyof ColorTokens;

export const tokens: Readonly<Record<ThemeName, Readonly<ColorTokens>>> = {
  dark: {
    night: "#101826",
    deepSlate: "#172133",
    raised: "#1D2940",
    hover: "#243150",
    hairline: "#243049",
    mist: "#C9D2E0",
    snow: "#EEF2F7",
    rise: "#2BB3A3",
    fall: "#E8586B",
    riseText: "#2BB3A3",
    fallText: "#EC7585",
    amber: "#F2B84B",
    amberText: "#F2B84B",
  },
  // Same token names, read as roles: "night" is the app background, "snow" the
  // primary text. A cool paper, not cream, so the two themes read as one family.
  daylight: {
    night: "#EEF1F6",
    deepSlate: "#F8F9FC",
    raised: "#FFFFFF",
    hover: "#ECF0F5",
    hairline: "#D3D9E3",
    mist: "#475467",
    snow: "#121A29",
    rise: "#0B7A6E",
    fall: "#C42F48",
    riseText: "#0B7A6E",
    fallText: "#C42F48",
    amber: "#9A6A00",
    amberText: "#8F6300",
  },
};

/** Colour-blind-safe up/down pair (Okabe-Ito sky blue and vermilion family). */
export const cbSafe: Readonly<
  Record<
    ThemeName,
    Readonly<Pick<ColorTokens, "rise" | "fall" | "riseText" | "fallText">>
  >
> = {
  dark: {
    rise: "#56B4E9",
    fall: "#EE6F2D",
    riseText: "#56B4E9",
    fallText: "#EF783A",
  },
  daylight: {
    rise: "#0072B2",
    fall: "#C2410C",
    riseText: "#0071B1",
    fallText: "#C1410C",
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
  return `--q-${token.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)}`;
}

export const TYPE_SCALE = [12, 13, 15, 18, 24] as const;

/** Panel open; the drawer uses a spring of the same length. */
export const MOTION = { panelMs: 140, drawerMs: 320 } as const;
