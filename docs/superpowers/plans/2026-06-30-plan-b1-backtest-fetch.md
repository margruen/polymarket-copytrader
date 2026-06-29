# Plan B1: Backtest Fetch & Cache Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the offline cache (`backtest.db`) and the resumable fetchers that populate it: each candidate's `/activity` history, per-market resolution outcome + volume, and per-token price series — the inputs the replay engine (Plan B2) runs over.

**Architecture:** A standalone `pmct.backtest` package with its own SQLite cache, separate from the live `pmct.db`. Fetchers reuse the live read clients (`DataAPI`, `GammaAPI`, `ClobAPI`), extended with two new read methods (`GammaAPI.resolution`, `ClobAPI.prices_history`). Fetch is resumable via a per-account cursor.

**Tech Stack:** Python 3.11+, `httpx`, `respx`, `aiosqlite`, `pytest`. Reuses Plan-1..6 clients.

---

## File Structure (this plan)

```
src/pmct/
  polymarket/gamma_api.py     # MODIFY: add resolution(condition_id)
  polymarket/clob.py          # MODIFY: add prices_history(token_id, start, end, fidelity)
  backtest/__init__.py        # CREATE
  backtest/store.py           # CREATE: cache schema + init_cache + connect + repo
  backtest/fetch.py           # CREATE: fetchers + fetch_all + CLI
tests/
  polymarket/test_resolution.py
  polymarket/test_prices_history.py
  backtest/__init__.py
  backtest/test_store.py
  backtest/test_fetch.py
```

> **Branch:** `git checkout -b build/backtest-fetch` before Task 1.

---

### Task 1: Cache store (schema + init + connect)

**Files:**
- Create: `src/pmct/backtest/__init__.py`
- Create: `src/pmct/backtest/store.py`
- Test: `tests/backtest/__init__.py`, `tests/backtest/test_store.py`

- [ ] **Step 1: Write the failing test**

`tests/backtest/__init__.py`:
```python
```

`tests/backtest/test_store.py`:
```python
from pmct.backtest.store import init_cache, connect

EXPECTED = {"bt_trades", "bt_resolutions", "bt_price_series",
            "bt_fetch_cursor", "bt_meta"}


async def test_init_cache_creates_tables(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    async with connect(db) as c:
        rows = await c.execute_fetchall(
            "SELECT name FROM sqlite_master WHERE type='table'")
    assert EXPECTED <= {r[0] for r in rows}


async def test_init_cache_idempotent(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    await init_cache(db)  # must not raise
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_store.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.backtest.store'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/backtest/__init__.py`:
```python
"""Offline copy-trade backtester (cache + replay)."""
```

`src/pmct/backtest/store.py`:
```python
from contextlib import asynccontextmanager

import aiosqlite

CACHE_SCHEMA = """
CREATE TABLE IF NOT EXISTS bt_trades (
    address    TEXT NOT NULL,
    trade_id   TEXT PRIMARY KEY,
    market_id  TEXT NOT NULL,
    side       TEXT NOT NULL,
    action     TEXT NOT NULL,
    size       REAL NOT NULL,
    price      REAL,
    ts         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bt_resolutions (
    market_id       TEXT PRIMARY KEY,
    resolved        INTEGER NOT NULL,
    winning_outcome TEXT,
    volume          REAL,
    end_date        TEXT
);
CREATE TABLE IF NOT EXISTS bt_price_series (
    token_id TEXT NOT NULL,
    t        INTEGER NOT NULL,
    p        REAL NOT NULL,
    PRIMARY KEY (token_id, t)
);
CREATE TABLE IF NOT EXISTS bt_fetch_cursor (
    address TEXT PRIMARY KEY,
    last_ts TEXT
);
CREATE TABLE IF NOT EXISTS bt_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


async def init_cache(db_path: str) -> None:
    """Create all cache tables if absent. Idempotent."""
    async with aiosqlite.connect(db_path) as db:
        await db.executescript(CACHE_SCHEMA)
        await db.commit()


@asynccontextmanager
async def connect(db_path: str):
    db = await aiosqlite.connect(db_path)
    try:
        yield db
    finally:
        await db.close()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_store.py -v`
