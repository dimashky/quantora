import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// Every stylesheet is global once its screen has loaded, so a class two stylesheets both
// define is styled by whichever loaded last (the System monitor's facts list once took
// the Data screen's layout this way). Each class belongs to one stylesheet.
const SRC = fileURLToPath(new URL("..", import.meta.url));

function stylesheets(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return stylesheets(path);
    return entry.name.endsWith(".css") ? [path] : [];
  });
}

/** Classes a stylesheet defines: those that start a selector (after any comma). */
function definedClasses(css: string): Set<string> {
  const out = new Set<string>();
  const body = css.replace(/\/\*[\s\S]*?\*\//g, "");
  for (const [, selector] of body.matchAll(/([^{}]+)\{/g)) {
    for (const part of (selector ?? "").split(",")) {
      const m = /^\s*\.(q-[\w-]+)/.exec(part);
      if (m?.[1]) out.add(m[1]);
    }
  }
  return out;
}

describe("stylesheet scope", () => {
  it("no class is defined by two stylesheets", () => {
    const owners = new Map<string, string[]>();
    const files = stylesheets(SRC);
    expect(files.length).toBeGreaterThan(5);
    for (const file of files) {
      for (const cls of definedClasses(readFileSync(file, "utf8"))) {
        owners.set(cls, [...(owners.get(cls) ?? []), relative(SRC, file)]);
      }
    }
    const shared = [...owners].filter(([, files]) => files.length > 1);
    expect(shared).toEqual([]);
  });

  it("the visually-hidden helper is global, not tied to one screen's stylesheet", () => {
    // Settings uses it before the Asset screen (which once owned it) has ever loaded.
    const theme = readFileSync(join(SRC, "design/theme.css"), "utf8");
    expect(definedClasses(theme).has("q-visually-hidden")).toBe(true);
  });

  it("no old type tokens remain", () => {
    const old = /--q-text-(13|15|18|24)\b|--q-leading-(13|15|18|24)\b/;
    const offenders = stylesheets(SRC).filter((f) =>
      old.test(readFileSync(f, "utf8")),
    );
    expect(offenders.map((f) => relative(SRC, f))).toEqual([]);
  });

  it("rectangular surfaces and controls share the same radius", () => {
    const allowed =
      /^(0|1px|2px|3px|50%|inherit|0 1px 1px 0|var\(--q-radius\))$/;
    const offenders: string[] = [];
    for (const file of stylesheets(SRC)) {
      const css = readFileSync(file, "utf8");
      for (const [, value] of css.matchAll(/border-radius:\s*([^;]+);/g)) {
        if (!allowed.test((value ?? "").trim()))
          offenders.push(`${relative(SRC, file)}: ${value ?? ""}`);
      }
    }
    expect(offenders).toEqual([]);
    const theme = readFileSync(join(SRC, "design/theme.css"), "utf8");
    expect(theme).toContain("--q-radius: 10px;");
    expect(theme).not.toMatch(/--q-radius-[\w-]+:/);
  });

  it("normalizes native buttons, fieldsets, and single-choice selects", () => {
    const theme = readFileSync(join(SRC, "design/theme.css"), "utf8");
    expect(theme).toMatch(
      /:where\(button\)\s*\{[^}]*appearance: none;[^}]*border: 0;/,
    );
    expect(theme).toMatch(/:where\(fieldset\)\s*\{[^}]*border: 0;/);
    expect(theme).toMatch(
      /select:not\(\[multiple\], \[size\]\)\s*\{[^}]*appearance: none;/,
    );
  });

  it("floating surfaces use the pop elevation", () => {
    const primitives = readFileSync(
      join(SRC, "design/primitives/primitives.css"),
      "utf8",
    );
    const shell = readFileSync(join(SRC, "shell/shell.css"), "utf8");
    for (const [css, selector] of [
      [primitives, ".q-dialog"],
      [primitives, ".q-menu,\n.q-tooltip"],
      [shell, ".q-gate-banner"],
    ] as const) {
      const rule = new RegExp(
        `${selector.replace(/[.]/g, "\\.")} \\{[^}]*box-shadow: var\\(--q-elev-pop\\)`,
      );
      expect(css, selector).toMatch(rule);
    }
    expect(primitives + shell).not.toContain("--q-shadow-overlay");
  });

  it("selected rows carry the mint start bar", () => {
    const rules: [string, string][] = [
      ["screens/Watchlists/watchlists.css", ".q-wl-list[data-selected]"],
      ["screens/Data/data.css", '.q-sync-row[aria-current="true"]'],
      ["palette/palette.css", '.q-palette-item[data-selected="true"]'],
      ["shared/symbolPicker.css", '.q-sym-hit[aria-selected="true"]'],
    ];
    for (const [file, selector] of rules) {
      const css = readFileSync(join(SRC, file), "utf8");
      const at = css.indexOf(`${selector} {`);
      expect(at, selector).toBeGreaterThanOrEqual(0);
      const body = css.slice(at, css.indexOf("}", at));
      expect(body, selector).toContain(
        "box-shadow: inset 3px 0 0 var(--q-primary)",
      );
    }
  });

  it("the glow sits behind the header, never the chart", () => {
    const shell = readFileSync(join(SRC, "shell/shell.css"), "utf8");
    expect(shell).toMatch(
      /radial-gradient\(60rem 26rem at 50% -10rem, var\(--q-glow\), transparent 70%\)/,
    );
    const asset = readFileSync(
      join(SRC, "screens/AssetWorkspace/asset.css"),
      "utf8",
    );
    expect(asset).not.toContain("--q-glow");
  });

  it("old motion tokens are gone", () => {
    const old = /--q-ease-out\b|--q-duration-(panel|drawer)\b/;
    const offenders = stylesheets(SRC).filter((f) =>
      old.test(readFileSync(f, "utf8")),
    );
    expect(offenders.map((f) => relative(SRC, f))).toEqual([]);
  });
  it("menus, tooltips and dialogs float above every layer on the page", () => {
    // Radix portals these to <body> and copies the content's z-index onto its wrapper; at
    // `auto` the chart legend (3), the drawer (4) and the splitters (5) painted over the
    // timeframe menu.
    const theme = readFileSync(join(SRC, "design/theme.css"), "utf8");
    const token = /--q-layer-float:\s*(\d+);/.exec(theme);
    expect(token, "--q-layer-float in theme.css").not.toBeNull();
    const float = Number(token?.[1]);
    const inPage = stylesheets(SRC).flatMap((f) =>
      [...readFileSync(f, "utf8").matchAll(/z-index:\s*(\d+)/g)].map((m) =>
        Number(m[1]),
      ),
    );
    expect(Math.max(...inPage)).toBeLessThan(float);
    const primitives = readFileSync(
      join(SRC, "design/primitives/primitives.css"),
      "utf8",
    );
    for (const selector of [
      ".q-menu",
      ".q-tooltip",
      ".q-dialog-overlay",
      ".q-dialog",
    ] as const) {
      const bodies = primitives
        .split(`${selector} {`)
        .slice(1)
        .map((rest) => rest.slice(0, rest.indexOf("}")));
      expect(
        bodies.some((b) => b.includes("z-index: var(--q-layer-float)")),
        selector,
      ).toBe(true);
    }
  });
});
