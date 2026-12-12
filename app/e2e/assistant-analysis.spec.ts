import { expect, test } from "@playwright/test";

test("analyzes the actual chart viewport and restores its prior analysis", async ({
  page,
}) => {
  let requestView:
    { visible_from_ms: number; visible_to_ms: number } | undefined;
  await page.route("**/llm/status", (route) =>
    route.fulfill({ json: { can_send: true } }),
  );
  await page.route("**/assistant/analysis?*", (route) =>
    route.fulfill({ body: "null", contentType: "application/json" }),
  );
  await page.route("**/assistant/sessions", (route) =>
    route.fulfill({
      json: {
        session_id: "s1",
        awaiting_confirmation: false,
        payload_preview: [],
      },
    }),
  );
  const snapshot = () => ({
    revision: 1,
    can_undo: true,
    bias: "upward",
    reason: "Price is above a rising average.",
    visible_from_ms: requestView?.visible_from_ms,
    visible_through_ms: requestView?.visible_to_ms,
    as_of_ms: requestView?.visible_to_ms,
    setup: {
      entry: 100,
      take_profit: 110,
      invalidation: 95,
      potential_move_pct: 10,
      reward_risk_ratio: 2,
      evidence_ids: [],
    },
    evidence: [],
    notes: [],
    indicators: [{ id: "sma", params: { n: 20 } }],
    drawings: [],
    summary: "Upward",
    truncated: false,
  });
  await page.route("**/assistant/sessions/s1/chat", async (route) => {
    const request = route.request().postDataJSON() as {
      analyze: boolean;
      view: typeof requestView;
    };
    expect(request.analyze).toBe(true);
    requestView = request.view;
    await route.fulfill({
      json: {
        reply: "Price is above a rising average.",
        evidence_ids: [],
        evidence: [],
        actions: [],
        rejected: [],
        fell_back_from: null,
        analysis: { draft_id: "draft", snapshot: snapshot() },
      },
    });
  });
  await page.route("**/assistant/analysis/apply", async (route) => {
    expect(route.request().postDataJSON()).toEqual({ draft_id: "draft" });
    await route.fulfill({
      json: snapshot(),
    });
  });
  await page.route("**/assistant/analysis/undo", (route) =>
    route.fulfill({ body: "null", contentType: "application/json" }),
  );

  await page.goto("/");
  await page.getByRole("button", { name: "Asset" }).click();
  const chart = page.getByTestId("price-chart");
  await expect(chart).toHaveAttribute("data-first-visible-ts", /\d+/);
  await page.getByRole("button", { name: "AI Assistant" }).click();
  await page.getByRole("button", { name: "Analyze chart" }).click();
  const card = page.getByRole("region", { name: "Chart analysis" });
  await expect(card).toContainText("Entry reference");
  await expect(card).toContainText("10.00%");
  const indicators = page.getByRole("group", { name: "Indicators" });
  await expect(indicators).toHaveCount(0);
  await page.getByRole("button", { name: "Apply overlay" }).click();
  await expect(indicators).toContainText("Simple moving average");
  await page.getByRole("button", { name: "Hide AI overlay" }).click();
  await expect(indicators).toHaveCount(0);
  await page.getByRole("button", { name: "Show AI overlay" }).click();
  await expect(indicators).toContainText("Simple moving average");
  expect(requestView?.visible_from_ms).toBe(
    Number(await chart.getAttribute("data-first-visible-ts")),
  );
  await page.getByRole("button", { name: "Undo analysis" }).click();
  await expect(card).toHaveCount(0);
  await page.setViewportSize({ width: 620, height: 800 });
  const assistant = page.getByRole("button", { name: "AI Assistant" });
  const composer = page.getByRole("textbox", { name: "Ask the assistant" });
  await composer.fill("What did the chart show?");
  await page.getByRole("button", { name: "Insights" }).click();
  await expect(composer).toHaveCount(0);
  await assistant.click();
  await expect(composer).toHaveValue("What did the chart show?");
  const pane = page.getByRole("complementary", { name: "AI Assistant" });
  await expect(pane).toBeVisible();
  await expect(chart).toBeVisible();
  const chartBox = await chart.boundingBox();
  const paneBox = await pane.boundingBox();
  if (!chartBox || !paneBox)
    throw new Error("Chart and assistant must both be visible.");
  expect(paneBox.y).toBeGreaterThan(chartBox.y);
  await page.keyboard.press("Escape");
  await expect(assistant).toBeFocused();
});
