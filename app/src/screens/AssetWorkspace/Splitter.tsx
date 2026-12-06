/**
 * A resize handle with the ARIA separator pattern: focusable, `aria-valuenow/min/max`, moved
 * by the arrow keys (`step` per press, Home and End to the ends) and by pointer drag.
 *
 * `value` is in the splitter's own unit (pixels, a ratio). `grow` and `shrink` name the
 * arrow keys that make it larger and smaller; `fromPointer` turns a pointer position into a
 * value (the handle's element is given for measuring).
 */

import { type KeyboardEvent, type PointerEvent, useRef } from "react";

export interface SplitterProps {
  label: string;
  orientation: "vertical" | "horizontal";
  value: number;
  min: number;
  max: number;
  step: number;
  grow: string;
  shrink: string;
  onChange: (value: number) => void;
  fromPointer: (
    point: { clientX: number; clientY: number },
    el: HTMLElement,
  ) => number;
  valueText?: string;
  controls?: string;
  className?: string;
  /** Nothing to resize: ignores keys and the pointer and says so with aria-disabled. */
  disabled?: boolean;
}

export function Splitter(props: SplitterProps) {
  const { value, min, max, step } = props;
  const dragging = useRef(false);

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (props.disabled === true) return;
    let next: number | null = null;
    if (e.key === props.grow) next = value + step;
    else if (e.key === props.shrink) next = value - step;
    else if (e.key === "Home") next = min;
    else if (e.key === "End") next = max;
    if (next === null) return;
    e.preventDefault();
    props.onChange(next);
  };

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button > 0 || props.disabled === true) return;
    dragging.current = true;
    e.currentTarget.setPointerCapture(e.pointerId);
    e.preventDefault();
  };
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (!dragging.current) return;
    props.onChange(props.fromPointer(e, e.currentTarget));
  };
  const onPointerEnd = (e: PointerEvent<HTMLDivElement>) => {
    if (!dragging.current) return;
    dragging.current = false;
    e.currentTarget.releasePointerCapture(e.pointerId);
  };

  return (
    <div
      role="separator"
      tabIndex={0}
      aria-label={props.label}
      aria-orientation={props.orientation}
      aria-valuenow={value}
      aria-valuemin={min}
      aria-valuemax={max}
      aria-valuetext={props.valueText}
      aria-controls={props.controls}
      aria-disabled={props.disabled === true ? true : undefined}
      className={`q-splitter ${props.className ?? ""}`}
      data-orientation={props.orientation}
      onKeyDown={onKeyDown}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerEnd}
      onPointerCancel={onPointerEnd}
    />
  );
}
