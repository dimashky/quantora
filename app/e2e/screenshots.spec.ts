/**
 * Design-gate screenshots (docs/design/<screen>-{dark,daylight}.png), 1440x900, against
 * the dev-web harness. Not part of `make e2e`: run with
 *   QUANTORA_SCREENSHOTS=1 pnpm -C app exec playwright test screenshots
 * and, for onboarding (a fresh data folder),
 *   QUANTORA_SCREENSHOTS=1 QUANTORA_HARNESS_DATA=onboarding pnpm -C app exec playwright test screenshots
 *
 * The System monitor collects live metrics first, so its memory chart shows a real line:
 * QUANTORA_SAMPLE_SECONDS (default 240) sets how long; both themes share one collection.
 */

import path from "node:path";

import { expect, type Page, test } from "@playwright/test";

const OUT = path.resolve(import.meta.dirname, "../../docs/design");
const THEMES = ["dark", "daylight"] as const;
const ONBOARDING = process.env.QUANTORA_HARNESS_DATA === "onboarding";

test.skip(!process.env.QUANTORA_SCREENSHOTS, "screenshots run on request");
test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });

/**
 * The theme comes from the engine's settings (re-applied as they load), so the rail
 * screens switch it the way a user does, in Settings; `restoreDark` puts it back.
 */
async function switchTheme(
  page: Page,
  theme: (typeof THEMES)[number],
): Promise<void> {
  await openScreen(page, "Settings");
  await page
    .getByRole("radiogroup", { name: "Theme" })
    .getByRole("radio", { name: theme === "dark" ? "Dark" : "Daylight" })
    .click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
}

async function restoreDark(page: Page): Promise<void> {
  await switchTheme(page, "dark");
}

async function openScreen(page: Page, name: string): Promise<void> {
  await page
    .getByRole("toolbar", { name: "Screens" })
    .getByRole("button", { name })
    .click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
}

/** For each theme: switch, reopen the screen (`show`), let it settle, shoot. */
async function shoot(
  page: Page,
  name: string,
  show: () => Promise<void>,
): Promise<void> {
  try {
    for (const theme of THEMES) {
      await switchTheme(page, theme);
      await show();
      await page.waitForTimeout(600);
      await page.mouse.move(1430, 890); // no hover state
      await page.screenshot({ path: `${OUT}/${name}-${theme}.png` });
    }
  } finally {
    await restoreDark(page);
  }
}

test.describe("first run", () => {
  test.skip(!ONBOARDING, "onboarding needs the fresh folder");

  test("onboarding, dark and daylight", async ({ page }) => {
    await page.goto("/");
    const title = page.getByRole("heading", { level: 2 });
    await expect(title).toHaveText("Welcome");
    await page.getByRole("button", { name: "Next" }).click();
    await expect(title).toHaveText("Network mode");
    // Onboarding has no Settings screen: the theme is set on the page once the settings
    // have loaded (nothing re-applies them on this step).
    await page.waitForTimeout(800);
    for (const theme of THEMES) {
      await page.evaluate((t) => {
        document.documentElement.dataset.theme = t;
      }, theme);
      await page.waitForTimeout(300);
      await page.mouse.move(1430, 890);
      await page.screenshot({ path: `${OUT}/onboarding-${theme}.png` });
    }
  });
});

