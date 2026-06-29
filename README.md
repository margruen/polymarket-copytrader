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

## Known follow-ups

- **Reconciliation wiring**: `reconcile_position` (pure) exists; periodic snapshot vs
  feed-reconstruction needs a current-share-size field on `DataAPI.positions`.
- **Live submission body** in `LivePlacer` (requires a funded account to verify).
- Endpoint field names for the Data/Gamma/CLOB APIs are pinned to a sensible shape and
  flagged in code; verify against current Polymarket docs before live use.

## Tests

```bash
.venv/Scripts/python -m pytest -q
```
