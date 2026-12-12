import { expect, test } from "@playwright/test";

import { openScreen } from "./navigation";

const entry = (index: number) => ({
  id: String(index),
  ts: "2026-12-12T10:00:00+00:00",
  level: "WARNING",
  logger: "quantora.test",
  msg: `Engine event ${String(index)}`,
  exc: "A detail retained for inspection",
});

test("logs poll by cursor and virtualize the retained rows", async ({
  page,
}) => {
  const cursors: (string | null)[] = [];
  await page.route(/\/logs(?:\?|$)/, (route) => {
    const cursor = new URL(route.request().url()).searchParams.get("cursor");
    cursors.push(cursor);
    return route.fulfill({
      json: {
        reset: cursor === null,
        cursor: cursor === null ? "1.a:1000" : "1.a:1001",
        entries:
          cursor === null
            ? Array.from({ length: 1_000 }, (_, index) => entry(1_000 - index))
            : cursor === "1.a:1000"
              ? [entry(1_001)]
              : [],
      },
    });
  });
  await page.setViewportSize({ width: 550, height: 720 });
  await page.goto("/");
  await openScreen(page, "Logs");

  const viewport = page.getByRole("region", { name: /recent engine logs/i });
  const rows = viewport.getByRole("listitem");
  await expect(rows.first()).toContainText("Engine event 1000");
  expect(await rows.count()).toBeLessThan(50);
  await expect(rows.first()).toContainText("Engine event 1001");
  expect(cursors.slice(0, 2)).toEqual([null, "1.a:1000"]);

  await page.getByRole("button", { name: "Pause updates" }).click();
  await viewport.evaluate((element) => {
    element.scrollTop = element.scrollHeight;
  });
  const oldest = rows.last().getByRole("button");
  await expect(oldest).toContainText("Engine event 1");
  expect(await rows.count()).toBeLessThan(50);
  await oldest.click();
  const detail = page.getByRole("dialog", { name: "Log entry" });
  await expect(detail).toContainText("A detail retained for inspection");
  await detail.getByRole("button", { name: "Close" }).click();
  await expect(oldest).toBeFocused();

  const pausedCount = cursors.length;
  await page.waitForTimeout(2_200);
  expect(cursors).toHaveLength(pausedCount);
  await page.getByRole("button", { name: "Resume updates" }).click();
  await expect.poll(() => cursors.length).toBeGreaterThan(pausedCount);

  await page.getByRole("tab", { name: "Settings", exact: true }).click();
  const closedCount = cursors.length;
  await page.waitForTimeout(2_200);
  expect(cursors).toHaveLength(closedCount);
});

test("level and logger filters include matching live entries", async ({
  page,
}) => {
  let publish = false;
  await page.route(/\/logs(?:\?|$)/, (route) => {
    const cursor = new URL(route.request().url()).searchParams.get("cursor");
    if (cursor === null) {
      return route.fulfill({
        json: {
          cursor: "1.a:10",
          reset: true,
          entries: [
            { ...entry(3), level: "ERROR", logger: "quantora.sync" },
            { ...entry(2), level: "INFO", logger: "quantora.engine" },
            { ...entry(1), level: "ERROR", logger: "quantora.engine" },
          ],
        },
      });
    }
    const updated = publish && cursor === "1.a:10";
    return route.fulfill({
      json: {
        cursor: updated ? "1.a:20" : cursor,
        reset: false,
        entries: updated
          ? [
              { ...entry(5), level: "INFO", logger: "quantora.engine" },
              { ...entry(4), level: "INFO", logger: "quantora.sync" },
            ]
          : [],
      },
    });
  });
  await page.goto("/");
  await openScreen(page, "Logs");

  const rows = page.getByRole("listitem");
  const level = page.getByRole("combobox", { name: "Level" });
  const logger = page.getByRole("combobox", { name: "Logger" });
  const pause = page.getByRole("button", { name: "Pause updates" });
  await expect(rows).toHaveCount(3);
  expect((await level.boundingBox())?.y).toBe((await pause.boundingBox())?.y);
  await page.setViewportSize({ width: 550, height: 720 });
  await expect(level).toBeInViewport();
  await expect(logger).toBeInViewport();
  expect((await level.boundingBox())?.y).toBe((await logger.boundingBox())?.y);

  await logger.selectOption("quantora.sync");
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText("Engine event 3");
  await level.selectOption("INFO");
  await expect(page.getByText("No logs match these filters")).toBeVisible();
  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(rows).toHaveCount(3);
  await level.selectOption("INFO");
  await logger.selectOption("quantora.sync");
  await expect(rows).toHaveCount(0);

  publish = true;
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText("Engine event 4");
  await expect(page.getByText("1 of 5 recent entries")).toBeVisible();

  await level.selectOption("");
  await expect(rows).toHaveCount(2);
  await logger.selectOption("");
  await level.selectOption("ERROR");
  await expect(rows).toHaveCount(2);
});
