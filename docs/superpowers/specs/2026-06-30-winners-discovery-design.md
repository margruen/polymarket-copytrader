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
  (lowest) entry price. **Page oldest-first** (ascending / from `end_date`
  backward) so the early low-price entries — the highest edge-weight signal — are
  captured before the page cap, not dropped: the feed defaults to newest-first, so
  the longshot entries `(1 − entry_price)` rewards are the *oldest* trades and
  would otherwise be the first lost. (Ordering mechanism pinned during the probe.)
  Markets whose lookups fail are skipped and counted.
- **`score_consistency(calls, split_ts)`** (pure) →
  `(list[Candidate], inactive_count)`. Given all
  `(address, market_id, end_date, entry_price)` correct-calls, split markets by
  `split_ts` into **train** (resolved before) and **holdout** (resolved after).
  Per account compute distinct `train_markets`/`holdout_markets`, edge-weighted
  `train_score`/`holdout_score` = `Σ (1 − entry_price)` over each period, and
  `full_score` over **train+holdout pooled**.
  **Gate, in order:** (a) `train_markets ≥ min_train_markets`; (b) **holdout
  *activity*** — `holdout_markets ≥ min_holdout_markets`; an account inactive in
  the holdout window is *not* failed as "wrong" — it's a separate `inactive`
  outcome, counted and returned (so we can see if `split_ts` is mis-placed);
  (c) for the active, `holdout_score ≥ min_holdout` (skill persisted out-of-sample).
  **Rank survivors by `full_score`, NOT `train_score`** — the split *proves*
  durability, then ranking uses all the evidence; ranking on the in-sample score
  would re-introduce select-on-the-window-you-scored-in bias.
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
  → split markets at T_split → train/holdout (edge-weighted)
  → gate: train_markets>=min, holdout_markets>=min (active), holdout_score>=min
  → rank survivors by FULL-window pooled score → top-K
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
`winner_min_holdout_markets`, `winner_min_holdout`).

## Error handling

- Any market whose resolution / trades lookup fails is skipped and counted; never
  fatal (same discipline as the watcher).
- Empty validated result → optional `/trades` + `cashPnl` fallback (config) so the
  pipeline still runs.

## Limitations (stated, not hidden)

- **Per-market trade sampling.** `max_pages` of `/trades` per market may not
  surface every winning buyer in a very deep market. The cap is **aimed**
  oldest-first so the high-edge early entries are kept (see `winning_buyers`); the
  under-count then falls on low-edge near-resolution buyers, which the edge weight
  already discounts. Mitigated further by scanning many markets and ranking on the
  aggregate; a v2 can re-measure a shortlisted candidate from full `/activity`.
  Documented, not silent.
- **Holdout activity vs accuracy.** Accounts inactive in the holdout window are
  reported as `inactive` (a counted, separate outcome), not failed as "wrong"; a
  high inactive count signals a mis-placed `split_ts`. The tracked set still skews
  toward holdout-active accounts (deliberate: no recent evidence → don't copy).
- **Edge weight uses the account's own entry price**, a good per-account proxy for
  "how contested was this call." It does not model later price drift; that's fine
  for ranking skill.
- **Survivorship**: only resolvable markets with a fetchable trade feed are used;
  skipped count is logged.

## Risks / probe-time pins

- **Listing resolved markets by category + volume** — Gamma exposes
  `closed`/`volumeNum`; category lives in CLOB `tags`. Exact query pinned during
  the plan by probing. Fallback: list resolved by volume (Gamma), filter category
  via tags fetched per market, capped at `top_n` kept.
- **`/trades` ordering** — confirm whether the feed can be paged oldest-first (or
  time-bounded); needed so `winning_buyers` captures the early low-price entries
  rather than the page cap dropping them (newest-first default over-samples the
  low-edge near-resolution buyers).
- **`end_date` semantics** — confirm Gamma's end date is the **actual resolution
  time**, not the scheduled close. The `ts < end_date` gate must key off real
  resolution: if resolution can post-date the listed close, legitimate
  late-but-pre-resolution buys would be wrongly excluded. Gate on resolution time
  if exposed.

## Testing

- **Unit:** `score_consistency` — edge weighting; train/holdout split; **ranking
  by `full_score` not `train_score`** (a train-overperformer who's merely average
  in holdout ranks below a steadier account with higher pooled score); the gate
  (one-market lucky caller rejected; active-but-wrong-in-holdout rejected;
  **inactive-in-holdout counted separately, not lumped with "wrong"**). `winning_buyers`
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
