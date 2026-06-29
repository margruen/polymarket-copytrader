# Plan B2: Backtest Engine, Walk-Forward & Report Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replay the cached data through the live detection logic to produce copy P&L: an empirical lag+haircut fill model, a settlement engine (round-trip and hold-to-resolution), a walk-forward harness (rank-then-copy, multi-T), and a report with the breakeven surface + coverage/survivorship stats.

**Architecture:** Pure functions throughout, fed by the Plan B1 cache. The engine reuses the **same `classify_trade`** the live system uses (detection parity) and `scoring.score_account`/`rank_and_select` for training. The CLI sweeps `(lag, haircut)` over the cache with no refetch.

**Tech Stack:** Python 3.11+, `aiosqlite`, `pytest`, stdlib `csv`. Reuses `pmct.classify`, `pmct.scoring`, and the `pmct.backtest.store` cache.

---

## File Structure (this plan)

```
src/pmct/backtest/
  pricing.py        # CREATE: load_series + price_at (step lookup)
  fill.py           # CREATE: simulate_fill (lag-arrival + haircut + max_chase miss)
  engine.py         # CREATE: settle_group (one account+market -> CopyRecords)
  walkforward.py    # CREATE: split, train-rank, test-copy, multi-T
  report.py         # CREATE: aggregate -> metrics, breakeven, coverage, CSV
  run.py            # CREATE: run_backtest orchestrator + CLI args
tests/backtest/
  test_pricing.py
  test_fill.py
  test_engine.py
  test_walkforward.py
  test_report.py
  test_run.py
```

> **Branch:** `git checkout -b build/backtest-engine` before Task 1.

---

### Task 1: Pricing — series load + step lookup

**Files:**
- Create: `src/pmct/backtest/pricing.py`
- Test: `tests/backtest/test_pricing.py`

> `price_at` is a step function: the price in effect at time `t` is the last point at or
> before `t`. Before the first point, returns `None` (no price known yet).

- [ ] **Step 1: Write the failing test**

`tests/backtest/test_pricing.py`:
```python
from pmct.backtest.pricing import price_at


def test_price_at_returns_last_at_or_before():
    series = [(100, 0.50), (160, 0.55), (220, 0.60)]
    assert price_at(series, 100) == 0.50
    assert price_at(series, 159) == 0.50
    assert price_at(series, 160) == 0.55
    assert price_at(series, 999) == 0.60


def test_price_at_before_first_point_is_none():
    assert price_at([(100, 0.5)], 50) is None


def test_price_at_empty_series_is_none():
    assert price_at([], 100) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_pricing.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.backtest.pricing'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/backtest/pricing.py`:
```python
import bisect

import aiosqlite


def price_at(series: list[tuple[int, float]], t: int) -> float | None:
    """Step lookup: price in effect at time t = last point at or before t."""
    if not series:
        return None
    times = [pt[0] for pt in series]
    idx = bisect.bisect_right(times, t) - 1
    if idx < 0:
        return None
    return series[idx][1]


async def load_series(
    db: aiosqlite.Connection, token_id: str
) -> list[tuple[int, float]]:
    rows = await db.execute_fetchall(
        "SELECT t, p FROM bt_price_series WHERE token_id = ? ORDER BY t",
        (token_id,),
    )
    return [(int(t), float(p)) for t, p in rows]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_pricing.py -v`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/backtest/pricing.py tests/backtest/test_pricing.py
git commit -m "feat: backtest price-series load + step lookup"
```

---

### Task 2: Fill model

**Files:**
- Create: `src/pmct/backtest/fill.py`
- Test: `tests/backtest/test_fill.py`

> A fill takes the **arrival price** (the market price at `source_ts + lag`, looked up by the
> caller) and applies adverse slippage. BUY fills at `arrival + haircut`, SELL at
> `arrival − haircut`. **max_chase** gates BUYs only: if the arrival price has run more than
> `max_chase` past the source's price, the copy is a MISS (you didn't get in). SELLs always
> fill (you take liquidity to get out). Prices are clamped to (0, 1).

- [ ] **Step 1: Write the failing test**

`tests/backtest/test_fill.py`:
```python
from pmct.backtest.fill import simulate_fill


def test_buy_fill_adds_haircut():
    f = simulate_fill(source_price=0.50, arrival_price=0.52, action="BUY",
                      haircut=0.01, max_chase=0.10)
    assert f["filled"] is True
    assert round(f["price"], 4) == 0.53   # 0.52 + 0.01


def test_sell_fill_subtracts_haircut():
    f = simulate_fill(source_price=0.50, arrival_price=0.48, action="SELL",
                      haircut=0.01, max_chase=0.10)
    assert f["filled"] is True
    assert round(f["price"], 4) == 0.47


def test_buy_miss_when_price_ran_past_max_chase():
    f = simulate_fill(source_price=0.30, arrival_price=0.45, action="BUY",
                      haircut=0.01, max_chase=0.10)   # ran 0.15 > 0.10
    assert f["filled"] is False