Expected: 2 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/backtest/__init__.py src/pmct/backtest/store.py tests/backtest/__init__.py tests/backtest/test_store.py
git commit -m "feat: backtest cache store (schema + init)"
```

---

### Task 2: Cache repo functions

**Files:**
- Modify: `src/pmct/backtest/store.py`
- Test: `tests/backtest/test_store_repo.py`

- [ ] **Step 1: Write the failing test**

`tests/backtest/test_store_repo.py`:
```python
from pmct.backtest.store import (
    init_cache, connect, upsert_trade, get_cursor, set_cursor,
    upsert_resolution, insert_price_points, count_trades,
)


async def test_upsert_trade_dedups(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    async with connect(db) as c:
        await upsert_trade(c, address="0xA", trade_id="t1", market_id="m1",
                           side="Yes", action="BUY", size=10, price=0.5,
                           ts="2026-06-30T00:00:00+00:00")
        await upsert_trade(c, address="0xA", trade_id="t1", market_id="m1",
                           side="Yes", action="BUY", size=10, price=0.5,
                           ts="2026-06-30T00:00:00+00:00")  # dup
        await c.commit()
        assert await count_trades(c) == 1


async def test_cursor_round_trip(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    async with connect(db) as c:
        assert await get_cursor(c, "0xA") is None
        await set_cursor(c, "0xA", "2026-06-30T00:00:05+00:00")
        await c.commit()
        assert await get_cursor(c, "0xA") == "2026-06-30T00:00:05+00:00"


async def test_resolution_and_price_points(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    async with connect(db) as c:
        await upsert_resolution(c, market_id="m1", resolved=True,
                                winning_outcome="Yes", volume=12345.0,
                                end_date="2026-06-20T00:00:00Z")
        await insert_price_points(c, "tok1", [(100, 0.5), (160, 0.55)])
        await c.commit()
        res = await c.execute_fetchall(
            "SELECT resolved, winning_outcome FROM bt_resolutions WHERE market_id='m1'")
        pts = await c.execute_fetchall(
            "SELECT t, p FROM bt_price_series WHERE token_id='tok1' ORDER BY t")
    assert res == [(1, "Yes")]
    assert pts == [(100, 0.5), (160, 0.55)]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_store_repo.py -v`
Expected: FAIL with `ImportError: cannot import name 'upsert_trade'`.

- [ ] **Step 3: Append to `src/pmct/backtest/store.py`**

```python
async def upsert_trade(
    db: aiosqlite.Connection, *, address: str, trade_id: str, market_id: str,
    side: str, action: str, size: float, price: float | None, ts: str,
) -> None:
    await db.execute(
        "INSERT INTO bt_trades (address, trade_id, market_id, side, action, "
        "size, price, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(trade_id) DO NOTHING",
        (address, trade_id, market_id, side, action, size, price, ts),
    )


async def count_trades(db: aiosqlite.Connection) -> int:
    rows = await db.execute_fetchall("SELECT COUNT(*) FROM bt_trades")
    return rows[0][0]


async def get_cursor(db: aiosqlite.Connection, address: str) -> str | None:
    rows = await db.execute_fetchall(
        "SELECT last_ts FROM bt_fetch_cursor WHERE address = ?", (address,))
    return rows[0][0] if rows else None


async def set_cursor(db: aiosqlite.Connection, address: str, last_ts: str) -> None:
    await db.execute(
        "INSERT INTO bt_fetch_cursor (address, last_ts) VALUES (?, ?) "
        "ON CONFLICT(address) DO UPDATE SET last_ts = excluded.last_ts",
        (address, last_ts),
    )


async def upsert_resolution(
    db: aiosqlite.Connection, *, market_id: str, resolved: bool,
    winning_outcome: str | None, volume: float | None, end_date: str | None,
) -> None:
    await db.execute(
        "INSERT INTO bt_resolutions (market_id, resolved, winning_outcome, "
        "volume, end_date) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(market_id) DO UPDATE SET resolved=excluded.resolved, "
        "winning_outcome=excluded.winning_outcome, volume=excluded.volume, "
        "end_date=excluded.end_date",
        (market_id, 1 if resolved else 0, winning_outcome, volume, end_date),
    )


async def insert_price_points(
    db: aiosqlite.Connection, token_id: str, points: list[tuple[int, float]]
) -> None:
    await db.executemany(
        "INSERT INTO bt_price_series (token_id, t, p) VALUES (?, ?, ?) "
        "ON CONFLICT(token_id, t) DO NOTHING",
        [(token_id, t, p) for t, p in points],
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_store_repo.py -v`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/backtest/store.py tests/backtest/test_store_repo.py
git commit -m "feat: backtest cache repo (trades, cursor, resolutions, price series)"
```

---

### Task 3: New read methods — resolution + prices_history

**Files:**
- Modify: `src/pmct/polymarket/gamma_api.py`
- Modify: `src/pmct/polymarket/clob.py`
- Test: `tests/polymarket/test_resolution.py`, `tests/polymarket/test_prices_history.py`

> Gamma returns `outcomes` and `outcomePrices` as **JSON-encoded strings** (verified live).
> After resolution the winning outcome's price is `"1"`. CLOB `/prices-history` returns
> `{"history": [{"t", "p"}]}` and accepts `startTs`/`endTs`/`fidelity` (verified live).

- [ ] **Step 1: Write the failing tests**

`tests/polymarket/test_resolution.py`:
```python
import httpx
import respx

from pmct.polymarket.gamma_api import GammaAPI, Resolution


@respx.mock
async def test_resolution_picks_winning_outcome():
    respx.get("https://gamma-api.polymarket.com/markets").mock(
        return_value=httpx.Response(200, json=[{
            "conditionId": "0xc1", "closed": True,
            "outcomes": "[\"Yes\", \"No\"]",
            "outcomePrices": "[\"1\", \"0\"]",
            "volumeNum": 12345.0, "endDate": "2026-06-20T00:00:00Z",
        }])
    )
    api = GammaAPI(base="https://gamma-api.polymarket.com")
    r = await api.resolution("0xc1")
    await api.aclose()
    assert r == Resolution(market_id="0xc1", resolved=True,
                           winning_outcome="Yes", volume=12345.0,
                           end_date="2026-06-20T00:00:00Z")


@respx.mock
async def test_resolution_open_market_has_no_winner():
    respx.get("https://gamma-api.polymarket.com/markets").mock(
        return_value=httpx.Response(200, json=[{
            "conditionId": "0xc2", "closed": False,
            "outcomes": "[\"Yes\", \"No\"]",
            "outcomePrices": "[\"0.6\", \"0.4\"]",
            "volumeNum": 50.0, "endDate": "2026-12-31T00:00:00Z",
        }])
    )
    api = GammaAPI(base="https://gamma-api.polymarket.com")
    r = await api.resolution("0xc2")
    await api.aclose()
    assert r.resolved is False and r.winning_outcome is None


@respx.mock
async def test_resolution_missing_market_returns_unresolved():
    respx.get("https://gamma-api.polymarket.com/markets").mock(
        return_value=httpx.Response(200, json=[])
    )
    api = GammaAPI(base="https://gamma-api.polymarket.com")
    r = await api.resolution("0xmissing")
    await api.aclose()
    assert r == Resolution(market_id="0xmissing", resolved=False,
                           winning_outcome=None, volume=None, end_date=None)
```

`tests/polymarket/test_prices_history.py`:
```python
import httpx
import respx

from pmct.polymarket.clob import ClobAPI


@respx.mock
async def test_prices_history_parses_series():
    respx.get("https://clob.polymarket.com/prices-history").mock(
        return_value=httpx.Response(200, json={"history": [
            {"t": 100, "p": 0.50}, {"t": 160, "p": 0.55}]})
    )
    api = ClobAPI(base="https://clob.polymarket.com")
    series = await api.prices_history("tok1", start_ts=0, end_ts=200, fidelity=1)
    await api.aclose()
    assert series == [(100, 0.50), (160, 0.55)]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/Scripts/python -m pytest tests/polymarket/test_resolution.py tests/polymarket/test_prices_history.py -v`
Expected: FAIL (`ImportError: cannot import name 'Resolution'`; `AttributeError ... prices_history`).

- [ ] **Step 3: Add `Resolution` + `resolution()` to `src/pmct/polymarket/gamma_api.py`**

Add the dataclass after the existing `Market` dataclass:
```python
@dataclass(frozen=True)
class Resolution:
    market_id: str
    resolved: bool
    winning_outcome: str | None
    volume: float | None
    end_date: str | None
```

Add this import at the top of the file (with the existing imports):
```python
import json
```

Add this method inside the `GammaAPI` class:
```python
    async def resolution(self, condition_id: str) -> "Resolution":
        resp = await self._client.get(
            f"{self._base}/markets", params={"condition_ids": condition_id}
        )
        resp.raise_for_status()
        rows = resp.json()
        if not rows:
            return Resolution(condition_id, False, None, None, None)
        row = rows[0]
        closed = bool(row.get("closed"))
        winner = None
        if closed:
            outcomes = json.loads(row.get("outcomes", "[]"))
            prices = json.loads(row.get("outcomePrices", "[]"))
            for name, price in zip(outcomes, prices):
                if float(price) >= 0.5:   # resolved markets settle to 1/0
                    winner = name
                    break
        vol = row.get("volumeNum")
        return Resolution(
            market_id=condition_id, resolved=closed, winning_outcome=winner,
            volume=float(vol) if vol is not None else None,
            end_date=row.get("endDate"),
        )
```

- [ ] **Step 4: Add `prices_history()` to `src/pmct/polymarket/clob.py`**

Add this method inside the `ClobAPI` class:
```python
    async def prices_history(
        self, token_id: str, *, start_ts: int, end_ts: int, fidelity: int = 1
    ) -> list[tuple[int, float]]:
        resp = await self._client.get(
            f"{self._base}/prices-history",
            params={"market": token_id, "startTs": start_ts,
                    "endTs": end_ts, "fidelity": fidelity},
        )
        resp.raise_for_status()
        return [(int(pt["t"]), float(pt["p"]))
                for pt in resp.json().get("history", [])]
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/polymarket/test_resolution.py tests/polymarket/test_prices_history.py -v`
Expected: 4 passed.

- [ ] **Step 6: Commit**

```bash
git add src/pmct/polymarket/gamma_api.py src/pmct/polymarket/clob.py tests/polymarket/test_resolution.py tests/polymarket/test_prices_history.py
git commit -m "feat: GammaAPI.resolution + ClobAPI.prices_history (backtest inputs)"
```

---

### Task 4: Fetchers + orchestrator

**Files:**
- Create: `src/pmct/backtest/fetch.py`
- Test: `tests/backtest/test_fetch.py`

> `fetch_account` is resumable: it reads the account's cursor, asks `DataAPI.activity`
> for trades since the cursor, upserts them, and advances the cursor to the newest ts.
> `fetch_all` then resolves every distinct market and fetches a price series per touched
> token over the span of that token's trades.

- [ ] **Step 1: Write the failing test**

`tests/backtest/test_fetch.py`:
```python
from datetime import datetime, timezone

from pmct.polymarket.data_api import Trade
from pmct.polymarket.gamma_api import Resolution
from pmct.backtest.store import init_cache, connect
from pmct.backtest import fetch as bt_fetch


class FakeData:
    def __init__(self):
        self.calls = []

    async def activity(self, address, since=None, limit=500):
        self.calls.append((address, since))
        return [
            Trade(trade_id="t1", address=address, market_id="m1", side="Yes",
                  action="BUY", size=10, price=0.5,
                  ts="2026-06-30T00:00:01+00:00"),
            Trade(trade_id="t2", address=address, market_id="m1", side="Yes",
                  action="SELL", size=10, price=0.6,
                  ts="2026-06-30T00:00:02+00:00"),
        ]


class FakeGamma:
    async def resolution(self, condition_id):
        return Resolution(condition_id, True, "Yes", 999.0, "2026-06-29T00:00:00Z")


class FakeClob:
    async def token_id(self, condition_id, side):
        return f"tok-{condition_id}-{side}"

    async def prices_history(self, token_id, *, start_ts, end_ts, fidelity=1):
        return [(start_ts, 0.5), (end_ts, 0.6)]


async def test_fetch_account_records_trades_and_advances_cursor(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    data = FakeData()
    async with connect(db) as c:
        n = await bt_fetch.fetch_account(data, c, "0xA")
        await c.commit()
        from pmct.backtest.store import get_cursor, count_trades
        assert n == 2
        assert await count_trades(c) == 2
        assert await get_cursor(c, "0xA") == "2026-06-30T00:00:02+00:00"


async def test_fetch_all_populates_resolutions_and_series(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    async with connect(db) as c:
        await bt_fetch.fetch_all(FakeData(), FakeGamma(), FakeClob(), c,
                                 candidates=["0xA"])
        await c.commit()
        res = await c.execute_fetchall(
            "SELECT market_id, winning_outcome FROM bt_resolutions")
        series = await c.execute_fetchall(
            "SELECT DISTINCT token_id FROM bt_price_series")
    assert res == [("m1", "Yes")]
    assert series == [("tok-m1-Yes",)]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_fetch.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.backtest.fetch'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/backtest/fetch.py`:
```python
from datetime import datetime

import aiosqlite

from pmct.backtest import store


async def fetch_account(data_api, db: aiosqlite.Connection, address: str) -> int:
    """Fetch an account's activity since its cursor; upsert; advance cursor.

    Returns the number of trades fetched this call. Resumable: re-running only
    pulls trades newer than the stored cursor.
    """
    cursor = await store.get_cursor(db, address)
    trades = await data_api.activity(address, since=cursor)
    for t in trades:
        await store.upsert_trade(
            db, address=t.address, trade_id=t.trade_id, market_id=t.market_id,
            side=t.side, action=t.action, size=t.size, price=t.price, ts=t.ts,
        )
    if trades:
        newest = max(t.ts for t in trades)
        await store.set_cursor(db, address, newest)
    return len(trades)


def _epoch(iso_ts: str) -> int:
    return int(datetime.fromisoformat(iso_ts).timestamp())


async def fetch_all(
    data_api, gamma_api, clob_api, db: aiosqlite.Connection, *,
    candidates: list[str],
) -> None:
    """Full fetch: each candidate's activity, then per-market resolution +
    per-token price series spanning that token's trades."""
    for address in candidates:
        await fetch_account(data_api, db, address)

    # distinct (market_id, side) and their trade-time spans, from the cache
    rows = await db.execute_fetchall(
        "SELECT market_id, side, MIN(ts), MAX(ts) FROM bt_trades GROUP BY market_id, side"
    )
    seen_markets: set[str] = set()
    for market_id, side, min_ts, max_ts in rows:
        if market_id not in seen_markets:
            res = await gamma_api.resolution(market_id)
            await store.upsert_resolution(
                db, market_id=res.market_id, resolved=res.resolved,
                winning_outcome=res.winning_outcome, volume=res.volume,
                end_date=res.end_date,
            )
            seen_markets.add(market_id)
        token_id = await clob_api.token_id(market_id, side)
        series = await clob_api.prices_history(
            token_id, start_ts=_epoch(min_ts), end_ts=_epoch(max_ts) + 3600,
            fidelity=1,
        )
        await store.insert_price_points(db, token_id, series)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_fetch.py -v`
Expected: 2 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/backtest/fetch.py tests/backtest/test_fetch.py
git commit -m "feat: resumable backtest fetchers + fetch_all orchestrator"
```

---

### Task 5: Fetch CLI

**Files:**
- Create: `src/pmct/backtest/__main__.py`
- Test: `tests/backtest/test_cli_import.py`

> CLI usage: `python -m pmct.backtest` builds the live read clients from `Settings`,
> seeds the candidate universe from the `/trades` feed (`DataAPI.large_trades`), and runs
> `fetch_all` into `backtest.db`. The long-running fetch itself is not unit-tested; we test
> that the module imports and the candidate-seeding helper works.

- [ ] **Step 1: Write the failing test**

`tests/backtest/test_cli_import.py`:
```python
import pmct.backtest.__main__ as m


class FakeData:
    async def large_trades(self, min_usdc, limit=500):
        return ["0xA", "0xB", "0xA"]


async def test_seed_candidates_dedups():
    out = await m.seed_candidates(FakeData(), min_usdc=500.0)
    assert out == ["0xA", "0xB"]


def test_entrypoint_imports():
    assert hasattr(m, "_main")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_cli_import.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.backtest.__main__'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/backtest/__main__.py`:
```python
import asyncio

from pmct.backtest import fetch as bt_fetch
from pmct.backtest.store import connect, init_cache
from pmct.config import Settings
from pmct.polymarket.clob import ClobAPI
from pmct.polymarket.data_api import DataAPI
from pmct.polymarket.gamma_api import GammaAPI

CACHE_DB = "backtest.db"


async def seed_candidates(data_api, *, min_usdc: float) -> list[str]:
    addrs = await data_api.large_trades(min_usdc=min_usdc)
    out: list[str] = []
    for a in addrs:
        if a not in out:
            out.append(a)
    return out


async def _main():  # pragma: no cover - network entrypoint
    settings = Settings()
    await init_cache(CACHE_DB)
    data = DataAPI(settings.data_api_base)
    gamma = GammaAPI(settings.gamma_api_base)
    clob = ClobAPI(settings.clob_api_base)
    candidates = await seed_candidates(
        data, min_usdc=settings.large_trade_min_usdc)
    print(f"seeded {len(candidates)} candidates; fetching into {CACHE_DB} ...")
    async with connect(CACHE_DB) as db:
        await bt_fetch.fetch_all(data, gamma, clob, db, candidates=candidates)
        await db.commit()
    await data.aclose(); await gamma.aclose(); await clob.aclose()
    print("fetch complete")


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(_main())
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/backtest/test_cli_import.py -v`
Expected: 2 passed.

- [ ] **Step 5: Run the full suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all tests pass (live system + backtest fetch).

- [ ] **Step 6: Commit**

```bash
git add src/pmct/backtest/__main__.py tests/backtest/test_cli_import.py
git commit -m "feat: backtest fetch CLI (python -m pmct.backtest)"
```

---

## Self-Review

**Spec coverage (Fetch & cache slice):**
- Separate `backtest.db` cache → Task 1. ✓
- Cache tables `bt_trades`/`bt_resolutions`/`bt_price_series`/`bt_fetch_cursor`/`bt_meta` → Task 1. ✓
- Resumable fetch with per-account cursor (#9) → Task 2 (`get/set_cursor`) + Task 4 (`fetch_account`). ✓
- Resolution outcome + **volume** (for #2 survivorship + #3 depth proxy) → Task 3 (`GammaAPI.resolution`) + Task 4. ✓
- Price series for empirical lag/drift fill (#1) → Task 3 (`ClobAPI.prices_history`) + Task 4. ✓
- Candidate universe from `/trades` feed → Task 5 (`seed_candidates`). ✓
- Out of scope here (Plan B2): replay engine, fill model (lag/haircut/max_chase), settlement A/B, walk-forward, metrics/breakeven/coverage report. `bt_meta` window logging is written by the fetch CLI in B2 when the full run is wired; the table exists now.

**Placeholder scan:** No TBD/TODO; every code step is complete. The `pragma: no cover` on the network entrypoint is deliberate (long-running, hits live API), with `seed_candidates` factored out and unit-tested.

**Type consistency:** `Trade` fields (`trade_id`/`address`/`market_id`/`side`/`action`/`size`/`price`/`ts`) consumed by `fetch_account` match the live `DataAPI.Trade`. `Resolution(market_id, resolved, winning_outcome, volume, end_date)` defined in Task 3, consumed in Task 4. Cache repo signatures (`upsert_trade`, `get_cursor`/`set_cursor`, `upsert_resolution`, `insert_price_points`, `count_trades`) match call sites in Tasks 2 & 4. `prices_history(token_id, *, start_ts, end_ts, fidelity)` matches the Task 4 call.
