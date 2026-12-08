// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "../../design/primitives";
import { Toolbar, type ToolbarProps } from "./Toolbar";

afterEach(cleanup);

function Harness({
  onChange,
  onPatterns = () => undefined,
}: {
  onChange: (on: boolean) => void;
  onPatterns?: (on: boolean) => void;
}) {
  const [on, setOn] = useState(false);
  const [patternsOn, setPatternsOn] = useState(false);
  const props: ToolbarProps = {
    instruments: [],
    instrument: undefined,
    onInstrument: () => undefined,
    timeframes: [],
    tf: "1h",
    onTimeframe: () => undefined,
    sessions: "all",
    onSessions: () => undefined,
    sessionsLockedReason: null,
    drawerOpen: false,
    onDrawer: () => undefined,
    drawerId: "drawer",
    issueCount: undefined,
    following: false,
    onReload: undefined,
    reloading: false,
    structure: {
      on,
      onChange: (next) => {
        setOn(next);
        onChange(next);
      },
    },
    patterns: {
      on: patternsOn,
      onChange: (next) => {
        setPatternsOn(next);
        onPatterns(next);
      },
    },
  };
  return (
    <TooltipProvider>
      <Toolbar {...props} />
    </TooltipProvider>
  );
}

describe("Structure toggle", () => {
  it("Structure toggle is keyboard operable", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    const toggle = screen.getByRole("button", { name: "Structure" });
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    toggle.focus();
    await user.keyboard(" ");
    expect(onChange).toHaveBeenLastCalledWith(true);
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    await user.keyboard("{Enter}");
    expect(onChange).toHaveBeenLastCalledWith(false);
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
  });

  it("Patterns toggle is keyboard operable", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    const onPatterns = vi.fn();
    render(<Harness onChange={onChange} onPatterns={onPatterns} />);
    const toggle = screen.getByRole("button", { name: "Patterns" });
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    toggle.focus();
    await user.keyboard(" ");
    expect(onPatterns).toHaveBeenLastCalledWith(true);
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    await user.keyboard("{Enter}");
    expect(onPatterns).toHaveBeenLastCalledWith(false);
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    // Its own toggle: Structure was never touched.
    expect(onChange).not.toHaveBeenCalled();
    // Reached by Tab from Structure, in that order.
    screen.getByRole("button", { name: "Structure" }).focus();
    await user.tab();
    expect(document.activeElement).toBe(toggle);
  });

  it("is absent without a chart to draw on", () => {
    render(
      <TooltipProvider>
        <Toolbar
          instruments={[]}
          instrument={undefined}
          onInstrument={() => undefined}
          timeframes={[]}
          tf="1h"
          onTimeframe={() => undefined}
          sessions="all"
          onSessions={() => undefined}
          sessionsLockedReason={null}
          drawerOpen={false}
          onDrawer={() => undefined}
          drawerId="drawer"
          issueCount={undefined}
          following={false}
          onReload={undefined}
          reloading={false}
        />
      </TooltipProvider>,
    );
    expect(screen.queryByRole("button", { name: "Structure" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Patterns" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Forecast" })).toBeNull();
  });

  it("Forecast overlay stays off until the user turns it on", async () => {
    const user = userEvent.setup();
    const onForecast = vi.fn();
    render(
      <TooltipProvider>
        <Toolbar
          instruments={[]}
          instrument={undefined}
          onInstrument={() => undefined}
          timeframes={[]}
          tf="1h"
          onTimeframe={() => undefined}
          sessions="all"
          onSessions={() => undefined}
          sessionsLockedReason={null}
          drawerOpen={false}
          onDrawer={() => undefined}
          drawerId="drawer"
          issueCount={undefined}
          following={false}
          onReload={undefined}
          reloading={false}
          forecast={{ on: false, onChange: onForecast }}
        />
      </TooltipProvider>,
    );
    const toggle = screen.getByRole("button", { name: "Forecast" });
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    await user.click(toggle);
    expect(onForecast).toHaveBeenCalledWith(true);
  });
});
