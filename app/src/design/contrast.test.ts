import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import { contrastRatio, oklchHue } from "./contrast";
import {
  CHART_SURFACES,
  SERIES_TOKENS,
  TEXT_SURFACES,
  THEMES,
  CANVAS_FONT,
  MOTION,
  TYPE_SCALE,
  cbSafe,
  cssVarName,
  resolveColors,
  tokens,
  type ColorToken,
} from "./tokens";

const AA_TEXT = 4.5;
const AA_UI = 3;

describe("contrastRatio (WCAG 2.x)", () => {
  it("black on white is 21:1 and is symmetric", () => {
    expect(contrastRatio("#000000", "#FFFFFF")).toBeCloseTo(21, 5);
    expect(contrastRatio("#FFFFFF", "#000000")).toBeCloseTo(21, 5);
  });

  it("a colour against itself is 1:1", () => {
    expect(contrastRatio("#2BB3A3", "#2bb3a3")).toBeCloseTo(1, 5);
  });

  it("matches published reference values", () => {
    // #767676 on white is the classic lightest grey that passes AA (4.54:1).
    expect(contrastRatio("#767676", "#FFFFFF")).toBeCloseTo(4.54, 2);
    expect(contrastRatio("#777777", "#FFFFFF")).toBeLessThan(AA_TEXT);
  });

  it("accepts 3-digit hex and rejects malformed input", () => {
    expect(contrastRatio("#fff", "#000")).toBeCloseTo(21, 5);
    expect(() => contrastRatio("white", "#000")).toThrow();
    expect(() => contrastRatio("#12345", "#000")).toThrow();
  });
});

