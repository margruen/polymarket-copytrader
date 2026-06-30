# Winners-from-Resolved-Markets Discovery — Design

**Date:** 2026-06-30
**Status:** Approved design (revised after review), pre-implementation
**Builds on:** the live `pmct` screener (reuses `category`, `store`, `ClobAPI`,
`GammaAPI`, `DataAPI`).

## Purpose

Replace the recency-biased `/trades` candidate seeding with a source of
**demonstrably-correct accounts**: those who **bought the winning outcome of
resolved markets BEFORE resolution**, in the categories we copy. Buying the
eventual winner ahead of time, repeatedly, across markets where it wasn't the
obvious favorite, is durable skill — not luck. This fixes the binding constraint
found in observation: `/trades` surfaces fresh/losing accounts, so honest scoring
tracked nobody worth copying.

This is, in effect, a backtest of *account selection* — judge accounts by how
their past bets resolved — so the same disciplines as the backtester apply:
**trades feed as source of truth**, and **out-of-sample validation** (no
look-ahead).

## The measurement (the core of the method)

For each resolved market we know its **winning outcome** and **end date**. An
account "called it" in that market iff, in the per-market trades feed, it has a
trade with `side=BUY`, `outcome == winning_outcome`, and `timestamp < end_date`.

This is measured from the **trades feed**, never from holdings:
- **Immune to redemption** — the buy stays in the log forever, so disciplined
  winners who redeemed and recycled capital are counted (current `/holders` would
  drop exactly these, the accounts we most want).
- **Immune to post-resolution parking** — the `ts < end_date` gate excludes
  anyone who bought the winner cheap *after* it was decided.
- **Edge-weighted** — each correct call is weighted by `(1 − entry_price)`, so
  buying a 0.30 longshot that wins counts ~23× a 0.97 favorite. Winning the
  obvious is weak evidence; winning the contested is strong.

`/holders` is **not used** — its redemption bias contaminates even a "seed" role.

## Scope

**In scope (v1):**
- Enumerate high-volume, allow-listed-category **resolved** markets over a long
  scan window, each with winning outcome + end date.
- For each, fetch the per-market trades feed and extract **pre-resolution winning
  buyers** with their entry price.
- Rank candidates by **edge-weighted, out-of-sample-validated consistency**.
- Make this the **primary** candidate source for `refresh_tracked`; keep `/trades`
  seeding as a config-gated fallback.
- Persist per-account stats (correct-call count, edge-weighted score) for the
  dashboard.

**Out of scope (v1):**
- `/holders` / current-holdings signals (rejected — see above).
- The `/positions` `cashPnl` scorer on this path (rejected as a validation gate —
  not independent of selection, and shares the holdings problem). It remains only
  on the `/trades` fallback path.
- Per-candidate full-`/activity` precise re-measurement (a v2 refinement; v1
  measures from the per-market scan, see Limitations).
- Position-size weighting beyond the entry-price edge weight.

## Architecture

A new `pmct.winners` module owns sourcing **and** validation for this path
(because selection and validation must come from the same trades-feed evidence,
partitioned by time). It outputs the validated tracked set directly.

### Components

- **`resolved_markets(gamma, clob, *, categories, scan_window_days, top_n)`** →
  `list[Market]` of `(condition_id, winning_outcome, end_date)`. High-volume
  resolved markets in allowed categories over the (long) scan window, capped at
  `top_n`. (Listing/category mechanism pinned during the plan — see Risks.)
- **`winning_buyers(data_api, condition_id, winning_outcome, end_date, *,
  max_pages)`** (per market) → `list[(address, entry_price)]`. Page the
  `/trades?market=conditionId` feed; keep `side=BUY`, `outcome==winning_outcome`,
  `ts < end_date`; for an account with multiple qualifying buys, keep its best
  (lowest) entry price. Markets whose lookups fail are skipped and counted.
- **`score_consistency(calls, split_ts)`** (pure) → `list[Candidate]`. Given all
  `(address, market_id, end_date, entry_price)` correct-calls, split markets by
  `split_ts` into **train** (resolved before) and **holdout** (resolved after).
  For each account compute `train_score` and `holdout_score` =
  `Σ (1 − entry_price)` over distinct correct markets in each period. Rank by
  `train_score`; **require `holdout_score ≥ min_holdout`** (skill persists
  out-of-sample) and `train_markets ≥ min_train_markets`. Return survivors, ranked.
- **`discover_winners(...)`** — orchestrates: enumerate → per-market winning
  buyers → `score_consistency` → top-K validated candidates. Upserts accounts
  (source `"winner"`) and `winner_stats`.

### Integration

