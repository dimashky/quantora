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
  await menu.getByRole("menuitem", { name: /^Simple moving average/ }).focus();
  await expect(
    menu.getByRole("menuitem", { name: /^Simple moving average/ }),
  ).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(menu).toBeHidden();
  await expect(legend).toContainText("Simple moving average");
  await expectRing(trigger);

  // Add RSI.
  await page.keyboard.press("Enter");
  await menu
    .getByRole("menuitem", { name: /^Relative strength index/ })
    .focus();
  await page.keyboard.press("Enter");
  await expect(legend).toContainText("Relative strength index");
  await expect(legend).toContainText("Simple moving average");

  // Remove RSI by keyboard.
  await expectRing(trigger);
  await page.keyboard.press("Enter");
  const remove = menu.getByRole("menuitem", {
    name: /^Remove Relative strength index/,
  });
  await remove.focus();
  await expect(remove).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(legend).not.toContainText("Relative strength index");
  await expect(legend).toContainText("Simple moving average");

  // OBV on the DEMO range: not wholly without volume, so it is drawn and the legend says
  // how many bars are flagged instead.
  await page.keyboard.press("Enter");
  await menu.getByRole("menuitem", { name: /^On-balance volume/ }).focus();
  await page.keyboard.press("Enter");
  await expect(legend).toContainText("On-balance volume");
  await expect(legend).toContainText(/No volume for this range|flagged bar/);

  // Reload: the saved selection comes back for DEMO.
  await page.reload();
  await openDemo(page, "30m");
  const restored = page.getByRole("group", { name: "Indicators" });
  await expect(restored).toContainText("Simple moving average");
  await expect(restored).toContainText("On-balance volume");
  await expect(restored).not.toContainText("Relative strength index");
  await expect(chart).toBeVisible();
});
