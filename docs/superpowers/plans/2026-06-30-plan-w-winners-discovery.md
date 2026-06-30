# Plan W: Winners-from-Resolved-Markets Discovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Discover proven-correct accounts by finding who **bought the winning outcome of resolved markets before resolution** (trades-feed measurement, edge-weighted, out-of-sample validated), and make them the primary tracked-account source.

**Architecture:** A new `pmct.winners` module owns sourcing + out-of-sample validation (both must come from the same time-partitioned trades evidence). It reuses the category allow-list and store; it does NOT use `/holders` or the `cashPnl`/`positions` scorer. Probed mechanics: Gamma `/markets?closed=true&order=volumeNum` lists resolved markets (winner from `outcomePrices`, resolution time from `umaEndDate`); category via CLOB `tags`; per-market `/trades?market=` is newest-first but offset-paginates backward in time.

**Tech Stack:** Python 3.11+, `httpx`/`respx`, `aiosqlite`, `pytest`. Reuses `pmct.category`, `pmct.store`, read clients.

---

## File Structure (this plan)

```
src/pmct/
  polymarket/gamma_api.py   # MODIFY: list_resolved()
  polymarket/data_api.py    # MODIFY: market_trades()
  winners.py                # CREATE: resolved_markets, winning_buyers,
                            #         score_consistency (pure), discover_winners
  store/schema.sql          # MODIFY: winner_stats table
  store/repo.py             # MODIFY: upsert_winner_stats, winner_stats
  refresh.py                # MODIFY: winners as primary source + /trades fallback
  config.py                 # MODIFY: winner_* settings
tests/
  polymarket/test_gamma_resolved.py
  polymarket/test_market_trades.py
  test_winners_score.py
  test_winners.py
  store/test_repo_winner.py
```

> **Branch:** `git checkout -b build/winners-discovery` before Task 1.

---

### Task 1: `winner_stats` store

**Files:**
- Modify: `src/pmct/store/schema.sql`
- Modify: `src/pmct/store/repo.py`
- Test: `tests/store/test_repo_winner.py`

- [ ] **Step 1: Write the failing test**

`tests/store/test_repo_winner.py`:
```python
from pmct.store.db import init_db, connect
from pmct.store import repo


async def test_winner_stats_round_trip(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.upsert_winner_stats(db, "0xA", correct_markets=12,
                                       edge_score=4.2, holdout_score=1.1,
                                       updated_at="2026-06-30T00:00:00")
        await repo.upsert_winner_stats(db, "0xA", correct_markets=15,
                                       edge_score=5.0, holdout_score=1.4,
                                       updated_at="2026-06-30T01:00:00")  # upsert
        await db.commit()
        rows = await repo.winner_stats(db)
    assert rows == {"0xA": {"correct_markets": 15, "edge_score": 5.0,
                            "holdout_score": 1.4}}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/store/test_repo_winner.py -v`
Expected: FAIL with `AttributeError: ... 'upsert_winner_stats'`.

- [ ] **Step 3: Add the table to `src/pmct/store/schema.sql`**

Append:
```sql

CREATE TABLE IF NOT EXISTS winner_stats (
    address         TEXT PRIMARY KEY,
    correct_markets INTEGER NOT NULL,   -- distinct resolved markets called correctly
    edge_score      REAL NOT NULL,      -- full-window edge-weighted score
    holdout_score   REAL,               -- out-of-sample edge score
    updated_at      TEXT NOT NULL
);
```

- [ ] **Step 4: Append to `src/pmct/store/repo.py`**

```python
async def upsert_winner_stats(
    db: aiosqlite.Connection, address: str, *, correct_markets: int,
    edge_score: float, holdout_score: float | None, updated_at: str,
) -> None:
    await db.execute(
        "INSERT INTO winner_stats (address, correct_markets, edge_score, "
        "holdout_score, updated_at) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(address) DO UPDATE SET correct_markets=excluded.correct_markets, "
        "edge_score=excluded.edge_score, holdout_score=excluded.holdout_score, "
        "updated_at=excluded.updated_at",
        (address, correct_markets, edge_score, holdout_score, updated_at),
    )


async def winner_stats(db: aiosqlite.Connection) -> dict:
    rows = await db.execute_fetchall(
        "SELECT address, correct_markets, edge_score, holdout_score FROM winner_stats")
    return {a: {"correct_markets": cm, "edge_score": es, "holdout_score": hs}
            for a, cm, es, hs in rows}
```

