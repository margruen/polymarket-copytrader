# Polymarket Copy-Trade Screener — Design

**Date:** 2026-06-30
**Status:** Approved design (revised after review), pre-implementation
**Revision note:** Detection logic, sizing, provenance, approval atomicity, paper-fill
realism, and copy/market lifecycle were revised after design review. This document is
the single source of truth; there is no separate addendum.

## Purpose

A standalone Python service that tracks top-performing Polymarket accounts, detects
when they open or adjust positions, and surfaces those as **approval-gated copy-trade
signals** delivered to the user's phone. On approval, the service mirrors the trade
(same market, same side, sized per the rules below) onto the user's own Polymarket
account.

The behavior combines **copy-trading mechanics** with **manual confirmation**: nothing
places a real order without explicit per-signal user approval. Rebalancing of held
positions is **proposal-only** — also approval-gated, never autonomous.

The user is starting from zero (no wallet, no funds). The entire screener/signal side
runs against live **read-only** data with no funds required. Execution runs in
**paper mode by default** and only touches real money when explicitly switched to live
mode with a funded key. The user's jurisdiction is non-restricted, so the live executor
is a real target (Polymarket CLOB blocks order placement from restricted regions).

## Scope

**In scope (v1):**
- Hybrid account discovery: leaderboard **and large-trade activity** seed candidates;
  custom metrics re-rank/filter.
- Continuous watching of tracked accounts via the **trades/activity feed**.
- Signals: new entries; source adds, partial trims, and full exits of markets we hold.
- Resolution-aware classification (a size decrease is not assumed to be a trade).
- ntfy push with approve/reject + size override; nonce-authenticated callbacks.
- Local web dashboard (signals, tracked accounts, open positions, executions, controls).
- Paper-mode executor sharing the live code path **and** the live fill model.
- Live executor via `py-clob-client` (IOC marketable-limit, slippage-bounded).
- Lifecycle job that settles/redeems our copies on market resolution.
- SQLite persistence with retention.
- Live-money safety gates (mode flag, hard caps, kill-switch w/ order cancel, secret key).

**Out of scope (v1):**
- Fully autonomous execution (everything approval-gated).
- Auto mode for adjustments (deferred config flag, default off).
- Many-to-many copy provenance — v1 is one copy per (market, side), first source wins.
- Mirroring exits of markets we do not hold a copy of.
- Multi-user support.

## Architecture

Single async Python service (`asyncio` loop + scheduled jobs), a `FastAPI` app for
approval callbacks and the web dashboard, and `SQLite` for state. One process to run.

### Components

- **`discovery`** — seeds candidate proxy-wallet addresses from (a) Polymarket's
  leaderboard and (b) large-trade activity (to catch consistent accounts not currently
  top-of-board). Scheduled (e.g., daily).
- **`scorer`** — pulls each candidate's trade history; computes metrics over **resolved
  markets** (win rate, ROI, n resolved) with recent-window PnL as a secondary recency
  signal only. Configurable cutoffs (min resolved trades, min ROI) → ranked tracked-set.
- **`watcher`** — per tracked account, reads the **append-only trades/activity feed**
  from a persisted cursor; classifies each trade (resolution-aware) into a signal or
  ignore; reconciles against position snapshots periodically. Emits ENTRY / ADD_HELD /
  PARTIAL_EXIT_HELD / EXIT_HELD.
- **`notifier`** — pushes signals to ntfy with Approve/Reject actions carrying a
  per-signal nonce, plus a dashboard link.
- **`api`** (FastAPI) — nonce-authenticated approve/reject/override callbacks; serves
  the web dashboard and status.
- **`executor`** — consumes approved signals. Paper mode (default) and live mode share
  the same code path **and fill model** (walk the book). Live orders via `py-clob-client`
  as IOC marketable-limit with a slippage bound.
- **`lifecycle`** — polls Gamma for resolution of markets we hold; settles (paper) or
  redeems (live) the copy and books realized PnL.
- **`store`** (SQLite) — accounts, scores, cursors, trades, snapshots, signals,
  copied-positions, executions.

### Data flow

```
leaderboard + large-trade activity ──> discovery ──> candidates
candidates ──> scorer (resolved-market metrics) ──> tracked_accounts (ranked)
tracked_accounts ──> watcher ──trades-feed/classify──> signal
                                  │
                                  └──snapshot──> reconcile (drift check only)
signal ──> notifier ──ntfy(+nonce)──> phone
phone/dashboard approve/override ──> api ──conditional UPDATE──> approved signal
approved signal ──> executor ──paper|live (walk book, IOC)──> execution (+copied_positions)
gamma resolution poll ──> lifecycle ──> settle/redeem copies ──> execution (REDEEM)
```

## Detection: trades feed, not snapshot diffs

Detection runs off the **append-only trades/activity feed** per tracked account, not
position-snapshot diffs. Snapshots are kept only as a reconciliation baseline.

Rationale: a snapshot diff loses round-trips between polls, nets add-then-trim into one
number, and cannot distinguish a discretionary exit from a resolution redemption. The
trades feed is an event log — each trade has a stable id, so it is naturally idempotent
and preserves intermediate events.

