/** Glyphs specific to the Watchlists screen (1.5 px strokes, currentColor). */

export function Plus() {
  return (
    <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
      <path d="M6 2v8M2 6h8" stroke="currentColor" strokeWidth="1.5" />
    </svg>
  );
}

export function Pencil() {
  return (
    <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
      <path
        d="M2 10l.6-2.6L8.2 1.8l1.9 1.9-5.6 5.6L2 10z"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.25"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function Trash() {
  return (
    <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
      <path
        d="M2 3.25h8M4.75 3.25V2h2.5v1.25M3.25 3.25l.4 6.75h4.7l.4-6.75"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.25"
        strokeLinejoin="round"
      />
    </svg>
  );
}
