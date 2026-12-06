/**
 * Smoke tests against the dev-web harness: a real engine on `.dev-data`, Vite on
 * localhost:1420. Run with `make e2e` (seed first with `make seed-dev` for the data checks).
 */

import path from "node:path";

import { expect, type Page, test } from "@playwright/test";

/**
 * The open dataset's stored bar count, from the Evidence drawer. A re-run of `make
 * seed-dev` syncs BTCUSDT 1h on to the present, so the count is read rather than fixed.
 */
async function storedBars(page: Page): Promise<number> {
  const text = await page
    .getByRole("complementary", { name: "Evidence" })
    .getByText(/^[\d,]+ bars$/)
    .first()
    .textContent();
  return Number((text ?? "").replace(/[^\d]/g, ""));
}

test.beforeEach(async ({ page }) => {
  await page.goto("/");
});

test("the shell renders", async ({ page }) => {
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
  await expect(
    page.getByRole("heading", { level: 1, name: "Dashboard" }),
  ).toBeVisible();
  await expect(page.getByRole("contentinfo", { name: "Status" })).toBeVisible();
});

test("the status bar shows Offline from the live engine", async ({ page }) => {
  const status = page.getByRole("contentinfo", { name: "Status" });
  await expect(status.getByText("Offline", { exact: true })).toBeVisible();
  await expect(status.getByText("Last known")).toHaveCount(0);
});

