# Plan 5: Executor + Lifecycle Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn an approved signal into an order — paper (walk the real book) or live (`py-clob-client`) — under hard caps and the kill-switch, recording the execution and updating our copied position; plus a lifecycle job that settles/redeems our copies when their market resolves.

**Architecture:** A pure book-walking fill model and pure sizing/caps functions are unit-tested. An `OrderPlacer` protocol has a tested `PaperPlacer` (walks an injected book with the same slippage bound the live path uses) and a thin `LivePlacer` (lazy-imports `py-clob-client`; refuses without a funded key). The executor flips the signal `approved→executing` atomically, enforces caps + halt, places, records, and updates `copied_positions`. The lifecycle job is independent of signals. Builds on Plans 1–4.

**Tech Stack:** Python 3.11+, `httpx`, `respx`, `aiosqlite`, `pytest`; `py-clob-client` as an optional `[live]` extra.

---

## File Structure (this plan)

```
src/pmct/
  polymarket/clob.py     # CREATE: ClobAPI.book() (read-only book)
  fills.py               # CREATE: walk_book (pure fill model)
  sizing.py              # CREATE: OrderPlan + order_for_signal (pure)
  caps.py                # CREATE: check_caps (pure)
  placer.py              # CREATE: OrderPlacer protocol + PaperPlacer + LivePlacer
  executor.py            # CREATE: execute_signal orchestrator
  lifecycle.py           # CREATE: run_lifecycle (resolution settlement)
  store/repo.py          # MODIFY: execution/position/caps helpers
tests/
  polymarket/test_clob.py
  test_fills.py
  test_sizing.py
  test_caps.py
  test_placer.py
  store/test_repo_exec.py
  test_executor.py
  test_lifecycle.py
pyproject.toml           # MODIFY: add [live] extra
```

> **Branch:** `git checkout -b build/executor-lifecycle` before Task 1.

---

### Task 1: CLOB book client + fill model

**Files:**
- Create: `src/pmct/polymarket/clob.py`
- Create: `src/pmct/fills.py`
- Test: `tests/polymarket/test_clob.py`, `tests/test_fills.py`

> **Endpoint caveat:** the CLOB `/book` path/fields are verified against current docs at implementation; only `_parse` changes if fields differ. Asks are returned ascending, bids descending.

- [ ] **Step 1: Write the failing tests**

`tests/polymarket/test_clob.py`:
```python
import httpx
import respx

from pmct.polymarket.clob import ClobAPI


@respx.mock
async def test_book_sorts_asks_ascending_bids_descending():
    respx.get("https://clob.polymarket.com/book").mock(
        return_value=httpx.Response(200, json={
            "asks": [{"price": "0.62", "size": "10"},
                     {"price": "0.60", "size": "5"}],
            "bids": [{"price": "0.58", "size": "8"},
                     {"price": "0.59", "size": "4"}],
        })
    )
    api = ClobAPI(base="https://clob.polymarket.com")
    book = await api.book("tok1")
    await api.aclose()
    assert book["asks"] == [(0.60, 5.0), (0.62, 10.0)]
    assert book["bids"] == [(0.59, 4.0), (0.58, 8.0)]
```

`tests/test_fills.py`:
```python
from pmct.fills import walk_book


def test_buy_walks_asks_until_filled():
    asks = [(0.60, 5.0), (0.62, 10.0)]
    filled, avg = walk_book(asks, shares=8.0, price_limit=0.65, is_buy=True)
    assert filled == 8.0
    # 5 @ 0.60 + 3 @ 0.62 = 3.0 + 1.86 = 4.86 over 8 = 0.6075
    assert round(avg, 4) == 0.6075


def test_buy_stops_at_price_limit_partial_fill():
    asks = [(0.60, 5.0), (0.70, 10.0)]
    filled, avg = walk_book(asks, shares=8.0, price_limit=0.65, is_buy=True)
    assert filled == 5.0          # second level above limit, not taken
    assert avg == 0.60


def test_sell_walks_bids_until_filled():
    bids = [(0.59, 4.0), (0.58, 8.0)]
    filled, avg = walk_book(bids, shares=6.0, price_limit=0.55, is_buy=False)
    assert filled == 6.0
    # 4 @ 0.59 + 2 @ 0.58 = 2.36 + 1.16 = 3.52 / 6 = 0.586666...
    assert round(avg, 4) == 0.5867


def test_no_fill_when_first_level_beyond_limit():
    filled, avg = walk_book([(0.80, 5.0)], shares=3.0, price_limit=0.65,
                            is_buy=True)
    assert filled == 0.0 and avg == 0.0
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/Scripts/python -m pytest tests/polymarket/test_clob.py tests/test_fills.py -v`
Expected: FAIL with `ModuleNotFoundError` for `pmct.polymarket.clob` / `pmct.fills`.