test.describe("rail screens", () => {
  test.skip(ONBOARDING, "the rail screens need the seeded folder");

  test("asset workspace, dark and daylight", async ({ page }) => {
    await page.goto("/");
    try {
      for (const theme of THEMES) {
        await switchTheme(page, theme);
        await openScreen(page, "Asset");
        const chart = page.getByTestId("price-chart");
        await expect(chart.locator("canvas").first()).toBeVisible();
        await page.getByRole("button", { name: /Timeframe:/ }).click();
        await page.getByRole("menuitemradio", { name: "1h" }).click();
        await expect(chart).toHaveAttribute(
          "aria-label",
          "Price chart, 5000 bars",
        );
        // The drawer is open by default.
        await expect(
          page
            .getByRole("list", { name: "Issues" })
            .getByRole("listitem")
            .first(),
        ).toBeVisible();
        // The drawer spring has settled; hover an outlier so the legend shows its flag.
        await page.waitForTimeout(600);
        await page.mouse.move(930, 470);
        await page.waitForTimeout(150);
        await page.screenshot({ path: `${OUT}/asset-${theme}.png` });
      }
    } finally {
      await restoreDark(page);
    }
  });

  const SAMPLE_SECONDS = Number(process.env.QUANTORA_SAMPLE_SECONDS ?? "240");

  test("system monitor, dark and daylight", async ({ page }) => {
    test.setTimeout((SAMPLE_SECONDS + 60) * 1000);
    await page.goto("/");
    await openScreen(page, "System");
    await expect(
      page.getByTestId("memory-chart").locator("canvas").first(),
    ).toBeVisible();
    await expect(page.getByRole("table", { name: "Egress log" })).toBeVisible();
    await page.waitForTimeout(SAMPLE_SECONDS * 1000);
    await shoot(page, "system", async () => {
      await openScreen(page, "System");
      // The chart repaints on the next metrics feed (at most a second away).
      await page.waitForTimeout(2500);
    });
  });

  test("watchlists and dashboard, dark and daylight", async ({ page }) => {
    test.setTimeout(120_000);
    // A list of the seeded symbols for the shots, removed again at the end.
    const name = "Core";
    await page.goto("/");
    await openScreen(page, "Watchlists");
    const remove = async () => {
      await page.getByRole("button", { name, exact: true }).hover();
      await page.getByRole("button", { name: `Delete list ${name}` }).click();
      await page
        .getByRole("alertdialog")
        .getByRole("button", { name: `Delete ${name}` })
        .click();
      await expect(page.getByRole("button", { name, exact: true })).toHaveCount(
        0,
      );
    };
    // A run cut short may have left the list behind.
    await page.waitForTimeout(500);
    if ((await page.getByRole("button", { name, exact: true }).count()) > 0)
      await remove();
    await page.getByRole("button", { name: "New list" }).click();
    await page.getByRole("textbox", { name: "New list name" }).fill(name);
    await page.keyboard.press("Enter");
    const list = page.getByRole("button", { name, exact: true });
    await expect(list).toBeVisible();
    try {
      await list.click();
      await page.getByRole("button", { name: "Add a symbol" }).first().click();
      const dialog = page.getByRole("dialog", { name: "Add a symbol" });
      // DEMO is not in a provider's saved symbol list, so the watchlist cannot take it.
      for (const symbol of ["BTCUSDT", "ETHUSDT"]) {
        await dialog
          .getByRole("combobox", { name: "Search symbols" })
          .fill(symbol);
        await dialog
          .getByRole("option", { name: new RegExp(`^${symbol},`) })
          .click();
        await expect(dialog.getByRole("status")).toHaveText(
          `Added ${symbol} to ${name}.`,
        );
      }
      await dialog.getByRole("button", { name: "Done" }).click();
      await expect(page.getByRole("row", { name: /^ETHUSDT,/ })).toBeVisible();
      await shoot(page, "watchlists", async () => {
        await openScreen(page, "Watchlists");
        await page.getByRole("button", { name, exact: true }).click();
        await expect(
          page.getByRole("row", { name: /^ETHUSDT,/ }),
        ).toBeVisible();
      });
      await shoot(page, "dashboard", async () => {
        await openScreen(page, "Dashboard");
        await expect(
          page.getByRole("region", { name: "Markets you follow" }),
        ).toBeVisible();
      });
    } finally {
      await openScreen(page, "Watchlists");
      await remove();
    }
  });

  test("data coverage, dark and daylight", async ({ page }) => {
    await page.goto("/");
    await shoot(page, "data", async () => {
      await openScreen(page, "Data");
      await page.getByRole("tab", { name: "Coverage" }).click();
      await expect(
        page.getByRole("grid", { name: "Coverage" }).getByRole("row").nth(1),
      ).toBeVisible();
    });
  });

  test("settings, dark and daylight", async ({ page }) => {
    await page.goto("/");
    await shoot(page, "settings", async () => {
      await openScreen(page, "Settings");
    });
  });
});
