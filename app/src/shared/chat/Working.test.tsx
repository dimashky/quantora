// @vitest-environment jsdom
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Working } from "./Working";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("Working", () => {
  it("is one steady status for a screen reader, while the visible phrase moves on", () => {
    vi.useFakeTimers();
    const { container } = render(
      <Working
        label="Working"
        phrases={["One", "Two", "Three"]}
        every={1000}
      />,
    );
    expect(screen.getByRole("status", { name: "Working" })).toBeTruthy();
    const phrase = () =>
      container.querySelector(".q-working-phrase")?.textContent;
    expect(phrase()).toBe("One");
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(phrase()).toBe("Two");
    act(() => {
      vi.advanceTimersByTime(5000);
    });
    expect(phrase()).toBe("Three"); // the last one stays
    // The changing text is hidden from assistive technology.
    expect(
      container.querySelector(".q-working-text")?.getAttribute("aria-hidden"),
    ).toBe("true");
  });
});