describe("design tokens", () => {
  it("dark and daylight carry the Steady values", () => {
    const lower = (o: object) =>
      Object.fromEntries(
        Object.entries(o).map(([k, v]) => [k, String(v).toLowerCase()]),
      );
    expect(lower(tokens.dark)).toMatchObject({
      night: "#101011",
      deepSlate: "#151516",
      raised: "#1d1d1f",
      hairline: "#2a2a2d",
      mist: "#a3a3a3",
      snow: "#fafafa",
      rise: "#4ade80",
      fall: "#ff6b6b",
      amber: "#ff9f0a",
      primary: "#0ddd8d",
      onPrimary: "#06281b",
      accent: "#31d495",
      accentSoft: "#0f2a22",
    });
    expect(lower(tokens.daylight)).toMatchObject({
      night: "#f6f6f7",
      deepSlate: "#ffffff",
      raised: "#efeff1",
      hairline: "#e3e3e6",
      mist: "#5f5f66",
      snow: "#111113",
      rise: "#0b7a47",
      fall: "#c0392b",
      amber: "#96630a",
      primary: "#0ddd8d",
      onPrimary: "#06281b",
      accent: "#0a7a50",
      accentSoft: "#e1f6ec",
    });
  });

  it("accent is AA text on every text surface", () => {
    for (const theme of THEMES) {
      const c = tokens[theme];
      for (const surface of [...TEXT_SURFACES, "accentSoft"] as const) {
        const ratio = contrastRatio(c.accent, c[surface]);
        expect(
          ratio,
          `${theme}: accent on ${surface} = ${ratio.toFixed(2)}`,
        ).toBeGreaterThanOrEqual(AA_TEXT);
      }
    }
  });

  it("onPrimary is AA on primary", () => {
    for (const theme of THEMES) {
      const c = tokens[theme];
      expect(contrastRatio(c.onPrimary, c.primary)).toBeGreaterThanOrEqual(
        AA_TEXT,
      );
    }
  });

  it("snow is AA on the selected-row fill", () => {
    for (const theme of THEMES) {
      const c = tokens[theme];
      expect(contrastRatio(c.snow, c.accentSoft)).toBeGreaterThanOrEqual(
        AA_TEXT,
      );
    }
  });

  it("amber stays apart from the colour-blind fall", () => {
    // Colour-blind users lose hue in the orange-to-amber range, so only lightness can
    // keep an amber evidence mark apart from a falling candle next to it.
    for (const theme of THEMES) {
      const ratio = contrastRatio(tokens[theme].amber, cbSafe[theme].fall);
      expect(
        ratio,
        `${theme}: amber vs cb fall contrast ${ratio.toFixed(2)}`,
      ).toBeGreaterThanOrEqual(1.5);
    }
  });

  it("oklchHue matches reference hues", () => {
    // OKLCH hues of the sRGB primaries.
    expect(oklchHue("#ff0000")).toBeCloseTo(29.2, 0);
    expect(oklchHue("#00ff00")).toBeCloseTo(142.5, 0);
    expect(oklchHue("#0000ff")).toBeCloseTo(264.1, 0);
  });

  it("every text pair meets AA in both themes", () => {
    for (const theme of THEMES) {
      const c = tokens[theme];
      for (const surface of TEXT_SURFACES) {
        for (const text of ["snow", "mist"] as const) {
          const ratio = contrastRatio(c[text], c[surface]);
          expect(
            ratio,
            `${theme}: ${text} on ${surface} = ${ratio.toFixed(2)}`,
          ).toBeGreaterThanOrEqual(AA_TEXT);
        }
      }
    }
  });

  it("rise, fall and amber marks are at least 3:1 against the chart background in both themes and cb mode", () => {
    for (const theme of THEMES) {
      for (const updown of ["standard", "cb"] as const) {
        const c = resolveColors(theme, updown);
        for (const surface of CHART_SURFACES) {
          for (const mark of ["rise", "fall", "amber"] as const) {
            const ratio = contrastRatio(c[mark], c[surface]);
            expect(
              ratio,
              `${theme}/${updown}: ${mark} on ${surface} = ${ratio.toFixed(2)}`,
            ).toBeGreaterThanOrEqual(AA_UI);
          }
        }
      }
    }
  });

  it("rise, fall and amber marks are at least 3:1 on raised and hover surfaces", () => {
    for (const theme of THEMES) {
      for (const updown of ["standard", "cb"] as const) {
        const c = resolveColors(theme, updown);
        for (const surface of ["raised", "hover"] as const) {
          for (const mark of ["rise", "fall", "amber"] as const) {
            const ratio = contrastRatio(c[mark], c[surface]);
            expect(
              ratio,
              `${theme}/${updown}: ${mark} mark on ${surface} = ${ratio.toFixed(2)}`,
            ).toBeGreaterThanOrEqual(AA_UI);
          }
        }
      }
    }
  });

  it("rise and fall text meets AA on every surface that carries text", () => {
    for (const theme of THEMES) {
      for (const updown of ["standard", "cb"] as const) {
        const c = resolveColors(theme, updown);
        for (const surface of TEXT_SURFACES) {
          for (const text of ["riseText", "fallText"] as const) {
            const ratio = contrastRatio(c[text], c[surface]);
            expect(
              ratio,
              `${theme}/${updown}: ${text} on ${surface} = ${ratio.toFixed(2)}`,
            ).toBeGreaterThanOrEqual(AA_TEXT);
          }
        }
      }
    }
  });

  it("amber text meets AA on every surface that carries text", () => {
    for (const theme of THEMES) {
      for (const updown of ["standard", "cb"] as const) {
        const c = resolveColors(theme, updown);
        for (const surface of TEXT_SURFACES) {
          const ratio = contrastRatio(c.amberText, c[surface]);
          expect(
            ratio,
            `${theme}/${updown}: amberText on ${surface} = ${ratio.toFixed(2)}`,
          ).toBeGreaterThanOrEqual(AA_TEXT);
        }
      }
    }
  });

  it("text-safe rise, fall and amber stay close to the binding hue", () => {
    const channels = (hex: string) =>
      [1, 3, 5].map((i) => Number.parseInt(hex.slice(i, i + 2), 16));
    for (const theme of THEMES) {
      for (const updown of ["standard", "cb"] as const) {
        const c = resolveColors(theme, updown);
        for (const [text, base] of [
          ["riseText", "rise"],
          ["fallText", "fall"],
          ["amberText", "amber"],
        ] as const) {
          const a = channels(c[text]);
          const b = channels(c[base]);
          for (let i = 0; i < 3; i++) {
            expect(Math.abs((a[i] ?? 0) - (b[i] ?? 0))).toBeLessThanOrEqual(40);
          }
        }
      }
    }
  });

  it("the accent focus ring is at least 3:1 against every surface", () => {
    for (const theme of THEMES) {
      const c = tokens[theme];
      for (const surface of TEXT_SURFACES) {
        expect(contrastRatio(c.accent, c[surface])).toBeGreaterThanOrEqual(
          AA_UI,
        );
      }
    }
  });

  it("every series colour is at least 3:1 on the chart surfaces in both themes (and on raised and hover)", () => {
    for (const theme of THEMES) {
      const c = tokens[theme];
      for (const s of SERIES_TOKENS) {
        for (const surface of [...CHART_SURFACES, "raised", "hover"] as const) {
          const ratio = contrastRatio(c[s], c[surface]);
          expect(
            ratio,
            `${theme}: ${s} on ${surface} = ${ratio.toFixed(2)}`,
          ).toBeGreaterThanOrEqual(AA_UI);
        }
      }
    }
  });

  it("series colours stay distinct from rise, fall and amber including colour-blind mode", () => {
    // Two lines count as distinct when their OKLCH hues are at least 25 degrees apart
    // or their contrast ratio is at least 1.4. The palette is chosen to pass this.
    const MIN_HUE = 25;
    const MIN_CONTRAST = 1.4;
    const distinct = (a: string, b: string) => {
      const d = Math.abs(oklchHue(a) - oklchHue(b));
      return (
        Math.min(d, 360 - d) >= MIN_HUE || contrastRatio(a, b) >= MIN_CONTRAST
      );
    };
    for (const theme of THEMES) {
      for (const updown of ["standard", "cb"] as const) {
        const c = resolveColors(theme, updown);
        for (const s of SERIES_TOKENS) {
          for (const other of ["rise", "fall", "amber"] as const) {
            expect(
              distinct(c[s], c[other]),
              `${theme}/${updown}: ${s} ${c[s]} vs ${other} ${c[other]}`,
            ).toBe(true);
          }
        }
      }
      const c = tokens[theme];
      SERIES_TOKENS.forEach((a, i) => {
        for (const b of SERIES_TOKENS.slice(i + 1)) {
          expect(
            distinct(c[a], c[b]),
            `${theme}: ${a} ${c[a]} vs ${b} ${c[b]}`,
          ).toBe(true);
        }
      });
    }
  });

  it("series colours do not change under colour-blind mode", () => {
    for (const theme of THEMES) {
      const std = resolveColors(theme, "standard");
      const cb = resolveColors(theme, "cb");
      for (const s of SERIES_TOKENS) expect(cb[s]).toBe(std[s]);
    }
  });

  it("the cb-safe pair replaces only rise and fall", () => {
    for (const theme of THEMES) {
      const c = resolveColors(theme, "cb");
      expect(c.rise).toBe(cbSafe[theme].rise);
      expect(c.fall).toBe(cbSafe[theme].fall);
      expect(c.amber).toBe(tokens[theme].amber);
      expect(c.night).toBe(tokens[theme].night);
    }
  });
});

