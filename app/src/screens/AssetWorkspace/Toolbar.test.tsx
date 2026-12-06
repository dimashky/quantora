// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "../../design/primitives";
import { Toolbar, type ToolbarProps } from "./Toolbar";

afterEach(cleanup);

function Harness({ onChange }: { onChange: (on: boolean) => void }) {
  const [on, setOn] = useState(false);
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
  });
});
