/**
 * Shown while an answer is on its way: three pulsing dots, a shimmering bar and a status line
 * that moves on every few seconds, so a slow model never looks stuck. Screen readers hear one
 * steady "working" label, not the changing phrases.
 */

import "./chat.css";

import { useEffect, useState } from "react";

export function Working({
  label,
  phrases,
  every = 2800,
}: {
  /** What a screen reader announces. */
  label: string;
  /** Shown one after another, then the last stays. */
  phrases: readonly string[];
  every?: number;
}) {
  const [i, setI] = useState(0);
  useEffect(() => {
    if (i >= phrases.length - 1) return;
    const t = setTimeout(() => {
      setI((n) => n + 1);
    }, every);
    return () => {
      clearTimeout(t);
    };
  }, [i, phrases.length, every]);
  const phrase = phrases[Math.min(i, phrases.length - 1)] ?? label;
  return (
    <div className="q-working q-enter" role="status" aria-label={label}>
      <span className="q-working-dots" aria-hidden="true">
        <i />
        <i />
        <i />
      </span>
      <span className="q-working-text" aria-hidden="true">
        <span key={phrase} className="q-working-phrase">
          {phrase}
        </span>
        <span className="q-working-bar" />
      </span>
    </div>
  );
}
