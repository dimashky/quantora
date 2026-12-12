import type {
  IPrimitivePaneRenderer,
  ISeriesPrimitive,
  Logical,
  SeriesAttachedParameter,
  UTCTimestamp,
} from "lightweight-charts";

import type { ColorTokens } from "../../design/tokens";
import { withAlpha } from "../../shared/chartColors";
import type { Anchor, ManualDrawing, Tool } from "./useManualDrawings";
import {
  DEFAULT_MANUAL_DRAWING_COLOR,
  type DrawingColor,
  drawingColor,
  type TimeAxis,
} from "./drawings";
import { lowerBound } from "./window";

export interface Point {
  x: number;
  y: number;
}
export interface DrawingGeometry {
  shape: Tool;
  anchors: readonly Anchor[];
  color?: DrawingColor;
  label?: string;
}
export const FIB_RATIOS = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1] as const;
export const fibPrice = (a: number, b: number, ratio: number) =>
  a * ratio + b * (1 - ratio);

export function measure(a: Anchor, b: Anchor, win: Pick<TimeAxis, "ts">) {
  if (a.ts == null || b.ts == null) return null;
  const delta = b.price - a.price;
  return {
    delta,
    percent: a.price === 0 ? null : (100 * delta) / a.price,
    elapsed: Math.abs(b.ts - a.ts),
    bars: Math.abs(lowerBound(win.ts, b.ts) - lowerBound(win.ts, a.ts)),
  };
}

export function validAnchors(shape: Tool, a: Anchor, b: Anchor) {
  if (a.ts == null || b.ts == null) return false;
  if (shape === "rectangle" || shape === "fibonacci")
    return a.ts !== b.ts && a.price !== b.price;
  return a.ts !== b.ts || a.price !== b.price;
}

type Canvas = Parameters<IPrimitivePaneRenderer["draw"]>[0];

interface Bounds {
  x: number;
  y: number;
  w: number;
  h: number;
}

interface Projected {
  handles: Point[];
  lines: { a: Point; b: Point; label?: string }[];
  box?: Bounds;
}

function distance(p: Point, a: Point, b: Point) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const lengthSquared = dx * dx + dy * dy;
  const f = lengthSquared
    ? Math.max(
        0,
        Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / lengthSquared),
      )
    : 0;
  return Math.hypot(p.x - a.x - f * dx, p.y - a.y - f * dy);
}

function contains(box: Bounds, point: Point) {
  return (
    point.x >= box.x &&
    point.x <= box.x + box.w &&
    point.y >= box.y &&
    point.y <= box.y + box.h
  );
}

function fitLabel(
  context: CanvasRenderingContext2D,
  label: string,
  width: number,
) {
  if (context.measureText(label).width <= width) return label;
  const chars = Array.from(label);
  let low = 0;
  let high = chars.length;
  while (low < high) {
    const mid = Math.ceil((low + high) / 2);
    if (context.measureText(chars.slice(0, mid).join("") + "…").width <= width)
      low = mid;
    else high = mid - 1;
  }
  return low > 0 ? chars.slice(0, low).join("") + "…" : "";
}

function paintLabel(
  context: CanvasRenderingContext2D,
  size: { width: number; height: number },
  item: DrawingGeometry,
  geometry: Projected,
  color: string,
  colors: ColorTokens,
): Bounds | null {
  const [a, b] = geometry.handles;
  if (!item.label || !a || size.width < 30 || size.height < 23) return null;
  const text = fitLabel(context, item.label, Math.min(248, size.width - 18));
  if (!text) return null;

  const w = Math.ceil(context.measureText(text).width) + 12;
  const h = 17;
  const anchorX =
    item.shape === "level" ? size.width : b ? (a.x + b.x) / 2 : a.x;
  const anchorY =
    geometry.box?.y ??
    (b
      ? item.shape === "fibonacci"
        ? Math.min(a.y, b.y)
        : (a.y + b.y) / 2
      : a.y);
  const x = Math.max(3, Math.min(size.width - w - 3, anchorX - w / 2));
  const y = Math.max(3, Math.min(size.height - h - 3, anchorY - h - 4));
  context.fillStyle = colors.raised;
  context.fillRect(x, y, w, h);
  context.fillStyle = color;
  context.fillRect(x, y, 2, h);
  context.fillStyle = colors.snow;
  context.fillText(text, x + 6, y + 12);
  return { x, y, w, h };
}

export class ManualDrawingPrimitive implements ISeriesPrimitive {
  private attachedTo: SeriesAttachedParameter | null = null;
  private win: TimeAxis | null = null;
  private items: readonly ManualDrawing[] = [];
  private selection: string | null = null;
  private draft: DrawingGeometry | null = null;
  private cursor: Point | null = null;
  private replacedId: string | null = null;
  private readonly labelHits: { item: ManualDrawing; box: Bounds }[] = [];
  private colors: ColorTokens | null = null;
  private readonly renderer = {
    draw: (target: Canvas) => {
      this.draw(target);
    },
  };
  private readonly view = {
    zOrder: () => "top" as const,
    renderer: () => this.renderer,
  };
  private readonly views = [this.view];

