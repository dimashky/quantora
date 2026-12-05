// @vitest-environment jsdom
import { describe, expect, it } from "vitest";

import { DEFAULT_APPEARANCE, applyAppearance } from "./theme";

describe("applyAppearance", () => {
  it("sets data-theme and toggles data-updown on the root", () => {
    const root = document.createElement("html");
    applyAppearance({ theme: "daylight", updown: "cb" }, root);
    expect(root.getAttribute("data-theme")).toBe("daylight");
    expect(root.getAttribute("data-updown")).toBe("cb");
    applyAppearance(DEFAULT_APPEARANCE, root);
    expect(root.getAttribute("data-theme")).toBe("dark");
    expect(root.hasAttribute("data-updown")).toBe(false);
  });
});
