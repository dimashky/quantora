import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// `app/scripts/` is the dev-only web harness (it starts an engine and hands Vite a token).
// Nothing the Tauri build bundles may reach it.
const SRC = fileURLToPath(new URL(".", import.meta.url));
const SELF = fileURLToPath(import.meta.url);

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return sourceFiles(path);
    return /\.(ts|tsx|js|jsx|mjs|cjs|css)$/.test(entry.name) ? [path] : [];
  });
}

describe("dev harness boundary", () => {
  it("finds the source files it checks", () => {
    expect(sourceFiles(SRC).length).toBeGreaterThan(10);
  });

  it("src/ never references app/scripts/", () => {
    const offenders = sourceFiles(SRC)
      .filter((file) => file !== SELF)
      .filter((file) => /\bscripts\//.test(readFileSync(file, "utf8")))
      .map((file) => relative(SRC, file));
    expect(offenders).toEqual([]);
  });
});
