/**
 * Wide tables in a narrow drawer: the CSS turns a `.q-stacked` table into one card per row, with
 * each value under its column's name. The names are read from the header here, so the panels
 * keep writing plain tables. The roles are set too, because a table shown as blocks would
 * otherwise stop being a table to a screen reader.
 */

import { type RefObject, useEffect } from "react";

const text = (el: Element) => el.textContent.replace(/\s+/g, " ").trim();

export function labelStackedTables(root: ParentNode): void {
  for (const table of root.querySelectorAll<HTMLTableElement>(
    "table.q-stacked",
  )) {
    const names = Array.from(table.querySelectorAll("thead th"), (th) =>
      text(th),
    );
    table.setAttribute("role", "table");
    for (const row of table.querySelectorAll("tr")) {
      row.setAttribute("role", "row");
      for (const cell of row.querySelectorAll<HTMLElement>("th, td")) {
        const isHead = cell.tagName === "TH";
        const inHeader = cell.closest("thead") !== null;
        cell.setAttribute(
          "role",
          inHeader ? "columnheader" : isHead ? "rowheader" : "cell",
        );
        if (!inHeader && !isHead) {
          const name = names[(cell as HTMLTableCellElement).cellIndex];
          if (name && cell.getAttribute("data-label") !== name)
            cell.setAttribute("data-label", name);
        }
      }
    }
  }
}

/** Keep every `.q-stacked` table inside `ref` labelled as its rows come and go. */
export function useStackedTables(ref: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    const root = ref.current;
    if (!root) return;
    labelStackedTables(root);
    const watch = new MutationObserver(() => {
      labelStackedTables(root);
    });
    watch.observe(root, { childList: true, subtree: true });
    return () => {
      watch.disconnect();
    };
  }, [ref]);
}
