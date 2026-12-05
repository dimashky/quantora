# Newest-first sync

Approved by the owner on 5 Dec 2026 ("when sync, always start from now to past").

## Why

A first sync of a long dataset (5 years of 1m bars is about 2.6 million bars) used to fill
from the provider's earliest date forward. The chart showed nothing recent until the very
end. With newest-first, the latest bars arrive first, the chart is useful within seconds,
and older history keeps filling in behind it.

## Goals

- A dataset's first sync fetches from now backward, down to the requested start or the
  provider's earliest date.
- A later sync first catches up forward from the stored end, as before, so no hole opens at
  the recent end. Then it continues an unfinished backfill from the oldest stored bar.
- An interrupted backfill resumes where it stopped, within a page, like any sync.
- The chart sees new bars as they are stored, not only when the task ends.

## Non-goals

- No change to providers. The backward walk uses the existing forward
  `fetch_bars(start, end)` on successive windows; `end` is exclusive.
- No backfill for datasets synced before this change: they already hold their history.
- The follow syncs the app runs for the open chart never backfill; they stay small.

## Approaches considered

1. **Backward windows over the forward fetch (chosen).** Each window is one provider page
   of bars wide. Each window is fetched forward, page by page, through the existing loop.
   No provider changes; resume and pressure handling are reused.
2. **A newest-first fetch in each provider.** Binance accepts endTime-only requests;
   Alpaca's `sort=desc` is unconfirmed. Two adapters would change, and pages would arrive in
   reverse inside a page. Rejected: more surface for the same result.
3. **Fetch the last N days first, then run the old forward sync.** Recent data is quick,
   but the middle still fills oldest-first, and the overlap is fetched twice. Rejected.

## Design

- **Coverage column `history_floor_ts`** (migration `003`): older history still to fetch,
  down to this time. NULL means nothing is pending: the backfill finished, or the dataset
  was synced oldest-first before this change. It is internal; the API is unchanged.
- **Window width:** `BACKFILL_WINDOW_BARS` (1,000, Binance's klines page) bars of the
  timeframe, doubled for equities and ETFs (sessions and weekends leave calendar time
  empty). It is clamped at the floor. A window holding more bars than a provider page is
  still fine: its pages are stored one at a time.
- **Empty stretch above the history (added after the final review):** until a bar is found, each empty window doubles the next one's width, so a delisted symbol costs a few requests instead of one per window.
- **Stop rule:** at the floor, or once 30 days of consecutive empty windows lie below the
  oldest bar found (the provider has nothing older). Before any bar is found, the walk
  goes on to the floor, so a symbol with no recent bars still finds its history.
- **Run order:**
  1. Forward catch-up, when the dataset exists.
  2. Backward windows, when this is a first sync or a floor is pending and the run is not
     a follow sync.
  3. Clear the floor when the walk ends.
- **The window edge:** after each window, the first stored bars above it (up to 128) are
  validated again with the window's tail. Issues that need the older bars (an outlier at
  the edge) are recorded; `record_issues` skips the ones already stored.
- **`data.updated`:** published while the sync runs, at most once a second, merging the
  changed ranges in between; whatever is left is published when the run ends or stops.
  The app already prepends older ranges into an open window (up to its 20k cap) and
  refetches an empty chart on any update.
- **Splits and derivation** use the lowest bar the run stored as their start.

## Tests (engine, `tests/data/test_sync.py`)

The sync clock (`sync._now_ms`) is fixed in the tests, so windows are deterministic.

- A first sync fetches its windows newest first, and stores every bar.
- An interrupted backfill: the next sync catches up forward first, then continues the
  backfill from the oldest bar.
- A walk stops after 30 days with no bars below the oldest bar; the floor is cleared.
- A dataset with no recent bars still finds its older history.
- The bars either side of a window edge are validated together (the edge outlier).
- With no publish interval, the newest page is announced first.
- A follow sync never backfills.
- The existing tests keep passing, with the clock fixed just after their data.
