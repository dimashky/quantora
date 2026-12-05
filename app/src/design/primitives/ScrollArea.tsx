import * as ScrollAreaPrimitive from "@radix-ui/react-scroll-area";
import type { ComponentPropsWithRef } from "react";

import { cx } from "./cx";

export interface ScrollAreaProps extends Omit<
  ComponentPropsWithRef<typeof ScrollAreaPrimitive.Root>,
  "aria-label"
> {
  /** Names the scrollable region; the viewport is focusable so keys can scroll it. */
  "aria-label": string;
}

export function ScrollArea({
  className,
  children,
  "aria-label": label,
  ...props
}: ScrollAreaProps) {
  return (
    <ScrollAreaPrimitive.Root
      className={cx("q-scroll", className)}
      type="hover"
      {...props}
    >
      <ScrollAreaPrimitive.Viewport
        className="q-scroll-viewport"
        role="region"
        aria-label={label}
        tabIndex={0}
      >
        {children}
      </ScrollAreaPrimitive.Viewport>
      <ScrollAreaPrimitive.Scrollbar
        className="q-scrollbar"
        orientation="vertical"
      >
        <ScrollAreaPrimitive.Thumb className="q-scroll-thumb" />
      </ScrollAreaPrimitive.Scrollbar>
      <ScrollAreaPrimitive.Scrollbar
        className="q-scrollbar"
        orientation="horizontal"
      >
        <ScrollAreaPrimitive.Thumb className="q-scroll-thumb" />
      </ScrollAreaPrimitive.Scrollbar>
      <ScrollAreaPrimitive.Corner />
    </ScrollAreaPrimitive.Root>
  );
}
