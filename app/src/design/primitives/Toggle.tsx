import * as TogglePrimitive from "@radix-ui/react-toggle";
import type { ComponentPropsWithRef } from "react";

import { cx } from "./cx";

export function Toggle({
  className,
  ...props
}: ComponentPropsWithRef<typeof TogglePrimitive.Root>) {
  return (
    <TogglePrimitive.Root
      className={cx("q-toggle q-press", className)}
      {...props}
    />
  );
}
