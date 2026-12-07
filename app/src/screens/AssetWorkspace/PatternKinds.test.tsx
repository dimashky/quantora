// @vitest-environment jsdom
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PatternKinds } from "./PatternKinds";
import {
  PATTERN_GROUPS,
  PATTERN_KINDS,
  type PatternKind,
} from "./patternLines";

afterEach(cleanup);

function Harness({
  start = PATTERN_KINDS,
  onChange = () => undefined,
}: {
  start?: readonly PatternKind[];
  onChange?: (next: readonly PatternKind[]) => void;
}) {
  const [on, setOn] = useState<readonly PatternKind[]>(start);
  return (
    <PatternKinds
      enabled={on}
      onChange={(next) => {
        setOn(next);
        onChange(next);
      }}
    />
  );
}

const group = (name: string) => screen.getByRole("group", { name });
const box = (name: string) => screen.getByRole("checkbox", { name });

describe("PatternKinds", () => {
  it("has a labelled group per family and a checked checkbox per kind", () => {
    render(<Harness />);
    for (const g of PATTERN_GROUPS) {
      const boxes = within(group(g.label)).getAllByRole("checkbox");
      expect(boxes).toHaveLength(g.kinds.length);
      for (const b of boxes) expect((b as HTMLInputElement).checked).toBe(true);
    }
    expect(screen.getAllByRole("checkbox")).toHaveLength(13);
    expect(box("Head and shoulders")).toBeTruthy();
    expect(box("Inverse head and shoulders")).toBeTruthy();
  });

  it("switches one kind off and on with the mouse", async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(<Harness onChange={onChange} />);
    await user.click(box("Flag"));
    expect(onChange).toHaveBeenLastCalledWith(
      PATTERN_KINDS.filter((k) => k !== "flag"),
    );
    expect((box("Flag") as HTMLInputElement).checked).toBe(false);
    expect((box("Pennant") as HTMLInputElement).checked).toBe(true);
    await user.click(box("Flag"));
    expect((box("Flag") as HTMLInputElement).checked).toBe(true);
  });

  it("is fully keyboard operable: Tab reaches each control and Space switches a kind", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.tab();
    // The first group's All button, then None, then its checkboxes in order.
    expect(document.activeElement?.textContent).toBe("All");
    await user.tab();
    expect(document.activeElement?.textContent).toBe("None");
    await user.tab();
    expect(document.activeElement).toBe(box("Double top"));
    await user.keyboard(" ");
    expect((box("Double top") as HTMLInputElement).checked).toBe(false);
    await user.keyboard(" ");
    expect((box("Double top") as HTMLInputElement).checked).toBe(true);
    // Enter on a focused button works too.
    await user.tab({ shift: true });
    expect(document.activeElement?.textContent).toBe("None");
    await user.keyboard("{Enter}");
    for (const b of within(group("Reversal patterns")).getAllByRole("checkbox"))
      expect((b as HTMLInputElement).checked).toBe(false);
  });

  it("has a None and an All button per group that touch only that group", async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(<Harness onChange={onChange} />);
    await user.click(
      screen.getByRole("button", {
        name: "Switch off all: Triangles and wedges",
      }),
    );
    expect(onChange).toHaveBeenLastCalledWith(
      PATTERN_KINDS.filter((k) => !PATTERN_GROUPS[1]?.kinds.includes(k)),
    );
    for (const b of within(group("Triangles and wedges")).getAllByRole(
      "checkbox",
    ))
      expect((b as HTMLInputElement).checked).toBe(false);
    expect((box("Flag") as HTMLInputElement).checked).toBe(true);
    expect((box("Double top") as HTMLInputElement).checked).toBe(true);
    await user.click(
      screen.getByRole("button", {
        name: "Switch on all: Triangles and wedges",
      }),
    );
    expect(onChange).toHaveBeenLastCalledWith(PATTERN_KINDS);
  });

  it("reflects the kinds it is given and counts them per group", () => {
    render(<Harness start={["range", "double_top"]} />);
    expect((box("Range") as HTMLInputElement).checked).toBe(true);
    expect((box("Channel") as HTMLInputElement).checked).toBe(false);
    expect((box("Pennant") as HTMLInputElement).checked).toBe(false);
    expect(
      within(group("Ranges and channels")).getByText("1 of 2 on"),
    ).toBeTruthy();
    expect(
      within(group("Flags and pennants")).getByText("0 of 2 on"),
    ).toBeTruthy();
  });
});
