import * as DialogPrimitive from "@radix-ui/react-dialog";
import type { ComponentPropsWithRef, ReactNode } from "react";

import { cx } from "./cx";

export const Dialog = DialogPrimitive.Root;
export const DialogTrigger = DialogPrimitive.Trigger;
export const DialogClose = DialogPrimitive.Close;

export interface DialogContentProps extends Omit<
  ComponentPropsWithRef<typeof DialogPrimitive.Content>,
  "title"
> {
  /** Sentence case; it names the dialog for assistive tech. */
  title: string;
  description?: ReactNode;
}

export function DialogContent({
  title,
  description,
  className,
  children,
  ...props
}: DialogContentProps) {
  // Without a description, tell Radix there is none rather than leave a dangling reference.
  const describedBy =
    description === undefined ? { "aria-describedby": undefined } : {};
  return (
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay className="q-dialog-overlay" />
      <DialogPrimitive.Content
        className={cx("q-dialog", className)}
        {...describedBy}
        {...props}
      >
        <DialogPrimitive.Title className="q-dialog-title">
          {title}
        </DialogPrimitive.Title>
        {description !== undefined && (
          // A <div>, not Radix's default <p>, so block content (<p>, <ul>) is valid.
          <DialogPrimitive.Description asChild>
            <div className="q-dialog-description">{description}</div>
          </DialogPrimitive.Description>
        )}
        {children}
        <DialogPrimitive.Close
          className="q-icon-button q-press q-dialog-close"
          aria-label="Close"
        >
          <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
            <path
              d="M2 2l8 8M10 2l-8 8"
              stroke="currentColor"
              strokeWidth="1.5"
            />
          </svg>
        </DialogPrimitive.Close>
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  );
}
