import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import { contrastRatio } from "./contrast";
import {
  CHART_SURFACES,
  TEXT_SURFACES,
  THEMES,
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
  it("dark theme carries the binding palette verbatim", () => {
    expect(tokens.dark).toMatchObject({
      night: "#101826",
      deepSlate: "#172133",
      hairline: "#243049",
      mist: "#C9D2E0",
      snow: "#EEF2F7",
      rise: "#2BB3A3",
      fall: "#E8586B",
      amber: "#F2B84B",
    });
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

  it("the amber focus ring is at least 3:1 against every surface", () => {
    for (const theme of THEMES) {
      const c = tokens[theme];
      for (const surface of TEXT_SURFACES) {
        expect(contrastRatio(c.amber, c[surface])).toBeGreaterThanOrEqual(
          AA_UI,
        );
      }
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

  it("declares the type scale and tabular figures on :root", () => {
    for (const size of [12, 13, 15, 18, 24]) {
      expect(css).toContain(`--q-text-${String(size)}: ${String(size)}px`);
    }
    expect(css).toMatch(/:root\s*\{[^}]*font-variant-numeric:\s*tabular-nums/);
  });

  it("switches motion off under prefers-reduced-motion", () => {
    const reduced =
      /@media \(prefers-reduced-motion: reduce\)\s*\{([\s\S]*?)\n\}/.exec(css);
    expect(reduced, "reduced-motion block").not.toBeNull();
    expect(reduced?.[1]).toMatch(/--q-duration-panel:\s*0ms/);
    expect(reduced?.[1]).toMatch(/--q-duration-drawer:\s*0ms/);
    expect(reduced?.[1]).toMatch(/animation-duration:\s*0\.01ms !important/);
    expect(reduced?.[1]).toMatch(/transition-duration:\s*0\.01ms !important/);
  });

  it("references no remote origin", () => {
    expect(css).not.toMatch(/https?:\/\//i);
  });
});