- [ ] **Step 3: Write the implementations**

`src/pmct/polymarket/clob.py`:
```python
import httpx


class ClobAPI:
    """Read-only client for the Polymarket CLOB order book."""

    def __init__(self, base: str, client: httpx.AsyncClient | None = None):
        self._base = base.rstrip("/")
        self._client = client or httpx.AsyncClient(timeout=15.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def book(self, token_id: str) -> dict:
        resp = await self._client.get(
            f"{self._base}/book", params={"token_id": token_id}
        )
        resp.raise_for_status()
        data = resp.json()
        asks = sorted(
            ((float(l["price"]), float(l["size"])) for l in data.get("asks", [])),
            key=lambda x: x[0],
        )
        bids = sorted(
            ((float(l["price"]), float(l["size"])) for l in data.get("bids", [])),
            key=lambda x: x[0], reverse=True,
        )
        return {"asks": asks, "bids": bids}
```

`src/pmct/fills.py`:
```python
def walk_book(
    levels: list[tuple[float, float]], shares: float, price_limit: float,
    is_buy: bool,
) -> tuple[float, float]:
    """Walk price levels filling up to `shares`, respecting a price limit.

    Buys consume asks ascending while price <= limit; sells consume bids
    descending while price >= limit. Returns (filled_shares, vwap).
    """
    filled = 0.0
    cost = 0.0
    for price, size in levels:
        within = price <= price_limit if is_buy else price >= price_limit
        if not within:
            break
        take = min(size, shares - filled)
        if take <= 0:
            break
        filled += take
        cost += take * price
        if filled >= shares - 1e-9:
            break
    return filled, (cost / filled if filled > 0 else 0.0)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/polymarket/test_clob.py tests/test_fills.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/polymarket/clob.py src/pmct/fills.py tests/polymarket/test_clob.py tests/test_fills.py
git commit -m "feat: CLOB book client + pure book-walking fill model"
```

---

### Task 2: Sizing

**Files:**
- Create: `src/pmct/sizing.py`
- Test: `tests/test_sizing.py`

> Sizing maps an approved signal to an order plan. Shares (not notional) are mirrored via the frozen copy ratio (spec). ENTRY is sized by USDC / best ask.

- [ ] **Step 1: Write the failing test**

`tests/test_sizing.py`:
```python
from pmct.sizing import OrderPlan, order_for_signal


def _sig(type, source_size=100.0, override_usdc=None):
    return {"type": type, "source_size": source_size,
            "proposed_size_usdc": override_usdc}


def test_entry_sized_by_usdc_over_ask():
    plan = order_for_signal(_sig("ENTRY", override_usdc=50.0), default_usdc=40.0,
                            best_ask=0.5, best_bid=0.49, copy_ratio=0.0,
                            our_holding=0.0)
    assert plan == OrderPlan(action="BUY", shares=100.0, ref_price=0.5,
                             usdc=50.0)


def test_entry_uses_default_when_no_override():
    plan = order_for_signal(_sig("ENTRY"), default_usdc=40.0, best_ask=0.5,
                            best_bid=0.49, copy_ratio=0.0, our_holding=0.0)
    assert plan.usdc == 40.0 and plan.shares == 80.0


def test_add_held_uses_copy_ratio_on_source_size():
    plan = order_for_signal(_sig("ADD_HELD", source_size=200.0), default_usdc=40,
                            best_ask=0.5, best_bid=0.49, copy_ratio=0.1,
                            our_holding=20.0)
    assert plan.action == "BUY" and plan.shares == 20.0  # 200 * 0.1


def test_partial_exit_capped_at_holding():
    plan = order_for_signal(_sig("PARTIAL_EXIT_HELD", source_size=500.0),
                            default_usdc=40, best_ask=0.5, best_bid=0.49,
                            copy_ratio=0.1, our_holding=30.0)
    # 500 * 0.1 = 50, capped at our 30
    assert plan.action == "SELL" and plan.shares == 30.0 and plan.ref_price == 0.49


def test_exit_held_sells_entire_holding():
    plan = order_for_signal(_sig("EXIT_HELD"), default_usdc=40, best_ask=0.5,
                            best_bid=0.49, copy_ratio=0.1, our_holding=42.0)
    assert plan.action == "SELL" and plan.shares == 42.0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_sizing.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.sizing'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/sizing.py`:
