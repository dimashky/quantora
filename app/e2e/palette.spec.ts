/** The command palette against the dev-web harness: ⌘K, a screen, Esc and focus. */

import { expect, test } from "@playwright/test";

test("the palette opens with ⌘K, goes to a screen and Esc returns focus", async ({
  page,
}) => {
  await page.goto("/");
  const rail = page.getByRole("toolbar", { name: "Screens" });
  await page.keyboard.press("Tab");
  const focused = rail.getByRole("button", { name: "Dashboard" });
  await expect(focused).toBeFocused();

  await page.keyboard.press("ControlOrMeta+k");
  const dialog = page.getByRole("dialog", { name: "Command palette" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("combobox")).toBeFocused();

  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(focused).toBeFocused();

  await page.keyboard.press("ControlOrMeta+k");
  await page.keyboard.type("settings");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Settings");
  await expect(dialog).toBeHidden();
});