def test_sell_always_fills_even_past_max_chase():
    f = simulate_fill(source_price=0.50, arrival_price=0.20, action="SELL",
                      haircut=0.01, max_chase=0.10)
    assert f["filled"] is True


def test_price_clamped_to_unit_interval():
    f = simulate_fill(source_price=0.99, arrival_price=0.999, action="BUY",
                      haircut=0.05, max_chase=1.0)
    assert f["price"] <= 1.0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_fill.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.backtest.fill'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/backtest/fill.py`:
```python
def _clamp(p: float) -> float:
    return max(0.0, min(1.0, p))


def simulate_fill(
    *, source_price: float, arrival_price: float, action: str,
    haircut: float, max_chase: float,
) -> dict:
    """Return {'filled': bool, 'price': float}.

    BUY fills at arrival+haircut and MISSES if arrival ran > max_chase above the
    source price; SELL fills at arrival-haircut and always fills.
    """
    if action == "BUY":
        if arrival_price - source_price > max_chase:
            return {"filled": False, "price": 0.0}
        return {"filled": True, "price": _clamp(arrival_price + haircut)}
    # SELL
    return {"filled": True, "price": _clamp(arrival_price - haircut)}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_fill.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/backtest/fill.py tests/backtest/test_fill.py
git commit -m "feat: backtest fill model (lag-arrival + haircut + max_chase miss)"
```

---

### Task 3: Settlement engine

**Files:**
- Create: `src/pmct/backtest/engine.py`
- Test: `tests/backtest/test_engine.py`

> `settle_group` processes ONE account's trades in ONE market, ascending, driving the live
> `classify_trade` to label each trade, simulating fills, and producing a `CopyRecord` for
> the position. `copy_ratio` is frozen at the first simulated ENTRY fill (`our_shares /
> source_entry_size`). Mode A mirrors the source's sells (proportional, share-weighted exit)
> and settles any remainder at the resolved outcome; Mode B ignores sells and settles
> everything at the outcome. P&L is net of `fee_bps` per side. The caller supplies
> `arrival(ts)` (price at ts+lag, via pricing) so the engine stays pure of I/O.

- [ ] **Step 1: Write the failing test**

`tests/backtest/test_engine.py`:
```python
from pmct.polymarket.data_api import Trade
from pmct.backtest.engine import settle_group, CopyRecord


def _t(tid, action, size, price, ts):
    return Trade(trade_id=tid, address="0xS", market_id="m1", side="Yes",
                 action=action, size=size, price=price, ts=ts)


# arrival(ts) returns the market price the copier sees at ts+lag.
# Here we make arrival == the source's own trade price (lag=0, no drift) for clarity.
def _arrival_from(trades):
    by_ts = {t.ts: t.price for t in trades}
    return lambda ts: by_ts[ts]


def test_mode_b_winning_market_pays_out():
    trades = [_t("1", "BUY", 100, 0.50, "2026-06-01T00:00:00+00:00")]
    recs = settle_group(
        trades, mode="B", winning_outcome="Yes", resolved=True,
        arrival=_arrival_from(trades), lag=0, haircut=0.0, max_chase=1.0,
        default_usdc=50.0, fee_bps=0,
    )
    assert len(recs) == 1
    r = recs[0]
    # entry 50/0.50 = 100 shares; settle Yes-win at 1.0 -> 100*(1-0.5)=50 pnl
    assert r.shares == 100.0 and r.exit_price == 1.0
    assert round(r.pnl_usdc, 4) == 50.0


def test_mode_b_losing_market_loses_capital():
    trades = [_t("1", "BUY", 100, 0.50, "2026-06-01T00:00:00+00:00")]
    recs = settle_group(
        trades, mode="B", winning_outcome="No", resolved=True,
        arrival=_arrival_from(trades), lag=0, haircut=0.0, max_chase=1.0,
        default_usdc=50.0, fee_bps=0,
    )
    assert recs[0].exit_price == 0.0
    assert round(recs[0].pnl_usdc, 4) == -50.0   # 100*(0-0.5)


def test_mode_a_round_trip_uses_source_exit():
    trades = [
        _t("1", "BUY", 100, 0.50, "2026-06-01T00:00:00+00:00"),
        _t("2", "SELL", 100, 0.70, "2026-06-02T00:00:00+00:00"),
    ]
    recs = settle_group(
        trades, mode="A", winning_outcome="Yes", resolved=True,
        arrival=_arrival_from(trades), lag=0, haircut=0.0, max_chase=1.0,
        default_usdc=50.0, fee_bps=0,
    )
    # exit at source sell 0.70, not resolution; 100*(0.70-0.50)=20
    assert recs[0].exit_price == 0.70
    assert round(recs[0].pnl_usdc, 4) == 20.0
    assert recs[0].settled_at_resolution is False


def test_haircut_eats_pnl_on_both_legs():
    trades = [
        _t("1", "BUY", 100, 0.50, "2026-06-01T00:00:00+00:00"),
        _t("2", "SELL", 100, 0.70, "2026-06-02T00:00:00+00:00"),
    ]
    recs = settle_group(
        trades, mode="A", winning_outcome="Yes", resolved=True,
        arrival=_arrival_from(trades), lag=0, haircut=0.02, max_chase=1.0,
        default_usdc=50.0, fee_bps=0,
    )
    # buy at 0.52, sell at 0.68; shares = 50/0.52 = 96.153...; pnl=shares*(0.68-0.52)
    r = recs[0]
    assert round(r.entry_price, 4) == 0.52 and round(r.exit_price, 4) == 0.68
    assert round(r.pnl_usdc, 4) == round((50.0 / 0.52) * (0.68 - 0.52), 4)


def test_missed_entry_produces_no_position():
    # arrival ran far above source price -> BUY miss
    trades = [_t("1", "BUY", 100, 0.30, "2026-06-01T00:00:00+00:00")]
    recs = settle_group(
        trades, mode="B", winning_outcome="Yes", resolved=True,
        arrival=lambda ts: 0.60, lag=0, haircut=0.0, max_chase=0.10,
        default_usdc=50.0, fee_bps=0,
    )
    assert len(recs) == 1 and recs[0].missed is True and recs[0].pnl_usdc == 0.0


def test_unresolved_holding_is_dropped_not_settled():
    trades = [_t("1", "BUY", 100, 0.50, "2026-06-01T00:00:00+00:00")]
    recs = settle_group(
        trades, mode="B", winning_outcome=None, resolved=False,
        arrival=_arrival_from(trades), lag=0, haircut=0.0, max_chase=1.0,
        default_usdc=50.0, fee_bps=0,
    )
    assert recs[0].pnl_usdc == 0.0 and recs[0].open_unresolved is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_engine.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.backtest.engine'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/backtest/engine.py`:
