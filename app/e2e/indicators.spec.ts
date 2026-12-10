/**
 * Indicators by keyboard only on the seeded DEMO 30m dataset: open the menu, add SMA and
 * RSI, read the legend, remove RSI, see OBV's volume state, reload and find the selection
 * restored. DEMO has one bar with no volume and one with zero volume, so OBV is flagged,
 * not wholly "no volume".
 */

import { expect, type Locator, type Page, test } from "@playwright/test";

/** Press Tab until `target` has focus; fails after `max` presses. */
async function tabTo(page: Page, target: Locator, max = 25): Promise<void> {
  for (let i = 0; i < max; i++) {
    if (await target.evaluate((el) => el === document.activeElement)) return;
    await page.keyboard.press("Tab");
  }
  await expect(target).toBeFocused();
}

/** The focused element shows a ring: keyboard focus, a drawn outline of some width. */
async function expectRing(target: Locator): Promise<void> {
  await expect(target).toBeFocused();
  const ring = await target.evaluate((el) => {
    const s = getComputedStyle(el);
    return {
      visible: el.matches(":focus-visible"),
      width: parseFloat(s.outlineWidth),
      style: s.outlineStyle,
    };
  });
  expect(ring.visible).toBe(true);
  expect(ring.style).not.toBe("none");
  expect(ring.width).toBeGreaterThan(0);
}

async function openDemo(page: Page, tf: string): Promise<Locator> {
  await page.getByRole("button", { name: "Asset" }).click();
  await page.getByRole("button", { name: /^Instrument: / }).click();
  await page.getByRole("menuitem", { name: /^DEMO/ }).click();
  await expect(
    page.getByRole("button", { name: /^Instrument: DEMO/ }),
  ).toBeVisible();
  await page.getByRole("button", { name: /^Timeframe: / }).click();
  await page.getByRole("menuitemradio", { name: tf, exact: true }).click();
  await expect(
    page.getByRole("button", { name: `Timeframe: ${tf}` }),
  ).toBeVisible();
  const chart = page.getByTestId("price-chart");
  await expect(chart.locator("canvas").first()).toBeVisible();
  return chart;
}

test.beforeEach(async ({ page }) => {
  await page.goto("/");
});

/** Move through an open menu with ArrowDown until `item` has focus (keyboard only). */
async function arrowTo(page: Page, item: Locator, max = 40): Promise<void> {
  const where = () =>
    page.evaluate(() => {
      const el = document.activeElement;
      return `${el?.getAttribute("aria-label") ?? ""}|${el?.textContent ?? ""}`;
    });
  for (let i = 0; i < max; i++) {
    if (await item.evaluate((el) => el === document.activeElement)) return;
    const before = await where();
    await page.keyboard.press("ArrowDown");
    // The focus move lands a tick later; wait for it before looking again.
    await expect.poll(where).not.toBe(before);
  }
  await expect(item).toBeFocused();
}

