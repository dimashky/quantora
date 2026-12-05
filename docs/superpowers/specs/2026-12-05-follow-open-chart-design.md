# Keep the open chart current — short design

**Status:** approved by the owner on 2026-12-05 ("Option 1, build it").

## Intent

Today a chart only changes when a sync runs: you press Sync, refresh a watchlist, or launch the app with refresh-on-launch turned on. The owner wants the chart on screen to pick up each new candle shortly after it closes, without pressing anything.

## Approaches considered

1. **Follow the open chart with small catch-up syncs (chosen).** While a chart is open and the app is in Sync mode, the app asks the engine for an incremental sync of that dataset each time a candle could have closed. The existing chart refresh on `data.updated` draws the new candles. This reuses the sync task, the rate limits, the egress gateway, the audit log and the offline rules.
2. **Tick-by-tick streaming.** Rejected for Phase 1:
   - It needs a WebSocket path through the egress gateway, which only allows plain HTTPS requests today.
   - The forming candle would have to be shown as provisional.
   - Alpaca's free plan has no consolidated real-time feed.
   This gets its own design later.

## Rules

- **When it runs.** Only while all of these hold:
  - the Asset screen shows a dataset;
  - the network mode is not offline;
  - the window is visible.

  Imported datasets (`import:` and `derived:import:` sources) are never followed, because there's nothing to sync them from.
- **How often.**
  - The interval is the timeframe, kept between 1 and 5 minutes; daily and longer timeframes use 15 minutes.
  - Checks land on wall-clock multiples of the interval, plus 5 s of grace, so a candle is fetched just after it closes.
  - Every provider timeframe closes on a multiple of 5 minutes, including Alpaca's 30m bars and the derived 1h/4h bars anchored at 09:30, and so does Alpaca's 15-minute delay. So the aligned checks catch each close without the UI knowing a provider's delay.
  - One check runs as soon as a chart opens, and again when the window becomes visible.
- **What it asks for.** `POST /sync` with `follow: true` for the one (instrument, timeframe) pair.
  - An active sync for the pair is reused, as before, so checks never stack.
  - A refusal (offline, no provider) stops following until the dataset, the mode or the visibility changes.
- **Task list.** Follow syncs are ordinary background sync tasks marked `follow` in their params. Each follow submission first deletes the pair's earlier *finished* follow tasks, so the task list holds at most one row per followed dataset instead of one per minute.
- **What doesn't change.**
  - Unfinished candles are still never stored or shown.
  - Stocks stay 15 minutes behind on the free plan.
  - Bad data is still flagged, never fixed.
- **On screen.** The toolbar shows a quiet "Auto-sync" mark while the chart is being followed. Its tooltip says that new candles appear shortly after they close.

## Left to the builder

- Where the scheduler lives in the app; it should be one small hook with a pure "next check" function.
- The test shapes: fake timers in vitest, and a pytest for the follow pruning.
