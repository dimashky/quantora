/** The chat input: Enter sends, Shift+Enter adds a line, and a hint says so. */

import "./chat.css";

import { type Ref } from "react";

import { Button } from "../../design/primitives";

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
  return (
    <div className="q-composer-wrap">
      <form
        className="q-chat-ask"
        onSubmit={(e) => {
          e.preventDefault();
          onSubmit();
        }}
      >
        <textarea
          ref={inputRef}
          className="q-input q-composer"
          aria-label={label}
          placeholder={placeholder}
          value={value}
          maxLength={maxLength}
          rows={2}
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
        <Button
          type="submit"
          aria-busy={busy}
          disabled={disabled || busy || value.trim() === ""}
        >
          {busy ? busyLabel : sendLabel}
        </Button>
      </form>
      <p className="q-composer-hint">{hint}</p>
    </div>
  );
}
