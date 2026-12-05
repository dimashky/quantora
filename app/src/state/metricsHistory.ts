/**
 * The memory history behind the System monitor's chart: the last 10 minutes of samples
 * from `system.metrics`, collected from app start so the chart has a past when it opens.
 *
 * Bounded twice over: by time (the window) and by count (if samples ever arrive faster
 * than the engine's 2 s). It lives outside React state, so recording a sample re-renders
 * nothing; the chart reads it on its own schedule.
 */

export interface MemorySample {
  /** Epoch milliseconds. */
  t: number;
  swap: number;
  compressed: number;
  /** The engine's phys_footprint; null when the engine could not read it. */
  engine: number | null;
}

export const WINDOW_MS = 10 * 60_000;
/** 10 minutes at the engine's 2 s cadence is 300; twice that is a hard ceiling. */
export const MAX_SAMPLES = 600;

class MetricsHistory {
  private buf: MemorySample[] = [];

  /** Records a `system.metrics` payload; ignores one that is malformed, repeated or late. */
  record(payload: Record<string, unknown>): void {
    const { t, swap_used, compressed_bytes, engine_footprint } = payload;
    if (
      typeof t !== "number" ||
      typeof swap_used !== "number" ||
      typeof compressed_bytes !== "number"
    )
      return;
    const last = this.buf.at(-1);
    if (last && t <= last.t) return;
    this.buf.push({
      t,
      swap: swap_used,
      compressed: compressed_bytes,
      engine: typeof engine_footprint === "number" ? engine_footprint : null,
    });
    const cutoff = t - WINDOW_MS;
    let drop = 0;
    while (drop < this.buf.length && (this.buf[drop]?.t ?? 0) < cutoff) drop++;
    drop = Math.max(drop, this.buf.length - MAX_SAMPLES);
    if (drop > 0) this.buf.splice(0, drop);
  }

  samples(): readonly MemorySample[] {
    return this.buf;
  }

  clear(): void {
    this.buf = [];
  }
}

export const metricsHistory = new MetricsHistory();