test("indicators: add, read, remove and restore by keyboard", async ({
  page,
}) => {
  const chart = await openDemo(page, "30m");
  const legend = page.getByRole("group", { name: "Indicators" });
  const menu = page.getByRole("menu");

  const trigger = page.getByRole("button", { name: /^Indicators/ });
  await tabTo(page, trigger, 40);
  await expectRing(trigger);
  await page.keyboard.press("Enter");
  await expect(menu).toBeVisible();

  // Add SMA with Enter on its item; the menu closes and gives focus back.
  await arrowTo(
    page,
    menu.getByRole("menuitem", { name: /^Simple moving average/ }),
  );
  await expect(
    menu.getByRole("menuitem", { name: /^Simple moving average/ }),
  ).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(menu).toBeHidden();
  await expect(legend).toContainText("Simple moving average");
  await expectRing(trigger);

  // Add RSI.
  await page.keyboard.press("Enter");
  await arrowTo(
    page,
    menu.getByRole("menuitem", { name: /^Relative strength index/ }),
  );
  await page.keyboard.press("Enter");
  await expect(legend).toContainText("Relative strength index");
  await expect(legend).toContainText("Simple moving average");

  // Remove RSI by keyboard.
  await expectRing(trigger);
  await page.keyboard.press("Enter");
  const remove = menu.getByRole("menuitem", {
    name: /^Remove Relative strength index/,
  });
  await arrowTo(page, remove);
  await expect(remove).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(legend).not.toContainText("Relative strength index");
  await expect(legend).toContainText("Simple moving average");

  // OBV on the DEMO range: not wholly without volume, so it is drawn with a value, and the
  // legend counts the flagged bars.
  await expectRing(trigger);
  await page.keyboard.press("Enter");
  await expect(menu).toBeVisible();
  await arrowTo(
    page,
    menu.getByRole("menuitem", { name: /^On-balance volume/ }),
  );
  await page.keyboard.press("Enter");
  await expect(legend).toContainText("On-balance volume");
  const obv = legend.locator(".q-ind-item", { hasText: "On-balance volume" });
  await expect(obv).not.toHaveAttribute("data-state", "no-volume");
  await expect(obv).not.toContainText("No volume for this range");
  await expect(obv.locator(".q-ind-value")).toHaveText(/\d/);
  await expect(legend).toContainText(/\d+ flagged bars?/);

  // Ichimoku: its legend says the projection past the last bar is not drawn; removing it
  // takes the note away.
  await page.keyboard.press("Enter");
  await arrowTo(page, menu.getByRole("menuitem", { name: /^Ichimoku/ }));
  await page.keyboard.press("Enter");
  await expect(legend).toContainText("Ichimoku");
  await expect(legend).toContainText(
    "projection beyond the last bar not drawn",
  );
  await expectRing(trigger);
  await page.keyboard.press("Enter");
  const removeIchimoku = menu.getByRole("menuitem", {
    name: /^Remove Ichimoku/,
  });
  await arrowTo(page, removeIchimoku);
  await page.keyboard.press("Enter");
  await expect(legend).not.toContainText("Ichimoku");
  await expect(legend).not.toContainText("projection beyond the last bar");

  // Breakout participation: added by keyboard, named in the legend.
  await expectRing(trigger);
  await page.keyboard.press("Enter");
  await expect(menu).toBeVisible();
  await arrowTo(
    page,
    menu.getByRole("menuitem", { name: /^Breakout participation/ }),
  );
  await page.keyboard.press("Enter");
  await expect(legend).toContainText("Breakout participation");
  // The readout is words, not a colour or an arrow: "breakout up/down, relative volume
  // 2.3×" at a breakout bar, a dash at any other.
  await expect(
    legend.locator(".q-ind-item", { hasText: "Breakout participation" }),
  ).toHaveText(
    /Breakout participation.*(breakout (up|down), relative volume (\d+\.\d×|\u2014)|\u2014)/s,
  );
  await expectRing(trigger);

  // Statistics tab by keyboard: its wording says breakouts are past behaviour, not a signal.
  const drawerToggle = page.getByRole("button", { name: /^Insights/ });
  if ((await drawerToggle.getAttribute("aria-expanded")) !== "true")
    await drawerToggle.click();
  const statsTab = page.getByRole("tab", { name: "Statistics" });
  await page.getByRole("tab", { name: "Evidence" }).focus();
  await page.keyboard.press("ArrowRight");
  await expect(statsTab).toBeFocused();
  await expect(statsTab).toHaveAttribute("aria-selected", "true");
  const panel = page.getByRole("tabpanel", { name: "Statistics" });
  await expect(panel).toContainText(
    "evidence of past behaviour, not a forecast",
  );
  await expect(panel.getByRole("table", { name: /histogram/i })).toBeVisible();
  await page.keyboard.press("Home");
  await expect(page.getByRole("tab", { name: "Evidence" })).toHaveAttribute(
    "aria-selected",
    "true",
  );

  // Swing pivots by keyboard, then the Structure toggle: the legend names the indicator,
  // and the Structure, Timeframes and Relationships tabs answer in words (never a score or a direction).
  await tabTo(page, trigger, 40);
  await page.keyboard.press("Enter");
  await expect(menu).toBeVisible();
  await arrowTo(page, menu.getByRole("menuitem", { name: /^Swing pivots/ }));
  await page.keyboard.press("Enter");
  await expect(legend).toContainText("Swing pivots");
  const structure = page.getByRole("button", { name: "Structure" });
  await tabTo(page, structure, 40);
  await expect(structure).toHaveAttribute("aria-pressed", "false");
  await page.keyboard.press("Space");
  await expect(structure).toHaveAttribute("aria-pressed", "true");
  // The Patterns toggle is the next stop after Structure, and works from the keyboard too.
  const patternsToggle = page.getByRole("button", { name: "Patterns" });
  await tabTo(page, patternsToggle, 4);
  await expect(patternsToggle).toHaveAttribute("aria-pressed", "false");
  await page.keyboard.press("Space");
  await expect(patternsToggle).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("tab", { name: "Evidence" }).focus();
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("ArrowRight");
  const structureTab = page.getByRole("tab", { name: "Structure" });
  await expect(structureTab).toBeFocused();
  await expect(structureTab).toHaveAttribute("aria-selected", "true");
  const structurePanel = page.getByRole("tabpanel", { name: "Structure" });
  await expect(structurePanel).toContainText(/pivot highs? and .* pivot lows?/);
  await expect(structurePanel).toContainText(
    /not a forecast|No levels met the touch rule/,
  );
  // Patterns: the section's heading, then either the tables or the empty sentence (what the
  // demo bars hold is not the test's business), always with the rules in words.
  await expect(
    structurePanel.getByRole("heading", { name: "Patterns", exact: true }),
  ).toBeVisible();
  await expect(
    structurePanel.getByRole("region", { name: "Patterns", exact: true }),
  ).toContainText(
    /not a forecast|No chart patterns met the rules in this range/,
  );
  await expect(
    structurePanel.getByRole("heading", { name: "How patterns are found" }),
  ).toBeVisible();
  // One switch per kind, in named groups, all on until the user turns some off; each is a
  // checkbox reached with Tab and switched with Space, and the next request leaves it out.
  await expect(
    structurePanel.getByRole("heading", { name: "Pattern kinds" }),
  ).toBeVisible();
  await expect(structurePanel.getByRole("checkbox")).toHaveCount(13);
  const flag = structurePanel.getByRole("checkbox", { name: "Flag" });
  await expect(flag).toBeChecked();
  await structureTab.focus();
  await tabTo(page, flag, 80);
  await expectRing(flag);
  const withoutFlag = page.waitForRequest((r) => {
    const body = r.postDataJSON() as { kinds?: string[] } | null;
    return (
      r.url().includes("/analysis/patterns") &&
      Array.isArray(body?.kinds) &&
      body.kinds.length === 12 &&
      !body.kinds.includes("flag")
    );
  });
  await page.keyboard.press("Space");
  await expect(flag).not.toBeChecked();
  await withoutFlag;
  // A group's None button, from the keyboard, switches its kinds off together.
  const noneFlags = structurePanel.getByRole("button", {
    name: "Switch off all: Flags and pennants",
  });
  await page.keyboard.press("Shift+Tab"); // the group's None sits just before its checkboxes
  await expect(noneFlags).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(
    structurePanel
      .getByRole("group", { name: "Flags and pennants" })
      .getByRole("checkbox", { checked: true }),
  ).toHaveCount(0);
  await expect(structurePanel.getByRole("checkbox")).toHaveCount(13);
  await structureTab.focus();
  await page.keyboard.press("ArrowRight");
  const timeframesTab = page.getByRole("tab", { name: "Timeframes" });
  await expect(timeframesTab).toBeFocused();
  const timeframesPanel = page.getByRole("tabpanel", { name: "Timeframes" });
  await expect(
    timeframesPanel.getByRole("table", { name: "Timeframes" }),
  ).toBeVisible();
  await expect(
    timeframesPanel.getByRole("columnheader", { name: /score|direction/i }),
  ).toHaveCount(0);
  // Relationships is the next stop: with nothing chosen it says what to pick and
  // calculates nothing (no tables). The picker itself is covered by the unit tests.
  await page.keyboard.press("ArrowRight");
  const relationshipsTab = page.getByRole("tab", { name: "Relationships" });
  await expect(relationshipsTab).toBeFocused();
  await expect(relationshipsTab).toHaveAttribute("aria-selected", "true");
  const relationshipsPanel = page.getByRole("tabpanel", {
    name: "Relationships",
  });
  await expect(relationshipsPanel).toContainText(
    /Choose up to 5 other instruments to compare DEMO with\. Nothing is calculated until you choose one\.|There are no other instruments to compare DEMO with/,
  );
  await expect(relationshipsPanel.getByRole("table")).toHaveCount(0);
  await page.keyboard.press("Home");
  await expect(page.getByRole("tab", { name: "Evidence" })).toHaveAttribute(
    "aria-selected",
    "true",
  );

  // Reload: the saved selection comes back for DEMO.
  await page.reload();
  await openDemo(page, "30m");
  const restored = page.getByRole("group", { name: "Indicators" });
  await expect(restored).toContainText("Simple moving average");
  await expect(restored).toContainText("On-balance volume");
  await expect(restored).not.toContainText("Relative strength index");
  await expect(chart).toBeVisible();
});
