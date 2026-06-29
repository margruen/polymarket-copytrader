# Polymarket Copy-Trade Backtester — Design

**Date:** 2026-06-30
**Status:** Approved design (revised after review), pre-implementation
**Builds on:** the live `pmct` system (reuses `classify_trade`, `order_for_signal`,
`scoring`).

## Purpose

Backtest the copy-trade strategy in two sequential phases:

- **Phase A — validate the edge (walk-forward):** does "rank accounts on resolved-market
  performance, then copy the top-K's entries" produce positive *forward* P&L, and does it
  survive a realistic latency + slippage haircut?
- **Phase B — tune the copy policy:** given the edge exists, which rules (entry size
  threshold, consensus N, setup types, exit handling) maximize it?

The headline output is a **breakeven surface**: how much slippage *and* follow-lag the
edge tolerates before P&L crosses zero.

## What this backtest is NOT

It does not reproduce live fills exactly — Polymarket exposes no historical L2 order-book
depth. The optimism a naive copy-backtest hides is **not** the ES "passive-fill artifact"
(a resting limit assumed to fill when it wouldn't); the source's trade is a real executed
print. The real optimism is **latency + taker-slippage + market-impact**: you copy *after*
the source, on an approval-gated delay, taking liquidity at a moved price. This design
surfaces that via two explicit, swept knobs (lag and haircut) and a fill-probability gate.

## Architecture

A standalone `pmct.backtest` package with its **own cache DB** (`backtest.db`), separate
from the live `pmct.db`. Two phases:

- **Phase 1 — `fetch`** (network): pull historical data into the cache. Resumable.
- **Phase 2 — `run`** (offline): replay over the cache. Sweeps re-run with zero refetch.

The replay reuses the **same** `classify_trade` (detection parity anchor) and
`order_for_signal` (sizing) the live system uses; only the fill, settlement, and
walk-forward harness are backtest-specific.

## Phase 1 — Fetch & cache

Resumable, with a per-account cursor (like the live watcher) so rate-limited pagination
can resume rather than restart.

1. **Candidate universe:** accounts appearing in the historical `/trades`/`/activity`
   window (same trades-feed seeding live discovery).
2. **Per account:** full `/activity` history (paginated as far back as the API allows).
3. **Per touched market (conditionId):** resolution outcome via Gamma (`closed` +
   final `outcomePrices` → winning outcome) and the market's traded **volume** (depth proxy).
4. **Per touched token, around trade times:** price series via CLOB
   `/prices-history?market={token_id}&startTs&endTs&fidelity` (verified live) — used for
   the empirical lag/drift fill model.

### Cache tables (`backtest.db`)

- `bt_trades(address, trade_id, market_id, side, action, size, price, ts)` — same shape
  as live `seen_trades`.
- `bt_resolutions(market_id, resolved, winning_outcome, volume, end_date)`.
- `bt_price_series(token_id, t, p)` — time/price points for drift lookups.
- `bt_fetch_cursor(address, last_ts)` — resumability.
- `bt_meta(fetched_at, window_start, window_end)` — actual span fetched (logged).

## Phase 2 — Replay engine

### Fill model (two realism knobs + a miss gate)

For a copied entry detected at the source's trade (`source_ts`, `source_price`):

- **lag** (seconds): your arrival delay. `arrival_price = price_series(token, source_ts + lag)`
  — the market's *actual* price when you'd realistically act (empirical drift).
- **haircut** (¢, probability units): adverse taker slippage on top: a BUY fills at
  `arrival_price + haircut`, a SELL at `arrival_price − haircut`.
- **max_chase**: if `arrival_price` has moved beyond `source_price + max_chase` (BUY) /
  below `source_price − max_chase` (SELL), the copy is a **MISS** — not filled, recorded
  and counted (this is the "price ran away before you got in" case, i.e. fill probability).

`lag=0, haircut=0, max_chase=∞` recovers the ceiling (≈ source price). Both knobs are
**swept**; results form a 2D surface.

### Sizing

Reuse `order_for_signal`. `shares = usdc / fill_price`. `copy_ratio` is frozen at the
**simulated** first fill (not the source's size), so `ADD_HELD`/`*_EXIT_HELD` mirror our
actual simulated holding. A **depth-proxy guard**: when a proposed copy's notional exceeds
`max_pct_of_volume × market_volume`, log a warning and (configurably) skip — guards the
thin-book assumption, especially for proportional `ADD_HELD` from whale sources.

### Settlement (two modes; A is the headline)

- **Mode A — round-trip:** enter on the source's buy (fill model above); for each source
  sell, mirror a proportional sell (`copy_ratio` applied) at its fill; round-trip P&L =
  share-weighted average exit. Any shares still held when the market resolves settle at the
  real outcome (1/0).
- **Mode B — hold-to-resolution:** enter on the source's buy, always settle at the resolved
  outcome; ignore source exits.

Both run on the same data; the **A−B gap** quantifies how much edge depends on timing the
source's exit vs. picking the right markets — itself a finding.

P&L per copy = `shares × (exit_price − entry_price)`, minus `fee_bps` per side (both legs).

## Walk-forward (Phase A; single split, multiple T)

- Split at date **T**. **Train:** for each candidate, run the *same settlement engine* over
  their own trades resolved **before T** → realized win-rate/ROI → feed
  `scoring.score_account` / `rank_and_select` → top-K. **Test:** copy only the top-K's
  entries **after T**.
- No look-ahead: ranking never sees the trades it copies.
- **Robustness:** run the split at **2–3 different T values**; report whether top-K
  membership and breakeven are stable across them. Wild swings ⇒ the headline is noise
  (cheap to learn). Full rolling/expanding walk-forward is a documented **v2**.

## Metrics / output

Per `(mode, lag, haircut)` cell:

- Total P&L (USDC); **ROI = P&L ÷ peak concurrent capital deployed** (honest denominator);
  **total volume = sum of entry notionals** reported separately.
- Win rate, #copies, #misses (from `max_chase`), avg hold time.
- **Breakeven slippage** (haircut at P&L=0, per lag) and **breakeven lag** (per haircut) —
  reported as a 2D surface; **breakeven-fee** reported separately so slippage and fees
  aren't conflated.
- Per-setup-type (ENTRY/ADD/…) and per-account contribution breakdowns.
- **Coverage/survivorship report:** count *and* volume distribution of markets dropped
  (unresolvable) vs retained — so an outcome-correlated drop is visible, not hidden.

Output: printed summary table + CSV to `reports/backtest/`.

## Honest limitations (stated, not hidden)

- **`/activity` depth:** history pagination is capped by the API; the backtest covers only
  the retrievable window, which is logged (`bt_meta`).
- **No historical book:** fills come from the price *series* (last/mid) + haircut, not a
  walked book. Depth is approximated by the volume guard, not modeled per level.
- **lag/haircut/max_chase are proxies**, not a microstructure simulation — but they are the
  two real enemies (lateness and slippage) made explicit and swept.
- **Resolution retrieval** depends on Gamma retaining `outcomePrices`; unresolvable markets
  are dropped, counted, and size-profiled (see coverage report).

## Testing

- **Unit:** fill model (lag lookup, haircut direction per side, max_chase miss), settlement
  (win/lose, partial multi-scaleout share-weighted exit, hold-to-resolution), walk-forward
  split (assert training uses only pre-T trades — no look-ahead), peak-concurrent-capital
  accounting, breakeven computation, depth-guard trigger.
- **Integration:** a small synthetic cached dataset (trades + resolutions + price series)
  → full `run` → known P&L for both modes and a couple of (lag, haircut) cells.

## Decomposition

Two implementation plans (clean seam — phase 1 has no dependency on the engine, and
`backtest.db` separation means a re-fetch can't corrupt a run):

- **Plan B1 — Fetch & cache:** cache schema, resumable fetchers (activity, resolutions+volume,
  price-series), candidate universe, `fetch` CLI.
- **Plan B2 — Engine, walk-forward, report:** fill model, settlement (A/B), walk-forward
  harness (multi-T), metrics + breakeven surface + coverage report, `run` CLI.

## Tech stack

Python 3.11+, `httpx`, `aiosqlite`, `pytest`; reuses `pmct.classify`, `pmct.sizing`,
`pmct.scoring`. CSV via stdlib.
