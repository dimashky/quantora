// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { type ReactNode, useState } from "react";
import {
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";

import { Button } from "../design/primitives";
import { EngineApiError, EngineUnavailable } from "../engine/errors";
import { queryKeys } from "../engine/queries";
import { ConfirmDialog } from "./ConfirmDialog";
import { isOfflineBlocked } from "./offline";
import { EmptyState, ErrorState, OfflineBlocked } from "./states";

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
vi.mock("../engine/client", () => ({ api: apiCall }));

beforeAll(() => {
  // jsdom never fires animationend, so Radix Presence would wait forever on an exit animation.
  const noAnimation = document.createElement("style");
  noAnimation.textContent =
    "*, ::before, ::after { animation-name: none !important; }";
  document.head.appendChild(noAnimation);
});

beforeEach(() => {
  apiCall.mockReset();
});

afterEach(() => {
  cleanup();
});

const BLOCKED = new EngineApiError(
  409,
  "network.blocked",
  "Quantora is in Offline mode, so it sent nothing.",
  "Switch to Sync mode to fetch data.",
);

function withQuery(ui: ReactNode, qc = new QueryClient()) {
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe("EmptyState", () => {
  it("names the next action", async () => {
    const user = userEvent.setup();
    const onImport = vi.fn();
    render(
      <EmptyState
        title="No instruments yet."
        action={{ label: "Import a file", onClick: onImport }}
        secondary={{ label: "Search symbols", onClick: vi.fn() }}
      />,
    );
    expect(screen.getByText("No instruments yet.")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Import a file" }));
    expect(onImport).toHaveBeenCalledOnce();
    expect(screen.getByRole("button", { name: "Search symbols" })).toBeTruthy();
  });
});

describe("ErrorState", () => {
  it("ErrorState shows engine message and hint verbatim", async () => {
    const user = userEvent.setup();
    const retry = vi.fn();
    const error = new EngineApiError(
      422,
      "bars.rth_only",
      "Equity 1h bars exist for regular hours only.",
      "Choose “Regular hours” or a 30m timeframe.",
    );
    render(<ErrorState error={error} retry={retry} />);
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain(
      "Equity 1h bars exist for regular hours only.",
    );
    expect(alert.textContent).toContain(
      "Choose “Regular hours” or a 30m timeframe.",
    );
    expect(screen.queryByText(/bars\.rth_only/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledOnce();
  });

  it("omits the hint and the retry when there are none", () => {
    render(<ErrorState error={new EngineApiError(500, "x", "Broke.", null)} />);
    expect(screen.getByRole("alert").textContent).toBe("Broke.");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("shows the unreachable-engine message and hint", () => {
    render(<ErrorState error={new EngineUnavailable()} />);
    const text = screen.getByRole("alert").textContent;
    expect(text).toContain("The Quantora engine is not reachable right now.");
    expect(text).toContain("Quantora reconnects on its own.");
  });
});

describe("OfflineBlocked", () => {
  it("isOfflineBlocked matches network.blocked engine errors only", () => {
    expect(isOfflineBlocked(BLOCKED)).toBe(true);
    expect(
      isOfflineBlocked(new EngineApiError(409, "task.busy", "m", null)),
    ).toBe(false);
    expect(isOfflineBlocked({ code: "network.blocked" })).toBe(false);
    expect(isOfflineBlocked(new EngineUnavailable())).toBe(false);
    expect(isOfflineBlocked(null)).toBe(false);
  });

  it("OfflineBlocked switches mode and calls onSwitched", async () => {
    const user = userEvent.setup();
    const onSwitched = vi.fn();
    apiCall.mockResolvedValue({ network_mode: "sync" });
    const qc = new QueryClient();
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    withQuery(<OfflineBlocked error={BLOCKED} onSwitched={onSwitched} />, qc);

    const region = screen.getByRole("alert");
    expect(region.textContent).toContain(BLOCKED.message);
    expect(region.textContent).toContain(BLOCKED.hint);
    await user.click(
      screen.getByRole("button", { name: "Switch to Sync mode" }),
    );

    await waitFor(() => {
      expect(onSwitched).toHaveBeenCalledOnce();
    });
    expect(apiCall).toHaveBeenCalledWith("put", "/settings/network-mode", {
      body: { mode: "sync" },
    });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.settings() });
  });

  it("shows the engine's own error when the switch fails", async () => {
    const user = userEvent.setup();
    const onSwitched = vi.fn();
    apiCall.mockRejectedValue(
      new EngineApiError(
        409,
        "settings.locked",
        "Settings are busy.",
        "Try again.",
      ),
    );
    withQuery(<OfflineBlocked error={BLOCKED} onSwitched={onSwitched} />);
    await user.click(
      screen.getByRole("button", { name: "Switch to Sync mode" }),
    );
    expect(await screen.findByText("Settings are busy.")).toBeTruthy();
    expect(onSwitched).not.toHaveBeenCalled();
  });
});

describe("ConfirmDialog", () => {
  function Harness({
    onConfirm,
    body = "Its bars, coverage and issues are removed. This cannot be undone.",
  }: {
    onConfirm: () => void | Promise<void>;
    body?: ReactNode;
  }) {
    const [open, setOpen] = useState(false);
    return (
      <>
        <Button
          onClick={() => {
            setOpen(true);
          }}
        >
          Delete AAPL
        </Button>
        <ConfirmDialog
          open={open}
          onOpenChange={setOpen}
          title="Delete AAPL?"
          body={body}
          confirmLabel="Delete AAPL and its bars"
          destructive
          onConfirm={onConfirm}
        />
      </>
    );
  }

  it("ConfirmDialog traps and restores focus", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    render(<Harness onConfirm={onConfirm} />);
    const trigger = screen.getByRole("button", { name: "Delete AAPL" });
    await user.click(trigger);

    const dialog = await screen.findByRole("alertdialog", {
      name: "Delete AAPL?",
    });
    // Cancel holds the initial focus, so Return alone never confirms.
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Cancel" }),
    );
    // Tab cycles inside the dialog, never back to the page.
    for (let i = 0; i < 6; i += 1) {
      await user.tab();
      expect(dialog.contains(document.activeElement)).toBe(true);
    }
    expect(screen.queryByRole("button", { name: "OK" })).toBeNull();

    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    expect(document.activeElement).toBe(trigger);
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("confirms with the named action, then closes and restores focus", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    render(<Harness onConfirm={onConfirm} />);
    const trigger = screen.getByRole("button", { name: "Delete AAPL" });
    await user.click(trigger);
    const confirm = await screen.findByRole("button", {
      name: "Delete AAPL and its bars",
    });
    expect(confirm.className).toContain("q-button--destructive");
    await user.click(confirm);
    expect(onConfirm).toHaveBeenCalledOnce();
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    expect(document.activeElement).toBe(trigger);
  });

  it("takes block content in the body without a nesting warning", async () => {
    const user = userEvent.setup();
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {
      /* captured */
    });
    try {
      render(
        <Harness
          onConfirm={vi.fn()}
          body={
            <>
              <p>Its bars, coverage and issues are removed.</p>
              <ul>
                <li>3 datasets</li>
              </ul>
            </>
          }
        />,
      );
      await user.click(screen.getByRole("button", { name: "Delete AAPL" }));
      const dialog = await screen.findByRole("alertdialog");
      expect(dialog.querySelector("ul li")?.textContent).toBe("3 datasets");
      expect(dialog.getAttribute("aria-describedby")).toBeTruthy();
      expect(consoleError).not.toHaveBeenCalled();
    } finally {
      consoleError.mockRestore();
    }
  });

  it("stays open and busy while an async confirm runs, then closes", async () => {
    const user = userEvent.setup();
    let resolve: () => void = () => undefined;
    const onConfirm = vi.fn(
      () =>
        new Promise<void>((r) => {
          resolve = r;
        }),
    );
    render(<Harness onConfirm={onConfirm} />);
    const trigger = screen.getByRole("button", { name: "Delete AAPL" });
    await user.click(trigger);
    await user.click(
      await screen.findByRole("button", { name: "Delete AAPL and its bars" }),
    );

    const dialog = screen.getByRole("alertdialog");
    expect(dialog.getAttribute("aria-busy")).toBe("true");
    expect(
      screen.getByRole("button", { name: "Delete AAPL and its bars" }),
    ).toHaveProperty("disabled", true);
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveProperty(
      "disabled",
      true,
    );
    expect(dialog.contains(document.activeElement)).toBe(true);
    // Escape does not close it mid-action.
    await user.keyboard("{Escape}");
    expect(screen.getByRole("alertdialog")).toBeTruthy();

    resolve();
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    expect(onConfirm).toHaveBeenCalledOnce();
    expect(document.activeElement).toBe(trigger);
  });

  it("shows a failed async confirm's engine error and stays open", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn(() =>
      Promise.reject(
        new EngineApiError(
          409,
          "instrument.busy",
          "AAPL has a sync running.",
          "Cancel the sync in System, then delete.",
        ),
      ),
    );
    render(<Harness onConfirm={onConfirm} />);
    await user.click(screen.getByRole("button", { name: "Delete AAPL" }));
    await user.click(
      await screen.findByRole("button", { name: "Delete AAPL and its bars" }),
    );

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("AAPL has a sync running.");
    expect(alert.textContent).toContain(
      "Cancel the sync in System, then delete.",
    );
    const dialog = screen.getByRole("alertdialog");
    expect(dialog.contains(alert)).toBe(true);
    expect(dialog.getAttribute("aria-busy")).toBe("false");
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Delete AAPL and its bars" }),
    );
    expect(
      screen.getByRole("button", { name: "Delete AAPL and its bars" }),
    ).toHaveProperty("disabled", false);
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveProperty(
      "disabled",
      false,
    );
  });
});
