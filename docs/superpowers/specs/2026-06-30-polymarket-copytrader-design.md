# Polymarket Copy-Trade Screener — Design

**Date:** 2026-06-30
**Status:** Approved design, pre-implementation

## Purpose

A standalone Python service that tracks top-performing Polymarket accounts, detects
when they open or adjust positions, and surfaces those as **approval-gated copy-trade
signals** delivered to the user's phone. On approval, the service mirrors the trade
(same market, same side, configured size) onto the user's own Polymarket account.

The behavior is a combination of **copy-trading mechanics** and **manual confirmation**:
nothing places a real order without explicit user approval per signal.

The user is starting from zero (no wallet, no funds). The entire screener/signal side
runs against live **read-only** data with no funds required. Execution runs in
**paper mode by default** and only touches real money when explicitly switched to live
mode with a funded key.

## Scope

**In scope (v1):**
- Hybrid account discovery: leaderboard seeds candidates, custom metrics re-rank/filter.
- Continuous watching of tracked accounts for entries and adjustments.
- Signals for: new entries, source adds to held markets, source partial trims of held
  markets, source full exits of held markets.
- ntfy push notifications with approve/reject + size override.
- Local web dashboard (signals, tracked accounts, open positions, executions, controls).
- Paper-mode executor sharing the live code path; live executor via `py-clob-client`.
- SQLite persistence.
- Live-money safety gates (mode flag, hard caps, kill-switch, secret-only key).

**Out of scope (v1):**
- Fully autonomous execution (everything is approval-gated — rebalancing is proposal-only).
- Auto mode for position adjustments (deferred config flag, default off, later).
- Mirroring exits of markets the user does not hold a copy of.
- Multi-user support.

## Architecture

Single async Python service (`asyncio` event loop + scheduled jobs), a `FastAPI` app
for the approval callbacks and web dashboard, and `SQLite` for state. One process to
run and operate; may split into multiple services later if needed.

### Components

- **`discovery`** — pulls Polymarket's leaderboard (Data API) → candidate proxy-wallet
  addresses. Scheduled (e.g., daily).
- **`scorer`** — for each candidate, pulls trade/position history → computes custom
  metrics (realized PnL, ROI %, win rate, recent-window performance) → writes a ranked
  tracked-set with configurable cutoffs (min trades, min ROI). Runs after discovery.
- **`watcher`** — continuous poll of each tracked account's positions/activity → diffs
  against last-seen snapshot → detects new entries (size + optional consensus filter)
  and adjustments to markets we hold (add / partial trim / full exit) → emits signals.
- **`notifier`** — pushes signals to ntfy with action buttons (Approve / Reject) plus a
  link to the size-override view on the dashboard.
- **`api`** (FastAPI) — receives approve/reject/override callbacks; serves the web
  dashboard; exposes status.
- **`executor`** — consumes approved signals. **Paper mode** (default) records the
  intended order filled at current CLOB price; **live mode** signs + submits via
  `py-clob-client`. Sizing = configured fixed default, overridable at approval.
- **`store`** (SQLite) — accounts, scores, seen-state, signals, copied-positions,
  executions.

### Data flow

```
leaderboard ──> discovery ──> candidates
candidates ──> scorer ──> tracked_accounts (ranked)
tracked_accounts ──> watcher ──poll/diff──> signal (ENTRY | ADD_HELD | PARTIAL_EXIT_HELD | EXIT_HELD)
signal ──> notifier ──ntfy──> phone
phone/dashboard approve/override ──> api ──> approved signal ──> executor
executor ──paper|live──> execution record (+ copied_positions update)
```

## Signal types

All signals are approval-gated. Rebalancing is **proposal-only** (no autonomous fills).

- **`ENTRY`** — tracked account enters a market they weren't in. Filtered by a
  configurable min source $ size. Optional **consensus** boost flag when ≥N tracked
  accounts enter the same market/side.
- **`ADD_HELD`** — tracked account increases a position in a market we currently hold a
  copy of. Proposes a proportional add.
- **`PARTIAL_EXIT_HELD`** — tracked account reduces (not fully closes) a position in a
  market we hold. Proposes a proportional trim.
- **`EXIT_HELD`** — tracked account fully closes a position in a market we hold.
  Proposes closing our copy.

Exits/adjustments are only signalled for markets where the user **currently holds a
copied position**; all other exits are ignored.

