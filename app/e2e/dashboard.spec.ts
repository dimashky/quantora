/** The Dashboard against the dev-web harness (a real engine on `.dev-data`). */

import { expect, test } from "@playwright/test";

test("the dashboard shows its sections or the first-launch empty state", async ({
  page,
}) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { level: 1, name: "Dashboard" }),
  ).toBeVisible();
  const empty = page.getByText("No watchlists yet — Add a symbol");
  const markets = page.getByRole("region", { name: "Markets you follow" });
  await expect(empty.or(markets)).toBeVisible();
  if (await markets.isVisible()) {
    await expect(
      page.getByRole("region", { name: "Data freshness" }),
    ).toBeVisible();
    await expect(
      page.getByRole("region", { name: "Recent tasks" }),
    ).toBeVisible();
  }
});
