/**
 * Keyboard-only reachability (the M6 exit check) and the seeded DEMO edge states, against
 * the dev-web harness. The DEMO datasets come from `make seed-dev`: 30m from
 * app/scripts/fixtures/demo_30m.csv (one missing bar, one zero-volume bar, one bar with no
 * volume) and the regular-hours 1h bars derived from it.
 */

import { expect, type Locator, type Page, test } from "@playwright/test";

import { openScreen, settingsTabs } from "./navigation";

const SCREENS = [
  "Dashboard",
  "Asset",
  "Watchlists",
  "Scanner",
  "Research",
  "Forecast Lab",
  "Settings",
] as const;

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

test("every screen reachable by keyboard only", async ({ page }) => {
  const rail = page.getByRole("toolbar", { name: "Screens" });
  const title = page.getByRole("heading", { level: 1 });
  const main = page.getByRole("main");

  // Tab enters the rail on the current screen; the arrows reach every item, ring and all.
  await page.keyboard.press("Tab");
  for (const [i, name] of SCREENS.entries()) {
    if (i > 0) await page.keyboard.press("ArrowDown");
    await expectRing(rail.getByRole("button", { name }));
  }
  await page.keyboard.press("ArrowDown"); // wraps
  await expectRing(rail.getByRole("button", { name: "Dashboard" }));

  // Each screen's primary control, reached with Tab from the rail.
  const primary: Record<(typeof SCREENS)[number], Locator> = {
    // With watchlists the first control is a row of the markets table; without, the
    // empty state's next action. Either way: the first Tab stop in the screen.
    Dashboard: main.locator(":is(button, [tabindex='0'], a[href])").first(),
    Asset: page.getByRole("button", { name: /^Instrument: / }),
    Watchlists: page.getByRole("button", { name: "New list" }),
    Scanner: page.getByLabel("Preset"),
    Research: page.getByRole("button", { name: "New conversation" }),
    "Forecast Lab": page.getByRole("combobox", { name: "Asset" }),
    Settings: settingsTabs(page).getByRole("tab", { name: "Settings" }),
  };
  for (const name of SCREENS) {
    const item = rail.getByRole("button", { name });
    await item.focus();
    await page.keyboard.press("Enter");
    await expect(title).toHaveText(name);
    await expect(item).toHaveAttribute("aria-current", "page");
    await tabTo(page, primary[name]);
    await expectRing(primary[name]);
  }

  // The parent tabs activate with Enter and keep their own keyboard group.
  const sections = settingsTabs(page);
  for (const name of ["Models", "System", "Data"]) {
    await page.keyboard.press("ArrowRight");
    const tab = sections.getByRole("tab", { name, exact: true });
    await expectRing(tab);
    await expect(tab).toHaveAttribute("aria-selected", "false");
    await page.keyboard.press("Enter");
    await expect(tab).toHaveAttribute("aria-selected", "true");
  }

  // Data's inner tabs have their own arrows.

  const providers = page.getByRole("tab", { name: "Providers" });
  await providers.focus();
  for (const tab of ["Sync jobs", "Import", "Export", "Coverage", "Issues"]) {
    await page.keyboard.press("ArrowRight");
    await expectRing(page.getByRole("tab", { name: tab }));
  }
});

test("rth_only disables extended toggle with engine hint", async ({ page }) => {
  await openDemo(page, "1h");
  const hint = "Extended hours are available on 30m and shorter timeframes.";
  const toggle = page.getByRole("button", { name: "Extended hours" });
  await expect(toggle).toHaveAttribute("aria-pressed", "false");

  // Ask for extended hours by keyboard: the engine refuses (bars.rth_only), the chart
  // stays on regular hours and the toggle locks with the engine's hint.
  await tabTo(page, toggle);
  await page.keyboard.press("Space");
  await expect(toggle).toHaveAttribute("aria-disabled", "true");
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  await expect(toggle).toHaveAccessibleDescription(hint);
  await expect(page.getByTestId("price-chart")).toHaveAttribute(
    "aria-label",
    /^Price chart, \d+ bars$/,
  );
  // The lock keeps the keyboard where it was: the toggle still holds focus.
  await expectRing(toggle);
  // Its tooltip says why, and the description survives the tooltip opening.
  await expect(page.getByRole("tooltip")).toHaveText(hint);
  await expect(toggle).toHaveAccessibleDescription(hint);
});

