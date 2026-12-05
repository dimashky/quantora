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
});
