# pmct — Polymarket copy-trade screener

Tracks top-performing Polymarket accounts, detects when they trade, and surfaces
**approval-gated copy-trade signals** to your phone via ntfy. On approval it mirrors the
trade onto your own account. Paper-mode by default — it never touches real money until
you explicitly switch to live with a funded key.

See the design and phased plans in `docs/superpowers/`.

## Setup

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"      # add "[live]" for live trading
cp .env.example .env                                  # then edit .env
```

## Run (paper mode)

```bash
.venv/Scripts/python -m pmct
```

This starts the dashboard at http://127.0.0.1:8000 and a scheduler that, each tick:
discovers/scores tracked accounts (daily), watches their trades, pushes new signals to
ntfy, executes any you've **approved**, and settles resolved copies.

- Dashboard: pending signals, copied positions, executions, and a **kill-switch**
  (`POST /control/halt` / `/control/resume`).
- Approve/reject from the ntfy push (nonce-authenticated) or the dashboard.

## Configuration

All knobs are `PMCT_*` env vars (see `.env.example`): mode, caps
(`MAX_PER_TRADE_USDC`, `MAX_DAILY_USDC`, `MAX_OPEN_POSITIONS`), default copy size,
slippage bound, screener thresholds, ntfy topic/token, and `PUBLIC_BASE_URL` (the
externally-reachable URL for callbacks — use **Tailscale** so the approve endpoints
aren't public).

## Going live (later)

1. Fund a Polymarket wallet (USDC on Polygon) and obtain the private key.
2. `pip install -e ".[live]"`, set `PMCT_MODE=live` and `PMCT_PRIVATE_KEY` (via secret).
3. Implement/verify `LivePlacer.place` against current `py-clob-client` docs (the paper
   path and the live interface are in place; the submission body is gated until a funded
   account exists).

Hard caps + kill-switch apply in live mode; a live-intent CLOB/auth failure refuses
rather than silently paper-filling.

## API notes

Read clients are **verified against the live Polymarket API**. Polymarket exposes no
public leaderboard endpoint, so discovery seeds candidates from the global `/trades`
feed (accounts trading above `LARGE_TRADE_MIN_USDC`); the scorer re-ranks the full
accumulated account universe on resolved-market performance. Markets are keyed by
`conditionId`; resolution status and per-outcome token ids both come from CLOB
`/markets/{conditionId}`.

## Backtesting

Offline copy-trade backtester (`pmct.backtest`) with its own cache (`backtest.db`):

```bash
python -m pmct.backtest        # phase 1: fetch candidates' history + resolutions + price series
python -m pmct.backtest run    # phase 2: replay -> per-(mode,lag,haircut) cells -> reports/backtest/results.csv
```

- Reuses the live `classify_trade` (detection parity); only fills/settlement are
  backtest-specific.
- **Two realism knobs, swept**: `lag` (seconds you arrive late — fill = market price at
  `source_ts + lag`) and `haircut` (adverse slippage). `max_chase` models *missed* fills
  (price ran away). Headline = **breakeven surface**: how much lag + slippage the edge
  survives.
- **Mode A** (round-trip, mirrors source exits) and **Mode B** (hold-to-resolution); the
  A−B gap isolates exit-timing edge from market-selection edge.
- **Walk-forward**, no look-ahead: accounts are ranked only on markets resolved *before* the
  split date T, then their post-T entries are copied. Run at multiple T to check stability.
- ROI is over **peak concurrent capital**; a coverage report shows markets dropped
  (unresolvable) vs retained, by count and volume.

The `(market, side) → CLOB token id` mapping is cached during fetch (`bt_token_map`) and read
by the `run` CLI, so the backtest replays against the real price series end-to-end. Markets
that aren't resolvable on CLOB (empty/odd outcome, delisted) are skipped during fetch and
counted in the coverage report. The main remaining limit is **`/activity` history depth**: a
meaningful run needs candidates whose markets have already *resolved*, so widen the candidate
set / window if the coverage report shows mostly open (unresolved) markets.

## Known follow-ups

- **Live submission body** in `LivePlacer` (requires a funded account to verify against
  `py-clob-client`).
- **Reconciliation wiring**: `reconcile_position` (pure) exists; periodic snapshot vs
  feed-reconstruction can use the `size` field now confirmed on `/positions`.

## Tests

```bash
.venv/Scripts/python -m pytest -q
```