```python
from dataclasses import dataclass

from pmct.classify import ClassifyContext, classify_trade
from pmct.backtest.fill import simulate_fill


@dataclass
class CopyRecord:
    account: str
    market_id: str
    side: str
    mode: str
    setup: str
    entry_ts: str
    entry_price: float
    exit_ts: str | None
    exit_price: float | None
    shares: float
    capital_usdc: float
    pnl_usdc: float
    missed: bool = False
    settled_at_resolution: bool = False
    open_unresolved: bool = False


def _epoch(ts: str) -> int:
    from datetime import datetime, timezone
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def settle_group(
    trades: list, *, mode: str, winning_outcome: str | None, resolved: bool,
    arrival, lag: int, haircut: float, max_chase: float, default_usdc: float,
    fee_bps: float,
) -> list["CopyRecord"]:
    """Simulate copying ONE account's trades in ONE market. Returns CopyRecords.

    `arrival(ts)` yields the market price at the copier's arrival (source ts + lag).
    """
    if not trades:
        return []
    account = trades[0].address
    market_id = trades[0].market_id
    side = trades[0].side
    fee = fee_bps / 10_000.0

    source_pos = 0.0
    our_shares = 0.0
    copy_ratio = 0.0
    entry_price = None
    entry_ts = None
    cost_basis = 0.0          # USDC paid into the position (incl. fees)
    realized = 0.0            # USDC realized from exits (net fees)
    exit_price_last = None
    exit_ts_last = None
    fee_paid = 0.0

    def fill_price(src_price, ts, action):
        a = arrival(_iso_at(ts, lag))
        if a is None:
            return None
        return simulate_fill(source_price=src_price, arrival_price=a,
                             action=action, haircut=haircut, max_chase=max_chase)

    for t in trades:
        prior = source_pos
        ctx = ClassifyContext(
            source_prior_size=prior, we_hold=our_shares > 1e-9,
            held_source=account, market_resolved=False,
            min_entry_usdc=0.0,   # entry-size filtering happens upstream (policy)
        )
        signal = classify_trade(t, ctx)
        # advance source position
        source_pos += t.size if t.action in ("BUY", "SPLIT") else -t.size

        if signal == "ENTRY":
            f = fill_price(t.price, t.ts, "BUY")
            if f is None or not f["filled"]:
                return [CopyRecord(account, market_id, side, mode, "ENTRY",
                                   t.ts, 0.0, None, None, 0.0, 0.0, 0.0,
                                   missed=True)]
            entry_price = f["price"]
            entry_ts = t.ts
            our_shares = default_usdc / entry_price
            copy_ratio = our_shares / t.size if t.size else 0.0
            cost_basis = default_usdc * (1 + fee)
            fee_paid += default_usdc * fee
        elif signal == "ADD_HELD":
            f = fill_price(t.price, t.ts, "BUY")
            if f and f["filled"]:
                add_shares = t.size * copy_ratio
                notional = add_shares * f["price"]
                our_shares += add_shares
                cost_basis += notional * (1 + fee)
                fee_paid += notional * fee
        elif signal in ("PARTIAL_EXIT_HELD", "EXIT_HELD") and mode == "A":
            f = fill_price(t.price, t.ts, "SELL")
            if f and f["filled"]:
                sell_shares = (our_shares if signal == "EXIT_HELD"
                               else min(t.size * copy_ratio, our_shares))
                proceeds = sell_shares * f["price"]
                realized += proceeds * (1 - fee)
                fee_paid += proceeds * fee
                our_shares -= sell_shares
                exit_price_last = f["price"]
                exit_ts_last = t.ts

    if entry_price is None:
        return []   # no qualifying entry in this group

    # settle any remaining shares
    settled_res = False
    open_unresolved = False
    if our_shares > 1e-9:
        if resolved and winning_outcome is not None:
            payout = 1.0 if side == winning_outcome else 0.0
            realized += our_shares * payout   # redemption has no taker fee
            exit_price_last = payout
            settled_res = True
            our_shares = 0.0
        else:
            open_unresolved = True

    pnl = realized - cost_basis
    return [CopyRecord(
        account=account, market_id=market_id, side=side, mode=mode,
        setup="ENTRY", entry_ts=entry_ts, entry_price=entry_price,
        exit_ts=exit_ts_last, exit_price=exit_price_last,
        shares=default_usdc / entry_price, capital_usdc=cost_basis,
        pnl_usdc=(0.0 if open_unresolved else pnl),
        settled_at_resolution=settled_res, open_unresolved=open_unresolved,
    )]


def _iso_at(ts: str, lag: int) -> str:
    from datetime import datetime, timedelta, timezone
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (dt + timedelta(seconds=lag)).isoformat()
```