```python
from dataclasses import dataclass


@dataclass
class OrderPlan:
    action: str        # BUY | SELL
    shares: float
    ref_price: float   # reference price for the slippage bound
    usdc: float        # notional at ref price


def order_for_signal(
    signal: dict, *, default_usdc: float, best_ask: float, best_bid: float,
    copy_ratio: float, our_holding: float,
) -> OrderPlan:
    stype = signal["type"]
    if stype == "ENTRY":
        usdc = signal.get("proposed_size_usdc") or default_usdc
        shares = usdc / best_ask if best_ask > 0 else 0.0
        return OrderPlan("BUY", shares, best_ask, usdc)

    if stype == "ADD_HELD":
        shares = signal["source_size"] * copy_ratio
        return OrderPlan("BUY", shares, best_ask, shares * best_ask)

    if stype == "PARTIAL_EXIT_HELD":
        shares = min(signal["source_size"] * copy_ratio, our_holding)
        return OrderPlan("SELL", shares, best_bid, shares * best_bid)

    if stype == "EXIT_HELD":
        return OrderPlan("SELL", our_holding, best_bid, our_holding * best_bid)

    raise ValueError(f"unknown signal type {stype}")
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_sizing.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/sizing.py tests/test_sizing.py
git commit -m "feat: order sizing from signal (share-delta x frozen copy ratio)"
```

---

### Task 3: Caps + execution/position repo helpers

**Files:**
- Create: `src/pmct/caps.py`
- Modify: `src/pmct/store/repo.py`
- Test: `tests/test_caps.py`, `tests/store/test_repo_exec.py`

- [ ] **Step 1: Write the failing tests**

`tests/test_caps.py`:
```python
from pmct.caps import check_caps


def test_within_caps_is_ok():
    assert check_caps(50, daily_spent=100, open_count=3,
                      max_per_trade=50, max_daily=200, max_open=10) == "ok"


def test_per_trade_cap():
    assert check_caps(51, daily_spent=0, open_count=0,
                      max_per_trade=50, max_daily=200, max_open=10) == "per_trade"


def test_daily_cap():
    assert check_caps(50, daily_spent=180, open_count=0,
                      max_per_trade=50, max_daily=200, max_open=10) == "daily"


def test_open_positions_cap():
    assert check_caps(10, daily_spent=0, open_count=10,
                      max_per_trade=50, max_daily=200, max_open=10) == "max_open"
```

`tests/store/test_repo_exec.py`:
```python
from pmct.store.db import init_db, connect
from pmct.store import repo


async def test_record_execution_and_daily_spent(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.record_execution(
            db, exec_id="e1", signal_id="s1", mode="paper", action="BUY",
            shares=10, size_usdc=5, price=0.5, order_id=None, result="filled",
            ts="2026-06-30T01:00:00")
        await repo.record_execution(
            db, exec_id="e2", signal_id="s2", mode="paper", action="BUY",
            shares=20, size_usdc=12, price=0.6, order_id=None, result="filled",
            ts="2026-06-30T02:00:00")
        await repo.record_execution(
            db, exec_id="e3", signal_id="s3", mode="paper", action="SELL",
            shares=5, size_usdc=3, price=0.6, order_id=None, result="filled",
            ts="2026-06-30T03:00:00")
        await db.commit()
        spent = await repo.daily_spent_usdc(db, "2026-06-30")
    assert spent == 17  # only BUYs counted: 5 + 12


async def test_open_copy_count_and_close(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.open_copy(db, market_id="m1", side="YES",
                             source_address="0xS", copy_ratio=0.1, shares=10,
                             size_usdc=5, entry_price=0.5,
                             opened_at="2026-06-30T00:00:00")
        assert await repo.count_open_positions(db) == 1
        full = await repo.get_copy_full(db, "m1", "YES")
        assert full["shares"] == 10 and full["copy_ratio"] == 0.1
        await repo.close_copy(db, "m1", "YES")
        await db.commit()
        assert await repo.count_open_positions(db) == 0


async def test_reduce_copy_subtracts_shares(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.open_copy(db, market_id="m1", side="YES",
                             source_address="0xS", copy_ratio=0.1, shares=10,
                             size_usdc=5, entry_price=0.5,
                             opened_at="2026-06-30T00:00:00")
        await repo.reduce_copy(db, "m1", "YES", shares_removed=4)
        await db.commit()
        full = await repo.get_copy_full(db, "m1", "YES")
    assert full["shares"] == 6
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/Scripts/python -m pytest tests/test_caps.py tests/store/test_repo_exec.py -v`
Expected: FAIL (`No module named 'pmct.caps'`, then missing repo attrs).