test("gap band and missing-volume band render on DEMO", async ({ page }) => {
  const chart = await openDemo(page, "30m");
  await expect(chart).toHaveAttribute("aria-label", "Price chart, 38 bars");

  // The bands are canvas paint: find amber-tinted columns along the top of the price pane
  // (above the candles), where the background is otherwise plain Night. The chart repaints
  // once the bundled font has loaded, so look until the paint has settled.
  const findBands = () =>
    chart.evaluate((host) => {
      const canvases = [...host.querySelectorAll("canvas")];
      const pane = canvases
        .filter((c) => c.width > 0 && c.height > 0)
        .sort((a, b) => b.width * b.height - a.width * a.height)[0];
      if (!pane) return [];
      const ctx = pane.getContext("2d");
      if (!ctx) return [];
      const row = ctx.getImageData(0, 4, pane.width, 1).data;
      const scale = pane.width / pane.getBoundingClientRect().width;
      const runs: { from: number; to: number }[] = [];
      let from = -1;
      for (let x = 0; x <= pane.width; x++) {
        const i = x * 4;
        const r = row[i] ?? 0;
        const g = row[i + 1] ?? 0;
        const b = row[i + 2] ?? 0;
        const amber = x < pane.width && r > b + 6 && g > b + 3;
        if (amber && from < 0) from = x;
        else if (!amber && from >= 0) {
          runs.push({ from: from / scale, to: (x - 1) / scale });
          from = -1;
        }
      }
      const box = pane.getBoundingClientRect();
      return runs
        .filter((r) => r.to - r.from >= 2) // a band is a bar wide; a dash is a hairline
        .map((r) => ({ x: box.left + (r.from + r.to) / 2, y: box.top + 40 }));
    });
  await expect.poll(async () => (await findBands()).length).toBe(2);
  const bands = await findBands();

  // Hovering each band names its flag in the legend.
  const flags = page.locator(".q-legend-flags");
  const seen: string[] = [];
  for (const { x, y } of bands) {
    await page.mouse.move(x, y);
    await expect(flags).toBeVisible();
    seen.push((await flags.textContent()) ?? "");
  }
  expect(seen.join(" | ")).toMatch(/gap/i);
  expect(seen.join(" | ")).toMatch(/volume/i);

  // The Evidence drawer lists the same issues, the zero-volume bar among them.
  const issues = page
    .getByRole("complementary", { name: "Insights" })
    .getByRole("list", { name: "Issues" });
  for (const kind of [/^Gap/, /^Missing volume/, /^Zero volume/])
    await expect(
      issues.getByRole("listitem").filter({ hasText: kind }).first(),
    ).toBeVisible();
});

test("a confirmation traps focus, gives it back on Escape, and a delete moves it on", async ({
  page,
}) => {
  const rail = page.getByRole("toolbar", { name: "Screens" });
  const item = rail.getByRole("button", { name: "Watchlists" });
  await item.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(
    "Watchlists",
  );

  // A list of its own, made by keyboard, so the shared dev data is left as it was.
  const name = `Keys ${String(Date.now())}`;
  const newList = page.getByRole("button", { name: "New list" });
  await tabTo(page, newList);
  await page.keyboard.press("Enter");
  await page.keyboard.type(name);
  await page.keyboard.press("Enter");
  const pick = page.getByRole("button", { name, exact: true });
  await expect(pick).toBeVisible();
  await pick.focus();

  // Delete opens the confirmation; Cancel comes first and holds focus.
  await page.keyboard.press("Delete");
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
  // Tab and Shift+Tab never leave the dialog.
  for (const key of [
    "Tab",
    "Tab",
    "Tab",
    "Shift+Tab",
    "Shift+Tab",
    "Shift+Tab",
  ]) {
    await page.keyboard.press(key);
    expect(
      await dialog.evaluate((d) => d.contains(document.activeElement)),
    ).toBe(true);
  }
  // Escape closes it and gives focus back to the list it was opened from.
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expectRing(pick);

  // Confirmed by keyboard: the list goes, and focus goes to a neighbour or the heading,
  // never to the page body.
  await page.keyboard.press("Delete");
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(
    dialog.getByRole("button", { name: `Delete ${name}` }),
  ).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(dialog).toBeHidden();
  await expect(pick).toHaveCount(0);
  const landed = await page.evaluate(() => {
    const el = document.activeElement;
    return el === null || el === document.body
      ? "body"
      : el.classList.contains("q-wl-side-title")
        ? "heading"
        : el.classList.contains("q-wl-pick")
          ? "list"
          : el.tagName;
  });
  expect(["heading", "list"]).toContain(landed);
});

