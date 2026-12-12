import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// jsdom applies no layout, so the dashboard's spacing rules are pinned in the stylesheet.
const css = readFileSync(new URL("./dashboard.css", import.meta.url), "utf8");

const shared = readFileSync(
  new URL("../../design/workspace.css", import.meta.url),
  "utf8",
);

function rule(selector: string, stylesheet = css): string {
  const at = stylesheet.indexOf(`\n${selector} {`);
  expect(at, selector).toBeGreaterThanOrEqual(0);
  return stylesheet.slice(at, stylesheet.indexOf("}", at));
}

describe("dashboard layout", () => {
  it("rows centre their text and leave room above and below it", () => {
    // Baseline alignment with no vertical padding sat Geist's text on the row's top edge.
    const row = rule(".q-dash-row");
    expect(row).toContain("align-items: center");
    expect(row).not.toContain("align-items: baseline");
    const min = /min-height:\s*(\d+)px/.exec(row);
    expect(Number(min?.[1])).toBeGreaterThanOrEqual(40);
  });

  it("the symbol column fits the longest symbol instead of a fixed 72px", () => {
    const row = rule(".q-dash-row");
    expect(row).not.toMatch(/grid-template-columns:\s*72px/);
    expect(row).toContain("var(--q-dash-symbol-w");
  });

  it("each section is a card", () => {
    const section = rule(".q-workspace-panel", shared);
    expect(section).toContain("border-radius: var(--q-radius)");
    expect(section).toContain("box-shadow: var(--q-elev-card)");
    expect(section).not.toContain("border-bottom");
  });

  it("headings read as titles, not captions", () => {
    const heading = rule(".q-workspace-heading", shared);
    expect(heading).toContain("font-size: var(--q-text-16)");
    expect(heading).toContain("color: var(--q-snow)");
  });
});