describe("theme.css stays in step with tokens.ts", () => {
  const css = readFileSync(new URL("./theme.css", import.meta.url), "utf8");

  /** Declarations of the first rule whose selector list is exactly `selector`. */
  function block(selector: string): Map<string, string> {
    const normalise = (s: string) => s.replace(/\s+/g, " ").trim();
    for (const match of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      const head = match[1] ?? "";
      const body = match[2] ?? "";
      const sel = normalise(head.replace(/\/\*[\s\S]*?\*\//g, ""));
      if (sel === normalise(selector)) {
        const decls = new Map<string, string>();
        for (const d of body.split(";")) {
          const [prop, ...rest] = d.split(":");
          if (prop && rest.length)
            decls.set(prop.trim(), rest.join(":").trim());
        }
        return decls;
      }
    }
    throw new Error(`theme.css has no rule for ${selector}`);
  }

  const expectColours = (
    selector: string,
    colours: Partial<Record<ColorToken, string>>,
  ) => {
    const decls = block(selector);
    for (const [name, value] of Object.entries(colours)) {
      expect(
        decls.get(cssVarName(name as ColorToken))?.toUpperCase(),
        `${selector} ${name}`,
      ).toBe(value.toUpperCase());
    }
  };

  it("declares every dark and daylight token", () => {
    expectColours(':root, [data-theme="dark"]', tokens.dark);
    expectColours('[data-theme="daylight"]', tokens.daylight);
  });

  it("declares the Steady surface effects for both themes", () => {
    for (const selector of [
      ':root, [data-theme="dark"]',
      '[data-theme="daylight"]',
    ]) {
      const decls = block(selector);
      for (const name of [
        "--q-glow",
        "--q-highlight",
        "--q-shadow",
        "--q-scrim",
        "--q-selection",
      ]) {
        expect(decls.get(name), `${selector} ${name}`).toBeDefined();
      }
    }
    expect(block(':root, [data-theme="dark"]').get("--q-glow")).toBe(
      "rgb(13 221 141 / 0.075)",
    );
    expect(block('[data-theme="daylight"]').get("--q-glow")).toBe(
      "rgb(13 221 141 / 0.09)",
    );
  });

  it("the focus ring is the accent", () => {
    expect(block(":focus-visible").get("outline")).toBe(
      "2px solid var(--q-accent)",
    );
  });

  it("index.html paints the dark night before the app loads", () => {
    const html = readFileSync(
      new URL("../../index.html", import.meta.url),
      "utf8",
    );
    expect(html.toLowerCase()).toContain(
      `background: ${tokens.dark.night.toLowerCase()}`,
    );
  });

  it("declares the cb-safe pair for both themes", () => {
    expectColours('[data-updown="cb"]', cbSafe.dark);
    expectColours(
      '[data-theme="daylight"][data-updown="cb"], [data-theme="daylight"] [data-updown="cb"]',
      cbSafe.daylight,
    );
  });

  it("selected text (snow and mist on --q-selection) meets AA in both themes", () => {
    for (const theme of THEMES) {
      const selector =
        theme === "dark"
          ? ':root, [data-theme="dark"]'
          : '[data-theme="daylight"]';
      const selection = block(selector).get("--q-selection");
      expect(selection, `${theme} --q-selection`).toBeDefined();
      for (const updown of ["standard", "cb"] as const) {
        const c = resolveColors(theme, updown);
        for (const text of ["snow", "mist"] as const) {
          expect(
            contrastRatio(c[text], selection ?? ""),
            `${theme}/${updown}: ${text} on selection`,
          ).toBeGreaterThanOrEqual(AA_TEXT);
        }
      }
    }
  });

  it("type scale is Steady's", () => {
    expect(TYPE_SCALE).toEqual([12, 14, 16, 20, 28]);
    const declared = [...css.matchAll(/--q-text-(\d+):/g)].map((m) =>
      Number(m[1]),
    );
    expect(declared).toEqual([12, 14, 16, 20, 28]);
    const leading = [...css.matchAll(/--q-leading-(\d+):\s*(\d+)px/g)].map(
      (m) => [Number(m[1]), Number(m[2])],
    );
    expect(leading).toEqual([
      [12, 16],
      [14, 20],
      [16, 24],
      [20, 28],
      [28, 34],
    ]);
  });

  it("the UI and data fonts are Geist, bundled", () => {
    const geist = /"Geist Variable", -apple-system, system-ui, sans-serif/;
    expect(css).toMatch(new RegExp(`--q-font-ui:\\s*${geist.source}`));
    expect(css).toMatch(new RegExp(`--q-font-data:\\s*${geist.source}`));
    const fonts = readFileSync(new URL("./fonts.css", import.meta.url), "utf8");
    expect(fonts).toContain('@import "@fontsource-variable/geist/wght.css"');
    expect(fonts).not.toMatch(/plex/i);
  });

  it("canvas font is Geist", () => {
    expect(CANVAS_FONT.startsWith('"Geist Variable"')).toBe(true);
  });

  it("declares tabular figures on :root", () => {
    expect(css).toMatch(/:root\s*\{[^}]*font-variant-numeric:\s*tabular-nums/);
  });

  const STEADY_SPRING =
    "linear(0, 0.065, 0.213, 0.39, 0.563, 0.712, 0.83, 0.917, 0.976, 1.012, 1.031, 1.038, 1.037, 1.033, 1.026, 1.019, 1.013, 1.008, 1.004, 1.002, 1, 0.999, 0.999, 0.999, 0.999, 0.999, 0.999, 0.999, 1, 1, 1)";
  const STEADY_POP =
    "linear(0, 0.08, 0.269, 0.501, 0.726, 0.913, 1.047, 1.127, 1.16, 1.158, 1.133, 1.097, 1.059, 1.025, 1, 0.983, 0.975, 0.974, 0.976, 0.982, 0.988, 0.994, 0.999, 1.002, 1.004, 1.004, 1.004, 1.003, 1.002, 1.001, 1.001, 1)";
  const flat = (v: string | undefined) =>
    (v ?? "").replace(/\s+/g, " ").replace(/\( /g, "(").replace(/,? \)/g, ")");

  it("curves and durations are Steady's", () => {
    const root = new Map<string, string>();
    for (const m of css.matchAll(/(--q-(?:ease|dur)-[a-z]+):\s*([^;]+);/g))
      if (m[1] && !root.has(m[1])) root.set(m[1], m[2] ?? "");
    expect(root.get("--q-ease-settle")).toBe("cubic-bezier(0.23, 1, 0.32, 1)");
    expect(root.get("--q-ease-sheet")).toBe("cubic-bezier(0.32, 0.72, 0, 1)");
    expect(flat(root.get("--q-ease-spring"))).toBe(STEADY_SPRING);
    expect(flat(root.get("--q-ease-pop"))).toBe(STEADY_POP);
    expect(root.get("--q-dur-fast")).toBe("100ms");
    expect(root.get("--q-dur-base")).toBe("160ms");
    expect(root.get("--q-dur-slow")).toBe("320ms");
    expect(root.get("--q-dur-sheet")).toBe("520ms");
    expect(MOTION).toEqual({
      fastMs: 100,
      baseMs: 160,
      slowMs: 320,
      sheetMs: 520,
    });
  });

  it("press dips to 0.97 and springs back", () => {
    const press = block(".q-press");
    expect(press.get("transition-timing-function")).toMatch(
      /^var\(--q-ease-spring\),/,
    );
    expect(block(".q-press:active").get("scale")).toBe("0.97");
  });

  it("switches motion off under prefers-reduced-motion", () => {
    const reduced =
      /@media \(prefers-reduced-motion: reduce\)\s*\{([\s\S]*?)\n\}/.exec(css);
    expect(reduced, "reduced-motion block").not.toBeNull();
    expect(reduced?.[1]).toMatch(/animation-duration:\s*0\.01ms !important/);
    expect(reduced?.[1]).toMatch(/transition-duration:\s*0\.01ms !important/);
    expect(reduced?.[1]).toMatch(/\.q-press:active\s*\{\s*scale:\s*none/);
  });

  it("references no remote origin", () => {
    expect(css).not.toMatch(/https?:\/\//i);
  });
});