> NOTE: the test's `arrival` is keyed by the source's exact ISO ts with `lag=0`. `_iso_at`
> with `lag=0` returns the same instant in `+00:00` form, matching the test's trade ts
> strings. For non-zero lag in the real run, `arrival` is the cache-backed `price_at`
> closure (Task 6), which tolerates arbitrary lookup times.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_engine.py -v`
Expected: 6 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/backtest/engine.py tests/backtest/test_engine.py
git commit -m "feat: backtest settlement engine (mode A/B, copy_ratio, fees)"
```

---

### Task 4: Walk-forward harness

**Files:**
- Create: `src/pmct/backtest/walkforward.py`
- Test: `tests/backtest/test_walkforward.py`

> `train_rank` scores each account on its OWN trades that resolved **before T** (reusing
> `settle_group` in mode A to get realized P&L per market, then `score_account` /
> `rank_and_select`) and returns the top-K. `copy_topk` then runs `settle_group` over each
> top-K account's groups whose entry is **after T**. `walk_forward` ties them together for a
> single T; `multi_t` runs several T values and reports per-T top-K + summary.

- [ ] **Step 1: Write the failing test**

`tests/backtest/test_walkforward.py`:
```python
from pmct.polymarket.data_api import Trade
from pmct.backtest.walkforward import split_groups, train_rank


def _t(addr, tid, action, size, price, ts, market="m1"):
    return Trade(trade_id=tid, address=addr, market_id=market, side="Yes",
                 action=action, size=size, price=price, ts=ts)


def test_split_groups_partitions_on_entry_time():
    groups = {
        ("0xA", "m1"): [_t("0xA", "1", "BUY", 10, 0.5, "2026-01-01T00:00:00+00:00")],
        ("0xA", "m2"): [_t("0xA", "2", "BUY", 10, 0.5, "2026-09-01T00:00:00+00:00", "m2")],
    }
    train, test = split_groups(groups, split_ts="2026-06-01T00:00:00+00:00")
    assert list(train.keys()) == [("0xA", "m1")]
    assert list(test.keys()) == [("0xA", "m2")]


def test_train_rank_selects_profitable_accounts():
    # 0xWIN: 6 resolved winners pre-T; 0xLOSE: 6 resolved losers pre-T
    def grp(addr, mkt, win):
        ts = "2026-01-01T00:00:00+00:00"
        return [_t(addr, f"{addr}{mkt}", "BUY", 10, 0.5, ts, mkt)]
    train = {}
    res = {}
    for i in range(6):
        train[("0xWIN", f"w{i}")] = grp("0xWIN", f"w{i}", True)
        res[f"w{i}"] = ("Yes", True)      # winning_outcome, resolved
        train[("0xLOSE", f"l{i}")] = grp("0xLOSE", f"l{i}", False)
        res[f"l{i}"] = ("No", True)       # our Yes loses
    ranked = train_rank(
        train, resolutions=res, arrival=lambda ts: 0.5, lag=0, haircut=0.0,
        max_chase=1.0, default_usdc=50.0, fee_bps=0,
        min_resolved=5, min_roi=0.0, window_days=3650,
        now="2026-06-01T00:00:00+00:00", top_k=1,
    )
    assert ranked == ["0xWIN"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_walkforward.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.backtest.walkforward'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/backtest/walkforward.py`:
