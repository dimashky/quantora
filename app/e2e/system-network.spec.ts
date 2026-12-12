import { expect, test } from "@playwright/test";

import { openScreen } from "./navigation";

test("network log keeps all request fields inside their columns", async ({
  page,
}) => {
  const timestamp = Date.UTC(2026, 11, 12, 9, 25);
  await page.route(/\/audit(?:\?|$)/, (route) => {
    const kind = new URL(route.request().url()).searchParams.get("kind");
    return route.fulfill({
      json:
        kind === "egress"
          ? [
              {
                id: 2,
                ts: timestamp,
                kind,
                action: "request",
                target: "api.binance.com",
                detail: {
                  host: "api.binance.com",
                  method: "GET",
                  path: "/api/v3/klines",
                  status: 200,
                  ms: 308,
                },
              },
            ]
          : [
              {
                id: 1,
                ts: timestamp - 60000,
                kind: "egress_blocked",
                action: "request",
                target: "long-market-data-gateway.example.com",
                detail: {
                  method: "POST",
                  path: "/service/v1/long-market-data-endpoint",
                  reason: "network.host_not_allowed",
                },
              },
            ],
    });
  });
  await page.goto("/");
  await openScreen(page, "System");

  const log = page.getByRole("table", { name: "Egress log" });
  await expect(log.getByRole("columnheader")).toHaveText([
    "Time",
    "Request",
    "Result",
  ]);
  await expect(log.getByText("200, 308 ms")).toBeVisible();
  await expect(log.getByText("Refused: host not allowed")).toBeVisible();

  for (const width of [1160, 510]) {
    await page.setViewportSize({ width, height: 850 });
    const clipped = await log.locator("td").evaluateAll((cells) =>
      cells
        .filter((cell) => {
          const bounds = cell.getBoundingClientRect();
          const range = document.createRange();
          range.selectNodeContents(cell);
          return Array.from(range.getClientRects()).some(
            (rect) =>
              rect.left < bounds.left - 1 || rect.right > bounds.right + 1,
          );
        })
        .map((cell) => cell.textContent),
    );
    expect(clipped, `Network cells overflowing at ${String(width)}px`).toEqual(
      [],
    );
  }
});