- [ ] **Step 3: Write `src/pmct/caps.py`**

```python
def check_caps(
    usdc: float, daily_spent: float, open_count: int, *,
    max_per_trade: float, max_daily: float, max_open: int,
) -> str:
    """Return 'ok' or the name of the first cap that would be breached."""
    if usdc > max_per_trade:
        return "per_trade"
    if daily_spent + usdc > max_daily:
        return "daily"
    if open_count >= max_open:
        return "max_open"
    return "ok"
```

- [ ] **Step 4: Append helpers to `src/pmct/store/repo.py`**

```python
async def record_execution(
    db: aiosqlite.Connection, *, exec_id: str, signal_id: str | None, mode: str,
    action: str, shares: float, size_usdc: float, price: float,
    order_id: str | None, result: str, ts: str,
) -> None:
    await db.execute(
        "INSERT INTO executions (id, signal_id, mode, action, shares, size_usdc, "
        "price, order_id, result, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (exec_id, signal_id, mode, action, shares, size_usdc, price, order_id,
         result, ts),
    )


async def daily_spent_usdc(db: aiosqlite.Connection, day_prefix: str) -> float:
    rows = await db.execute_fetchall(
        "SELECT COALESCE(SUM(size_usdc), 0) FROM executions "
        "WHERE action = 'BUY' AND result IN ('filled', 'partial') "
        "AND ts LIKE ?",
        (day_prefix + "%",),
    )
    return rows[0][0]


async def count_open_positions(db: aiosqlite.Connection) -> int:
    rows = await db.execute_fetchall(
        "SELECT COUNT(*) FROM copied_positions WHERE status = 'open'"
    )
    return rows[0][0]


async def open_copy(
    db: aiosqlite.Connection, *, market_id: str, side: str, source_address: str,
    copy_ratio: float, shares: float, size_usdc: float, entry_price: float,
    opened_at: str,
) -> None:
    await db.execute(
        "INSERT INTO copied_positions (market_id, side, source_address, "
        "copy_ratio, shares, size_usdc, entry_price, opened_at, status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open') "
        "ON CONFLICT(market_id, side) DO UPDATE SET "
        "shares = copied_positions.shares + excluded.shares, "
        "size_usdc = copied_positions.size_usdc + excluded.size_usdc, "
        "status = 'open'",
        (market_id, side, source_address, copy_ratio, shares, size_usdc,
         entry_price, opened_at),
    )


async def get_copy_full(
    db: aiosqlite.Connection, market_id: str, side: str
) -> dict | None:
    rows = await db.execute_fetchall(
        "SELECT market_id, side, source_address, copy_ratio, shares, size_usdc, "
        "entry_price, status FROM copied_positions WHERE market_id = ? AND side = ?",
        (market_id, side),
    )
    if not rows:
        return None
    keys = ["market_id", "side", "source_address", "copy_ratio", "shares",
            "size_usdc", "entry_price", "status"]
    return dict(zip(keys, rows[0]))


async def reduce_copy(
    db: aiosqlite.Connection, market_id: str, side: str, shares_removed: float
) -> None:
    await db.execute(
        "UPDATE copied_positions SET shares = shares - ? "
        "WHERE market_id = ? AND side = ?",
        (shares_removed, market_id, side),
    )


async def close_copy(
    db: aiosqlite.Connection, market_id: str, side: str, status: str = "closed"
) -> None:
    await db.execute(
        "UPDATE copied_positions SET status = ?, shares = 0 "
        "WHERE market_id = ? AND side = ?",
        (status, market_id, side),
    )


async def list_open_copies(db: aiosqlite.Connection) -> list[dict]:
    rows = await db.execute_fetchall(
        "SELECT market_id, side, source_address, copy_ratio, shares, size_usdc, "
        "entry_price, status FROM copied_positions WHERE status = 'open'"
    )
    keys = ["market_id", "side", "source_address", "copy_ratio", "shares",
            "size_usdc", "entry_price", "status"]
    return [dict(zip(keys, r)) for r in rows]


async def execute_pickup(db: aiosqlite.Connection, signal_id: str) -> bool:
    """Atomically flip approved -> executing. True if this caller won the race."""
    cur = await db.execute(
        "UPDATE signals SET status = 'executing' "
        "WHERE id = ? AND status = 'approved'",
        (signal_id,),
    )
    return cur.rowcount == 1


async def set_signal_status(
    db: aiosqlite.Connection, signal_id: str, status: str
) -> None:
    await db.execute(
        "UPDATE signals SET status = ? WHERE id = ?", (status, signal_id)
    )
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_caps.py tests/store/test_repo_exec.py -v`
Expected: 7 passed.