```python
from datetime import datetime

from pmct.polymarket.data_api import Position
from pmct.scoring import score_account, rank_and_select
from pmct.backtest.engine import settle_group


def split_groups(groups: dict, split_ts: str) -> tuple[dict, dict]:
    """Partition {(account, market): [trades]} by first-trade time vs split_ts."""
    train, test = {}, {}
    for key, trades in groups.items():
        first_ts = min(t.ts for t in trades)
        (train if first_ts < split_ts else test)[key] = trades
    return train, test


def train_rank(
    train_groups: dict, *, resolutions: dict, arrival, lag, haircut, max_chase,
    default_usdc, fee_bps, min_resolved, min_roi, window_days, now, top_k,
) -> list[str]:
    """Score accounts on their OWN realized P&L over resolved pre-T markets, rank,
    return the top-K addresses. resolutions maps market_id -> (winning_outcome, resolved)."""
    # realized P&L per account, expressed as Position rows for score_account
    by_account: dict[str, list[Position]] = {}
    for (account, market_id), trades in train_groups.items():
        win, resolved = resolutions.get(market_id, (None, False))
        if not resolved:
            continue
        recs = settle_group(
            trades, mode="A", winning_outcome=win, resolved=resolved,
            arrival=arrival, lag=lag, haircut=haircut, max_chase=max_chase,
            default_usdc=default_usdc, fee_bps=fee_bps,
        )
        for r in recs:
            if r.missed or r.open_unresolved:
                continue
            by_account.setdefault(account, []).append(Position(
                market_id=market_id, side=r.side, cost_usdc=r.capital_usdc,
                realized_pnl=r.pnl_usdc, resolved=True,
                resolved_at=now,   # pre-T; recency not the ranking driver here
            ))
    now_dt = datetime.fromisoformat(now)
    scores = [score_account(a, ps, window_days, now_dt)
              for a, ps in by_account.items()]
    selected = rank_and_select(scores, min_resolved, min_roi)
    return [s.address for s in selected[:top_k]]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_walkforward.py -v`
Expected: 2 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/backtest/walkforward.py tests/backtest/test_walkforward.py
git commit -m "feat: walk-forward split + train-rank (reuses settle_group + scoring)"
```

---

### Task 5: Report — aggregation, breakeven, coverage

**Files:**
- Create: `src/pmct/backtest/report.py`
- Test: `tests/backtest/test_report.py`

> `aggregate` turns a list of `CopyRecord` into a metrics dict for one `(mode, lag, haircut)`
> cell: P&L, ROI (÷ **peak concurrent capital**), total volume (Σ entry notionals), win rate,
> #copies, #misses. `breakeven_haircut` finds the smallest haircut at which P&L ≤ 0 across a
> sweep. `coverage` summarizes dropped (unresolvable) vs retained markets by count and volume.

- [ ] **Step 1: Write the failing test**

`tests/backtest/test_report.py`:
```python
from pmct.backtest.engine import CopyRecord
from pmct.backtest.report import aggregate, breakeven_haircut, coverage


def _rec(pnl, capital, entry_ts, exit_ts, missed=False):
    return CopyRecord(account="0xA", market_id="m", side="Yes", mode="B",
                      setup="ENTRY", entry_ts=entry_ts, entry_price=0.5,
                      exit_ts=exit_ts, exit_price=1.0, shares=100,
                      capital_usdc=capital, pnl_usdc=pnl, missed=missed)


def test_aggregate_basic_metrics():
    recs = [
        _rec(50, 50, "2026-01-01T00:00:00+00:00", "2026-01-05T00:00:00+00:00"),
        _rec(-50, 50, "2026-02-01T00:00:00+00:00", "2026-02-03T00:00:00+00:00"),
        _rec(0, 0, "x", None, missed=True),
    ]
    m = aggregate(recs)
    assert m["n_copies"] == 2          # misses excluded from copies
    assert m["n_misses"] == 1
    assert m["pnl_usdc"] == 0.0
    assert m["win_rate"] == 0.5
    assert m["total_volume"] == 100.0  # 50 + 50


def test_aggregate_roi_uses_peak_concurrent_capital():
    # two NON-overlapping positions of $50 each -> peak concurrent = 50, not 100
    recs = [
        _rec(25, 50, "2026-01-01T00:00:00+00:00", "2026-01-02T00:00:00+00:00"),
        _rec(25, 50, "2026-03-01T00:00:00+00:00", "2026-03-02T00:00:00+00:00"),
    ]
    m = aggregate(recs)
    assert m["peak_capital"] == 50.0
    assert m["roi"] == (50.0 / 50.0)   # total pnl 50 / peak 50


def test_breakeven_haircut_finds_zero_crossing():
    sweep = {0.00: 40.0, 0.01: 15.0, 0.02: -5.0, 0.03: -30.0}
    assert breakeven_haircut(sweep) == 0.02   # first haircut with pnl <= 0


