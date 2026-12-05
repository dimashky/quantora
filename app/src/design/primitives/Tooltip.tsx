import * as TooltipPrimitive from "@radix-ui/react-tooltip";
import {
  cloneElement,
  type ComponentPropsWithoutRef,
  type ReactElement,
  type ReactNode,
  type Ref,
  useCallback,
} from "react";

export function TooltipProvider({
  delayDuration = 500,
  ...props
}: ComponentPropsWithoutRef<typeof TooltipPrimitive.Provider>) {
  return <TooltipPrimitive.Provider delayDuration={delayDuration} {...props} />;
}

export interface TooltipProps {
  content: ReactNode;
  /** A single focusable element (usually a Button); it keeps its own focus ring. */
  children: ReactElement;
  side?: "top" | "right" | "bottom" | "left";
  /**
   * The id of the trigger's own description, when the tooltip only repeats it on screen.
   * The trigger then stays described by that element alone: Radix's own
   * `aria-describedby` (added while the tooltip is open) is left out, so a screen reader
   * hears the text once.
   */
  describedBy?: string | undefined;
}

export function Tooltip({
  content,
  children,
  side = "top",
  describedBy,
}: TooltipProps) {
  return (
    <TooltipPrimitive.Root>
      <TooltipPrimitive.Trigger asChild>
        {describedBy === undefined ? (
          children
        ) : (
          <OwnDescription describedBy={describedBy}>{children}</OwnDescription>
        )}
      </TooltipPrimitive.Trigger>
      <TooltipPrimitive.Portal>
        <TooltipPrimitive.Content
          className="q-tooltip"
          side={side}
          sideOffset={6}
        >
          {content}
        </TooltipPrimitive.Content>
      </TooltipPrimitive.Portal>
    </TooltipPrimitive.Root>
  );
}

type AnyHandler = (...args: unknown[]) => void;

function setRef<T>(ref: Ref<T> | undefined, value: T | null): void {
  if (typeof ref === "function") ref(value);
  else if (ref) ref.current = value;
}

/**
 * Stands between the Radix trigger and the child: passes the trigger's props and ref on
 * (event handlers run after the child's own), with `aria-describedby` set to the child's
 * own description only.
 */
function OwnDescription({
  describedBy,
  children,
  ref,
  ...fromTrigger
}: {
  describedBy: string;
  children: ReactElement;
  ref?: Ref<HTMLElement>;
  "aria-describedby"?: string;
} & Record<string, unknown>) {
  const own = children.props as Record<string, unknown>;
  const ownRef = own.ref as Ref<HTMLElement> | undefined;
  const both = useCallback(
    (node: HTMLElement | null) => {
      setRef(ownRef, node);
      setRef(ref, node);
    },
    [ownRef, ref],
  );
  const merged: Record<string, unknown> = { ...fromTrigger };
  for (const [key, value] of Object.entries(fromTrigger)) {
    const mine = own[key];
    if (
      /^on[A-Z]/.test(key) &&
      typeof value === "function" &&
      typeof mine === "function"
    ) {
      merged[key] = (...args: unknown[]) => {
        (mine as AnyHandler)(...args);
        (value as AnyHandler)(...args);
      };
    }
  }
  // Radix's own aria-describedby (its content's id while open) is replaced, not joined.
  const props: Record<string, unknown> = {
    ...merged,
    ref: both,
    "aria-describedby": describedBy,
  };
  // The ref is handed on to the child, never read here.
  // eslint-disable-next-line react-hooks/refs
  return cloneElement(children as ReactElement<Record<string, unknown>>, props);
}
