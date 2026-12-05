import type { ComponentPropsWithRef } from "react";

import { cx } from "./cx";

export interface ButtonProps extends ComponentPropsWithRef<"button"> {
  /**
   * "default" is a raised push button; "quiet" has no fill until hovered; "destructive"
   * is a raised button in the Fall text colour, for actions that remove data.
   */
  variant?: "default" | "quiet" | "destructive";
}

export function Button({
  variant = "default",
  className,
  type = "button",
  ...props
}: ButtonProps) {
  return (
    <button
      type={type}
      className={cx(
        "q-button",
        "q-press",
        variant === "quiet" && "q-button--quiet",
        variant === "destructive" && "q-button--destructive",
        className,
      )}
      {...props}
    />
  );
}