- [ ] **Step 5: Run test to verify it passes**

Run: `.venv/Scripts/python -m pytest tests/store/test_repo_winner.py -v`
Expected: 1 passed.

- [ ] **Step 6: Commit**

```bash
git add src/pmct/store/schema.sql src/pmct/store/repo.py tests/store/test_repo_winner.py
git commit -m "feat: winner_stats store (per-account correct-call stats)"
```

---

### Task 2: `GammaAPI.list_resolved`

**Files:**
- Modify: `src/pmct/polymarket/gamma_api.py`
- Test: `tests/polymarket/test_gamma_resolved.py`

> Resolved markets ordered by volume. Winner = the outcome whose `outcomePrices`
> entry is ~1; resolution time = `umaEndDate` (fallback `endDate`). `outcomes`/
> `outcomePrices` are JSON-encoded strings (verified).

- [ ] **Step 1: Write the failing test**

`tests/polymarket/test_gamma_resolved.py`:
```python
import httpx
import respx

from pmct.polymarket.gamma_api import GammaAPI, ResolvedMarket


@respx.mock
async def test_list_resolved_parses_winner_and_resolution_time():
    respx.get("https://gamma-api.polymarket.com/markets").mock(
        return_value=httpx.Response(200, json=[
            {"conditionId": "0xc1", "closed": True,
             "outcomes": "[\"Yes\", \"No\"]", "outcomePrices": "[\"1\", \"0\"]",
             "volumeNum": 5000.0, "endDate": "2024-11-05T12:00:00Z",
             "umaEndDate": "2024-11-06T15:00:00Z"},
            {"conditionId": "0xc2", "closed": True,
             "outcomes": "[\"A\", \"B\"]", "outcomePrices": "[\"0\", \"1\"]",
             "volumeNum": 100.0, "endDate": "2026-01-01T00:00:00Z",
             "umaEndDate": None},
        ])
    )
    api = GammaAPI(base="https://gamma-api.polymarket.com")
    out = await api.list_resolved(limit=10)
    await api.aclose()
    assert out == [
        ResolvedMarket(market_id="0xc1", winning_outcome="Yes", volume=5000.0,
                       resolution_time="2024-11-06T15:00:00Z"),  # umaEndDate
        ResolvedMarket(market_id="0xc2", winning_outcome="B", volume=100.0,
                       resolution_time="2026-01-01T00:00:00Z"),  # falls back to endDate
    ]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/polymarket/test_gamma_resolved.py -v`
Expected: FAIL with `ImportError: cannot import name 'ResolvedMarket'`.

- [ ] **Step 3: Add to `src/pmct/polymarket/gamma_api.py`**

Add the dataclass after `Resolution`:
```python
@dataclass(frozen=True)
class ResolvedMarket:
    market_id: str
    winning_outcome: str | None
    volume: float
    resolution_time: str | None   # umaEndDate (actual resolution) or endDate
```

Add this method inside `GammaAPI` (uses `json`, already imported):
```python
    async def list_resolved(
        self, *, limit: int = 100, offset: int = 0
    ) -> list["ResolvedMarket"]:
        resp = await self._client.get(
            f"{self._base}/markets",
            params={"closed": "true", "order": "volumeNum",
                    "ascending": "false", "limit": limit, "offset": offset},
        )
        resp.raise_for_status()
        out = []
        for row in resp.json():
            winner = None
            outcomes = json.loads(row.get("outcomes", "[]") or "[]")
            prices = json.loads(row.get("outcomePrices", "[]") or "[]")
            for name, price in zip(outcomes, prices):
                if float(price) >= 0.99:
                    winner = name
                    break
            vol = row.get("volumeNum")
            out.append(ResolvedMarket(
                market_id=row["conditionId"], winning_outcome=winner,
                volume=float(vol) if vol is not None else 0.0,
                resolution_time=row.get("umaEndDate") or row.get("endDate"),
            ))
        return out
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/Scripts/python -m pytest tests/polymarket/test_gamma_resolved.py -v`
Expected: 1 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/polymarket/gamma_api.py tests/polymarket/test_gamma_resolved.py
git commit -m "feat: GammaAPI.list_resolved (resolved markets by volume + winner + resolution time)"
```

---

### Task 3: `DataAPI.market_trades`

**Files:**
- Modify: `src/pmct/polymarket/data_api.py`
- Test: `tests/polymarket/test_market_trades.py`

> Per-market trade history (`/trades?market=conditionId`), offset-paginated.
> Returns lightweight rows: `(proxyWallet, side, outcome, price, ts_unix)`.
> Newest-first; deeper offset = older trades (verified).

- [ ] **Step 1: Write the failing test**

`tests/polymarket/test_market_trades.py`:
```python
import httpx
import respx

