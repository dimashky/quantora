// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";

import { ATTRIBUTION_LABEL, nameAttribution } from "./chartAttribution";

function logo(): HTMLAnchorElement {
  const a = document.createElement("a");
  a.id = "tv-attr-logo";
  a.href = "https://www.tradingview.com/";
  return a;
}

const flush = () => new Promise((r) => setTimeout(r, 0));

afterEach(() => {
  document.body.innerHTML = "";
});

describe("the chart attribution link's accessible name", () => {
  it("names the link already in the chart", () => {
    const host = document.createElement("div");
    const a = logo();
    host.append(a);
    const stop = nameAttribution(host);
    expect(a.getAttribute("aria-label")).toBe(ATTRIBUTION_LABEL);
    expect(ATTRIBUTION_LABEL).toBe("TradingView Lightweight Charts");
    stop();
  });

  it("names a link the chart adds or replaces later (a theme change)", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const stop = nameAttribution(host);
    const inner = document.createElement("div");
    host.append(inner);
    const a = logo();
    inner.append(a);
    await flush();
    expect(a.getAttribute("aria-label")).toBe(ATTRIBUTION_LABEL);
    stop();
    const b = logo();
    inner.append(b);
    await flush();
    expect(b.hasAttribute("aria-label")).toBe(false);
  });
});