```
per tracked account, each watcher cycle:
  trades = data_api.activity(address, since=cursor[address])   # ordered asc by ts
  for t in trades:
      classify(t) -> signal | ignore
      advance cursor[address] to t.id/t.ts
  # snapshot fetched separately, only to reconcile (see Reconciliation)
```

The cursor (last-seen trade id/ts) is persisted per account; a crashed mid-cycle replays
from the cursor and already-seen trade ids are no-ops via the dedup guard.

**Verification dependency:** this assumes the data-api exposes per-account activity as
append-only events with stable ids and pagination. Confirmed against current Polymarket
docs at implementation; if the feed is lossy, reconciliation is the backstop.

## Resolution-aware classification

A position size dropping has three causes; only one is a tradable signal:

| Cause                        | Source action / market state        | Signal                 |
|------------------------------|-------------------------------------|------------------------|
| Discretionary sell           | SELL, market still open             | EXIT_HELD / trim       |
| Redemption after resolution  | REDEEM, or SELL w/ market resolved  | ignore (lifecycle)     |
| Auto-redeem / merge          | REDEEM / MERGE                      | ignore                 |

Before classifying any **decrease** as `PARTIAL_EXIT_HELD` / `EXIT_HELD`, join Gamma
resolution status:

```
def classify_decrease(trade, market):
    if market.resolved or trade.action in (REDEEM, MERGE):
        record_lifecycle(trade)      # books resolution outcome for scorer; no signal
        return IGNORE
    return EXIT_HELD if remaining_source_size == 0 else PARTIAL_EXIT_HELD
```

This keeps the scorer honest (resolution wins/losses booked as outcomes, not as
discretionary-exit PnL) and avoids firing a close-signal on a market that no longer
trades.

## Signal types

All approval-gated.

- **`ENTRY`** — tracked account enters a market they weren't in. Filtered by a
  configurable min source $ size. Optional **consensus** flag when ≥N tracked accounts
  enter the same market/side.
- **`ADD_HELD`** — owning source increases a position in a market we hold. Proposes a
  proportional add.
- **`PARTIAL_EXIT_HELD`** — owning source reduces (not fully closes) a held market.
  Proposes a proportional trim.
- **`EXIT_HELD`** — owning source fully closes a held market. Proposes closing our copy.

Adjustment signals (`ADD_HELD`, `*_EXIT_HELD`) only fire when the trade's source is the
**owning source** of our copy (see Provenance). A different tracked account in the same
market emits an `ENTRY`/consensus, never an adjustment.

## Sizing semantics

Share-delta mirroring scaled by a frozen copy ratio (notional, shares, and fraction
diverge once price moves — be explicit):

```
copy_ratio[market,side] = your_shares_at_first_copy / source_shares_at_first_copy
                          # frozen at first copy, read from copied_positions (actual fill)

ADD_HELD:          proposed_shares = source_shares_added   * copy_ratio
PARTIAL_EXIT_HELD: proposed_shares = source_shares_removed * copy_ratio  (cap at holding)
EXIT_HELD:         proposed_shares = entire current holding
ENTRY:             proposed_usdc   = configured default (overridable)
                   proposed_shares = proposed_usdc / current_ask
```

`copy_ratio` is computed from what we **actually** hold (partial fills / overrides
included), not from intended size. Every signal presents **both** shares and
USDC-at-current-price, since the IOC fill price differs from the quote.

## Provenance (multi-source markets) — v1

One copy per `(market, side)`, **first source wins**. The owning source is recorded on
the position; adjustment signals from other sources for that held market/side are
ignored (a non-owning source entering emits ENTRY/consensus instead). Many-to-many
provenance is explicitly deferred to v2.

## Web dashboard

Served by the same FastAPI app over Tailscale/local network (no public exposure):

- **Pending signals** — Approve / Reject / inline size override (shares + USDC shown).
- **Tracked accounts** — ranked table (resolved win rate, ROI, n resolved, recency PnL),
  pin/exclude toggle.
- **Open copied positions** — live PnL (current CLOB price vs entry), source-vs-our size,
  owning source, status.
- **Executions** — history log, paper vs live.
- **Controls** — current `MODE`, caps, and a **kill-switch**.

ntfy is the push layer; the dashboard is the richer surface and a second approval point.
Both approval surfaces go through the same atomic path (below).

## Approval (atomic, authenticated)

Two approval surfaces (ntfy + dashboard) can interleave under async handlers, so approval
uses a **conditional update**, never read-then-write:

```python
async def approve(signal_id, override_usdc=None):
    cur = await db.execute(
        "UPDATE signals SET status='approved', "
        "proposed_size_usdc=COALESCE(?, proposed_size_usdc) "
        "WHERE id=? AND status='pending'", (override_usdc, signal_id))
    await db.commit()
    if cur.rowcount != 1:
        return AlreadyHandled            # double-tap / race: no-op
    await enqueue_execution(signal_id)   # only the winner enqueues
```

The executor pickup uses the same guard (`WHERE id=? AND status='approved'` → `executing`)
so a signal can't be executed twice.