`refresh_tracked` (existing) uses this as the primary source and sets the tracked
set directly (selection + out-of-sample validation already done here):
```
winners = await discover_winners(...)                 # validated, ranked
if winners:
    await repo.replace_tracked(db, winners[:k], now)
elif settings.discovery_trades_fallback:
    candidates = await discover_candidates(...)        # /trades fallback
    await run_scorer(candidates, ...)                  # cashPnl path (unchanged)
```
The watcher's category allow-list still gates the *signals* tracked accounts
generate, independent of how they were discovered.

## Data flow

```
Gamma resolved markets (allow-cat, by volume, long scan window, top_n)
  └─ per market: winning outcome + end_date (Gamma resolution)
       └─ /trades?market=cond (paged): BUY & outcome==winner & ts<end_date
            → (account, market, end_date, entry_price)  [pre-resolution correct calls]
  → split markets at T_split → train_score / holdout_score (edge-weighted)
  → require holdout_score>=min AND train_markets>=min → ranked top-K
  → replace_tracked → watcher (category-filtered signals) → approve → copy
```

## Endpoints

- **Gamma `/markets`** — list resolved markets (filter `closed`, order `volumeNum`).
  **`GammaAPI.resolution(conditionId)`** — winning outcome + end date (built).
- **data `/trades?market={conditionId}`** — per-market trade history with
  `proxyWallet`/`side`/`outcome`/`price`/`timestamp` (verified). Paginated via offset.

## Data model (store additions)

- `accounts.source` = `"winner"` for this path.
- New `winner_stats(address PRIMARY KEY, correct_markets INTEGER,
  edge_score REAL, holdout_score REAL, updated_at TEXT)` — surfaced on the
  dashboard ("called the winner pre-resolution in N markets; out-of-sample edge
  X"). Idempotent upsert per refresh.

## Windows (two decoupled knobs)

- **`scan_window_days`** — how far back to enumerate resolved markets. Deliberately
  **long** (durability), not a short recency lookback.
- **`split_ts`** — the train/holdout boundary inside that window (e.g., the
  window's midpoint, or a fixed date). Selection uses train; validation uses
  holdout. These are independent of each other and of the watcher's live windows.

## Bounding & cost

`top_n` resolved markets (default 80) × up to `max_pages` of `/trades` each
(default 4) + cached `resolution`; then a pure tally. Roughly `top_n × max_pages`
calls per refresh (daily). All limits are config (`winner_top_n`, `winner_max_pages`,
`winner_top_k`, `winner_scan_window_days`, `winner_split_days`, `winner_min_train_markets`,
`winner_min_holdout`).

## Error handling

- Any market whose resolution / trades lookup fails is skipped and counted; never
  fatal (same discipline as the watcher).
- Empty validated result → optional `/trades` + `cashPnl` fallback (config) so the
  pipeline still runs.

## Limitations (stated, not hidden)

- **Per-market trade sampling.** `max_pages` of `/trades` per market may not
  surface every winning buyer in a very deep market, so an account's correct-call
  count can be under-counted. Mitigated by scanning many markets and ranking on
  the aggregate; a v2 can re-measure a shortlisted candidate precisely from its
  full `/activity`. Documented, not silent.
- **Edge weight uses the account's own entry price**, a good per-account proxy for
  "how contested was this call." It does not model later price drift; that's fine
  for ranking skill.
- **Survivorship**: only resolvable markets with a fetchable trade feed are used;
  skipped count is logged.

## Risks

- **Listing resolved markets by category + volume** — Gamma exposes
  `closed`/`volumeNum`; category lives in CLOB `tags`. Exact query pinned during
  the plan by probing. Fallback: list resolved by volume (Gamma), filter category
  via tags fetched per market, capped at `top_n` kept.

## Testing

- **Unit:** `score_consistency` — edge weighting, train/holdout split, the
  out-of-sample gate (an account strong in train but absent/negative in holdout is
  rejected; a one-market lucky caller is rejected), tie/dedup. `winning_buyers`
  filtering (BUY + winning outcome + pre-end_date only; best entry price per account).
- **Integration:** `discover_winners` over fakes → validated ranked candidates →
  `replace_tracked`; a durable cross-period winner passes, a train-only and a
  post-resolution-parker both fail.
- **Store:** `winner_stats` upsert/read.

## Decomposition

One cohesive plan (reuses `category`/`store`/clients; the out-of-sample validation
lives in this module, not the `cashPnl` scorer). If enumeration proves heavy, the
lister may split into its own task, but it remains one plan.

## Tech stack

Python 3.11+, `httpx`/`respx`, `aiosqlite`, `pytest`. Reuses `pmct.category`,
`pmct.store`, and the read clients.