def test_coverage_counts_and_volume():
    cov = coverage(
        retained=[("m1", 1000.0), ("m2", 500.0)],
        dropped=[("m3", 50.0)],
    )
    assert cov["n_retained"] == 2 and cov["n_dropped"] == 1
    assert cov["retained_volume"] == 1500.0 and cov["dropped_volume"] == 50.0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_report.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.backtest.report'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/backtest/report.py`:
```python
def _peak_concurrent(records: list) -> float:
    """Max simultaneously-deployed capital over the portfolio timeline."""
    events = []
    for r in records:
        if r.missed or r.entry_ts is None:
            continue
        events.append((r.entry_ts, r.capital_usdc))      # capital deployed
        close = r.exit_ts if r.exit_ts is not None else "9999"
        events.append((close, -r.capital_usdc))           # released
    events.sort(key=lambda e: e[0])
    running = peak = 0.0
    for _ts, delta in events:
        running += delta
        peak = max(peak, running)
    return peak


def aggregate(records: list) -> dict:
    copies = [r for r in records if not r.missed]
    misses = [r for r in records if r.missed]
    pnl = sum(r.pnl_usdc for r in copies)
    wins = sum(1 for r in copies if r.pnl_usdc > 0)
    peak = _peak_concurrent(records)
    volume = sum(r.capital_usdc for r in copies)
    return {
        "n_copies": len(copies),
        "n_misses": len(misses),
        "pnl_usdc": pnl,
        "win_rate": (wins / len(copies)) if copies else 0.0,
        "peak_capital": peak,
        "roi": (pnl / peak) if peak > 0 else 0.0,
        "total_volume": volume,
    }


def breakeven_haircut(sweep: dict) -> float | None:
    """Smallest haircut whose P&L is <= 0 (edge no longer survives). None if all > 0."""
    for h in sorted(sweep):
        if sweep[h] <= 0:
            return h
    return None


def coverage(retained: list, dropped: list) -> dict:
    return {
        "n_retained": len(retained),
        "n_dropped": len(dropped),
        "retained_volume": sum(v for _m, v in retained),
        "dropped_volume": sum(v for _m, v in dropped),
    }
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_report.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/backtest/report.py tests/backtest/test_report.py
git commit -m "feat: backtest report (metrics, peak-capital ROI, breakeven, coverage)"
```

---

### Task 6: Run orchestrator + CLI

**Files:**
- Create: `src/pmct/backtest/run.py`
- Modify: `src/pmct/backtest/__main__.py` (add a `run` subcommand)
- Test: `tests/backtest/test_run.py`

> `load_groups` reads `bt_trades` into `{(account, market): [Trade]}` ascending.
> `build_arrival` returns a closure `arrival(iso_ts)` that maps a market's token series to a
> price via `price_at`. `run_backtest` sweeps `(lag, haircut)`, runs walk-forward at each T,
> and returns the per-cell metrics + coverage. The CLI wires it over `backtest.db`.

- [ ] **Step 1: Write the failing test**

