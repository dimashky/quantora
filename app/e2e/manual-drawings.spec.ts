import { expect, test } from "@playwright/test";

test.use({ hasTouch: true });

test("places, edits, retries, and restores local chart drawings", async ({
  page,
}) => {
  // Exercise the real store while keeping other drawings in the dev fixture out of this test.
  const testIds = new Set<string>();
  let rejectFirst = true;
  await page.route(
    /\/instruments\/\d+\/drawings(?:\/[^?]+)?\?/,
    async (route) => {
      const request = route.request();
      if (request.method() === "GET") {
        const response = await route.fetch();
        const drawings = (await response.json()) as { id: string }[];
        const headers = Object.fromEntries(
          Object.entries(response.headers()).filter(
            ([name]) => name !== "content-length",
          ),
        );
        await route.fulfill({
          headers,
          json: drawings.filter(({ id }) => testIds.has(id)),
        });
        return;
      }
      if (request.method() === "PUT") {
        const id = new URL(request.url()).pathname.split("/").at(-1) ?? "";
        testIds.add(id);
        if (rejectFirst) {
          rejectFirst = false;
          await route.fulfill({
            status: 500,
            json: { code: "drawing.test", message: "Save failed", hint: null },
          });
          return;
        }
      }
      await route.continue();
    },
  );
  await page.goto("/");
  await page.getByRole("button", { name: "Asset", exact: true }).click();
  const chart = page.getByTestId("price-chart");
  const draw = page.getByRole("button", { name: /^Draw/ });
  const menu = page.getByRole("menu");
  const item = (name: string | RegExp) => menu.getByRole("menuitem", { name });
  const tool = async (name: string) => {
    await draw.click();
    await item(name).click();
  };
  const saved = () =>
    page.waitForResponse(
      (r) =>
        r.url().includes("/drawings/") &&
        r.request().method() === "PUT" &&
        r.ok(),
    );

  await expect(chart).toHaveAttribute("data-first-visible-ts", /\d+/);
  await tool("Trend line");
  await expect(chart).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("status").filter({ hasText: "Choose a second point" }),
  ).toBeVisible();
  await tool("Trend line");
  await expect(chart).toBeFocused();
  await expect(
    page.getByRole("status").filter({ hasText: "Choose a first point" }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(draw).toBeFocused();
  await expect(chart).not.toHaveAttribute("data-drawing", "");

  const plot = chart.locator("canvas").first();
  const bounds = await plot.boundingBox();
  if (!bounds) throw new Error("Missing price plot");
  const level = {
    x: bounds.x + bounds.width / 2,
    y: bounds.y + bounds.height * 0.42,
  };
  await tool("Horizontal level");
  await page.mouse.click(level.x, level.y);
  const error = page
    .getByRole("alert")
    .filter({ hasText: "Drawing change could not be saved" });
  await expect(error).toBeVisible();
  await Promise.all([
    saved(),
    error.getByRole("button", { name: "Retry" }).click(),
  ]);
  await expect(error).toHaveCount(0);
  await draw.click();
  await expect(item(/Horizontal level 1.*Selected/)).toBeVisible();
  await expect(item("Delete selected drawing")).toHaveAttribute(
    "aria-keyshortcuts",
    "Delete Backspace",
  );
  await item("Cursor").click();
  const context = page.getByRole("menu", { name: "Drawing actions" });
  const openDrawingContext = async () => {
    await page.mouse.click(level.x, level.y, { button: "right" });
    await expect(context).toBeVisible();
  };
  const emptySpace = await plot.evaluate(
    (canvas, at) =>
      canvas.dispatchEvent(
        new MouseEvent("contextmenu", {
          bubbles: true,
          cancelable: true,
          button: 2,
          clientX: at.x,
          clientY: at.y,
        }),
      ),
    { x: level.x, y: level.y + 50 },
  );
  expect(emptySpace).toBe(true);
  await expect(context).toHaveCount(0);
  const openColors = async () => {
    const colorMenu = item("Drawing color");
    await colorMenu.focus();
    await page.keyboard.press("ArrowRight");
  };
  const colorOption = (name: string) =>
    page.getByRole("menuitemradio", { name, exact: true });
  await openDrawingContext();
  const menuBounds = await context.boundingBox();
  if (!menuBounds) throw new Error("Missing drawing context menu");
  expect(Math.abs(menuBounds.x - level.x)).toBeLessThan(15);
  expect(Math.abs(menuBounds.y - level.y)).toBeLessThan(15);
  await context.getByRole("menuitem", { name: "Color", exact: true }).focus();
  await page.keyboard.press("ArrowRight");
  await expect(colorOption("Cyan")).toHaveAttribute("aria-checked", "true");
  const [recolored] = await Promise.all([
    saved(),
    colorOption("Purple").click(),
  ]);
  expect(recolored.request().postDataJSON()).toMatchObject({
    shape: "level",
    color: "purple",
  });
  await draw.click();
  const [undone] = await Promise.all([
    saved(),
    item("Undo drawing change").click(),
  ]);
  expect(undone.request().postDataJSON()).toMatchObject({ color: "cyan" });
  await draw.click();
  await openColors();
  await Promise.all([saved(), colorOption("Purple").click()]);

  const edit = saved();
  await page.mouse.move(level.x, level.y);
  await page.mouse.down();
  await page.mouse.move(level.x, level.y + 36, { steps: 4 });
  await page.mouse.up();
  const moved = await edit;
  const undo = () => page.keyboard.press("Alt+z");
  const redo = () => page.keyboard.press("Alt+Shift+z");
  const waitForHistory = async (name: string) => {
    // The engine replies before the query cache and history have updated.
    await draw.click();
    await expect(item(name)).toBeEnabled();
    await page.keyboard.press("Escape");
    await expect(draw).toBeFocused();
  };
  const applyHistoryShortcut = async (
    name: string,
    press: () => Promise<void>,
  ) => {
    await waitForHistory(name);
    const [response] = await Promise.all([saved(), press()]);
    const snapshot: unknown = await response.json();
    return snapshot;
  };
  const restored = await applyHistoryShortcut("Undo drawing change", undo);
  const reapplied = await applyHistoryShortcut("Redo drawing change", redo);
  const movedDrawing: unknown = await moved.json();
  expect(restored).not.toEqual(movedDrawing);
  expect(reapplied).toEqual(movedDrawing);
  expect(await applyHistoryShortcut("Undo drawing change", undo)).toEqual(
    restored,
  );
  await waitForHistory("Redo drawing change");
  await openDrawingContext();
  const deleted = page.waitForResponse(
    (r) =>
      r.url().includes("/drawings/") &&
      r.request().method() === "DELETE" &&
      r.ok(),
  );
  await context.getByRole("menuitem", { name: "Delete", exact: true }).click();
  await deleted;
  await expect(context).toBeHidden();
  await draw.click();
  await Promise.all([saved(), item("Undo drawing change").click()]);
  await waitForHistory("Redo drawing change");

  await openDrawingContext();
  await context.getByRole("menuitem", { name: "Edit label" }).click();
  const editor = page.getByRole("dialog", { name: "Edit drawing label" });
  const label = editor.getByRole("textbox", { name: "Label" });
  const saveLabel = editor.getByRole("button", { name: "Save label" });
  await expect(label).toBeFocused();
  await label.fill("  Retest at support  ");
  const [labeled] = await Promise.all([saved(), saveLabel.click()]);
  expect(labeled.request().postDataJSON()).toMatchObject({
    label: "Retest at support",
  });
  await expect(editor).toBeHidden();

  await page.reload();
  if (!(await chart.isVisible()))
    await page.getByRole("button", { name: "Asset", exact: true }).click();
  await expect(chart).toHaveAttribute("data-first-visible-ts", /\d+/);
  await draw.click();
  await item(/Horizontal level 1.*Retest at support/).click();
  await draw.click();
  await openColors();
  await expect(colorOption("Purple")).toHaveAttribute("aria-checked", "true");
  await page.keyboard.press("ArrowLeft");
  await page.keyboard.press("Escape");

  await draw.click();
  await item("Edit label").click();
  await expect(label).toHaveValue("Retest at support");
  await label.fill("New label");
  await Promise.all([saved(), saveLabel.click()]);
  await draw.click();
  await Promise.all([saved(), item("Undo drawing change").click()]);
  await draw.click();
  await item("Edit label").click();
  await expect(label).toHaveValue("Retest at support");
  await label.clear();
  await Promise.all([saved(), saveLabel.click()]);

  await tool("Price/time ruler");
  const current = await plot.boundingBox();
  if (!current) throw new Error("Missing price plot after reload");
  await page.touchscreen.tap(
    current.x + current.width * 0.45,
    current.y + current.height * 0.4,
  );
  await page.touchscreen.tap(
    current.x + current.width * 0.6,
    current.y + current.height * 0.5,
  );
  await expect(
    page.getByRole("status").filter({ hasText: "Δ price" }),
  ).toContainText(/\d+ bars?/);
  await page.keyboard.press("Escape");
  await expect(page.getByText("Δ price", { exact: false })).toHaveCount(0);

  const assistant = page.getByRole("tab", { name: "Assistant" });
  if (!(await assistant.isVisible()))
    await page.getByRole("button", { name: "Insights" }).click();
  await assistant.click();
  const pin = page.getByText(/^Pinned:/);
  await expect(pin).toHaveCount(0);
  const pricePlot = await plot.boundingBox();
  if (!pricePlot) throw new Error("Missing price plot for Insights pin");
  await page.touchscreen.tap(
    pricePlot.x + pricePlot.width * 0.42,
    pricePlot.y + pricePlot.height * 0.62,
  );
  await expect(pin).toBeVisible();

  await draw.click();
  await item("Horizontal level 1").click();
  const composer = page.getByRole("textbox", { name: "Ask the assistant" });
  await composer.fill("abc");
  await page.keyboard.press("Backspace");
  await expect(composer).toHaveValue("ab");
  const nativeEditing = await composer.evaluate((field) =>
    field.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "z",
        code: "KeyZ",
        altKey: true,
        bubbles: true,
        cancelable: true,
      }),
    ),
  );
  expect(nativeEditing).toBe(true);
  await expect(composer).toBeFocused();
  await draw.click();
  await expect(item(/Horizontal level 1.*Selected/)).toBeVisible();
  await page.keyboard.press("Escape");

  await tool("Trend line");
  await expect(chart).toBeFocused();
  await page.keyboard.press("Enter");
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("ArrowUp");
  const keyboardSave = saved();
  await page.keyboard.press("Enter");
  expect((await keyboardSave).request().postDataJSON()).toMatchObject({
    shape: "trend",
    anchors: [{ ts: expect.any(Number) }, { ts: expect.any(Number) }],
  });

  await expect(pin).toBeVisible();
  const leftBeforeZoom = await chart.getAttribute("data-first-visible-ts");
  await page.mouse.move(
    pricePlot.x + pricePlot.width * 0.65,
    pricePlot.y + pricePlot.height * 0.48,
  );
  await page.mouse.wheel(0, -420);
  await expect(chart).not.toHaveAttribute(
    "data-first-visible-ts",
    leftBeforeZoom ?? "",
  );
  await page.mouse.down();
  await page.mouse.move(
    pricePlot.x + pricePlot.width * 0.45,
    pricePlot.y + pricePlot.height * 0.48,
    { steps: 6 },
  );
  await page.mouse.up();
  await page.setViewportSize({ width: 600, height: 760 });
  await expect(draw).toBeVisible();
  await draw.click();
  await item("Horizontal level 1").click();
  await expect(draw).toBeFocused();
  const cleanup = page.waitForResponse(
    (r) =>
      r.url().includes("/drawings/") &&
      r.request().method() === "DELETE" &&
      r.ok(),
  );
  await page.keyboard.press("Backspace");
  await cleanup;
  await draw.click();
  await item("Trend line 1").click();
  await draw.click();
  await item("Delete selected drawing").click();
  await draw.click();
  await expect(item("Trend line 1")).toHaveCount(0);
});

