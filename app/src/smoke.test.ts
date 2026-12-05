import { readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { build } from "vite";
import { beforeAll, describe, expect, it } from "vitest";

const CSP =
  "default-src 'self'; connect-src 'self' ipc: http://ipc.localhost http://127.0.0.1:* ws://127.0.0.1:*; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'";

function readAppFile(relative: string): string {
  return readFileSync(new URL(`../${relative}`, import.meta.url), "utf8");
}

describe("scaffold smoke", () => {
  it("index.html references no remote http(s) URL", () => {
    const html = readAppFile("index.html");
    expect(html).not.toMatch(/https?:\/\//i);
  });

  it("index.html starts in the dark theme so the first paint is Night", () => {
    const html = readAppFile("index.html");
    expect(html).toMatch(/<html[^>]*data-theme="dark"/);
    expect(html).toContain("#101011");
  });

  it("tauri.conf.json carries exactly the Global Constraints CSP", () => {
    const conf = JSON.parse(readAppFile("src-tauri/tauri.conf.json")) as {
      app?: { security?: { csp?: unknown } };
    };
    expect(conf.app?.security?.csp).toBe(CSP);
  });
});

// The production bundle, built fresh into a scratch folder (inside node_modules, so it is
// ignored): every absolute URL in its scripts, stylesheets and index.html must be on this
// list.
const APP = fileURLToPath(new URL("../", import.meta.url));
const OUT = `${APP}node_modules/.cache/smoke-dist`;
const ALLOWED: readonly RegExp[] = [
  // Lightweight Charts' attribution logo (attributionLogo: true); the shell refuses the
  // navigation, so it is a link that never opens.
  /^https:\/\/www\.tradingview\.com\//,
  // React's production error decoder link, printed in error messages only.
  /^https:\/\/react\.dev\/errors\//,
  // XML namespace names React DOM passes to createElementNS: identifiers, never fetched.
  /^http:\/\/www\.w3\.org\/(1999\/xhtml|1999\/xlink|2000\/svg|1998\/Math\/MathML|XML\/1998\/namespace)$/,
  // The local engine, on loopback.
  /^(http|ws):\/\/127\.0\.0\.1:/,
];

describe("smoke: built bundle", () => {
  let scripts: { name: string; text: string }[] = [];

  beforeAll(async () => {
    // Vitest sets NODE_ENV=test, which would bundle React's development build.
    const nodeEnv = process.env.NODE_ENV;
    process.env.NODE_ENV = "production";
    try {
      await build({
        root: APP,
        configFile: `${APP}vite.config.ts`,
        mode: "production",
        logLevel: "silent",
        build: { outDir: OUT, emptyOutDir: true },
      });
    } finally {
      process.env.NODE_ENV = nodeEnv;
    }
    // Scripts, stylesheets (an @import or url() could fetch) and the page itself.
    scripts = [
      ...readdirSync(`${OUT}/assets`)
        .filter((f) => f.endsWith(".js") || f.endsWith(".css"))
        .map((name) => `assets/${name}`),
      "index.html",
    ].map((name) => ({ name, text: readFileSync(`${OUT}/${name}`, "utf8") }));
  }, 120_000);

  it("dist (scripts, stylesheets, index.html) has no remote URL outside the allowlist", () => {
    expect(scripts.some((f) => f.name.endsWith(".js"))).toBe(true);
    expect(scripts.some((f) => f.name.endsWith(".css"))).toBe(true);
    expect(scripts.some((f) => f.name === "index.html")).toBe(true);
    const urls = scripts.flatMap(({ name, text }) =>
      [...text.matchAll(/\b(?:https?|wss?):\/\/[^\s"'`)<>\\]*/g)].map((m) => ({
        name,
        url: m[0],
      })),
    );
    // The scan finds what it is meant to (the attribution link is in the bundle).
    expect(
      urls.some((u) => u.url.startsWith("https://www.tradingview.com/")),
    ).toBe(true);
    const outside = urls.filter((u) => !ALLOWED.some((re) => re.test(u.url)));
    expect(outside).toEqual([]);
  });
});