`tests/backtest/test_run.py`:
```python
from pmct.polymarket.data_api import Trade
from pmct.backtest.store import (
    init_cache, connect, upsert_trade, upsert_resolution, insert_price_points)
from pmct.backtest.run import load_groups, run_backtest


async def _seed(db):
    # one account, one resolved winning market, entered after T
    await upsert_trade(db, address="0xA", trade_id="t1", market_id="m1",
                       side="Yes", action="BUY", size=100, price=0.5,
                       ts="2026-09-01T00:00:00+00:00")
    await upsert_resolution(db, market_id="m1", resolved=True,
                            winning_outcome="Yes", volume=1000.0,
                            end_date="2026-10-01T00:00:00Z")
    # price series for the token; token id mapping is conditionId+side here
    await insert_price_points(db, "m1|Yes", [(0, 0.5), (4102444800, 0.5)])


async def test_load_groups_groups_by_account_market(tmp_path):
    db_path = str(tmp_path / "bt.db")
    await init_cache(db_path)
    async with connect(db_path) as db:
        await _seed(db)
        await db.commit()
        groups = await load_groups(db)
    assert list(groups.keys()) == [("0xA", "m1")]
    assert groups[("0xA", "m1")][0].trade_id == "t1"


async def test_run_backtest_produces_cells(tmp_path):
    db_path = str(tmp_path / "bt.db")
    await init_cache(db_path)
    async with connect(db_path) as db:
        await _seed(db)
        await db.commit()
        result = await run_backtest(
            db, split_dates=["2026-06-01T00:00:00+00:00"], lags=[0],
            haircuts=[0.0], top_k=5, default_usdc=50.0, fee_bps=0,
            max_chase=1.0, min_resolved=1, min_roi=0.0, window_days=3650,
            token_key=lambda m, s: f"{m}|{s}",
        )
    cells = result["cells"]
    # one cell (modeA + modeB) for the single (T, lag, haircut)
    key = ("A", "2026-06-01T00:00:00+00:00", 0, 0.0)
    assert key in cells
    assert cells[key]["n_copies"] == 1
    assert round(cells[key]["pnl_usdc"], 4) == 50.0   # 100 shares Yes-win from $50
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_run.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.backtest.run'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/backtest/run.py`:
```python
import aiosqlite

from pmct.polymarket.data_api import Trade
from pmct.backtest.pricing import price_at, load_series
from pmct.backtest.engine import settle_group, _iso_at
from pmct.backtest.walkforward import split_groups, train_rank
from pmct.backtest.report import aggregate, coverage


async def load_groups(db: aiosqlite.Connection) -> dict:
    rows = await db.execute_fetchall(
        "SELECT address, trade_id, market_id, side, action, size, price, ts "
        "FROM bt_trades ORDER BY ts, trade_id")
    groups: dict = {}
    for address, tid, mkt, side, action, size, price, ts in rows:
        groups.setdefault((address, mkt), []).append(Trade(
            trade_id=tid, address=address, market_id=mkt, side=side,
            action=action, size=float(size),
            price=float(price) if price is not None else None, ts=ts))
    return groups


async def _resolutions(db: aiosqlite.Connection) -> dict:
    rows = await db.execute_fetchall(
        "SELECT market_id, resolved, winning_outcome, volume FROM bt_resolutions")
    return {m: (win, bool(res), vol) for m, res, win, vol in rows}


async def build_arrival(db, token_key, market_id, side):
    """Return arrival(iso_ts) -> price for one market/side via its cached series."""
    series = await load_series(db, token_key(market_id, side))

    def arrival(iso_ts: str):
        from datetime import datetime
        return price_at(series, int(datetime.fromisoformat(iso_ts).timestamp()))

    return arrival


async def run_backtest(
    db, *, split_dates, lags, haircuts, top_k, default_usdc, fee_bps,
    max_chase, min_resolved, min_roi, window_days, token_key,
) -> dict:
    groups = await load_groups(db)
    res_map = await _resolutions(db)            # market -> (win, resolved, vol)
    res_for_engine = {m: (w, r) for m, (w, r, _v) in res_map.items()}

    # coverage: which traded markets are resolvable
    traded = {m for (_a, m) in groups}
    retained = [(m, res_map[m][2] or 0.0) for m in traded
                if m in res_map and res_map[m][1]]
    dropped = [(m, (res_map.get(m, (None, False, 0.0))[2] or 0.0)) for m in traded
               if m not in res_map or not res_map[m][1]]

    # precompute an arrival per (market, side)
    arrivals = {}
    for (_a, m), trades in groups.items():
        s = trades[0].side
        arrivals[(m, s)] = await build_arrival(db, token_key, m, s)

    cells = {}
    per_t_topk = {}
    for T in split_dates:
        train, test = split_groups(groups, T)
        # training uses each account's own groups, each with its own market series
        topk = train_rank_multi(train, res_for_engine, arrivals, lags[0],
                                haircuts[0], max_chase, default_usdc, fee_bps,
                                min_resolved, min_roi, window_days, T, top_k)
        per_t_topk[T] = topk
        for lag in lags:
            for hc in haircuts:
                for mode in ("A", "B"):
                    recs = []
                    for (acct, m), trades in test.items():
                        if acct not in topk:
                            continue
                        win, resolved = res_for_engine.get(m, (None, False))
                        recs += settle_group(
                            trades, mode=mode, winning_outcome=win,
                            resolved=resolved, arrival=arrivals[(m, trades[0].side)],
                            lag=lag, haircut=hc, max_chase=max_chase,
                            default_usdc=default_usdc, fee_bps=fee_bps)
                    cells[(mode, T, lag, hc)] = aggregate(recs)
    return {"cells": cells, "per_t_topk": per_t_topk,
            "coverage": coverage(retained, dropped)}


def train_rank_multi(train, res_for_engine, arrivals, lag, haircut, max_chase,
                     default_usdc, fee_bps, min_resolved, min_roi, window_days,
                     now, top_k):
    """train_rank but with a per-group arrival (each market has its own series)."""
    from pmct.polymarket.data_api import Position
    from datetime import datetime
    from pmct.scoring import score_account, rank_and_select

    by_account = {}
    for (account, market_id), trades in train.items():
        win, resolved = res_for_engine.get(market_id, (None, False))
        if not resolved:
            continue
        recs = settle_group(
            trades, mode="A", winning_outcome=win, resolved=resolved,
            arrival=arrivals[(market_id, trades[0].side)], lag=lag,
            haircut=haircut, max_chase=max_chase, default_usdc=default_usdc,
            fee_bps=fee_bps)
        for r in recs:
            if r.missed or r.open_unresolved:
                continue
            by_account.setdefault(account, []).append(Position(
                market_id=market_id, side=r.side, cost_usdc=r.capital_usdc,
                realized_pnl=r.pnl_usdc, resolved=True, resolved_at=now))
    now_dt = datetime.fromisoformat(now)
    scores = [score_account(a, ps, window_days, now_dt)
              for a, ps in by_account.items()]
    selected = rank_and_select(scores, min_resolved, min_roi)
    return [s.address for s in selected[:top_k]]
```