test("keeps drawing management reachable in a short workspace", async ({
  page,
}) => {
  await page.setViewportSize({ width: 650, height: 560 });
  const drawings = Array.from({ length: 40 }, (_, i) => ({
    id: String(i),
    shape: "level",
    color: "cyan",
    label: "",
    anchors: [{ price: 100 + i }],
  }));
  await page.route(/\/instruments\/\d+\/drawings\?/, (route) =>
    route.fulfill({ json: drawings }),
  );
  await page.goto("/");
  await page.getByRole("button", { name: "Asset", exact: true }).click();
  const draw = page.getByRole("button", { name: "Draw", exact: true });
  await expect(page.getByTestId("price-chart")).toHaveAttribute(
    "data-first-visible-ts",
    /\d+/,
  );
  await draw.click();
  const menu = page.getByRole("menu");
  const last = menu.getByRole("menuitem", {
    name: "Horizontal level 40",
    exact: true,
  });
  await expect(last).toBeAttached();
  await page.keyboard.press("End");
  await expect(last).toBeFocused();
  await expect(last).toBeInViewport();
  await page.keyboard.press("Enter");
  await draw.click();
  await expect(
    menu.getByRole("menuitem", { name: "Delete selected drawing" }),
  ).toBeInViewport();
});

test("opens drawing tools with shortcuts and leaves typing alone", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Asset", exact: true }).click();
  const chart = page.getByTestId("price-chart");
  const draw = page.getByRole("button", { name: /^Draw/ });
  await expect(chart).toHaveAttribute("data-first-visible-ts", /\d+/);

  await draw.click();
  const menu = page.getByRole("menu");
  await expect(
    menu.getByRole("menuitem", { name: "Rectangle" }),
  ).toHaveAttribute("aria-keyshortcuts", "Alt+R");
  await page.keyboard.press("Alt+r");
  await expect(menu).toBeHidden();
  await expect(draw).toHaveAccessibleName("Draw · Rectangle");
  await expect(chart).toBeFocused();
  await page.keyboard.press("Escape");

  for (const [key, name] of [
    ["t", "Trend line"],
    ["h", "Horizontal level"],
    ["f", "Fibonacci retracement"],
    ["m", "Price/time ruler"],
  ] as const) {
    await page.keyboard.press(`Alt+${key}`);
    await expect(draw).toHaveAccessibleName(`Draw · ${name}`);
    await expect(chart).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(draw).toBeFocused();
  }

  // macOS Option can report a symbol for KeyboardEvent.key.
  await draw.dispatchEvent("keydown", {
    key: "†",
    code: "KeyT",
    altKey: true,
    bubbles: true,
  });
  await expect(draw).toHaveAccessibleName("Draw · Trend line");
  await expect(chart).toBeFocused();
  await page.keyboard.press("Escape");

  const assistant = page.getByRole("tab", { name: "Assistant" });
  if (!(await assistant.isVisible()))
    await page.getByRole("button", { name: "Insights" }).click();
  await assistant.click();
  const composer = page.getByRole("textbox", { name: "Ask the assistant" });
  await composer.focus();
  await page.keyboard.press("Alt+h");
  await expect(composer).toBeFocused();
  await expect(draw).toHaveAccessibleName("Draw");

  await page.getByRole("button", { name: /^Instrument:/ }).click();
  const picker = page.getByRole("dialog");
  await expect(picker).toBeVisible();
  await page.keyboard.press("Alt+t");
  await expect(picker).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(draw).toHaveAccessibleName("Draw");
});
