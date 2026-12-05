/** Glyphs specific to the Asset workspace (1.5 px strokes, currentColor). */

/** A ledger page with a mark in the margin: where the bars came from. */
export function EvidenceGlyph() {
  return (
    <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
      <rect
        x="2.25"
        y="1.75"
        width="9.5"
        height="10.5"
        rx="1.5"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
      />
      <path
        d="M4.75 5h4.5M4.75 7.5h4.5M4.75 10h2.5"
        stroke="currentColor"
        strokeWidth="1.25"
      />
    </svg>
  );
}

/** An open circle with an arrowhead: read again. */
export function ReloadGlyph() {
  return (
    <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
      <path
        d="M11.5 7a4.5 4.5 0 1 1-1.32-3.18"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
      <path
        d="M10.75 1.5v2.75H8"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** The chart's provenance marks, drawn the same way for the key and the issue list. */
export function MarkGlyph({ kind }: { kind: string }) {
  return (
    <svg
      className="q-mark-glyph"
      width="14"
      height="14"
      viewBox="0 0 14 14"
      aria-hidden="true"
    >
      {kind === "outlier" && (
        <circle
          cx="7"
          cy="7"
          r="3.25"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
        />
      )}
      {kind === "ohlc_invalid" && (
        <path d="M7 2.8L11.2 7 7 11.2 2.8 7z" fill="currentColor" />
      )}
      {kind === "revised" && (
        <circle cx="7" cy="7" r="2.4" fill="currentColor" />
      )}
      {(kind === "gap" ||
        kind === "band" ||
        kind === "missing_volume" ||
        kind === "zero_volume") && (
        <>
          <rect
            x="3"
            y="1"
            width="8"
            height="12"
            rx="1"
            fill="currentColor"
            opacity="0.28"
          />
          {kind === "gap" && (
            <path
              d="M3.5 1v2.5M3.5 5.5v3M3.5 10.5V13"
              stroke="currentColor"
              strokeWidth="1.25"
            />
          )}
        </>
      )}
      {kind === "duplicate_in_source" && (
        <path d="M4 4.5h6M4 9.5h6" stroke="currentColor" strokeWidth="1.5" />
      )}
    </svg>
  );
}
