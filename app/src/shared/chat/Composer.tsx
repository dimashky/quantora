/**
 * The chat input grows with what you type and keeps the send button inside it.
 * Enter sends, and Shift+Enter adds a line.
 */

import { ArrowUp } from "lucide-react";
import "./chat.css";
import { ActivityMark } from "../Activity";

import {
  type Ref,
  useId,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
} from "react";

const MAX_HEIGHT = 160;

export function Composer({
  value,
  onChange,
  onSubmit,
  label,
  placeholder,
  hint,
  sendLabel,
  busyLabel,
  busy = false,
  disabled = false,
  inputRef,
  maxLength = 2000,
}: {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  label: string;
  placeholder: string;
  hint: string;
  sendLabel: string;
  busyLabel: string;
  busy?: boolean;
  disabled?: boolean;
  inputRef?: Ref<HTMLTextAreaElement>;
  maxLength?: number;
}) {
  const hintId = useId();
  const own = useRef<HTMLTextAreaElement>(null);
  useImperativeHandle(
    inputRef,
    () => own.current ?? document.createElement("textarea"),
  );
  // Grow with the text, up to a limit, then scroll.
  useLayoutEffect(() => {
    const el = own.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${String(Math.min(el.scrollHeight, MAX_HEIGHT))}px`;
  }, [value]);

  const empty = value.trim() === "";
  return (
    <div className="q-composer-wrap">
      <form
        className="q-composer-box"
        data-disabled={disabled ? "" : undefined}
        onSubmit={(e) => {
          e.preventDefault();
          onSubmit();
        }}
      >
        <textarea
          ref={own}
          className="q-composer"
          aria-label={label}
          aria-describedby={hintId}
          placeholder={placeholder}
          value={value}
          maxLength={maxLength}
          rows={1}
          disabled={disabled}
          onChange={(e) => {
            onChange(e.target.value);
          }}
          onKeyDown={(e) => {
            if (
              e.key === "Enter" &&
              !e.shiftKey &&
              !e.nativeEvent.isComposing
            ) {
              e.preventDefault();
              onSubmit();
            }
          }}
        />
        <button
          type="submit"
          className="q-send q-press"
          aria-label={busy ? busyLabel : sendLabel}
          aria-busy={busy}
          title={busy ? busyLabel : sendLabel}
          disabled={disabled || busy || empty}
        >
          {busy ? <ActivityMark /> : <ArrowUp size={16} aria-hidden="true" />}
        </button>
      </form>
      <p id={hintId} className="q-composer-hint">
        {hint}
      </p>
    </div>
  );
}
