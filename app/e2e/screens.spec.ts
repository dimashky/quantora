/**
 * A smoke test per M6 screen against the dev-web harness: each opens with its heading and
 * its main region, and nothing reaches the console as an error (CSP refusals included).
 * Onboarding has the same check in onboarding.spec.ts (it needs a fresh data folder).
 */

import { expect, type Page, test } from "@playwright/test";

import { openScreen, settingsTabs } from "./navigation";

/** Console errors, CSP reports and uncaught exceptions seen by the page. */
function watchProblems(page: Page): string[] {
  const problems: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error" || /Content Security Policy/i.test(m.text()))
      problems.push(`${m.type()}: ${m.text()}`);
  });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  return problems;
}

test.beforeEach(async ({ page }) => {
  await page.goto("/");
});

test("dashboard opens without console errors", async ({ page }) => {
  const problems = watchProblems(page);
  await openScreen(page, "Dashboard");
  const empty = page.getByText("No watchlists yet — Add a symbol");
  await expect(
    empty.or(page.getByRole("region", { name: "Markets you follow" })),
  ).toBeVisible();
  await page.waitForTimeout(500);
  expect(problems).toEqual([]);
});

test("watchlists opens without console errors", async ({ page }) => {
  const problems = watchProblems(page);
  await openScreen(page, "Watchlists");
  await expect(page.getByRole("button", { name: "New list" })).toBeVisible();
  await page.waitForTimeout(500);
  expect(problems).toEqual([]);
});

test("every data tab opens without console errors", async ({ page }) => {
  const problems = watchProblems(page);
  await openScreen(page, "Data");
  for (const tab of [
    "Providers",
    "Sync jobs",
    "Import",
    "Export",
    "Coverage",
    "Issues",
  ]) {
    await page.getByRole("tab", { name: tab }).click();
    await expect(page.getByRole("tab", { name: tab })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    await expect(page.getByRole("tabpanel", { name: tab })).toBeVisible();
  }
  await page.waitForTimeout(500);
  expect(problems).toEqual([]);
});

test("settings opens without console errors", async ({ page }) => {
  const problems = watchProblems(page);
  await openScreen(page, "Settings");
  await expect(page.getByRole("radiogroup", { name: "Theme" })).toBeVisible();
  const shortcuts = page.getByRole("navigation", {
    name: "Jump to a preference",
  });
  const tabs = settingsTabs(page);
  for (const name of ["Appearance", "Chart", "Appearance"]) {
    await shortcuts.getByRole("button", { name, exact: true }).click();
    const heading = page.getByRole("heading", { name, exact: true });
    await expect(heading).toBeFocused();
    await expect(heading).toBeInViewport({ ratio: 1 });
    await expect(tabs).toBeInViewport({ ratio: 1 });
  }
  await page.waitForTimeout(500);
  expect(problems).toEqual([]);
});

test("settings navigation works in a narrow window", async ({ page }) => {
  await page.setViewportSize({ width: 600, height: 760 });
  const problems = watchProblems(page);
  await openScreen(page, "Settings");
  const shortcuts = page.getByRole("navigation", {
    name: "Jump to a preference",
  });
  const privacy = page.getByRole("heading", { name: "Privacy", exact: true });
  await shortcuts.getByRole("button", { name: "Privacy" }).press("Enter");
  await expect(privacy).toBeFocused();
  await expect(privacy).toBeInViewport();
  await expect(settingsTabs(page)).toBeInViewport({ ratio: 1 });
  await expect(
    page.getByRole("button", { name: "Save retention" }),
  ).toBeDisabled();

  await openScreen(page, "Models");
  await expect(
    page.getByRole("heading", { name: "Forecast models" }),
  ).toBeVisible();
  await openScreen(page, "System");
  await expect(
    page.getByRole("heading", { name: "Memory", exact: true }),
  ).toBeVisible();
  await openScreen(page, "Data");
  const workflows = page.getByRole("tablist", { name: "Data", exact: true });
  for (const name of ["Import", "Export", "Coverage", "Issues"]) {
    const workflow = workflows.getByRole("tab", { name });
    await expect(workflow).toBeInViewport();
    await workflow.click();
    await expect(page.getByRole("tabpanel", { name })).toBeVisible();
  }
  expect(problems).toEqual([]);
});

test("the asset screen opens DEMO 1h without console errors", async ({
  page,
}) => {
  const problems = watchProblems(page);
  await openScreen(page, "Asset");
  await page.getByRole("button", { name: /^Instrument: / }).click();
  await page.getByRole("menuitem", { name: /^DEMO/ }).click();
  await page.getByRole("button", { name: /^Timeframe: / }).click();
  await page.getByRole("menuitemradio", { name: "1h", exact: true }).click();
  await expect(page.getByTestId("price-chart")).toHaveAttribute(
    "aria-label",
    /^Price chart, \d+ bars$/,
  );
  await page.waitForTimeout(500);
  expect(problems).toEqual([]);
});

test("the command palette opens and closes without console errors", async ({
  page,
}) => {
  const problems = watchProblems(page);
  await page.keyboard.press("ControlOrMeta+k");
  const dialog = page.getByRole("dialog", { name: "Command palette" });
  await expect(dialog).toBeVisible();
  await page.keyboard.type("data");
  await expect(dialog.getByRole("option").first()).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  expect(problems).toEqual([]);
});

test("workspace tabs share styling and wrap while keeping keyboard navigation", async ({
  page,
}) => {
  await page.setViewportSize({ width: 600, height: 760 });
  await openScreen(page, "Data");
  const settings = page.getByRole("tablist", { name: "Settings sections" });
  const data = page.getByRole("tablist", { name: "Data", exact: true });
  const settingsTab = settings.getByRole("tab", { name: "Data", exact: true });
  const providers = data.getByRole("tab", { name: "Providers" });
  await expect(settingsTab).toHaveCSS("height", "36px");
  await expect(providers).toHaveCSS("height", "36px");
  await expect
    .poll(async () => {
      const settingsColor = await settingsTab.evaluate(
        (tab) => getComputedStyle(tab).color,
      );
      const dataColor = await providers.evaluate(
        (tab) => getComputedStyle(tab).color,
      );
      return settingsColor === dataColor;
    })
    .toBe(true);
  await expect(data).toHaveCSS("flex-wrap", "wrap");

  await settingsTab.focus();
  await page.keyboard.press("ArrowRight");
  const logs = settings.getByRole("tab", { name: "Logs" });
  await expect(logs).toBeFocused();
  await expect(settingsTab).toHaveAttribute("aria-selected", "true");
  await expect(logs).toHaveCSS("outline-style", "solid");
  await page.keyboard.press("Enter");
  await expect(logs).toHaveAttribute("aria-selected", "true");
});

test("the narrow Scanner keeps setup above its results without overlap", async ({
  page,
}) => {
  await page.setViewportSize({ width: 600, height: 760 });
  await openScreen(page, "Scanner");
  const run = page.getByRole("button", { name: "Run scan" });
  const results = page.getByRole("heading", { name: "Scan results" });
  await expect(run).toBeVisible();
  await expect(results).toBeVisible();
  const setupBounds = await run.boundingBox();
  const resultBounds = await results.boundingBox();
  if (!setupBounds || !resultBounds) {
    throw new Error("Scanner setup and results must have visible bounds.");
  }
  expect(resultBounds.y).toBeGreaterThanOrEqual(
    setupBounds.y + setupBounds.height,
  );
  await results.scrollIntoViewIfNeeded();
  await expect(results).toBeInViewport();
});
