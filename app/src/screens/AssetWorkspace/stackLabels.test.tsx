// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { useRef, useState } from "react";
import { afterEach, describe, expect, it } from "vitest";

import { labelStackedTables, useStackedTables } from "./stackLabels";

afterEach(cleanup);

function Host() {
  const ref = useRef<HTMLDivElement>(null);
  const [more, setMore] = useState(false);
  useStackedTables(ref);
  return (
    <div ref={ref}>
      <button
        onClick={() => {
          setMore(true);
        }}
      >
        more
      </button>
      <table className="q-stacked" aria-label="t">
        <thead>
          <tr>
            <th scope="col">Name</th>
            <th scope="col">ADX</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <th scope="row">15m</th>
            <td>53.6</td>
          </tr>
          {more && (
            <tr>
              <th scope="row">1h</th>
              <td>26.2</td>
            </tr>
          )}
        </tbody>
      </table>
      <table aria-label="plain">
        <tbody>
          <tr>
            <td>x</td>
          </tr>
        </tbody>
      </table>
    </div>
  );
}

describe("stacked tables", () => {
  it("name each value after its column, keep table roles, and follow new rows", async () => {
    render(<Host />);
    const cells = screen.getAllByRole("cell");
    expect(cells.map((c) => c.getAttribute("data-label"))).toEqual([
      "ADX",
      null, // the plain table is left alone
    ]);
    expect(screen.getAllByRole("rowheader").map((h) => h.textContent)).toEqual([
      "15m",
    ]);
    screen.getByRole("button").click();
    await waitFor(() => {
      expect(
        screen
          .getAllByRole("cell")
          .filter((c) => c.getAttribute("data-label") === "ADX"),
      ).toHaveLength(2);
    });
  });

  it("does nothing without stacked tables", () => {
    const div = document.createElement("div");
    div.innerHTML = "<table><tbody><tr><td>x</td></tr></tbody></table>";
    labelStackedTables(div);
    expect(div.querySelector("td")?.hasAttribute("data-label")).toBe(false);
  });
});