from pmct.polymarket.data_api import DataAPI, MarketTrade


@respx.mock
async def test_market_trades_parses_rows():
    respx.get("https://data-api.polymarket.com/trades").mock(
        return_value=httpx.Response(200, json=[
            {"proxyWallet": "0xA", "side": "BUY", "outcome": "Yes",
             "price": "0.30", "timestamp": 1700000000, "conditionId": "0xc"},
            {"proxyWallet": "0xB", "side": "SELL", "outcome": "Yes",
             "price": "0.99", "timestamp": 1700000500, "conditionId": "0xc"},
        ])
    )
    api = DataAPI(base="https://data-api.polymarket.com")
    rows = await api.market_trades("0xc", limit=50, offset=0)
    await api.aclose()
    assert rows == [
        MarketTrade(address="0xA", side="BUY", outcome="Yes", price=0.30,
                    ts=1700000000),
        MarketTrade(address="0xB", side="SELL", outcome="Yes", price=0.99,
                    ts=1700000500),
    ]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/polymarket/test_market_trades.py -v`
Expected: FAIL with `ImportError: cannot import name 'MarketTrade'`.

- [ ] **Step 3: Add to `src/pmct/polymarket/data_api.py`**

Add the dataclass near `Trade`:
```python
@dataclass(frozen=True)
class MarketTrade:
    address: str
    side: str        # BUY|SELL
    outcome: str     # outcome name
    price: float
    ts: int          # unix seconds
```

Add this method inside `DataAPI`:
```python
    async def market_trades(
        self, condition_id: str, *, limit: int = 500, offset: int = 0
    ) -> list["MarketTrade"]:
        resp = await self._client.get(
            f"{self._base}/trades",
            params={"market": condition_id, "limit": limit, "offset": offset},
        )
        resp.raise_for_status()
        return [
            MarketTrade(
                address=r["proxyWallet"], side=r["side"], outcome=r["outcome"],
                price=float(r["price"]), ts=int(r["timestamp"]),
            )
            for r in resp.json()
        ]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/Scripts/python -m pytest tests/polymarket/test_market_trades.py -v`
Expected: 1 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/polymarket/data_api.py tests/polymarket/test_market_trades.py
git commit -m "feat: DataAPI.market_trades (per-market trade history)"
```

---

### Task 4: `score_consistency` (pure)

**Files:**
- Create: `src/pmct/winners.py`
- Test: `tests/test_winners_score.py`

> The heart of the method. Input: correct-calls `(address, market_id,
> resolution_ts, entry_price)`. Split markets at `split_ts` into train (resolved
> before) / holdout (after). Gate: train activity, holdout activity (inactive is
> separate from wrong), holdout edge. **Rank survivors by FULL-window pooled edge
> score**, not train — the split proves durability, ranking uses all evidence.

- [ ] **Step 1: Write the failing test**

