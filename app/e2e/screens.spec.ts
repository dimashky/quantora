/**
 * A smoke test per M6 screen against the dev-web harness: each opens with its heading and
 * its main region, and nothing reaches the console as an error (CSP refusals included).
 * Onboarding has the same check in onboarding.spec.ts (it needs a fresh data folder).
 */

import { expect, type Page, test } from "@playwright/test";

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

async function open(page: Page, name: string): Promise<void> {
  await page
    .getByRole("toolbar", { name: "Screens" })
    .getByRole("button", { name })
    .click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  await page.goto("/");
});

test("dashboard opens without console errors", async ({ page }) => {
  const problems = watchProblems(page);
  await open(page, "Dashboard");
  const empty = page.getByText("No watchlists yet — Add a symbol");
  await expect(
    empty.or(page.getByRole("region", { name: "Markets you follow" })),
  ).toBeVisible();
  await page.waitForTimeout(500);
  expect(problems).toEqual([]);
});

test("watchlists opens without console errors", async ({ page }) => {
  const problems = watchProblems(page);
  await open(page, "Watchlists");
  await expect(page.getByRole("button", { name: "New list" })).toBeVisible();
  await page.waitForTimeout(500);
  expect(problems).toEqual([]);
});

test("every data tab opens without console errors", async ({ page }) => {
  const problems = watchProblems(page);
  await open(page, "Data");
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
  await open(page, "Settings");
  await expect(page.getByRole("radiogroup", { name: "Theme" })).toBeVisible();
  await page.waitForTimeout(500);
  expect(problems).toEqual([]);
});

test("the asset screen opens DEMO 1h without console errors", async ({
  page,
}) => {
  const problems = watchProblems(page);
  await open(page, "Asset");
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