test("the import wizard runs by keyboard only", async ({ page }) => {
  const rail = page.getByRole("toolbar", { name: "Screens" });
  const item = rail.getByRole("button", { name: "Settings" });
  await item.focus();
  await page.keyboard.press("Enter");
  const firstTab = settingsTabs(page).getByRole("tab", { name: "Settings" });
  await tabTo(page, firstTab);
  await page.keyboard.press("End");
  await expectRing(settingsTabs(page).getByRole("tab", { name: "Logs" }));
  await page.keyboard.press("ArrowLeft");
  await expectRing(settingsTabs(page).getByRole("tab", { name: "Data" }));
  await page.keyboard.press("Enter");
  const providers = page.getByRole("tab", { name: "Providers" });
  await tabTo(page, providers);
  await page.keyboard.press("ArrowRight");
  await expectRing(page.getByRole("tab", { name: "Sync jobs" }));
  await page.keyboard.press("ArrowRight");
  const importTab = page.getByRole("tab", { name: "Import" });
  await expect(importTab).toBeFocused();
  await page.keyboard.press("Enter");

  // 1. File: type the path, Enter previews.
  const path = page.getByRole("textbox", { name: "File path" });
  await tabTo(page, path);
  await page.keyboard.type(
    new URL("../scripts/fixtures/demo_30m.csv", import.meta.url).pathname,
  );
  await page.keyboard.press("Enter");

  // 2. Preview: the heading takes focus; the zone, instrument and timeframe by keys.
  const preview = page.getByRole("heading", { name: /^Preview of / });
  await expect(preview).toBeFocused();
  const zone = page.getByRole("combobox", { name: "Time zone of the file" });
  await tabTo(page, zone, 40);
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.type("America/New_York");
  const instrument = page.getByRole("combobox", { name: "Instrument" });
  await tabTo(page, instrument);
  await page.keyboard.type("DEMO");
  await expect(instrument).toHaveValue(/^\d+$/);
  const tf = page.getByRole("combobox", { name: "Timeframe" });
  await tabTo(page, tf);
  await page.keyboard.type("30m");
  await expect(tf).toHaveValue("30m");
  const check = page.getByRole("button", { name: "Check the file" });
  await tabTo(page, check);
  await expectRing(check);
  await page.keyboard.press("Enter");

  // 3. Check: the report waits for the explicit click; cancel it by keyboard instead, so
  // the shared DEMO data is left as it was.
  await expect(
    page.getByRole("button", { name: /^Import [\d,]+ rows?$/ }),
  ).toBeVisible({ timeout: 15_000 });
  const cancel = page.getByRole("button", { name: "Cancel import" });
  await tabTo(page, cancel);
  await expectRing(cancel);
  await page.keyboard.press("Enter");
  await expect(page.getByText(/Nothing was saved/)).toBeVisible();
});

test("the chart attribution link has a name", async ({ page }) => {
  const chart = await openDemo(page, "30m");
  await expect(
    chart.getByRole("link", { name: "TradingView Lightweight Charts" }),
  ).toHaveCount(1);
  await openScreen(page, "System");
  await expect(
    page.getByRole("link", { name: "TradingView Lightweight Charts" }),
  ).toHaveCount(1);
});

test("the scanner runs a preset on the seeded data and says why DEMO was skipped", async ({
  page,
}) => {
  const rail = page.getByRole("toolbar", { name: "Screens" });
  await rail.getByRole("button", { name: "Scanner" }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Scanner");

  await page.getByLabel("Preset").selectOption({ label: "Unusual volume" });
  await expect(
    page.getByRole("group", { name: "Condition 1" }).getByLabel("Value"),
  ).toHaveValue("2");
  await page.getByLabel("Timeframe").selectOption("30m");
  await page.getByRole("button", { name: "Run scan" }).click();

  // The seeded DEMO 30m dataset has fewer than the 60 bars a scan needs, so the run
  // finishes with no rows and says which instrument was skipped and why. (A result row's
  // Open button is covered in the screen's unit tests: no seeded dataset is long enough.)
  await expect(page.getByText(/values are as of then/)).toBeVisible();
  await expect(page.getByText("Nothing matched")).toBeVisible();
  await page.getByText(/\d+ skipped/).click();
  // The engine's own sentence, word for word, on DEMO's own list item.
  await expect(
    page.getByRole("listitem").filter({
      hasText: /^DEMO: Only \d+ 30m bars; at least 60 are needed\.$/,
    }),
  ).toBeVisible();
});