`tests/test_winners_score.py`:
```python
from pmct.winners import Candidate, score_consistency


def _call(addr, mkt, ts, price):
    return (addr, mkt, ts, price)


def test_score_ranks_by_full_window_not_train():
    # T_split = 2026-06; before = train, after = holdout
    calls = [
        # 0xSTEADY: 2 train + 2 holdout, moderate edge -> high pooled
        _call("0xSTEADY", "m1", "2026-01", 0.5), _call("0xSTEADY", "m2", "2026-02", 0.5),
        _call("0xSTEADY", "m3", "2026-08", 0.5), _call("0xSTEADY", "m4", "2026-09", 0.5),
        # 0xTRAINHERO: huge train edge, barely-passing holdout -> ranks BELOW steady
        _call("0xTRAINHERO", "m5", "2026-01", 0.1), _call("0xTRAINHERO", "m6", "2026-02", 0.1),
        _call("0xTRAINHERO", "m7", "2026-08", 0.9),
    ]
    ranked, inactive = score_consistency(
        calls, split_ts="2026-06", min_train_markets=1,
        min_holdout_markets=1, min_holdout=0.0)
    # both pass the gate; steady's FULL-window edge (4*0.5=2.0) > trainhero (0.9*2+0.1=1.9)
    assert [c.address for c in ranked] == ["0xSTEADY", "0xTRAINHERO"]
    assert inactive == 0


def test_inactive_in_holdout_is_separate_from_wrong():
    calls = [
        _call("0xINACTIVE", "m1", "2026-01", 0.5),   # train only, no holdout calls
        _call("0xACTIVE", "m2", "2026-01", 0.5), _call("0xACTIVE", "m3", "2026-08", 0.5),
    ]
    ranked, inactive = score_consistency(
        calls, split_ts="2026-06", min_train_markets=1,
        min_holdout_markets=1, min_holdout=0.0)
    assert [c.address for c in ranked] == ["0xACTIVE"]   # inactive excluded
    assert inactive == 1                                  # but counted as inactive


def test_one_market_lucky_caller_rejected():
    calls = [_call("0xLUCKY", "m1", "2026-01", 0.5)]   # 1 train, 0 holdout
    ranked, inactive = score_consistency(
        calls, split_ts="2026-06", min_train_markets=2,
        min_holdout_markets=1, min_holdout=0.0)
    assert ranked == [] and inactive == 0   # fails train_markets gate, not inactive
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_winners_score.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.winners'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/winners.py`:
```python
from dataclasses import dataclass


@dataclass
class Candidate:
    address: str
    correct_markets: int   # full-window distinct correct markets
    edge_score: float      # full-window edge-weighted score
    holdout_score: float


def score_consistency(
    calls: list[tuple], split_ts: str, *, min_train_markets: int,
    min_holdout_markets: int, min_holdout: float,
) -> tuple[list["Candidate"], int]:
    """calls: (address, market_id, resolution_ts, entry_price). resolution_ts and
    split_ts are ISO strings compared lexically (sortable). Returns
    (survivors ranked by full-window edge desc, inactive_count)."""
    # per account: distinct markets per period with best (lowest) entry price
    acc: dict[str, dict] = {}
    for address, market_id, ts, price in calls:
        a = acc.setdefault(address, {"train": {}, "holdout": {}})
        period = "train" if ts < split_ts else "holdout"
        prev = a[period].get(market_id)
        if prev is None or price < prev:
            a[period][market_id] = price

    def edge(markets: dict) -> float:
        return sum(1.0 - p for p in markets.values())

    survivors, inactive = [], 0
    for address, a in acc.items():
        if len(a["train"]) < min_train_markets:
            continue
        if len(a["holdout"]) < min_holdout_markets:
            inactive += 1            # active in train, silent in holdout — not "wrong"
            continue
        if edge(a["holdout"]) < min_holdout:
            continue                 # active in holdout but edge didn't persist
        full = {**a["train"], **a["holdout"]}
        survivors.append(Candidate(
            address=address, correct_markets=len(full), edge_score=edge(full),
            holdout_score=edge(a["holdout"]),
        ))
    survivors.sort(key=lambda c: c.edge_score, reverse=True)
    return survivors, inactive
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/Scripts/python -m pytest tests/test_winners_score.py -v`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/winners.py tests/test_winners_score.py
git commit -m "feat: winners score_consistency (edge-weighted, full-window rank, OOS gate)"
```

---

### Task 5: `resolved_markets` + `winning_buyers` + `discover_winners`

**Files:**
- Modify: `src/pmct/winners.py`
- Test: `tests/test_winners.py`

> `resolved_markets` filters the volume-ordered resolved list to allowed categories
> (CLOB tags) within the scan window, capped at `top_n`. `winning_buyers` pages a
> market's `/trades` (deep offset reaches early entries), keeping pre-resolution
> winning buys with best entry price. `discover_winners` ties them to
> `score_consistency`, persists `winner_stats`, and returns ranked addresses.

- [ ] **Step 1: Write the failing test**

`tests/test_winners.py`:
```python
from pmct.polymarket.gamma_api import ResolvedMarket
from pmct.polymarket.data_api import MarketTrade
from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.winners import resolved_markets, winning_buyers, discover_winners