## Sizing

- Default: a configured fixed USDC amount per copy (e.g., `$50`), shown in the
  notification and on the dashboard.
- The user can **override the amount** at approval time (ntfy preset buttons and/or the
  dashboard override field).
- Adjustment signals (`ADD_HELD`, `PARTIAL_EXIT_HELD`, `EXIT_HELD`) propose a size
  derived from the source's percentage change applied to the user's current position.

## Polymarket integration

- **Data API** (`data-api.polymarket.com`) — leaderboard + per-account positions/activity.
  Read-only, no auth, no funds.
- **Gamma API** (`gamma-api.polymarket.com`) — market metadata (condition/token ids,
  resolution status) to translate a source position into a tradable token.
- **CLOB** (`clob.polymarket.com` via `py-clob-client`) — current price/book for sizing
  and paper fills; live order signing/submission.
- Live orders are placed as **marketable limit orders with a max-slippage bound** (not
  blind market orders).
- Exact endpoint names/paths are verified against current Polymarket docs during
  implementation (the APIs shift); pull current docs (e.g., via context7) at that time.

## Web dashboard

Served by the same FastAPI app over Tailscale/local network (no public exposure):

- **Pending signals** — Approve / Reject / inline size override.
- **Tracked accounts** — ranked table (PnL, ROI, win rate, n trades), pin/exclude toggle.
- **Open copied positions** — live PnL (current CLOB price vs entry), source-vs-our size,
  status.
- **Executions** — history log, paper vs live.
- **Controls** — current `MODE`, caps, and a **kill-switch** that halts all execution.

ntfy remains the push layer; the dashboard is the richer surface and a second approval
point.

## Live-money safety gates

- `MODE=paper` is the default and the only mode that runs until the user explicitly sets
  `MODE=live` **and** provides a funded key.
- Private key supplied only via env/secret, never stored in code or DB.
- Hard caps enforced in `executor`: max per-trade USDC, max daily USDC, max open copied
  positions. Tripping a cap blocks execution and notifies.
- **Kill-switch** in the dashboard halts all execution immediately.
- Paper and live share the same execution code path, so paper genuinely exercises the
  logic. Every live order is dry-run-logged before submission.
- A live-intent CLOB/geo/auth failure is surfaced clearly and **refuses** — it never
  silently paper-fills a live intent.

## Data model (SQLite)

- `accounts(address, first_seen, source)`
- `account_scores(address, window, pnl, roi, win_rate, n_trades, rank, scored_at)`
- `tracked(address, active, added_at)`
- `seen_positions(address, market_id, side, size, snapshot_at)` — diff baseline
- `signals(id, type, source_address, market_id, side, source_size, price, consensus_n,
  proposed_size_usdc, status, created_at)` — status: pending → approved/rejected →
  executed/failed
- `copied_positions(market_id, side, size_usdc, entry_price, opened_at, status)` — what
  the user holds; drives held-market adjustment detection
- `executions(id, signal_id, mode, size_usdc, price, order_id, result, ts)`

## Error handling

- API failures → retry with backoff; watcher skips a cycle rather than crashing;
  persistent failure → ntfy alert.
- Idempotent signal creation (dedup key = source + market + side + snapshot) so a poll
  re-fire doesn't double-notify.
- Idempotent approval callbacks (signal status guard) so a double-tap can't
  double-execute.
- Geo/auth failure on CLOB in live mode → surfaced clearly; falls back to refusing.

## Testing

- **Unit:** scorer metrics, diff/detection logic (entry/add/trim/exit), sizing, cap
  enforcement — against fixtures.
- **Integration:** mocked Data/CLOB APIs driving watcher → signal → approval →
  paper-execution end to end.
- Paper mode *is* the live integration test until a wallet exists.

## Deployment note (phone approval)

The FastAPI callback + dashboard must be reachable from the user's phone. Recommended:
**Tailscale** (private, no public exposure) or ngrok for quick testing. The callback is
designed to work over either; no public internet exposure is required.

## Tech stack

- Python 3.11+
- `py-clob-client` (CLOB orders), `httpx` (Data/Gamma API), `FastAPI` + `uvicorn`
  (callbacks + dashboard), `SQLite` (via `sqlite3`/`aiosqlite`), `pydantic` (config +
  models), `pytest` (tests).
- Config via env / `.env` (mode, caps, default size, thresholds, ntfy topic, key).
