import type { LucideIcon } from "lucide-react";
import type { ComponentPropsWithRef } from "react";

import { ActivityMark } from "../../shared/Activity";
import { cx } from "./cx";

export interface ButtonProps extends ComponentPropsWithRef<"button"> {
  variant?: "default" | "primary" | "quiet" | "destructive";
  size?: "regular" | "compact";
  icon?: LucideIcon;
}

export function Button({
  variant = "default",
  size = "regular",
  icon: Icon,
  className,
  children,
  type = "button",
  ...props
}: ButtonProps) {
  const busy = props["aria-busy"] === true || props["aria-busy"] === "true";
  return (
    <button
      type={type}
      className={cx(
        "q-button",
        "q-press",
        variant !== "default" && `q-button--${variant}`,
        size === "compact" && "q-button--compact",
        className,
      )}
      {...props}
    >
      {busy ? (
        <ActivityMark />
      ) : (
        Icon && <Icon size={16} strokeWidth={1.75} aria-hidden="true" />
      )}
      {children}
    </button>
  );
}