- [ ] **Step 6: Commit**

```bash
git add src/pmct/caps.py src/pmct/store/repo.py tests/test_caps.py tests/store/test_repo_exec.py
git commit -m "feat: caps + execution/position repo helpers"
```

---

### Task 4: Order placers (paper + live)

**Files:**
- Modify: `pyproject.toml` (add `[live]` extra)
- Create: `src/pmct/placer.py`
- Test: `tests/test_placer.py`

- [ ] **Step 1: Add the `[live]` extra to `pyproject.toml`**

Under `[project.optional-dependencies]`, add a new group:
```toml
live = ["py-clob-client>=0.17"]
```

- [ ] **Step 2: Write the failing test**

`tests/test_placer.py`:
```python
import pytest

from pmct.placer import PaperPlacer, LivePlacer


async def test_paper_placer_walks_book_with_slippage():
    placer = PaperPlacer()
    book = {"asks": [(0.60, 5.0), (0.62, 10.0)], "bids": [(0.59, 8.0)]}
    fill = await placer.place(book=book, action="BUY", shares=8.0,
                              ref_price=0.60, max_slippage_bps=500)
    # limit = 0.60 * 1.05 = 0.63 -> both levels in; 8 shares filled
    assert fill["filled_shares"] == 8.0
    assert round(fill["avg_price"], 4) == 0.6075
    assert fill["result"] == "filled"


async def test_paper_placer_partial_when_book_thin():
    placer = PaperPlacer()
    book = {"asks": [(0.60, 3.0), (0.90, 10.0)], "bids": []}
    fill = await placer.place(book=book, action="BUY", shares=8.0,
                              ref_price=0.60, max_slippage_bps=200)
    assert fill["filled_shares"] == 3.0
    assert fill["result"] == "partial"


async def test_live_placer_refuses_without_key():
    placer = LivePlacer(private_key="", clob_base="https://clob.polymarket.com")
    with pytest.raises(RuntimeError, match="private key"):
        await placer.place(book={}, action="BUY", shares=1.0, ref_price=0.5,
                           max_slippage_bps=200)
```

- [ ] **Step 3: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_placer.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.placer'`.

- [ ] **Step 4: Write minimal implementation**

`src/pmct/placer.py`:
```python
from typing import Protocol

from pmct.fills import walk_book


class OrderPlacer(Protocol):
    async def place(
        self, *, book: dict, action: str, shares: float, ref_price: float,
        max_slippage_bps: int,
    ) -> dict:
        ...


def _price_limit(action: str, ref_price: float, max_slippage_bps: int) -> float:
    frac = max_slippage_bps / 10_000
    return ref_price * (1 + frac) if action == "BUY" else ref_price * (1 - frac)


class PaperPlacer:
    """Simulated fill that walks the real book under the same slippage bound
    the live path uses. No order is sent."""

    async def place(
        self, *, book: dict, action: str, shares: float, ref_price: float,
        max_slippage_bps: int,
    ) -> dict:
        is_buy = action == "BUY"
        levels = book["asks"] if is_buy else book["bids"]
        limit = _price_limit(action, ref_price, max_slippage_bps)
        filled, avg = walk_book(levels, shares, limit, is_buy)
        if filled <= 0:
            result = "failed"
        elif filled < shares - 1e-9:
            result = "partial"
        else:
            result = "filled"
        return {"filled_shares": filled, "avg_price": avg, "result": result,
                "order_id": None}


class LivePlacer:
    """Live order via py-clob-client. Refuses without a funded key; lazily
    imports the client so the package works without the [live] extra."""

    def __init__(self, private_key: str, clob_base: str):
        self._private_key = private_key
        self._clob_base = clob_base

    async def place(
        self, *, book: dict, action: str, shares: float, ref_price: float,
        max_slippage_bps: int,
    ) -> dict:
        if not self._private_key:
            raise RuntimeError("live mode requires a funded private key")
        try:
            from py_clob_client.client import ClobClient  # noqa: F401
        except ImportError as exc:  # pragma: no cover - exercised only in live
            raise RuntimeError(
                "py-clob-client not installed; install pmct[live]"
            ) from exc
        # Live submission (IOC marketable-limit at the slippage-bounded price)
        # is wired here against ClobClient when a funded key is configured.
        raise NotImplementedError(
            "live submission requires a configured funded account; "
            "verify against current py-clob-client docs before enabling"
        )  # pragma: no cover
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_placer.py -v`
Expected: 3 passed.

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml src/pmct/placer.py tests/test_placer.py
git commit -m "feat: paper book-walking placer + live placer skeleton (key-gated)"
```

---

### Task 5: Executor orchestrator

**Files:**
- Create: `src/pmct/executor.py`
- Test: `tests/test_executor.py`

> Flow: atomic `approved→executing` pickup; if halted → record halted; resolve sizing from the book; check caps; place; record execution; update `copied_positions` (open/add for BUY, reduce/close for SELL); set signal `executed`/`failed`/`halted`. `get_book(market_id, side)` is injected so the executor stays testable; the real provider (Gamma token-id → CLOB book) is wired in the integration plan.

- [ ] **Step 1: Write the failing test**

`tests/test_executor.py`:
```python
from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.placer import PaperPlacer
from pmct.executor import execute_signal


