import { expect, test } from "@playwright/test";

import { openScreen } from "./navigation";

test("Research starts a local run and reopens it from narrow-window history", async ({
  page,
}) => {
  await page.setViewportSize({ width: 630, height: 780 });
  const errors: string[] = [];
  page.on("pageerror", (error) => {
    errors.push(error.message);
  });
  await page.goto("/");
  await openScreen(page, "Research");

  const question = page.getByRole("textbox", { name: "Research question" });
  await page.getByRole("button", { name: /Give me an overview/ }).click();
  await expect(question).toHaveValue("Give me an overview of [symbol].");
  expect(
    await question.evaluate((field: HTMLTextAreaElement) =>
      field.value.slice(field.selectionStart, field.selectionEnd),
    ),
  ).toBe("[symbol]");

  const symbol = `RESEARCHUI${String(Date.now())}`;
  await page.keyboard.type(symbol);
  const prompt = `Give me an overview of ${symbol}.`;
  await expect(question).toHaveValue(prompt);
  await question.press("Enter");
  const report = page.getByRole("article", { name: "Research report" });
  await expect(
    report.getByText("Local analysis", { exact: false }),
  ).toBeVisible();

  await page.getByRole("button", { name: "New conversation" }).click();
  await expect(report).toHaveCount(0);
  const conversations = page.getByRole("button", {
    name: "Conversations",
    exact: true,
  });
  await conversations.click();
  const history = page.getByRole("complementary", { name: "Conversations" });
  await history.getByRole("searchbox").fill(symbol);
  await history.getByRole("button", { name: prompt }).click();
  await expect(conversations).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByRole("heading", { name: prompt })).toBeFocused();
  await expect(report).toBeVisible();
  expect(errors).toEqual([]);
});
