import type {
  IChartApi,
  ISeriesApi,
  MouseEventParams,
} from "lightweight-charts";
import {
  type RefObject,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import type { ColorTokens } from "../../design/tokens";
import type { DrawingContextTarget } from "./DrawingContextMenu";
import { DEFAULT_MANUAL_DRAWING_COLOR } from "./drawings";
import { formatPrice } from "./format";
import {
  type DrawingGeometry,
  ManualDrawingPrimitive,
  measure,
  type Point,
  validAnchors,
} from "./manualDrawingPrimitive";
import {
  type Anchor,
  type ManualDrawing,
  type ManualDrawings,
  TOOL_LABELS,
} from "./useManualDrawings";
import type { BarWindow } from "./window";

interface ChartHandles {
  chart: IChartApi;
  candles: ISeriesApi<"Candlestick">;
}
export interface DrawingInteraction {
  click: (event: MouseEventParams) => boolean;
  move: (event: MouseEventParams) => void;
  detach: () => void;
}
const NO_DRAWINGS: readonly ManualDrawing[] = [];

type Measurement = NonNullable<ReturnType<typeof measure>>;

function elapsedTime(ms: number) {
  const minutes = Math.floor(ms / 60_000);
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  return (
    [
      days && `${String(days)}d`,
      hours && `${String(hours)}h`,
      minutes % 60 && `${String(minutes % 60)}m`,
    ]
      .filter(Boolean)
      .join(" ") || (ms ? `${String(ms / 1000)}s` : "0m")
  );
}

export function ManualDrawingLayer({
  drawing,
  win,
  handles,
  host,
  register,
  suppressClick,
  openContextMenu,
  colors,
  precision,
}: {
  drawing: ManualDrawings;
  win: BarWindow;
  handles: RefObject<ChartHandles | null>;
  host: RefObject<HTMLDivElement | null>;
  register: (interaction: DrawingInteraction | null) => void;
  suppressClick: (point: Point) => void;
  openContextMenu: (target: DrawingContextTarget) => void;
  colors: ColorTokens;
  precision: number;
}) {
  const primitive = useRef<ManualDrawingPrimitive | null>(null);
  const latest = useRef({ drawing, win, colors });
  const [phase, setPhase] = useState<"first" | "second" | "invalid">("first");
  const [measurement, setMeasurement] = useState<Measurement | null>(null);
  const tool = drawing.tool;

  useLayoutEffect(() => {
    latest.current = { drawing, win, colors };
    primitive.current?.setView(
      win,
      drawing.hidden ? NO_DRAWINGS : drawing.items,
      drawing.selected,
      colors,
    );
  });

  useEffect(() => {
    const h = handles.current;
    const element = host.current;
    if (!h || !element) return;
    const layer = new ManualDrawingPrimitive();
    primitive.current = layer;
    h.candles.attachPrimitive(layer);
    const current = latest.current;
    layer.setView(
      current.win,
      current.drawing.hidden ? NO_DRAWINGS : current.drawing.items,
      current.drawing.selected,
      current.colors,
    );

    let tap: { pointer: number; start: Point } | null = null;
    let first: Anchor | null = null;
    let cursor: Point | null = null;
    let completed: DrawingGeometry | null = null;
    let drag: {
      item: ManualDrawing;
      index: number;
      pointer: number;
      next: Anchor | null;
    } | null = null;
    const focusFrame = tool
      ? requestAnimationFrame(() => {
          if (!element.contains(document.activeElement))
            element.focus({ preventScroll: true });
        })
      : null;

    const previewAt = (point: Point | null, keyboard = false) => {
      if (!tool || drag) return;
      if (completed) {
        layer.setPreview(completed, keyboard ? point : null);
        return;
      }
      const anchor = point && layer.anchorAt(point, tool === "level");
      const anchors = first
        ? anchor
          ? [first, anchor]
          : [first]
        : anchor
          ? [anchor]
          : [];
      layer.setPreview({ shape: tool, anchors }, keyboard ? point : null);
    };

    const returnFocus = () => {
      document
        .getElementById(latest.current.drawing.triggerId)
        ?.focus({ preventScroll: true });
    };
    const place = (point: Point, keyboard = false) => {
      const { drawing: state, win: window } = latest.current;
      if (!tool || (tool !== "ruler" && !state.canWrite)) return;
      const anchor = layer.anchorAt(point, tool === "level");
      if (!anchor) return;
      if (completed) {
        completed = null;
        setMeasurement(null);
      }
      let anchors = [anchor];
      if (tool !== "level") {
        if (!first) {
          first = anchor;
          setPhase("second");
          layer.setPreview({ shape: tool, anchors });
          return;
        }
        if (!validAnchors(tool, first, anchor)) {
          setPhase("invalid");
          return;
        }
        anchors = [first, anchor];
        first = null;
      }
      if (tool === "ruler") {
        completed = { shape: tool, anchors };
        const [a, b] = anchors;
        setMeasurement(a && b ? measure(a, b, window) : null);
        layer.setPreview(completed);
        setPhase("first");
      } else {
        const id = crypto.randomUUID();
        state.save(
          {
            id,
            shape: tool,
            anchors,
            color: DEFAULT_MANUAL_DRAWING_COLOR,
            label: "",
          },
          id,
        );
        state.choose(null);
        state.select(id);
        if (keyboard) returnFocus();
      }
    };

    let attached = true;
    const detach = () => {
      if (!attached) return;
      attached = false;
      h.candles.detachPrimitive(layer);
    };
    register({
      detach,
      click: (event) => {
        if (event.paneIndex !== 0 || !event.point) return !!tool;
        const state = latest.current.drawing;
        if (tool) return true;
        const { width, height } = h.chart.paneSize(0);
        const hit = layer.pick(event.point, width, height);
        const id = hit?.id ?? null;
        if (id !== state.selected) state.select(id);
        return hit !== null;
      },
      move: (event) => {
        if (tool)
          previewAt(event.paneIndex === 0 ? (event.point ?? null) : null);
      },
    });

    const plotPoint = (event: MouseEvent) => {
      const rect = h.chart
        .panes()[0]
        ?.getHTMLElement()
        ?.getBoundingClientRect();
      if (!rect) return null;
      const { width, height } = h.chart.paneSize(0);
      const point = {
        x: event.clientX - rect.left - h.chart.priceScale("left", 0).width(),
        y: event.clientY - rect.top,
      };
      return point.x >= 0 && point.y >= 0 && point.x < width && point.y < height
        ? { point, width, height }
        : null;
    };
    const contextMenu = (event: MouseEvent) => {
      if (
        event.defaultPrevented ||
        drag ||
        (event.target instanceof Element && event.target.closest("button, a"))
      )
        return;
      const plot = plotPoint(event);
      if (!plot) return;
      const hit = layer.pick(plot.point, plot.width, plot.height, true);
      if (!hit) return;
      event.preventDefault();
      tap = null;
      suppressClick(plot.point);
      const { drawing: state, win: window } = latest.current;
      if (state.tool) state.choose(null);
      state.select(hit.id);
      openContextMenu({
        id: hit.id,
        key: window.key,
        x: event.clientX,
        y: event.clientY,
      });
    };
    const down = (event: PointerEvent) => {
      if (!event.isPrimary) {
        if (event.pointerType === "touch") tap = null;
        return;
      }
      if (event.button !== 0 || event.ctrlKey) return;
      const plot = plotPoint(event);
      if (!plot) return;
      if (tool) {
        tap = { pointer: event.pointerId, start: plot.point };
        return;
      }
      if (!latest.current.drawing.canWrite) return;
      const hit = layer.pickHandle(plot.point, plot.width, plot.height);
      if (!hit) return;
      event.preventDefault();
      event.stopPropagation();
      drag = {
        item: hit.item,
        index: hit.index,
        pointer: event.pointerId,
        next: null,
      };
      element.setPointerCapture(event.pointerId);
    };
    const move = (event: PointerEvent) => {
      if (tap?.pointer === event.pointerId) {
        const plot = plotPoint(event);
        if (
          !plot ||
          Math.hypot(plot.point.x - tap.start.x, plot.point.y - tap.start.y) > 7
        )
          tap = null;
      }
      if (drag?.pointer !== event.pointerId) return;
      const plot = plotPoint(event);
      const anchor =
        plot && layer.anchorAt(plot.point, drag.item.shape === "level");
      drag.next = anchor;
      const anchors = drag.item.anchors.map((p, i) =>
        i === drag?.index && anchor ? anchor : p,
      );
      layer.setPreview(
        anchor ? { ...drag.item, anchors } : null,
        null,
        anchor ? drag.item.id : null,
      );
    };
    const finish = (event: PointerEvent) => {
      if (tap?.pointer === event.pointerId) {
        const plot = plotPoint(event);
        if (
          event.type === "pointerup" &&
          plot &&
          Math.hypot(plot.point.x - tap.start.x, plot.point.y - tap.start.y) <=
            7
        ) {
          // The chart treats consecutive taps as a double-tap gesture.
          // Commit each completed pointer gesture once while a tool is armed.
          suppressClick(plot.point);
          element.focus({ preventScroll: true });
          place(plot.point);
        }
        tap = null;
      }
      if (event.pointerId !== drag?.pointer) return;
      const { item, index, next } = drag;
      drag = null;
      layer.setPreview(null);
      if (element.hasPointerCapture(event.pointerId))
        element.releasePointerCapture(event.pointerId);
      const previous = item.anchors[index];
      if (
        event.type !== "pointerup" ||
        !next ||
        !previous ||
        ((previous.ts ?? null) === (next.ts ?? null) &&
          previous.price === next.price)
      )
        return;
      const state = latest.current.drawing;
      const saved = state.items.find((drawing) => drawing.id === item.id);
      const current = saved?.anchors[index];
      if (
        !saved ||
        !current ||
        (previous.ts ?? null) !== (current.ts ?? null) ||
        previous.price !== current.price
      )
        return;
      const anchors = saved.anchors.map((p, i) => (i === index ? next : p));
      const [a, b] = anchors;
      if (
        saved.shape !== "level" &&
        (!a || !b || !validAnchors(saved.shape, a, b))
      )
        return;
      state.save({ ...saved, anchors }, saved.id);
    };
    const key = (event: KeyboardEvent) => {
      const state = latest.current.drawing;
      if (event.key === "Escape" && (tool || state.selected || drag)) {
        event.preventDefault();
        if (drag && element.hasPointerCapture(drag.pointer))
          element.releasePointerCapture(drag.pointer);
        tap = null;
        drag = null;
        layer.setPreview(null);
        state.choose(null);
        returnFocus();
        return;
      }
      if (!tool) return;
      const offsets: Record<string, Point> = {
        ArrowLeft: { x: -1, y: 0 },
        ArrowRight: { x: 1, y: 0 },
        ArrowUp: { x: 0, y: -8 },
        ArrowDown: { x: 0, y: 8 },
      };
      const offset = offsets[event.key];
      if (event.key !== "Enter" && !offset) return;
      event.preventDefault();
      const { width, height } = h.chart.paneSize(0);
      const location =
        cursor ??
        layer.step({ x: width / 2, y: height / 2 }, 0, 0, tool === "level");
      if (offset) {
        cursor = layer.step(location, offset.x, offset.y, tool === "level");
        previewAt(cursor, true);
      } else {
        cursor = location;
        place(location, true);
      }
    };

    element.addEventListener("pointerdown", down, true);
    element.addEventListener("pointermove", move);
    element.addEventListener("pointerup", finish);
    element.addEventListener("pointercancel", finish);
    element.addEventListener("lostpointercapture", finish);
    element.addEventListener("keydown", key);
    element.addEventListener("contextmenu", contextMenu);
    return () => {
      if (focusFrame !== null) cancelAnimationFrame(focusFrame);
      register(null);
      primitive.current = null;
      element.removeEventListener("pointerdown", down, true);
      element.removeEventListener("pointermove", move);
      element.removeEventListener("pointerup", finish);
      element.removeEventListener("pointercancel", finish);
      element.removeEventListener("lostpointercapture", finish);
      element.removeEventListener("keydown", key);
      element.removeEventListener("contextmenu", contextMenu);
      if (drag && element.hasPointerCapture(drag.pointer))
        element.releasePointerCapture(drag.pointer);
      detach();
    };
  }, [handles, host, register, suppressClick, openContextMenu, tool]);

  if (!tool) return null;
  return (
    <div className="q-drawing-status" role="status">
      <strong>{TOOL_LABELS[tool]}</strong>{" "}
      {measurement
        ? [
            `Δ price ${formatPrice(measurement.delta, precision)}`,
            measurement.percent === null
              ? "Percentage unavailable"
              : `${measurement.percent.toFixed(2)}%`,
            elapsedTime(measurement.elapsed),
            `${String(measurement.bars)} ${measurement.bars === 1 ? "bar" : "bars"}`,
          ].join(" · ")
        : phase === "invalid"
          ? "Choose a different second point."
          : tool === "level"
            ? "Choose a price."
            : phase === "second"
              ? "Choose a second point."
              : "Choose a first point."}{" "}
      <span className="q-visually-hidden">
        Use arrow keys and Enter to place a point. Escape cancels.
      </span>
    </div>
  );
}