class Settings:
    mode = "paper"
    default_copy_usdc = 50.0
    max_slippage_bps = 500
    max_per_trade_usdc = 50.0
    max_daily_usdc = 200.0
    max_open_positions = 10


def _book():
    return {"asks": [(0.50, 1000.0)], "bids": [(0.49, 1000.0)]}


async def _approved_entry(db, sid="sig_1"):
    await repo.insert_signal(
        db, signal_id=sid, type="ENTRY", source_address="0xSRC", market_id="m1",
        side="YES", source_trade_id=sid + "_t", source_size=100, price=0.5,
        consensus_n=1, created_at="2026-06-30T00:00:00")
    await repo.set_nonce(db, sid, "N")
    await repo.approve_signal(db, sid, "N", override_usdc=50.0)


async def test_entry_executes_and_opens_copy(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await _approved_entry(db)
        await db.commit()

        async def get_book(market_id, side):
            return _book()

        await execute_signal(db, "sig_1", settings=Settings(),
                             placer=PaperPlacer(), get_book=get_book,
                             now="2026-06-30T01:00:00")
        await db.commit()
        sig = await repo.get_signal(db, "sig_1")
        copy = await repo.get_copy_full(db, "m1", "YES")
        execs = await db.execute_fetchall("SELECT action, result FROM executions")
    assert sig["status"] == "executed"
    assert copy["shares"] == 100.0          # $50 / 0.50
    assert copy["copy_ratio"] == 1.0        # 100 filled / 100 source_size
    assert execs == [("BUY", "filled")]


async def test_halted_blocks_execution(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await _approved_entry(db)
        await repo.set_halted(db, True)
        await db.commit()

        async def get_book(market_id, side):
            return _book()

        await execute_signal(db, "sig_1", settings=Settings(),
                             placer=PaperPlacer(), get_book=get_book,
                             now="2026-06-30T01:00:00")
        await db.commit()
        sig = await repo.get_signal(db, "sig_1")
        execs = await db.execute_fetchall("SELECT id FROM executions")
    assert sig["status"] == "halted"
    assert execs == []


async def test_per_trade_cap_blocks(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)

    class Tiny(Settings):
        max_per_trade_usdc = 10.0

    async with connect(db_path) as db:
        await _approved_entry(db)   # $50 > $10 cap
        await db.commit()

        async def get_book(market_id, side):
            return _book()

        await execute_signal(db, "sig_1", settings=Tiny(),
                             placer=PaperPlacer(), get_book=get_book,
                             now="2026-06-30T01:00:00")
        await db.commit()
        sig = await repo.get_signal(db, "sig_1")
    assert sig["status"] == "failed"


async def test_exit_held_closes_copy(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.open_copy(db, market_id="m1", side="YES", source_address="0xSRC",
                             copy_ratio=1.0, shares=100, size_usdc=50,
                             entry_price=0.5, opened_at="2026-06-30T00:00:00")
        await repo.insert_signal(
            db, signal_id="sig_x", type="EXIT_HELD", source_address="0xSRC",
            market_id="m1", side="YES", source_trade_id="x_t", source_size=100,
            price=0.49, consensus_n=0, created_at="2026-06-30T00:00:00")
        await repo.set_nonce(db, "sig_x", "N")
        await repo.approve_signal(db, "sig_x", "N")
        await db.commit()

        async def get_book(market_id, side):
            return _book()

        await execute_signal(db, "sig_x", settings=Settings(),
                             placer=PaperPlacer(), get_book=get_book,
                             now="2026-06-30T02:00:00")
        await db.commit()
        copy = await repo.get_copy_full(db, "m1", "YES")
        execs = await db.execute_fetchall("SELECT action FROM executions")
    assert copy["status"] == "closed" and copy["shares"] == 0
    assert execs == [("SELL",)]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_executor.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.executor'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/executor.py`:
```python
import aiosqlite

from pmct.caps import check_caps
from pmct.sizing import order_for_signal
from pmct.store import repo


async def execute_signal(
    db: aiosqlite.Connection, signal_id: str, *, settings, placer, get_book,
    now: str,
) -> str:
    """Execute one approved signal. Returns the terminal signal status."""
    if not await repo.execute_pickup(db, signal_id):
        return "skipped"  # not approved, or already picked up

    signal = await repo.get_signal(db, signal_id)

    if await repo.get_halted(db):
        await repo.set_signal_status(db, signal_id, "halted")
        return "halted"

    book = await get_book(signal["market_id"], signal["side"])
    best_ask = book["asks"][0][0] if book.get("asks") else 0.0
    best_bid = book["bids"][0][0] if book.get("bids") else 0.0

    existing = await repo.get_copy_full(db, signal["market_id"], signal["side"])
    copy_ratio = existing["copy_ratio"] if existing else 0.0
    holding = existing["shares"] if existing else 0.0

    plan = order_for_signal(
        signal, default_usdc=settings.default_copy_usdc, best_ask=best_ask,
        best_bid=best_bid, copy_ratio=copy_ratio, our_holding=holding,
    )

    if plan.action == "BUY":
        day = now[:10]
        daily = await repo.daily_spent_usdc(db, day)
        open_count = await repo.count_open_positions(db)
        verdict = check_caps(
            plan.usdc, daily, open_count,
            max_per_trade=settings.max_per_trade_usdc,
            max_daily=settings.max_daily_usdc,
            max_open=settings.max_open_positions,
        )
        if verdict != "ok":
            await repo.set_signal_status(db, signal_id, "failed")
            return "failed"

    fill = await placer.place(
        book=book, action=plan.action, shares=plan.shares,
        ref_price=plan.ref_price, max_slippage_bps=settings.max_slippage_bps,
    )

    exec_id = f"ex_{signal_id}"
    filled = fill["filled_shares"]
    notional = filled * fill["avg_price"]
    await repo.record_execution(
        db, exec_id=exec_id, signal_id=signal_id, mode=settings.mode,
        action=plan.action, shares=filled, size_usdc=notional,
        price=fill["avg_price"], order_id=fill["order_id"],
        result=fill["result"], ts=now,
    )

    if fill["result"] == "failed":
        await repo.set_signal_status(db, signal_id, "failed")
        return "failed"

    if plan.action == "BUY":
        ratio = (filled / signal["source_size"]) if signal["type"] == "ENTRY" \
            else copy_ratio
        await repo.open_copy(
            db, market_id=signal["market_id"], side=signal["side"],
            source_address=signal["source_address"], copy_ratio=ratio,
            shares=filled, size_usdc=notional, entry_price=fill["avg_price"],
            opened_at=now,
        )
    else:  # SELL
        if signal["type"] == "EXIT_HELD" or filled >= holding - 1e-9:
            await repo.close_copy(db, signal["market_id"], signal["side"])
        else:
            await repo.reduce_copy(db, signal["market_id"], signal["side"], filled)

    await repo.set_signal_status(db, signal_id, "executed")
    return "executed"
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_executor.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/executor.py tests/test_executor.py
git commit -m "feat: executor (atomic pickup, caps, halt, paper/live place, position update)"
```

---

### Task 6: Resolution lifecycle

**Files:**
- Create: `src/pmct/lifecycle.py`
- Test: `tests/test_lifecycle.py`

> Independent of signals: for each open copied position whose market has resolved, redeem (live) or settle (paper), record a REDEEM execution, and mark the copy `settled`.

- [ ] **Step 1: Write the failing test**

`tests/test_lifecycle.py`:
```python
from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.lifecycle import run_lifecycle


class FakeGamma:
    def __init__(self, resolved):
        self._resolved = resolved

    async def is_resolved(self, market_id):
        return self._resolved.get(market_id, False)


async def test_lifecycle_settles_resolved_copies_only(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.open_copy(db, market_id="mR", side="YES", source_address="0xS",
                             copy_ratio=1.0, shares=100, size_usdc=50,
                             entry_price=0.5, opened_at="2026-06-30T00:00:00")
        await repo.open_copy(db, market_id="mO", side="NO", source_address="0xS",
                             copy_ratio=1.0, shares=40, size_usdc=20,
                             entry_price=0.5, opened_at="2026-06-30T00:00:00")
        await db.commit()
        gamma = FakeGamma({"mR": True, "mO": False})
        await run_lifecycle(db, gamma, mode="paper", now="2026-06-30T05:00:00")
        await db.commit()
        resolved_copy = await repo.get_copy_full(db, "mR", "YES")
        open_copy = await repo.get_copy_full(db, "mO", "NO")
        execs = await db.execute_fetchall(
            "SELECT action, result FROM executions")
    assert resolved_copy["status"] == "settled"
    assert open_copy["status"] == "open"
    assert execs == [("REDEEM", "filled")]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_lifecycle.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.lifecycle'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/lifecycle.py`:
```python
import aiosqlite

from pmct.store import repo


async def run_lifecycle(
    db: aiosqlite.Connection, gamma_api, *, mode: str, now: str
) -> int:
    """Settle/redeem open copies whose market has resolved. Returns count settled."""
    settled = 0
    for copy in await repo.list_open_copies(db):
        if not await gamma_api.is_resolved(copy["market_id"]):
            continue
        exec_id = f"redeem_{copy['market_id']}_{copy['side']}"
        await repo.record_execution(
            db, exec_id=exec_id, signal_id=None, mode=mode, action="REDEEM",
            shares=copy["shares"], size_usdc=copy["size_usdc"],
            price=copy["entry_price"], order_id=None, result="filled", ts=now,
        )
        await repo.close_copy(db, copy["market_id"], copy["side"],
                              status="settled")
        settled += 1
    return settled
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_lifecycle.py -v`
Expected: 1 passed.

- [ ] **Step 5: Run the full suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all tests pass (Plans 1–5).

- [ ] **Step 6: Commit**

```bash
git add src/pmct/lifecycle.py tests/test_lifecycle.py
git commit -m "feat: resolution lifecycle (settle/redeem held copies)"
```

---

## Self-Review

**Spec coverage (Executor + Lifecycle slice):**
- Paper executor sharing the live fill model (walk the book under the same slippage bound) → Task 1 (`walk_book`) + Task 4 (`PaperPlacer`). ✓
- Live executor via `py-clob-client`, key-gated, IOC/slippage-bounded → Task 4 (`LivePlacer`, lazy import, refuses without key; full submission wiring flagged for verification with a funded account). ✓
- Sizing: ENTRY by USDC/ask; adjustments by share-delta × frozen copy ratio; EXIT sells full holding → Task 2. ✓
- Hard caps (per-trade, daily, max-open) blocking execution → Task 3 + Task 5. ✓
- Kill-switch enforcement (HALTED blocks execution) → Task 5 (reads `get_halted` from Plan 4). ✓
- Atomic execution pickup (no double-execute) → Task 3 `execute_pickup` + Task 5. ✓
- `copied_positions` lifecycle: open/add on BUY, reduce/close on SELL, `copy_ratio` frozen at first copy → Tasks 3 & 5. ✓
- Resolution lifecycle settling our copies independent of signals → Task 6. ✓
- **Remaining for a final integration plan (Plan 6, not in scope here):** the `main.py` async loop + scheduling (discovery/scorer cadence, watch interval, lifecycle interval), the real `get_book` provider (Gamma `clobTokenIds` → `ClobAPI.book`), nonce generation + `notify()` wiring on new signals, periodic snapshot reconciliation wiring, and live-submission body in `LivePlacer` verified against a funded account. These are integration glue over already-tested units.

**Placeholder scan:** No TBD/TODO. `LivePlacer` raising `NotImplementedError` for the live submission body is a deliberate, documented gate (the user has no funded key yet), not a vague placeholder — the paper path is complete and the live interface + refusal are tested.

**Type consistency:** `OrderPlan(action, shares, ref_price, usdc)` (Task 2) consumed by the executor (Task 5). Placer `.place(book, action, shares, ref_price, max_slippage_bps) -> {filled_shares, avg_price, result, order_id}` consistent across Tasks 4 & 5. Repo helpers (`record_execution`, `daily_spent_usdc`, `count_open_positions`, `open_copy`, `get_copy_full`, `reduce_copy`, `close_copy`, `list_open_copies`, `execute_pickup`, `set_signal_status`) signatures match call sites in Tasks 5 & 6. `check_caps` return values {ok, per_trade, daily, max_open} consumed in Task 5.