  attached(parameters: SeriesAttachedParameter) {
    this.attachedTo = parameters;
  }
  detached() {
    this.attachedTo = null;
  }
  paneViews() {
    return this.views;
  }
  setView(
    win: TimeAxis,
    items: readonly ManualDrawing[],
    selected: string | null,
    colors: ColorTokens,
  ) {
    if (
      this.win === win &&
      this.items === items &&
      this.selection === selected &&
      this.colors === colors
    )
      return;
    this.win = win;
    this.items = items;
    this.labelHits.length = 0;
    this.selection = selected;
    this.colors = colors;
    this.attachedTo?.requestUpdate();
  }
  setPreview(
    draft: DrawingGeometry | null,
    cursor: Point | null = null,
    replacedId: string | null = null,
  ) {
    if (
      this.cursor?.x === cursor?.x &&
      this.cursor?.y === cursor?.y &&
      this.replacedId === replacedId &&
      this.draft?.shape === draft?.shape &&
      this.draft?.color === draft?.color &&
      this.draft?.label === draft?.label &&
      this.draft?.anchors.length === draft?.anchors.length &&
      (!draft ||
        draft.anchors.every((anchor, index) => {
          const previous = this.draft?.anchors[index];
          return previous?.price === anchor.price && previous.ts === anchor.ts;
        }))
    )
      return;
    this.replacedId = replacedId;
    this.draft = draft;
    this.cursor = cursor;
    this.attachedTo?.requestUpdate();
  }

  private xAt(index: number) {
    const shown = this.win?.tsDisplay[index];
    return shown === undefined
      ? null
      : (this.attachedTo?.chart
          .timeScale()
          .timeToCoordinate((shown / 1000) as UTCTimestamp) ?? null);
  }

  anchorAt(point: Point, level = false): Anchor | null {
    const attached = this.attachedTo;
    const win = this.win;
    if (!attached || !win) return null;
    const price = attached.series.coordinateToPrice(point.y);
    if (price === null || !Number.isFinite(price)) return null;
    if (level) return { price };
    const first = this.xAt(0);
    const last = this.xAt(win.ts.length - 1);
    const scale = attached.chart.timeScale();
    const mouseIndex = scale.coordinateToLogical(point.x);
    // The slots at either end extend half a bar past their centers.
    const firstIndex = first === null ? null : scale.coordinateToLogical(first);
    const lastIndex = last === null ? null : scale.coordinateToLogical(last);
    if (
      mouseIndex === null ||
      firstIndex === null ||
      lastIndex === null ||
      mouseIndex < firstIndex ||
      mouseIndex > lastIndex
    )
      return null;
    const time = scale.coordinateToTime(point.x);
    if (typeof time !== "number") return null;
    const index = lowerBound(win.tsDisplay, time * 1000);
    const left = this.xAt(index - 1);
    const right = this.xAt(index);
    const nearest =
      left !== null &&
      (right === null || Math.abs(left - point.x) < Math.abs(right - point.x))
        ? index - 1
        : index;
    const ts = win.ts[nearest];
    return ts === undefined ? null : { ts, price };
  }

  step(point: Point, dx: number, dy: number, level: boolean): Point {
    const win = this.win;
    const attached = this.attachedTo;
    if (!attached || !win) return point;
    const { width, height } = attached.chart.paneSize(0);
    const scale = attached.chart.timeScale();
    const logical = scale.coordinateToLogical(point.x);
    const x =
      logical === null || dx === 0
        ? point.x
        : (scale.logicalToCoordinate((logical + dx) as Logical) ?? point.x);
    const first = level ? null : this.xAt(0);
    const last = level ? null : this.xAt(win.ts.length - 1);
    const minX = Math.max(0, first ?? 0);
    const maxX = Math.min(width - 1, last ?? width - 1);
    return {
      x: minX <= maxX ? Math.max(minX, Math.min(maxX, x)) : point.x,
      y: Math.max(0, Math.min(height - 1, point.y + dy)),
    };
  }

  private project(anchor: Anchor): Point | null {
    const win = this.win;
    const attached = this.attachedTo;
    if (!win || !attached) return null;
    const y = attached.series.priceToCoordinate(anchor.price);
    if (y === null || !Number.isFinite(y)) return null;
    if (anchor.ts == null) return { x: 0, y };
    const index = lowerBound(win.ts, anchor.ts);
    const x = this.xAt(index);
    const right = win.ts[index];
    if (x === null || right === undefined) return null;
    if (right === anchor.ts) return { x, y };
    const previous = win.ts[index - 1];
    const left = this.xAt(index - 1);
    if (previous === undefined || left === null) return null;
    return {
      x: left + (x - left) * ((anchor.ts - previous) / (right - previous)),
      y,
    };
  }