class FakeGamma:
    async def list_resolved(self, *, limit=100, offset=0):
        return [
            ResolvedMarket("mPolWin", "Yes", 9000.0, "2026-08-01T00:00:00Z"),
            ResolvedMarket("mSport", "Yes", 8000.0, "2026-08-01T00:00:00Z"),
            ResolvedMarket("mPolOld", "Yes", 7000.0, "2026-02-01T00:00:00Z"),
        ] if offset == 0 else []


class FakeClob:
    async def tags(self, condition_id):
        return {"mPolWin": ["Politics"], "mSport": ["Sports"],
                "mPolOld": ["Economy"]}.get(condition_id, [])


class FakeData:
    # market -> list of MarketTrade
    def __init__(self):
        self._by = {
            "mPolWin": [MarketTrade("0xW", "BUY", "Yes", 0.3, 1),    # pre-res winning buy
                        MarketTrade("0xW", "SELL", "Yes", 0.9, 5),
                        MarketTrade("0xLate", "BUY", "Yes", 0.99, 9999999999)],  # post-res
            "mPolOld": [MarketTrade("0xW", "BUY", "Yes", 0.4, 1)],
        }

    async def market_trades(self, condition_id, *, limit=500, offset=0):
        return self._by.get(condition_id, []) if offset == 0 else []


async def test_resolved_markets_filters_category_and_window():
    # window excludes mPolOld (Feb, before cutoff); mSport dropped (not allowed)
    out = await resolved_markets(
        FakeGamma(), FakeClob(), categories=frozenset({"politics", "economy"}),
        cutoff_ts="2026-06-01T00:00:00Z", top_n=10, scan_pages=1)
    assert out == [("mPolWin", "Yes", "2026-08-01T00:00:00Z")]


async def test_winning_buyers_keeps_preresolution_winning_buys():
    res = await winning_buyers(
        FakeData(), "mPolWin", "Yes", resolution_ts=1000, max_pages=1, page_size=500)
    # 0xW BUY Yes @0.3 ts=1 (<1000) kept; SELL excluded; 0xLate post-res excluded
    assert res == {"0xW": 0.3}