test("the rail is navigable by keyboard", async ({ page }) => {
  const rail = page.getByRole("toolbar", { name: "Screens" });
  const title = page.getByRole("heading", { level: 1 });

  // One Tab stop: the current screen.
  await page.keyboard.press("Tab");
  await expect(rail.getByRole("button", { name: "Dashboard" })).toBeFocused();

  await page.keyboard.press("ArrowDown");
  await expect(rail.getByRole("button", { name: "Asset" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(title).toHaveText("Asset");
  await expect(rail.getByRole("button", { name: "Asset" })).toHaveAttribute(
    "aria-current",
    "page",
  );

  await page.keyboard.press("End");
  await expect(rail.getByRole("button", { name: "Settings" })).toBeFocused();
  await page.keyboard.press("ArrowDown"); // wraps to the top
  await expect(rail.getByRole("button", { name: "Dashboard" })).toBeFocused();
  await page.keyboard.press("ArrowUp"); // and back to the bottom
  await page.keyboard.press("ArrowUp");
  await expect(rail.getByRole("button", { name: "System" })).toBeFocused();
  await page.keyboard.press("Space");
  await expect(title).toHaveText("System");
});

test.describe("asset workspace chart", () => {
  test("the chart canvas appears for BTCUSDT, with the evidence drawer", async ({
    page,
  }) => {
    const problems: string[] = [];
    page.on("console", (m) => {
      const text = m.text();
      if (/Content Security Policy|worker|bar decoder/i.test(text))
        problems.push(text);
    });
    page.on("pageerror", (e) => problems.push(e.message));

    await page.getByRole("button", { name: "Asset" }).click();
    await expect(
      page.getByRole("button", { name: /Instrument: BTCUSDT/ }),
    ).toBeVisible();
    const chart = page.getByTestId("price-chart");
    await expect(chart.locator("canvas").first()).toBeVisible();
    await expect(chart).toHaveAttribute("aria-label", /Price chart, \d+ bars/);

    // The 1h dataset holds a year of bars (over 8,000); the latest 5,000 load.
    await page.getByRole("button", { name: /Timeframe:/ }).click();
    await page.getByRole("menuitemradio", { name: "1h" }).click();
    await expect(chart).toHaveAttribute("aria-label", "Price chart, 5000 bars");

    // The drawer is open by default.
    const drawer = page.getByRole("complementary", { name: "Evidence" });
    await expect(drawer.getByText("binance", { exact: true })).toBeVisible();
    expect(await storedBars(page)).toBeGreaterThan(8000);
    await expect(
      drawer.getByText(
        "5,000 bars loaded. Scroll the chart back for older ones.",
      ),
    ).toBeVisible();
    await expect(
      drawer
        .getByRole("list", { name: "Issues" })
        .getByRole("listitem")
        .first(),
    ).toBeVisible();

    // Escape closes the drawer from inside it.
    await drawer.focus();
    await page.keyboard.press("Escape");
    await expect(drawer).toBeHidden();
    expect(problems).toEqual([]);
  });

  test("the splitters resize the drawer and the volume pane, and the layout is remembered", async ({
    page,
  }) => {
    await page.getByRole("button", { name: "Asset" }).click();
    await expect(
      page.getByTestId("price-chart").locator("canvas").first(),
    ).toBeVisible();
    const drawerSplit = page.getByRole("separator", {
      name: "Resize evidence drawer",
    });
    await drawerSplit.focus();
    await page.keyboard.press("ArrowLeft");
    await expect(drawerSplit).toHaveAttribute("aria-valuenow", "376");
    const volumeSplit = page.getByRole("separator", {
      name: "Resize volume pane",
    });
    await volumeSplit.focus();
    await page.keyboard.press("ArrowUp");
    await expect(volumeSplit).toHaveAttribute("aria-valuenow", "0.24");

    // Leaving and coming back, then a reload: the same layout.
    await page.getByRole("button", { name: "Dashboard" }).click();
    await page.getByRole("button", { name: "Asset" }).click();
    await expect(drawerSplit).toHaveAttribute("aria-valuenow", "376");
    await page.reload();
    await page.getByRole("button", { name: "Asset" }).click();
    await expect(drawerSplit).toHaveAttribute("aria-valuenow", "376");
    await expect(volumeSplit).toHaveAttribute("aria-valuenow", "0.24");
  });

  test("loading 5,000 bars keeps every main-thread task under 50 ms", async ({
    page,
  }) => {
    await page.getByRole("button", { name: "Asset" }).click();
    const chart = page.getByTestId("price-chart");
    await expect(chart.locator("canvas").first()).toBeVisible();
    // Measure from here: a switch to the 1h dataset (fetch, worker decode, chart build).
    await page.evaluate(() => {
      const w = window as unknown as { __longTasks: number[] };
      w.__longTasks = [];
      new PerformanceObserver((list) => {
        for (const e of list.getEntries()) w.__longTasks.push(e.duration);
      }).observe({ type: "longtask" });
    });
    await page.getByRole("button", { name: /Timeframe:/ }).click();
    await page.getByRole("menuitemradio", { name: "1h" }).click();
    await expect(chart).toHaveAttribute("aria-label", "Price chart, 5000 bars");
    await page.waitForTimeout(500);
    const tasks = await page.evaluate(
      () => (window as unknown as { __longTasks: number[] }).__longTasks,
    );
    console.log(
      `long tasks while loading 5,000 bars: ${JSON.stringify(tasks)}`,
    );
    expect(Math.max(0, ...tasks)).toBeLessThan(50);
  });
  test("scrolling back loads an older page without a long main-thread task", async ({
    page,
  }) => {
    await page.getByRole("button", { name: "Asset" }).click();
    const chart = page.getByTestId("price-chart");
    await expect(chart.locator("canvas").first()).toBeVisible();
    await page.getByRole("button", { name: /Timeframe:/ }).click();
    await page.getByRole("menuitemradio", { name: "1h" }).click();
    await expect(chart).toHaveAttribute("aria-label", "Price chart, 5000 bars");
    const total = await storedBars(page);
    expect(total).toBeGreaterThan(5000);
    expect(total).toBeLessThanOrEqual(10_000);

    const box = await chart.boundingBox();
    if (!box) throw new Error("no chart box");
    const y = box.y + box.height * 0.4;
    // Zoom out so a few drags cover the 5,000 bars.
    await page.mouse.move(box.x + box.width / 2, y);
    for (let i = 0; i < 12; i++) await page.mouse.wheel(0, 400);
    await expect(chart).toHaveAttribute("data-first-visible-ts", /\d+/);
    const before = Number(await chart.getAttribute("data-first-visible-ts"));

    await page.evaluate(() => {
      const w = window as unknown as { __longTasks: number[] };
      w.__longTasks = [];
      new PerformanceObserver((list) => {
        for (const e of list.getEntries()) w.__longTasks.push(e.duration);
      }).observe({ type: "longtask" });
    });
    // Drag the content right (back in time) until the older page has merged.
    for (let i = 0; i < 30; i++) {
      const label = await chart.getAttribute("aria-label");
      if (label !== "Price chart, 5000 bars") break;
      await page.mouse.move(box.x + box.width * 0.15, y);
      await page.mouse.down();
      await page.mouse.move(box.x + box.width * 0.85, y, { steps: 8 });
      await page.mouse.up();
    }
    // The dataset's other bars (under 5,000) arrive in one page.
    await expect(chart).toHaveAttribute(
      "aria-label",
      `Price chart, ${String(total)} bars`,
    );
    await page.waitForTimeout(500);
    const after = Number(await chart.getAttribute("data-first-visible-ts"));
    expect(after).toBeLessThan(before);

    const tasks = await page.evaluate(
      () => (window as unknown as { __longTasks: number[] }).__longTasks,
    );
    console.log(
      `long tasks while scrolling back a page: ${JSON.stringify(tasks)}`,
    );
    expect(Math.max(0, ...tasks)).toBeLessThan(50);
  });
});

test("launch timing marks are recorded and readable", async ({ page }) => {
  // A fresh load with the Asset screen opened at once: launch to an interactive chart.
  await page.reload();
  await page.getByRole("button", { name: "Asset" }).click();
  await expect(
    page.getByTestId("price-chart").locator("canvas").first(),
  ).toBeVisible();
  await page.waitForFunction(
    () => performance.getEntriesByName("quantora:asset-to-chart").length > 0,
  );
  const measures = await page.evaluate(() =>
    Object.fromEntries(
      performance
        .getEntriesByType("measure")
        .filter((m) => m.name.startsWith("quantora:"))
        .map((m) => [m.name, Math.round(m.duration)]),
    ),
  );
  console.log(`launch timing (dev-web, Vite dev): ${JSON.stringify(measures)}`);
  expect(Object.keys(measures).sort()).toEqual([
    "quantora:asset-to-chart",
    "quantora:launch:asset-open",
    "quantora:launch:chart-ready",
    "quantora:launch:engine-ready",
    "quantora:launch:shell-visible",
  ]);
});

test.describe("system monitor", () => {
  test("shows live memory, processes, tasks and the egress log", async ({
    page,
  }) => {
    const problems: string[] = [];
    page.on("console", (m) => {
      if (m.type() === "error" || /Content Security Policy/i.test(m.text()))
        problems.push(m.text());
    });
    page.on("pageerror", (e) => problems.push(e.message));

    await page.getByRole("button", { name: "System" }).click();
    await expect(
      page.getByTestId("memory-chart").locator("canvas").first(),
    ).toBeVisible();
    await page.evaluate(() => {
      const w = window as unknown as { __longTasks: number[] };
      w.__longTasks = [];
      new PerformanceObserver((list) => {
        for (const e of list.getEntries()) w.__longTasks.push(e.duration);
      }).observe({ type: "longtask" });
    });

    // Live values from the engine's metrics events.
    const readings = page.getByRole("group", { name: "Current readings" });
    await expect(readings.getByText(/^\d+\.\d%$/).first()).toBeVisible();
    await expect(
      page.getByRole("note", { name: /^WebKit content: n\/a/ }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: /^Profile: / }),
    ).toBeVisible();
    await expect(
      page.getByText("Loaded models — available in Phase 3"),
    ).toBeVisible();
    await expect(
      page.getByText("OpenAI budget — available in Phase 4"),
    ).toBeVisible();

    const tasks = page.getByRole("table", { name: "Tasks" });
    await expect(tasks.getByRole("row").first()).toBeVisible();

    const log = page.getByRole("table", { name: "Egress log" });
    await expect(log.getByRole("row").first()).toBeVisible();
    expect(await log.textContent()).not.toContain("?");

    // A few metrics events arrive (every 2 s) without a long main-thread task.
    await page.waitForTimeout(5000);
    const long = await page.evaluate(
      () => (window as unknown as { __longTasks: number[] }).__longTasks,
    );
    expect(Math.max(0, ...long)).toBeLessThan(50);
    expect(problems).toEqual([]);
  });
});

test("watchlists: create a list, add BTCUSDT, Enter opens the asset", async ({
  page,
}) => {
  const name = `e2e ${String(Date.now())}`;
  await page.getByRole("button", { name: "Watchlists" }).click();
  await expect(
    page.getByRole("heading", { level: 1, name: "Watchlists" }),
  ).toBeVisible();

  await page.getByRole("button", { name: "New list" }).click();
  await page.getByRole("textbox", { name: "New list name" }).fill(name);
  await page.keyboard.press("Enter");
  await expect(page.getByRole("button", { name, exact: true })).toBeVisible();
  await expect(
    page.getByText("This list is empty — Add a symbol"),
  ).toBeVisible();

  // Alt+ArrowUp moves the focused list up and focus stays on it (real browser, real layout).
  const second = `${name} b`;
  await page.getByRole("button", { name: "New list" }).click();
  await page.getByRole("textbox", { name: "New list name" }).fill(second);
  await page.keyboard.press("Enter");
  const secondButton = page.getByRole("button", { name: second, exact: true });
  await expect(secondButton).toBeVisible();
  await secondButton.focus();
  await page.keyboard.press("Alt+ArrowUp");
  const picks = page
    .getByRole("list", { name: "Watchlists" })
    .locator(".q-wl-pick");
  await expect(picks.nth((await picks.count()) - 2)).toHaveText(second);
  await expect(secondButton).toBeFocused();
  await page.keyboard.press("Alt+ArrowDown");
  await expect(picks.last()).toHaveText(second);
  await expect(secondButton).toBeFocused();
  await secondButton.hover();
  await page.getByRole("button", { name: `Delete list ${second}` }).click();
  await page
    .getByRole("alertdialog")
    .getByRole("button", { name: `Delete ${second}` })
    .click();
  await expect(secondButton).toHaveCount(0);
  await page.getByRole("button", { name, exact: true }).click();

  await page.getByRole("button", { name: "Add a symbol" }).first().click();
  const dialog = page.getByRole("dialog", { name: "Add a symbol" });
  await dialog
    .getByRole("combobox", { name: "Search symbols" })
    .fill("BTCUSDT");
  await dialog.getByRole("option", { name: /^BTCUSDT,/ }).click();
  await expect(dialog.getByRole("status")).toHaveText(
    `Added BTCUSDT to ${name}.`,
  );
  await dialog.getByRole("button", { name: "Done" }).click();

  const row = page.getByRole("row", { name: /^BTCUSDT,/ });
  await expect(row).toBeVisible();
  await row.focus();
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("heading", { level: 1, name: "Asset" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: /Instrument: BTCUSDT/ }),
  ).toBeVisible();

  // Leave the shared dev data as it was found.
  await page.getByRole("button", { name: "Watchlists" }).click();
  await page.getByRole("button", { name, exact: true }).hover();
  await page.getByRole("button", { name: `Delete list ${name}` }).click();
  await page
    .getByRole("alertdialog")
    .getByRole("button", { name: `Delete ${name}` })
    .click();
  await expect(page.getByRole("button", { name, exact: true })).toHaveCount(0);
});

test.describe("data screen", () => {
  test("Providers shows the key form, disabled in the browser harness", async ({
    page,
  }) => {
    await page.getByRole("button", { name: "Data" }).click();
    await expect(page.getByRole("tab", { name: "Providers" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    await expect(page.getByRole("region", { name: "Binance" })).toBeVisible();
    const form = page.getByRole("form", { name: "Alpaca key" });
    await expect(
      form.getByText("Keys are saved by the desktop app"),
    ).toBeVisible();
    await expect(form.getByLabel("Secret key")).toBeDisabled();
    await expect(form.getByRole("button", { name: "Save key" })).toBeDisabled();
  });

  test("Sync jobs lists the sync tasks", async ({ page }) => {
    await page.getByRole("button", { name: "Data" }).click();
    await page.getByRole("tab", { name: "Sync jobs" }).click();
    await expect(
      page.getByRole("form", { name: "Start a sync" }).getByRole("checkbox", {
        name: /BTCUSDT/,
      }),
    ).toBeVisible();
    const list = page.getByRole("list", { name: "Tasks" });
    await expect(list.getByRole("listitem").first()).toBeVisible();
    // Every task kind is listed; among them the seed's syncs: BTCUSDT and ETHUSDT at 1h
    // and 1D. Earlier runs' imports are newer, so the syncs can sit below the virtual
    // list's rendered rows: scroll its container to the end first.
    await list.evaluate((el) => {
      for (let n: Element | null = el; n; n = n.parentElement) {
        if (n.scrollHeight > n.clientHeight + 1) {
          n.scrollTop = n.scrollHeight;
          return;
        }
      }
    });
    // The harness folder keeps every earlier run's tasks and the list pages at 100, so
    // the seed's syncs can be on an older page: walk the pages until one shows.
    const sync = list
      .getByRole("listitem")
      .filter({ hasText: /Sync(BTC|ETH)USDT (1h|1D)/ })
      .first();
    const older = page.getByRole("button", { name: "Older tasks" });
    for (let guard = 0; guard < 50; guard++) {
      if ((await sync.count()) > 0 || (await older.isDisabled())) break;
      await older.click();
    }
    await expect(sync).toBeVisible();
  });

  test("Import brings the seeded fixture in through every step", async ({
    page,
  }) => {
    // The harness has no native dialog: a path field stands in (ruling R16). The seed
    // imported this same file as DEMO 1D, so the merge changes nothing in .dev-data.
    const fixture = path.resolve(
      import.meta.dirname,
      "../../engine/tests/fixtures/import_ok.csv",
    );
    await page.getByRole("button", { name: "Data" }).click();
    await page.getByRole("tab", { name: "Import" }).click();

    const file = page.getByRole("region", { name: "Choose a file" });
    await file.getByLabel("File path").fill(fixture);
    await file.getByRole("button", { name: "Preview" }).click();

    const preview = page.getByRole("region", { name: /Preview of import_ok/ });
    await expect(
      page.getByRole("heading", { name: /Preview of import_ok/ }),
    ).toBeFocused();
    await expect(
      preview
        .getByRole("table", { name: "First rows" })
        .getByText("2024-03-04"),
    ).toBeVisible();
    const columns = preview.getByRole("group", { name: "Columns" });
    await expect(columns.getByRole("combobox", { name: "Time" })).toHaveValue(
      "Date",
    );
    await preview.getByLabel("Time zone of the file").fill("America/New_York");
    await preview
      .getByRole("combobox", { name: "Instrument" })
      .selectOption({ label: "DEMO" });
    await preview
      .getByRole("combobox", { name: "Timeframe" })
      .selectOption("1D");
    await preview.getByRole("button", { name: "Check the file" }).click();

    // The engine's report, then nothing happens until the explicit click.
    const commit = page.getByRole("button", { name: "Import 4 rows" });
    await expect(commit).toBeVisible();
    await expect(page.getByText("import:import_ok.csv")).toBeVisible();
    await commit.focus();
    await page.keyboard.press("Enter");

    const result = page.getByRole("region", { name: "Imported" });
    await expect(result).toBeVisible();
    await expect(page.getByRole("heading", { name: "Imported" })).toBeFocused();
    await expect(result.getByText("import:import_ok.csv")).toBeVisible();
    await expect(result.getByText(/already stored/)).toBeVisible();
    // The import is listed with every other task under Sync jobs.
    await page.getByRole("tab", { name: "Sync jobs" }).click();
    await expect(
      page
        .getByRole("list", { name: "Tasks" })
        .getByRole("listitem")
        .filter({ hasText: "import_ok.csv into DEMO 1D" })
        .first(),
    ).toContainText("Import");
    await page.getByRole("tab", { name: "Import" }).click();
    await result.getByRole("button", { name: "Import another file" }).click();
    await expect(
      page.getByRole("region", { name: "Choose a file" }),
    ).toBeVisible();
  });

  test("Coverage shows the seeded datasets; a row opens Asset on it", async ({
    page,
  }) => {
    await page.getByRole("button", { name: "Data" }).click();
    await page.getByRole("tab", { name: "Coverage" }).click();
    const grid = page.getByRole("grid", { name: "Coverage" });
    // The seed: BTCUSDT and ETHUSDT at 1h and 1D from Binance, DEMO 1D from a file.
    for (const name of [
      /^BTCUSDT 1h binance, primary, Observed, [\d,]+ bars/,
      /^ETHUSDT 1D binance, primary/,
      /^DEMO 1D import:import_ok\.csv, primary/,
    ])
      await expect(grid.getByRole("row", { name })).toBeVisible();

    const eth = grid.getByRole("row", { name: /^ETHUSDT 1D binance/ });
    await eth.focus();
    await page.keyboard.press("Enter");
    await expect(
      page.getByRole("heading", { level: 1, name: "Asset" }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: /Instrument: ETHUSDT/ }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Timeframe: 1D" }),
    ).toBeVisible();
  });

  test("Issues lists issues; Enter on an old one opens Asset centred on it", async ({
    page,
  }) => {
    await page.getByRole("button", { name: "Data" }).click();
    await page.getByRole("tab", { name: "Issues" }).click();
    const grid = page.getByRole("grid", { name: "Issues" });
    await expect(grid.getByRole("row").nth(1)).toBeVisible();

    // BTCUSDT's 1h outliers, oldest last: far behind the latest 5,000 bars.
    await page
      .getByRole("combobox", { name: "Instrument" })
      .selectOption({ label: "BTCUSDT" });
    await page.getByRole("combobox", { name: "Timeframe" }).selectOption("1h");
    await page.getByRole("combobox", { name: "Kind" }).selectOption("outlier");
    const first = grid
      .getByRole("row", { name: /^Outlier, BTCUSDT 1h/ })
      .first();
    await expect(first).toBeVisible();
    await first.focus();
    await page.keyboard.press("End");
    const oldest = grid.locator('[role="row"]:focus');
    await expect(oldest).toHaveAccessibleName(/^Outlier, BTCUSDT 1h binance/);
    await page.keyboard.press("Enter");

    await expect(
      page.getByRole("heading", { level: 1, name: "Asset" }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: /Instrument: BTCUSDT/ }),
    ).toBeVisible();
    const chart = page.getByTestId("price-chart");
    await expect(chart.locator("canvas").first()).toBeVisible();
    // A window read around the issue: the view starts well before the latest page does.
    await expect
      .poll(async () =>
        Number(await chart.getAttribute("data-first-visible-ts")),
      )
      .toBeLessThan(Date.now() - 6000 * 3_600_000);
  });
});

test("settings: the theme switches to Daylight at once, and back", async ({
  page,
}) => {
  await page
    .getByRole("toolbar", { name: "Screens" })
    .getByRole("button", { name: "Settings" })
    .click();
  const theme = page.getByRole("radiogroup", { name: "Theme" });
  const html = page.locator("html");
  await theme.getByRole("radio", { name: "Daylight" }).click();
  await expect(html).toHaveAttribute("data-theme", "daylight");
  await expect(theme.getByRole("radio", { name: "Daylight" })).toHaveAttribute(
    "aria-checked",
    "true",
  );
  await theme.getByRole("radio", { name: "Dark" }).click();
  await expect(html).toHaveAttribute("data-theme", "dark");
  await expect(theme.getByRole("radio", { name: "Dark" })).toHaveAttribute(
    "aria-checked",
    "true",
  );
});