  private geometry(
    item: DrawingGeometry,
    width: number,
    height: number,
  ): Projected | null {
    const [first, second] = item.anchors;
    if (!first) return null;
    const a = this.project(first);
    if (!a) return null;
    if (item.shape === "level") {
      if (a.y < -11 || a.y > height + 11) return null;
      return {
        handles: [{ x: width / 2, y: a.y }],
        lines: [{ a, b: { x: width, y: a.y } }],
      };
    }
    if (!second) return { handles: [a], lines: [] };
    const b = this.project(second);
    if (!b) return null;
    const left = Math.min(a.x, b.x);
    const right = Math.max(a.x, b.x);
    if (
      right < -11 ||
      left > width + 11 ||
      Math.max(a.y, b.y) < -11 ||
      Math.min(a.y, b.y) > height + 11
    )
      return null;
    if (item.shape === "fibonacci") {
      const lines = FIB_RATIOS.flatMap((ratio) => {
        const y = this.attachedTo?.series.priceToCoordinate(
          fibPrice(first.price, second.price, ratio),
        );
        return y == null
          ? []
          : [
              {
                a: { x: left, y },
                b: { x: right, y },
                label: `${String(Number((ratio * 100).toFixed(1)))}%`,
              },
            ];
      });
      return { handles: [a, b], lines };
    }
    if (item.shape === "rectangle") {
      const top = Math.min(a.y, b.y);
      const bottom = Math.max(a.y, b.y);
      const tl = { x: left, y: top };
      const tr = { x: right, y: top };
      const bl = { x: left, y: bottom };
      const br = { x: right, y: bottom };
      return {
        handles: [a, b],
        lines: [
          { a: tl, b: tr },
          { a: tr, b: br },
          { a: br, b: bl },
          { a: bl, b: tl },
        ],
        box: { x: left, y: top, w: right - left, h: bottom - top },
      };
    }
    return { handles: [a, b], lines: [{ a, b }] };
  }

  pickHandle(point: Point, width: number, height: number) {
    const selected = this.items.find((item) => item.id === this.selection);
    if (selected) {
      const index = this.geometry(selected, width, height)?.handles.findIndex(
        (p) => Math.hypot(point.x - p.x, point.y - p.y) <= 11,
      );
      if (index !== undefined && index >= 0) return { item: selected, index };
    }
    return null;
  }

  pick(point: Point, width: number, height: number, includeFilledArea = false) {
    const handle = this.pickHandle(point, width, height);
    if (handle) return handle.item;
    for (let i = this.labelHits.length - 1; i >= 0; i--) {
      const hit = this.labelHits[i];
      if (hit && contains(hit.box, point)) return hit.item;
    }
    let filled: ManualDrawing | null = null;
    for (let i = this.items.length - 1; i >= 0; i--) {
      const item = this.items[i];
      if (!item) continue;
      const geometry = this.geometry(item, width, height);
      if (geometry?.lines.some(({ a, b }) => distance(point, a, b) <= 7))
        return item;
      const box = geometry?.box;
      if (includeFilledArea && !filled && box && contains(box, point))
        filled = item;
    }
    return filled;
  }

  private draw(target: Canvas) {
    const colors = this.colors;
    if (!colors) return;
    target.useMediaCoordinateSpace(({ context, mediaSize }) => {
      this.labelHits.length = 0;
      const paint = (
        item: DrawingGeometry,
        handles: boolean,
        preview: boolean,
      ) => {
        const geometry = this.geometry(item, mediaSize.width, mediaSize.height);
        if (!geometry) return null;
        const color = drawingColor(
          item.color ?? DEFAULT_MANUAL_DRAWING_COLOR,
          colors,
        );
        context.strokeStyle = color;
        context.lineWidth = handles ? 2 : 1.5;
        context.fillStyle = withAlpha(color, 0.13);
        if (geometry.box) {
          const { x, y, w, h } = geometry.box;
          context.fillRect(x, y, w, h);
        }
        context.setLineDash(preview ? [5, 4] : []);
        context.fillStyle = color;
        context.font = "11px sans-serif";
        for (const { a, b, label } of geometry.lines) {
          context.beginPath();
          context.moveTo(a.x, a.y);
          context.lineTo(b.x, b.y);
          context.stroke();
          if (label) context.fillText(label, Math.max(3, a.x + 4), a.y - 3);
        }
        if (handles) {
          context.setLineDash([]);
          for (const p of geometry.handles) {
            context.beginPath();
            context.arc(p.x, p.y, 4, 0, 2 * Math.PI);
            context.fill();
          }
        }
        return paintLabel(context, mediaSize, item, geometry, color, colors);
      };
      for (const item of this.items) {
        if (item.id === this.replacedId) continue;
        const box = paint(item, item.id === this.selection, false);
        if (box) this.labelHits.push({ item, box });
      }
      if (this.draft) paint(this.draft, true, true);
      if (this.cursor) {
        context.strokeStyle = colors.series4;
        context.setLineDash([]);
        context.strokeRect(this.cursor.x - 5, this.cursor.y - 5, 10, 10);
      }
    });
  }
}