**Callback auth:** each signal carries a single-use **nonce** embedded in the ntfy action
URL and dashboard link; the callback requires it. Paired with a self-hosted or
access-token'd ntfy topic — a public `ntfy.sh` topic would leak approve URLs to anyone on
the topic, unacceptable at `MODE=live`.

## Live-money safety gates

- `MODE=paper` is the default and the only mode that runs until `MODE=live` is set **and**
  a funded key is provided.
- Private key only via env/secret, never in code or DB.
- Hard caps in `executor`: max per-trade USDC, max daily USDC, max open copied positions.
  Tripping a cap blocks execution and notifies.
- **Kill-switch** does all three, in order: (1) set `HALTED` (blocks new executions and
  approvals); (2) **cancel resting CLOB orders** via cancel calls for every open order id;
  (3) mark in-flight `executing` signals `halted` after cancel confirms. Copy entries use
  IOC so a remainder doesn't rest in the first place; the cancel pass is defense-in-depth.
- Paper and live share the code path **and** fill model; every live order is
  dry-run-logged before submission.
- A live-intent CLOB/geo/auth failure is surfaced and **refuses** — never silently
  paper-fills a live intent.

## Paper-fill realism

Paper mode fills by **walking the actual CLOB book** for the requested size under the
same slippage bound the live IOC path uses — not a top-of-book/mid fill. Prediction-market
books are thin; a mid fill systematically overstates results and would make paper an
unfaithful test. The shared code path shares the fill model, not just the call site.

## Lifecycle: resolution of our copies

Independent of any source signal: a lifecycle job polls Gamma for resolution of markets
we hold; on `resolved`, it redeems (live) or marks settled (paper), books realized PnL,
and sets `copied_positions.status='settled'`.

```
gamma resolution poll ──> resolved markets ──> lifecycle
  ──> redeem/settle copied_positions ──> execution record (action=REDEEM)
```

## Data model (SQLite)

- `accounts(address, first_seen, source)` — source ∈ {leaderboard, large_trade}
- `account_scores(address, window, resolved_win_rate, roi, n_resolved, recency_pnl,
  rank, scored_at)`
- `tracked(address, active, pinned, excluded, added_at)`
- `seen_trades(address, trade_id PRIMARY KEY, market_id, side, action, size, price, ts)`
  — detection log; `action` ∈ {BUY, SELL, REDEEM, MERGE, SPLIT}
- `watcher_cursor(address PRIMARY KEY, last_trade_id, last_ts)`
- `position_snapshots(address, market_id, side, size, snapshot_at,
  PRIMARY KEY(address, market_id, side))` — upserted (latest only); reconciliation
- `signals(id, type, source_address, market_id, side, source_trade_id UNIQUE,
  source_size, price, consensus_n, proposed_shares, proposed_size_usdc, nonce, status,
  created_at)` — status: pending → approved/rejected → executing → executed/failed/halted
- `copied_positions(market_id, side, source_address, copy_ratio, shares, size_usdc,
  entry_price, opened_at, status, PRIMARY KEY(market_id, side))` — status ∈
  {open, settled, closed}
- `executions(id, signal_id, mode, action, shares, size_usdc, price, order_id, result, ts)`

## Error handling

- API failures → retry with backoff; watcher skips a cycle rather than crashing;
  persistent failure → ntfy alert.
- Signal dedup on `source_trade_id` (UNIQUE + `ON CONFLICT DO NOTHING`) — a replayed
  cycle re-presents the same trade id as a no-op; no double-notify.
- Approval and execution pickup are conditional-update guarded (atomic, no double-act).
- Reconciliation: snapshot vs feed-reconstructed position; mismatch beyond tolerance →
  log + ntfy warn + re-pull window; never emits trade signals itself.
- Live CLOB/geo/auth failure → surfaced clearly; refuses.

## Testing

- **Unit:** scorer metrics (resolved-market based), trade classification (entry / add /
  trim / exit / resolution-redeem), sizing (copy_ratio math), cap enforcement, atomic
  approval (simulated interleave) — against fixtures.
- **Integration:** mocked Data/Gamma/CLOB APIs driving trades-feed → classify → signal →
  approval → paper-execution (book-walking fill) end to end, including a resolution
  lifecycle pass.
- Paper mode (with the real fill model) is the live integration test until a wallet exists.

## Retention

Apply retention rather than unbounded growth: `position_snapshots` is upsert-latest-only;
`seen_trades` pruned beyond a configurable window once their markets are resolved and any
derived signals are terminal.

## Deployment note (phone approval)

The FastAPI callback + dashboard must be reachable from the user's phone. Recommended:
**Tailscale** (private, no public exposure) or ngrok for quick testing. No public
internet exposure required.

## Tech stack

- Python 3.11+
- `py-clob-client` (CLOB orders), `httpx` (Data/Gamma API), `FastAPI` + `uvicorn`
  (callbacks + dashboard), `aiosqlite`/`sqlite3` (state), `pydantic` (config + models),
  `pytest` (tests).
- Config via env / `.env` (mode, caps, default size, thresholds, scorer cutoffs, ntfy
  topic + token, key).