async def test_discover_winners_end_to_end(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    # Give 0xW a winning call in two markets straddling the split so it validates.
    class TwoMktData(FakeData):
        def __init__(self):
            super().__init__()
            self._by["mPolWin"] = [MarketTrade("0xW", "BUY", "Yes", 0.3, 10)]  # train
            self._by["mPolOld"] = [MarketTrade("0xW", "BUY", "Yes", 0.4, 10)]  # holdout

    class WindowGamma:
        async def list_resolved(self, *, limit=100, offset=0):
            return [ResolvedMarket("mPolWin", "Yes", 9000.0, "2026-03-01T00:00:00Z"),
                    ResolvedMarket("mPolOld", "Yes", 7000.0, "2026-09-01T00:00:00Z")] if offset == 0 else []

    async with connect(db_path) as db:
        ranked = await discover_winners(
            WindowGamma(), FakeClob(), TwoMktData(), db,
            categories=frozenset({"politics", "economy"}),
            cutoff_ts="2026-01-01T00:00:00Z", split_ts="2026-06-01T00:00:00Z",
            top_n=10, scan_pages=1, max_pages=1, top_k=10,
            min_train_markets=1, min_holdout_markets=1, min_holdout=0.0,
            now="2026-10-01T00:00:00Z")
        await db.commit()
        stats = await repo.winner_stats(db)
        acct_src = await db.execute_fetchall(
            "SELECT source FROM accounts WHERE address='0xW'")
    assert ranked == ["0xW"]
    assert stats["0xW"]["correct_markets"] == 2
    assert acct_src == [("winner",)]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_winners.py -v`
Expected: FAIL with `ImportError: cannot import name 'resolved_markets'`.

- [ ] **Step 3: Append to `src/pmct/winners.py`**

```python
import aiosqlite

from pmct.category import keep_market
from pmct.store import repo


async def resolved_markets(
    gamma_api, clob_api, *, categories: frozenset, cutoff_ts: str, top_n: int,
    scan_pages: int = 1, page_size: int = 100,
) -> list[tuple]:
    """Volume-ordered resolved markets in allowed categories, resolved on/after
    cutoff_ts, capped at top_n. Returns (market_id, winning_outcome, resolution_ts)."""
    out = []
    for page in range(scan_pages):
        markets = await gamma_api.list_resolved(limit=page_size, offset=page * page_size)
        if not markets:
            break
        for m in markets:
            if m.winning_outcome is None or not m.resolution_time:
                continue
            if m.resolution_time < cutoff_ts:
                continue
            try:
                tags = await clob_api.tags(m.market_id)
            except Exception:
                continue
            if categories and not keep_market(tags, categories, frozenset()):
                continue
            out.append((m.market_id, m.winning_outcome, m.resolution_time))
            if len(out) >= top_n:
                return out
    return out


async def winning_buyers(
    data_api, condition_id: str, winning_outcome: str, resolution_ts: int, *,
    max_pages: int, page_size: int = 500,
) -> dict:
    """Accounts that BOUGHT the winning outcome before resolution, with best
    (lowest) entry price. Deep offset paging reaches earlier (higher-edge) buys."""
    best: dict[str, float] = {}
    for page in range(max_pages):
        try:
            trades = await data_api.market_trades(
                condition_id, limit=page_size, offset=page * page_size)
        except Exception:
            break
        if not trades:
            break
        for t in trades:
            if (t.side == "BUY" and t.outcome == winning_outcome
                    and t.ts < resolution_ts):
                if t.address not in best or t.price < best[t.address]:
                    best[t.address] = t.price
        if len(trades) < page_size:
            break
    return best


def _epoch(iso_ts: str) -> int:
    from datetime import datetime, timezone
    dt = datetime.fromisoformat((iso_ts or "").replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


async def discover_winners(
    gamma_api, clob_api, data_api, db: aiosqlite.Connection, *, categories,
    cutoff_ts: str, split_ts: str, top_n: int, scan_pages: int, max_pages: int,
    top_k: int, min_train_markets: int, min_holdout_markets: int,
    min_holdout: float, now: str,
) -> list[str]:
    markets = await resolved_markets(
        gamma_api, clob_api, categories=categories, cutoff_ts=cutoff_ts,
        top_n=top_n, scan_pages=scan_pages)
    calls = []
    for market_id, winner, res_ts in markets:
        buyers = await winning_buyers(
            data_api, market_id, winner, _epoch(res_ts), max_pages=max_pages)
        for address, price in buyers.items():
            calls.append((address, market_id, res_ts, price))

    ranked, _inactive = score_consistency(
        calls, split_ts=split_ts, min_train_markets=min_train_markets,
        min_holdout_markets=min_holdout_markets, min_holdout=min_holdout)
    ranked = ranked[:top_k]
    for c in ranked:
        await repo.upsert_account(db, c.address, "winner", now)
        await repo.upsert_winner_stats(
            db, c.address, correct_markets=c.correct_markets,
            edge_score=c.edge_score, holdout_score=c.holdout_score, updated_at=now)
    return [c.address for c in ranked]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/Scripts/python -m pytest tests/test_winners.py -v`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/winners.py tests/test_winners.py
git commit -m "feat: winners discovery (resolved markets -> pre-res winning buyers -> validated candidates)"
```

---

### Task 6: Config + `refresh_tracked` integration

**Files:**
- Modify: `src/pmct/config.py`
- Modify: `src/pmct/refresh.py`
- Test: `tests/test_refresh_winners.py`

> Winners become the primary source; `replace_tracked` is set directly from the
> validated, ranked candidates (no `cashPnl` scorer on this path). `/trades`
> seeding stays as a config-gated fallback when winners returns nothing.

- [ ] **Step 1: Add settings to `src/pmct/config.py`**

After the screener-thresholds block, add:
```python
    # --- winners discovery (primary candidate source) ---
    winner_top_n: int = 80               # resolved markets to scan
    winner_scan_pages: int = 3           # pages of the resolved-markets list
    winner_max_pages: int = 8            # /trades pages per market (deep = earlier buys)
    winner_top_k: int = 50               # tracked candidates kept
    winner_scan_window_days: int = 365   # how far back to scan (durability)
    winner_split_days: int = 120         # train/holdout boundary = now - this
    winner_min_train_markets: int = 3    # min correct calls in train to qualify
    winner_min_holdout_markets: int = 1  # min holdout activity (else 'inactive')
    winner_min_holdout: float = 0.0      # min holdout edge to pass
    discovery_trades_fallback: bool = True  # fall back to /trades if winners empty
```

- [ ] **Step 2: Write the failing test**

`tests/test_refresh_winners.py`:
```python
from datetime import datetime, timezone

from pmct.polymarket.gamma_api import ResolvedMarket
from pmct.polymarket.data_api import MarketTrade
from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.refresh import refresh_tracked


class Settings:
    # winners knobs (window/ split computed by refresh from now)
    winner_top_n = 10; winner_scan_pages = 1; winner_max_pages = 1; winner_top_k = 10
    winner_scan_window_days = 365; winner_split_days = 120
    winner_min_train_markets = 1; winner_min_holdout_markets = 1; winner_min_holdout = 0.0
    include_categories_set = frozenset({"politics"})
    discovery_trades_fallback = False
    # /trades fallback knobs (unused here)
    large_trade_min_usdc = 1000.0; large_trade_pages = 1
    scorer_min_resolved = 5; scorer_min_roi = 0.0; scorer_window_days = 90


class WinGamma:
    async def list_resolved(self, *, limit=100, offset=0):
        # two politics markets straddling the split (~120d before now)
        return [ResolvedMarket("mA", "Yes", 9000.0, "2026-01-01T00:00:00Z"),
                ResolvedMarket("mB", "Yes", 8000.0, "2026-06-15T00:00:00Z")] if offset == 0 else []


class WinClob:
    async def tags(self, condition_id):
        return ["Politics"]


class WinData:
    async def market_trades(self, condition_id, *, limit=500, offset=0):
        if offset:
            return []
        return [MarketTrade("0xW", "BUY", "Yes", 0.3, 10)]


async def test_refresh_uses_winners_as_primary(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    now = datetime(2026, 7, 1, tzinfo=timezone.utc)
    async with connect(db_path) as db:
        tracked = await refresh_tracked(
            None, db, settings=Settings(), now=now, now_iso=now.isoformat(),
            gamma_api=WinGamma(), clob_api=WinClob(), winner_data_api=WinData(),
            include_categories=frozenset({"politics"}))
        await db.commit()
        active = await repo.get_tracked(db)
    assert tracked == ["0xW"]
    assert active == ["0xW"]
```

- [ ] **Step 3: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_refresh_winners.py -v`
Expected: FAIL (`refresh_tracked` doesn't accept `gamma_api`/winners args yet).

- [ ] **Step 4: Rewrite `refresh_tracked` in `src/pmct/refresh.py`**

```python
from datetime import datetime, timedelta

import aiosqlite

from pmct.discovery import discover_candidates
from pmct.scorer import run_scorer
from pmct.winners import discover_winners
from pmct.store import repo


async def refresh_tracked(
    data_api, db: aiosqlite.Connection, *, settings, now: datetime, now_iso: str,
    gamma_api=None, clob_api=None, winner_data_api=None,
    include_categories=frozenset(),
) -> list[str]:
    """Primary: winners-from-resolved-markets (validated, ranked) -> tracked.
    Fallback (config-gated): /trades seeding + cashPnl scorer."""
    if gamma_api is not None and clob_api is not None and winner_data_api is not None:
        cutoff = (now - timedelta(days=settings.winner_scan_window_days)).isoformat()
        split = (now - timedelta(days=settings.winner_split_days)).isoformat()
        winners = await discover_winners(
            gamma_api, clob_api, winner_data_api, db,
            categories=include_categories, cutoff_ts=cutoff, split_ts=split,
            top_n=settings.winner_top_n, scan_pages=settings.winner_scan_pages,
            max_pages=settings.winner_max_pages, top_k=settings.winner_top_k,
            min_train_markets=settings.winner_min_train_markets,
            min_holdout_markets=settings.winner_min_holdout_markets,
            min_holdout=settings.winner_min_holdout, now=now_iso)
        if winners:
            await repo.replace_tracked(db, winners, now_iso)
            return winners

    if not getattr(settings, "discovery_trades_fallback", True):
        await repo.replace_tracked(db, [], now_iso)
        return []

    candidates = await discover_candidates(
        data_api, db,
        large_trade_min_usdc=getattr(settings, "large_trade_min_usdc", 1000.0),
        pages=getattr(settings, "large_trade_pages", 1), now=now_iso)
    return await run_scorer(
        data_api, db, candidates=candidates,
        min_resolved=settings.scorer_min_resolved, min_roi=settings.scorer_min_roi,
        window_days=settings.scorer_window_days, now=now, scored_at=now_iso)
```

- [ ] **Step 5: Run test to verify it passes**

Run: `.venv/Scripts/python -m pytest tests/test_refresh_winners.py -v`
Expected: 1 passed.

- [ ] **Step 6: Wire the entrypoint** — in `src/pmct/__main__.py`, update the
`refresh_tracked(...)` call inside `_scheduler` to pass the winners clients:
```python
                await refresh_tracked(
                    data, db, settings=settings,
                    now=datetime.now(timezone.utc), now_iso=now,
                    gamma_api=gamma, clob_api=clob, winner_data_api=data,
                    include_categories=parse_categories(settings.include_categories),
                )
```

- [ ] **Step 7: Run the full suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all tests pass.

- [ ] **Step 8: Commit**

```bash
git add src/pmct/config.py src/pmct/refresh.py src/pmct/__main__.py tests/test_refresh_winners.py
git commit -m "feat: winners discovery as primary tracked source (cashPnl/trades as fallback)"
```

---

## Self-Review

**Spec coverage:**
- Trades-feed pre-resolution winning-buy measurement → Task 3 (`market_trades`) + Task 5 (`winning_buyers`, `ts < resolution`). ✓
- Edge weighting `(1 − entry_price)` → Task 4 (`edge`). ✓
- Out-of-sample split + **full-window ranking** (not train) → Task 4. ✓
- Holdout-activity gate distinct from "wrong" (`inactive` counted) → Task 4. ✓
- Resolution time = `umaEndDate` → Task 2. ✓
- Category allow-list via CLOB tags → Task 5 (`resolved_markets` + `keep_market`). ✓
- Decoupled scan window vs split → Task 6 (`winner_scan_window_days` vs `winner_split_days`). ✓
- Primary source + `/trades`/`cashPnl` fallback (config-gated) → Task 6. ✓
- `winner_stats` for dashboard → Task 1, persisted in Task 5. ✓
- No `/holders`, no `cashPnl` gate on this path → confirmed (neither referenced in Tasks 4–6). ✓
- Skip-and-continue on lookup failure → Task 5 (`try/except` in `resolved_markets`/`winning_buyers`). ✓
- **Deferred (documented in spec):** deep-market under-sampling beyond `max_pages` (mitigated by deep offset + many markets); `/trades` oldest-first not available (probed) so `max_pages` is raised instead; dashboard rendering of `winner_stats` is a thin follow-up (data is persisted now).

**Placeholder scan:** No TBD/TODO; every code step complete. The `winner_stats` dashboard surface is data-only here (rendering deferred), explicitly noted, not vague.

**Type consistency:** `ResolvedMarket(market_id, winning_outcome, volume, resolution_time)` (Task 2) consumed by `resolved_markets` (Task 5). `MarketTrade(address, side, outcome, price, ts)` (Task 3) consumed by `winning_buyers` (Task 5). `Candidate(address, correct_markets, edge_score, holdout_score)` (Task 4) consumed by `discover_winners` + `upsert_winner_stats` (Tasks 5,1). `score_consistency(calls, split_ts, *, min_train_markets, min_holdout_markets, min_holdout) -> (list, int)` identical across Tasks 4,5. `refresh_tracked` winners-args match the entrypoint call (Task 6).
