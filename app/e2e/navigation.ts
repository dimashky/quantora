import { expect, type Page } from "@playwright/test";

const SETTINGS_TABS = ["Settings", "Models", "System", "Data", "Logs"];

export function settingsTabs(page: Page) {
  return page.getByRole("tablist", { name: "Settings sections" });
}

export async function openScreen(page: Page, name: string): Promise<void> {
  const inSettings = SETTINGS_TABS.includes(name);
  const railLabel = inSettings ? "Settings" : name;
  await page
    .getByRole("toolbar", { name: "Screens" })
    .getByRole("button", { name: railLabel, exact: true })
    .click();
  await expect(
    page.getByRole("heading", { level: 1, name: railLabel, exact: true }),
  ).toBeVisible();
  if (inSettings) {
    const tab = settingsTabs(page).getByRole("tab", { name, exact: true });
    await tab.click();
    await expect(tab).toHaveAttribute("aria-selected", "true");
  }
}
