/**
 * Lightweight Charts keeps its attribution link (`attributionLogo: true`, a licence term).
 * The link is a Tab stop whose only content is an SVG, so it has no accessible name; this
 * gives it one. The chart drops and recreates the link when its text colour flips between
 * light and dark, so the name is re-applied to every link it adds. Following the link stays
 * refused by the shell.
 */

export const ATTRIBUTION_LABEL = "TradingView Lightweight Charts";

const SELECTOR = "a#tv-attr-logo";

function label(root: ParentNode): void {
  for (const a of root.querySelectorAll(SELECTOR)) {
    if (a.getAttribute("aria-label") !== ATTRIBUTION_LABEL)
      a.setAttribute("aria-label", ATTRIBUTION_LABEL);
  }
}

/** Names the attribution link inside `host`, now and whenever the chart replaces it. */
export function nameAttribution(host: HTMLElement): () => void {
  label(host);
  const observer = new MutationObserver(() => {
    label(host);
  });
  observer.observe(host, { childList: true, subtree: true });
  return () => {
    observer.disconnect();
  };
}
