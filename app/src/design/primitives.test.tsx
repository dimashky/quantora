// @vitest-environment jsdom
import { ScanSearch } from "lucide-react";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, describe, expect, it } from "vitest";

import {
  Button,
  Dialog,
  DialogContent,
  DialogTrigger,
  Menu,
  MenuContent,
  MenuItem,
  MenuTrigger,
  ScrollArea,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Toggle,
  Tooltip,
  TooltipProvider,
} from "./primitives";

// jsdom lacks the layout APIs Radix's popper and menus touch.
class ResizeObserverStub {
  observe() {
    /* no layout in jsdom */
  }
  unobserve() {
    /* no layout in jsdom */
  }
  disconnect() {
    /* no layout in jsdom */
  }
}

beforeAll(() => {
  globalThis.ResizeObserver = ResizeObserverStub;
  Element.prototype.scrollIntoView = function scrollIntoView() {
    /* no layout in jsdom */
  };
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.releasePointerCapture = () => undefined;

  // Load the real stylesheets so computed styles come from the shipped CSS.
  for (const file of ["theme.css", "primitives/primitives.css"]) {
    const style = document.createElement("style");
    style.textContent = readFileSync(join(import.meta.dirname, file), "utf8");
    document.head.appendChild(style);
  }
  // jsdom never fires animationend, so Radix Presence would wait forever on an exit animation.
  const noAnimation = document.createElement("style");
  noAnimation.textContent =
    "*, ::before, ::after { animation-name: none !important; }";
  document.head.appendChild(noAnimation);
});

afterEach(() => {
  cleanup();
});

function expectFocusRing(element: Element | null): void {
  expect(element, "a focused element").not.toBeNull();
  expect(document.activeElement).toBe(element);
  if (element === null) return;
  const style = getComputedStyle(element);
  expect(style.outlineStyle, "outline style").toBe("solid");
  expect(style.outlineWidth, "outline width").toBe("2px");
  expect(style.outlineColor, "outline colour").toMatch(
    /var\(--q-accent\)|rgb\(49, 212, 149\)/,
  );
}

describe("focus ring visible on every primitive", () => {
  it("Button", async () => {
    const user = userEvent.setup();
    render(<Button>Sync now</Button>);
    await user.tab();
    expectFocusRing(screen.getByRole("button", { name: "Sync now" }));
  });

  it("keeps the action name when a compact primary button has an icon", () => {
    render(
      <Button variant="primary" size="compact" icon={ScanSearch}>
        Run scan
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Run scan" });
    expect(button.classList.contains("q-button--primary")).toBe(true);
    expect(button.classList.contains("q-button--compact")).toBe(true);
    expect(button.querySelector("svg")?.getAttribute("aria-hidden")).toBe(
      "true",
    );
  });

  it("Toggle, and it reports its pressed state", async () => {
    const user = userEvent.setup();
    render(<Toggle aria-label="Extended hours">Extended hours</Toggle>);
    const toggle = screen.getByRole("button", { name: "Extended hours" });
    await user.tab();
    expectFocusRing(toggle);
    expect(toggle).toHaveProperty("ariaPressed", "false");
    await user.keyboard(" ");
    expect(toggle).toHaveProperty("ariaPressed", "true");
  });

  it("Tabs: triggers and the panel", async () => {
    const user = userEvent.setup();
    render(
      <Tabs defaultValue="providers">
        <TabsList aria-label="Data">
          <TabsTrigger value="providers">Providers</TabsTrigger>
          <TabsTrigger value="coverage">Coverage</TabsTrigger>
        </TabsList>
        <TabsContent value="providers">Provider status</TabsContent>
        <TabsContent value="coverage">Coverage table</TabsContent>
      </Tabs>,
    );
    await user.tab();
    expectFocusRing(screen.getByRole("tab", { name: "Providers" }));
    await user.keyboard("{ArrowRight}");
    const coverage = screen.getByRole("tab", { name: "Coverage" });
    expectFocusRing(coverage);
    expect(coverage.getAttribute("aria-selected")).toBe("true");
    await user.tab();
    expectFocusRing(screen.getByRole("tabpanel", { name: "Coverage" }));
  });

  it("Dialog: trigger, close button, and focus returns on Escape", async () => {
    const user = userEvent.setup();
    render(
      <Dialog>
        <DialogTrigger asChild>
          <Button>Import a file</Button>
        </DialogTrigger>
        <DialogContent
          title="Import a file"
          description="Pick a CSV or Parquet file."
        >
          <Button>Choose file</Button>
        </DialogContent>
      </Dialog>,
    );
    const trigger = screen.getByRole("button", { name: "Import a file" });
    await user.tab();
    expectFocusRing(trigger);
    await user.keyboard("{Enter}");
    const dialog = await screen.findByRole("dialog", { name: "Import a file" });
    expect(dialog.textContent).toContain("Pick a CSV or Parquet file.");
    expectFocusRing(screen.getByRole("button", { name: "Choose file" }));
    await user.tab();
    expectFocusRing(screen.getByRole("button", { name: "Close" }));
    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expectFocusRing(trigger);
  });

  it("DropdownMenu: trigger and items", async () => {
    const user = userEvent.setup();
    render(
      <Menu>
        <MenuTrigger asChild>
          <Button>Timeframe</Button>
        </MenuTrigger>
        <MenuContent>
          <MenuItem>1 hour</MenuItem>
          <MenuItem>1 day</MenuItem>
        </MenuContent>
      </Menu>,
    );
    await user.tab();
    expectFocusRing(screen.getByRole("button", { name: "Timeframe" }));
    await user.keyboard("{Enter}");
    await screen.findByRole("menu");
    await user.keyboard("{ArrowDown}");
    const items = screen.getAllByRole("menuitem");
    expect(items.map((i) => i.textContent)).toEqual(["1 hour", "1 day"]);
    expect(items).toContain(document.activeElement);
    expectFocusRing(document.activeElement);
  });

  it("Tooltip: the trigger keeps its ring and the tip opens on focus", async () => {
    const user = userEvent.setup();
    render(
      <TooltipProvider>
        <Tooltip content="Network mode: offline">
          <Button>Offline</Button>
        </Tooltip>
      </TooltipProvider>,
    );
    await user.tab();
    expectFocusRing(screen.getByRole("button", { name: "Offline" }));
    const tip = await screen.findByRole("tooltip");
    expect(tip.textContent).toBe("Network mode: offline");
  });

  it("ScrollArea: the viewport is keyboard-focusable and shows the ring", async () => {
    const user = userEvent.setup();
    render(
      <ScrollArea aria-label="Egress log">
        <p>Row</p>
      </ScrollArea>,
    );
    await user.tab();
    expectFocusRing(screen.getByRole("region", { name: "Egress log" }));
  });
});

describe("press", () => {
  it("Button and Toggle dip when pressed", () => {
    render(
      <>
        <Button>Sync now</Button>
        <Toggle aria-label="Extended hours">Extended hours</Toggle>
      </>,
    );
    expect(
      screen
        .getByRole("button", { name: "Sync now" })
        .classList.contains("q-press"),
    ).toBe(true);
    expect(
      screen
        .getByRole("button", { name: "Extended hours" })
        .classList.contains("q-press"),
    ).toBe(true);
  });
});