- [ ] **Step 4: Add a `run` subcommand to `src/pmct/backtest/__main__.py`**

Add this function and dispatch (keep the existing `seed_candidates`/`_main`):
```python
async def _run_cli():  # pragma: no cover - reads cache, prints report
    import json as _json
    from pmct.backtest.run import run_backtest
    from pmct.backtest.store import connect

    settings_haircuts = [0.0, 0.01, 0.02, 0.03]
    settings_lags = [0, 60, 300]
    async with connect("backtest.db") as db:
        result = await run_backtest(
            db, split_dates=["2026-03-01T00:00:00+00:00",
                             "2026-05-01T00:00:00+00:00"],
            lags=settings_lags, haircuts=settings_haircuts, top_k=20,
            default_usdc=50.0, fee_bps=0, max_chase=0.10, min_resolved=5,
            min_roi=0.0, window_days=3650,
            token_key=lambda m, s: f"{m}|{s}")
    print(_json.dumps({str(k): v for k, v in result["cells"].items()}, indent=2))
    print("coverage:", result["coverage"])
```

At the bottom of the file, replace the `if __name__` block with:
```python
if __name__ == "__main__":  # pragma: no cover
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "run":
        asyncio.run(_run_cli())
    else:
        asyncio.run(_main())
```

> NOTE: the live fetch CLI uses CLOB `token_id` (conditionId→token). The backtest run uses
> a `token_key(market_id, side)` to address `bt_price_series`; Plan B1's fetch stored series
> under the **CLOB token id**, so the production `token_key` must resolve the same token id.
> Wire that mapping (cache a `market_id,side -> token_id` table during fetch, or resolve via
> `ClobAPI.token_id` once and cache) when running against real data; the test uses a simple
> `f"{m}|{s}"` key against matching seeded series. This mapping wiring is the one integration
> point to confirm before the first real run.

- [ ] **Step 5: Write the test for `run` wiring**

(already covered by `tests/backtest/test_run.py` from Step 1)

- [ ] **Step 6: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_run.py -v`
Expected: 2 passed.

- [ ] **Step 7: Run the full suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all tests pass (live system + backtest fetch + backtest engine).

- [ ] **Step 8: Commit**

```bash
git add src/pmct/backtest/run.py src/pmct/backtest/__main__.py tests/backtest/test_run.py
git commit -m "feat: backtest run orchestrator + run CLI (sweep -> cells + coverage)"
```

---

## Self-Review

**Spec coverage (Engine + walk-forward + report slice):**
- Empirical lag fill (price at source_ts+lag) + haircut + max_chase miss (#1) → Task 1 (`price_at`) + Task 2 (`simulate_fill`) + Task 3 (wiring). ✓
- Settlement mode A (round-trip, share-weighted exit, copy_ratio frozen at first sim fill) and mode B (hold-to-resolution) → Task 3. ✓
- Detection parity: same `classify_trade` drives signal labelling → Task 3. ✓
- Fees per side, separable from slippage → Task 3 (`fee_bps`) + report keeps breakeven on haircut. ✓
- Walk-forward, no look-ahead, multi-T → Task 4 (`split_groups`/`train_rank`) + Task 6 (`run_backtest` loops T, trains on pre-T, copies post-T). ✓
- ROI = peak concurrent capital; total volume separate (#6) → Task 5 (`_peak_concurrent`/`aggregate`). ✓
- Breakeven surface → Task 5 (`breakeven_haircut`) + Task 6 cells keyed by (mode, T, lag, haircut). ✓
- Coverage/survivorship by count + volume (#2) → Task 5 (`coverage`) + Task 6 (retained/dropped from resolutions). ✓
- **Deferred (documented):** depth-proxy volume guard (#3) is data captured in B1 (`bt_resolutions.volume`) and surfaced via coverage; the per-copy "exceeds max_pct_of_volume" warning is a thin add over the engine — flagged as a fast follow rather than blocking the first run. Full rolling walk-forward (B-phase v2) remains future.

**Placeholder scan:** No TBD/TODO. The `token_key` mapping note is an explicit integration instruction (with a tested stand-in), not a vague placeholder — the math and sweep are fully exercised.

**Type consistency:** `CopyRecord` fields (Task 3) consumed by `aggregate`/`_peak_concurrent` (Task 5) and `train_rank` (Task 4). `settle_group(..., arrival, lag, haircut, max_chase, default_usdc, fee_bps)` signature identical across Tasks 3, 4, 6. `simulate_fill(*, source_price, arrival_price, action, haircut, max_chase)` matches the engine call. `price_at(series, t)`/`load_series(db, token_id)` match Task 6 usage. `aggregate` returns keys (`n_copies`, `n_misses`, `pnl_usdc`, `win_rate`, `peak_capital`, `roi`, `total_volume`) asserted in tests.
