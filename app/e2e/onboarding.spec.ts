/**
 * First-run onboarding against a fresh data folder (<repo>/.dev-data-onboarding, wiped when
 * the harness starts). Run by the second pass of `make e2e` with
 * QUANTORA_HARNESS_DATA=onboarding; the default pass skips this file.
 */

import { expect, test } from "@playwright/test";

test("fresh folder: onboarding, skip the key, finish, then the rail screens", async ({
  page,
}) => {
  const problems: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error" || /Content Security Policy/i.test(m.text()))
      problems.push(`${m.type()}: ${m.text()}`);
  });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  await page.goto("/");
  const title = page.getByRole("heading", { level: 2 });
  await expect(title).toHaveText("Welcome");
  await expect(title).toBeFocused();
  // The shell around it stays.
  await expect(page.getByRole("contentinfo", { name: "Status" })).toBeVisible();

  await page.getByRole("button", { name: "Next" }).click();
  await expect(title).toHaveText("Network mode");
  await expect(page.getByRole("radio", { name: "Offline" })).toBeChecked();

  await page.getByRole("button", { name: "Next" }).click();
  await expect(title).toHaveText("Alpaca key");
  // The browser harness has no shell, so the form is disabled and the step can be skipped.
  await page.getByRole("button", { name: "Skip for now" }).click();

  await expect(title).toHaveText("Profile");
  await page.getByRole("button", { name: "Next" }).click();

  await expect(title).toHaveText("First symbol");
  await expect(
    page.getByRole("button", { name: "Import a file" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Finish" }).click();

  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
  await expect(
    page.getByRole("heading", { level: 1, name: "Dashboard" }),
  ).toBeVisible();
  await expect(page.getByRole("heading", { name: "Welcome" })).toHaveCount(0);
  expect(problems).toEqual([]);
});

// Depends on the first test: it reuses the folder that test finished onboarding on.
test("a reload against the same folder does not show onboarding", async ({
  page,
}) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { level: 1, name: "Dashboard" }),
  ).toBeVisible();
  await expect(page.getByRole("heading", { name: "Welcome" })).toHaveCount(0);
  await page.reload();
  await expect(
    page.getByRole("heading", { level: 1, name: "Dashboard" }),
  ).toBeVisible();
  await expect(page.getByRole("heading", { name: "Welcome" })).toHaveCount(0);
});
