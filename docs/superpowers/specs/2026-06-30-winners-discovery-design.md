# Winners-from-Resolved-Markets Discovery — Design

**Date:** 2026-06-30
**Status:** Approved design, pre-implementation
**Builds on:** the live `pmct` screener (reuses `scorer`, `category`, `store`,
`ClobAPI`, `GammaAPI`, `DataAPI`).

## Purpose

Replace the recency-biased `/trades` candidate seeding with a source of
**demonstrably-correct accounts**: the holders of the **winning** side of
**resolved** markets in the categories we actually copy. An account that held
the winning outcome across many resolved markets has shown durable skill, not
luck. This directly addresses the binding constraint found in observation — the
`/trades` feed surfaces mostly fresh/losing accounts, so honest scoring tracked
nobody worth copying.

This discovery is, in effect, a historical-resolution analysis (a backtest of
*account selection*): we judge accounts by how their past bets resolved.

## Scope

**In scope (v1):**
- Enumerate recent, high-volume, allow-listed-category **resolved** markets.
- Determine each market's winning outcome and fetch holders of the winning token.
- Rank candidate accounts by **cross-market consistency** (count of distinct
  resolved markets where they held the winner); take the top-K.
- Make this the **primary** candidate source for `refresh_tracked`; the existing
  `cashPnl` scorer validates each candidate by ROI over its full resolved history.
- Persist a per-account "winning-markets" count for dashboard transparency.
- Keep `/trades` seeding as an optional, config-gated fallback.

**Out of scope (v1):**
- Holdings-at-resolution reconstruction (we use *current* holders of resolved
  markets as the proxy; see Limitations).
- Position-size / conviction weighting (consistency-first; size is a later lever).
- Changing the scorer, watcher, executor, or dashboard signal logic.

## Architecture

A new `pmct.winners` module produces the candidate list; the existing
`run_scorer` ranks/validates it. Clean separation: **winners = sourcing**,
**scorer = ranking gate**.

### Components

- **`resolved_markets(gamma, clob, *, categories, recent_days, top_n)`** →
  `list[(condition_id, winning_outcome)]`. Enumerate resolved markets ordered by
  volume, restricted to the allow-listed categories and a recent window, capped
  at `top_n`. (Listing/category mechanism pinned during the plan — see Risks.)
- **`winner_holders(clob, data_api, condition_id, winning_outcome, *, top_h)`** →
  `list[str]` addresses. Map `winning_outcome` → token id via CLOB market
  `tokens`; fetch `/holders?market=condition_id`; return up to `top_h` holders of
  the **winning** token. Markets whose lookups fail are skipped (return `[]`).
- **`consistency_tally(per_market_holders)`** (pure) → `list[(address, count)]`
  sorted by count desc. `count` = number of distinct winning markets the account
  appears in.
- **`discover_winners(gamma, clob, data_api, db, *, categories, recent_days,
  top_n, top_h, top_k, now)`** → ranked `list[str]` candidate addresses (top-K by
  consistency). Upserts accounts (source `"winner"`) and persists each account's
  winning-markets count.

### Integration

`refresh_tracked` (existing) calls `discover_winners` as the primary source:
```
candidates = await discover_winners(...)              # proven correct accounts
if not candidates and settings.discovery_trades_fallback:
    candidates = await discover_candidates(...)        # /trades fallback
tracked = await run_scorer(candidates, ...)            # cashPnl ROI gate (unchanged)
```
The scorer remains the quality gate (a winning-side holder still must clear the
ROI bar over its full resolved history). The watcher's category allow-list still
applies to the *signals* those tracked accounts generate.

## Data flow

```
Gamma resolved markets (allow-cat, by volume, recent, top_n)
  └─ per market: winning outcome (Gamma resolution)
       └─ winning token id (CLOB tokens)
            └─ /holders?market=conditionId → holders of winning token (top_h)
  → tally distinct winning markets per account → top_k candidates
  → run_scorer (cashPnl ROI over each account's /positions) → tracked
  → watcher (category-filtered signals) → approve → copy
```

## Endpoints

- **Gamma `/markets`** — list resolved markets (filter `closed`, order by
  `volumeNum`, recent). **`GammaAPI.resolution(conditionId)`** — winning outcome
  (already built).
- **CLOB `/markets/{conditionId}`** — `tokens` for outcome→token_id (already built).
- **data `/holders?market={conditionId}`** — per-token holder lists (verified:
  returns `[{token, holders:[{proxyWallet, asset, …}]}]`).

## Data model (store additions)

- `accounts.source` already exists; winner-discovered accounts use `"winner"`.
- New: `winner_stats(address PRIMARY KEY, winning_markets INTEGER, updated_at TEXT)`
  — the cross-market consistency count, surfaced on the dashboard
  ("won the call in N resolved markets"). Idempotent upsert each refresh.

## Bounding & cost

Per refresh (daily): `top_n` resolved markets (default 60), each costing one
market-tokens lookup + one `/holders` call + (cached) `resolution`; collect up to
`top_h` holders/market (default 50); tally; take `top_k` candidates (default 100)
to score. Roughly `top_n × ~2 + top_k` API calls — bounded and daily. All limits
are config (`winner_top_n`, `winner_top_h`, `winner_top_k`, `winner_recent_days`).

## Error handling

- A market whose resolution / tokens / holders lookup fails is **skipped and
  counted**, never fatal (same discipline as the watcher).
- Resolution-time caveat is accepted (see Limitations), not error-handled.
- Empty candidate result → optional `/trades` fallback (config) so the pipeline
  still runs.

## Limitations (stated, not hidden)

- **Current holders, not holders-at-resolution.** `/holders` returns who holds
  the winning token *now*. For a resolved market that is a strong proxy for "was
  right" (they still hold the redeemable winning side), but it misses accounts
  that already redeemed and over-counts anyone who bought the winner late/cheap
  post-resolution. Consistency across many markets + the `cashPnl` scorer second
  gate mitigate this.
- **Survivorship**: only markets we can resolve + whose holders we can fetch are
  used; the count of skipped markets is logged.
- **Category enumeration** is the implementation risk (see Risks).

## Risks

- **Listing resolved markets by category + volume.** Gamma `/markets` exposes
  `closed`/`volumeNum` but category lives in CLOB `tags`; there may be no single
  clean "resolved + category + by-volume" query. **Pinned during the plan by
  probing.** Fallback: list resolved markets by volume (Gamma), filter category
  via the tags we already fetch per market, capped at `top_n` kept.

## Testing

- **Unit:** `consistency_tally` (ranking/dedup/ties); outcome→winning-token→holders
  mapping (mocked CLOB + `/holders`); skip-on-failure resilience.
- **Integration:** `discover_winners` over fakes → ranked candidates → fed to
  `run_scorer` → tracked, with a winner who clears the ROI gate and a one-market
  lucky holder who does not.
- **Store:** `winner_stats` upsert/read.

## Decomposition

One cohesive plan (reuses scorer/store). If the resolved-market enumeration turns
out heavy, the lister may split into its own task, but it remains one plan.

## Tech stack

Python 3.11+, `httpx`/`respx`, `aiosqlite`, `pytest`. Reuses `pmct.scorer`,
`pmct.category`, `pmct.store`, and the read clients.
