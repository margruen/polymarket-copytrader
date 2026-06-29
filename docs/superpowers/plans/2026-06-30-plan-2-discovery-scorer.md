# Plan 2: Discovery + Scorer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Seed candidate accounts (leaderboard + large-trade activity), score each on **resolved-market** performance, rank/filter them, and persist the active tracked set.

**Architecture:** Pure metric/ranking functions (no I/O) are unit-tested with fixtures; thin store repo functions persist accounts/scores/tracked; two orchestrators (`discovery`, `scorer`) wire the read-only API clients to the store. Builds on Plan 1's `DataAPI`, `GammaAPI`, `Settings`, and SQLite store.

**Tech Stack:** Python 3.11+, existing `httpx`/`respx`, `aiosqlite`, `pytest`.

---

## File Structure (this plan)

```
src/pmct/
  polymarket/data_api.py     # MODIFY: add Position + positions() + large_trades()
  scoring.py                 # CREATE: pure score_account() + rank_and_select()
  store/repo.py              # CREATE: account/score/tracked persistence
  discovery.py               # CREATE: discover_candidates() orchestrator
  scorer.py                  # CREATE: run_scorer() orchestrator
tests/
  polymarket/test_data_api_positions.py
  test_scoring.py
  store/test_repo.py
  test_discovery.py
  test_scorer.py
```

> **Branch:** `git checkout -b build/discovery-scorer` before Task 1.

---

### Task 1: Extend DataAPI — positions + large trades

**Files:**
- Modify: `src/pmct/polymarket/data_api.py`
- Test: `tests/polymarket/test_data_api_positions.py`

> **Endpoint caveat (same as Plan 1):** exact paths/field names verified against current docs at implementation. Return types (`Position`, address lists) are fixed; only `_parse_*` changes if real fields differ.

- [ ] **Step 1: Write the failing test**

`tests/polymarket/test_data_api_positions.py`:
```python
import httpx
import respx

from pmct.polymarket.data_api import DataAPI, Position


@respx.mock
async def test_positions_parses_resolved_and_open():
    respx.get("https://data-api.polymarket.com/positions").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "market": "m1", "outcome": "YES", "initialValue": "100",
                    "realizedPnl": "40", "redeemable": True,
                    "resolvedAt": "2026-06-20T00:00:00",
                },
                {
                    "market": "m2", "outcome": "NO", "initialValue": "50",
                    "realizedPnl": "0", "redeemable": False, "resolvedAt": None,
                },
            ],
        )
    )
    api = DataAPI(base="https://data-api.polymarket.com")
    positions = await api.positions("0xAAA")
    await api.aclose()
    assert positions == [
        Position(market_id="m1", side="YES", cost_usdc=100.0,
                 realized_pnl=40.0, resolved=True,
                 resolved_at="2026-06-20T00:00:00"),
        Position(market_id="m2", side="NO", cost_usdc=50.0,
                 realized_pnl=0.0, resolved=False, resolved_at=None),
    ]


@respx.mock
async def test_large_trades_returns_unique_addresses_over_threshold():
    respx.get("https://data-api.polymarket.com/trades").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"proxyWallet": "0xBIG", "size": "1000", "price": "0.5"},   # $500
                {"proxyWallet": "0xBIG", "size": "400", "price": "0.5"},    # $200 (dup addr)
                {"proxyWallet": "0xSMALL", "size": "10", "price": "0.5"},   # $5
            ],
        )
    )
    api = DataAPI(base="https://data-api.polymarket.com")
    addrs = await api.large_trades(min_usdc=300.0)
    await api.aclose()
    assert addrs == ["0xBIG"]   # unique, only >= $300 notional
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/polymarket/test_data_api_positions.py -v`
Expected: FAIL with `ImportError: cannot import name 'Position'`.

- [ ] **Step 3: Add to `src/pmct/polymarket/data_api.py`**

Add the dataclass after the existing `Trade` dataclass:
```python
@dataclass(frozen=True)
class Position:
    market_id: str
    side: str
    cost_usdc: float       # capital deployed (cost basis)
    realized_pnl: float    # USDC, realized on resolution/exit
    resolved: bool
    resolved_at: str | None
```

Add these methods inside the `DataAPI` class:
```python
    async def positions(self, address: str) -> list["Position"]:
        resp = await self._client.get(
            f"{self._base}/positions", params={"user": address}
        )
        resp.raise_for_status()
        return [self._parse_position(row) for row in resp.json()]

    async def large_trades(self, min_usdc: float, limit: int = 500) -> list[str]:
        resp = await self._client.get(
            f"{self._base}/trades", params={"limit": limit}
        )
        resp.raise_for_status()
        seen: list[str] = []
        for row in resp.json():
            notional = float(row["size"]) * float(row["price"])
            if notional >= min_usdc:
                addr = row["proxyWallet"]
                if addr not in seen:
                    seen.append(addr)
        return seen
```

Add this static parser inside the `DataAPI` class:
```python
    @staticmethod
    def _parse_position(row: dict) -> "Position":
        return Position(
            market_id=row["market"],
            side=row["outcome"],
            cost_usdc=float(row["initialValue"]),
            realized_pnl=float(row["realizedPnl"]),
            resolved=bool(row.get("redeemable")) or row.get("resolvedAt") is not None,
            resolved_at=row.get("resolvedAt"),
        )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/polymarket/test_data_api_positions.py -v`
Expected: 2 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/polymarket/data_api.py tests/polymarket/test_data_api_positions.py
git commit -m "feat: DataAPI.positions + large_trades for discovery/scoring"
```

---

### Task 2: Scoring — per-account resolved-market metrics

**Files:**
- Create: `src/pmct/scoring.py`
- Test: `tests/test_scoring.py`

> **Metric definitions (spec: rank on resolved markets, recency PnL secondary):**
> - `n_resolved` = count of resolved positions.
> - `resolved_win_rate` = fraction of resolved positions with `realized_pnl > 0` (0 if none resolved).
> - `roi` = total realized PnL / total cost basis over resolved positions (0 if no cost).
> - `recency_pnl` = sum of realized PnL for positions resolved within `window_days` of `now`.

- [ ] **Step 1: Write the failing test**

`tests/test_scoring.py`:
```python
from datetime import datetime

from pmct.polymarket.data_api import Position
from pmct.scoring import AccountScore, score_account, rank_and_select


def _pos(market, pnl, cost, resolved=True, resolved_at="2026-06-25T00:00:00"):
    return Position(market_id=market, side="YES", cost_usdc=cost,
                    realized_pnl=pnl, resolved=resolved, resolved_at=resolved_at)


def test_score_account_computes_metrics():
    now = datetime(2026, 6, 30)
    positions = [
        _pos("m1", pnl=40, cost=100),                  # win
        _pos("m2", pnl=-20, cost=100),                 # loss
        _pos("m3", pnl=60, cost=100),                  # win
        _pos("m4", pnl=0, cost=50, resolved=False, resolved_at=None),  # open: excluded
    ]
    s = score_account("0xAAA", positions, window_days=90, now=now)
    assert s.n_resolved == 3
    assert s.resolved_win_rate == 2 / 3
    assert s.roi == (40 - 20 + 60) / 300        # 0.2666...
    assert s.recency_pnl == 80                   # all 3 within 90 days


def test_score_account_recency_window_excludes_old():
    now = datetime(2026, 6, 30)
    positions = [
        _pos("m1", pnl=100, cost=100, resolved_at="2026-06-29T00:00:00"),  # in window
        _pos("m2", pnl=100, cost=100, resolved_at="2026-01-01T00:00:00"),  # too old
    ]
    s = score_account("0xAAA", positions, window_days=30, now=now)
    assert s.n_resolved == 2
    assert s.recency_pnl == 100


def test_score_account_handles_no_resolved():
    now = datetime(2026, 6, 30)
    positions = [_pos("m1", 0, 0, resolved=False, resolved_at=None)]
    s = score_account("0xAAA", positions, window_days=90, now=now)
    assert s.n_resolved == 0
    assert s.resolved_win_rate == 0.0
    assert s.roi == 0.0
    assert s.recency_pnl == 0.0


def test_rank_and_select_filters_and_orders():
    scores = [
        AccountScore("0xLOW_N", 1.0, 0.9, n_resolved=5, recency_pnl=10),
        AccountScore("0xBEST", 0.7, 0.5, n_resolved=40, recency_pnl=100),
        AccountScore("0xMID", 0.6, 0.3, n_resolved=30, recency_pnl=50),
        AccountScore("0xNEG", 0.4, -0.1, n_resolved=25, recency_pnl=-5),
    ]
    selected = rank_and_select(scores, min_resolved=20, min_roi=0.0)
    # 0xLOW_N filtered (n<20); 0xNEG filtered (roi<0). Ordered by roi desc.
    assert [s.address for s in selected] == ["0xBEST", "0xMID"]
    assert [s.rank for s in selected] == [1, 2]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_scoring.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.scoring'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/scoring.py`:
```python
from dataclasses import dataclass
from datetime import datetime, timedelta

from pmct.polymarket.data_api import Position


@dataclass
class AccountScore:
    address: str
    resolved_win_rate: float
    roi: float
    n_resolved: int
    recency_pnl: float
    rank: int = 0


def score_account(
    address: str, positions: list[Position], window_days: int, now: datetime
) -> AccountScore:
    resolved = [p for p in positions if p.resolved]
    n = len(resolved)
    if n == 0:
        return AccountScore(address, 0.0, 0.0, 0, 0.0)

    wins = sum(1 for p in resolved if p.realized_pnl > 0)
    total_pnl = sum(p.realized_pnl for p in resolved)
    total_cost = sum(p.cost_usdc for p in resolved)
    cutoff = now - timedelta(days=window_days)
    recency = sum(
        p.realized_pnl
        for p in resolved
        if p.resolved_at is not None
        and datetime.fromisoformat(p.resolved_at) >= cutoff
    )
    return AccountScore(
        address=address,
        resolved_win_rate=wins / n,
        roi=(total_pnl / total_cost) if total_cost else 0.0,
        n_resolved=n,
        recency_pnl=recency,
    )


def rank_and_select(
    scores: list[AccountScore], min_resolved: int, min_roi: float
) -> list[AccountScore]:
    eligible = [
        s for s in scores if s.n_resolved >= min_resolved and s.roi >= min_roi
    ]
    eligible.sort(key=lambda s: (s.roi, s.resolved_win_rate), reverse=True)
    for i, s in enumerate(eligible, start=1):
        s.rank = i
    return eligible
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_scoring.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/scoring.py tests/test_scoring.py
git commit -m "feat: resolved-market scoring + ranking (pure functions)"
```

---

### Task 3: Store repo — accounts / scores / tracked

**Files:**
- Create: `src/pmct/store/repo.py`
- Test: `tests/store/test_repo.py`

- [ ] **Step 1: Write the failing test**

`tests/store/test_repo.py`:
```python
from pmct.store.db import init_db, connect
from pmct.store import repo


async def test_upsert_account_is_idempotent(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.upsert_account(db, "0xAAA", "leaderboard", "2026-06-30T00:00:00")
        await repo.upsert_account(db, "0xAAA", "large_trade", "2026-06-30T01:00:00")
        await db.commit()
        rows = await db.execute_fetchall("SELECT address, source FROM accounts")
    assert rows == [("0xAAA", "leaderboard")]  # first_seen wins, no duplicate


async def test_replace_tracked_sets_active_set(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.replace_tracked(db, ["0xA", "0xB"], "2026-06-30T00:00:00")
        await db.commit()
        first = await repo.get_tracked(db)
        await repo.replace_tracked(db, ["0xB", "0xC"], "2026-06-30T02:00:00")
        await db.commit()
        second = await repo.get_tracked(db)
    assert set(first) == {"0xA", "0xB"}
    assert set(second) == {"0xB", "0xC"}   # 0xA dropped, 0xC added


async def test_save_score_round_trips(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.save_score(
            db, address="0xA", window="90d", resolved_win_rate=0.6,
            roi=0.3, n_resolved=30, recency_pnl=50.0, rank=1,
            scored_at="2026-06-30T00:00:00",
        )
        await db.commit()
        rows = await db.execute_fetchall(
            "SELECT address, roi, rank FROM account_scores"
        )
    assert rows == [("0xA", 0.3, 1)]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/store/test_repo.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.store.repo'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/store/repo.py`:
```python
import aiosqlite


async def upsert_account(
    db: aiosqlite.Connection, address: str, source: str, first_seen: str
) -> None:
    await db.execute(
        "INSERT INTO accounts (address, first_seen, source) VALUES (?, ?, ?) "
        "ON CONFLICT(address) DO NOTHING",
        (address, first_seen, source),
    )


async def save_score(
    db: aiosqlite.Connection, *, address: str, window: str,
    resolved_win_rate: float, roi: float, n_resolved: int,
    recency_pnl: float, rank: int, scored_at: str,
) -> None:
    await db.execute(
        "INSERT INTO account_scores (address, window, resolved_win_rate, roi, "
        "n_resolved, recency_pnl, rank, scored_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(address, window, scored_at) DO UPDATE SET "
        "resolved_win_rate=excluded.resolved_win_rate, roi=excluded.roi, "
        "n_resolved=excluded.n_resolved, recency_pnl=excluded.recency_pnl, "
        "rank=excluded.rank",
        (address, window, resolved_win_rate, roi, n_resolved, recency_pnl,
         rank, scored_at),
    )


async def replace_tracked(
    db: aiosqlite.Connection, addresses: list[str], added_at: str
) -> None:
    """Make `addresses` the active tracked set: deactivate others, upsert these."""
    await db.execute("UPDATE tracked SET active = 0")
    for addr in addresses:
        await db.execute(
            "INSERT INTO tracked (address, active, added_at) VALUES (?, 1, ?) "
            "ON CONFLICT(address) DO UPDATE SET active = 1",
            (addr, added_at),
        )


async def get_tracked(db: aiosqlite.Connection) -> list[str]:
    rows = await db.execute_fetchall(
        "SELECT address FROM tracked WHERE active = 1 AND excluded = 0"
    )
    return [r[0] for r in rows]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/store/test_repo.py -v`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/store/repo.py tests/store/test_repo.py
git commit -m "feat: store repo for accounts, scores, tracked set"
```

---

### Task 4: Discovery orchestrator

**Files:**
- Create: `src/pmct/discovery.py`
- Test: `tests/test_discovery.py`

- [ ] **Step 1: Write the failing test**

`tests/test_discovery.py`:
```python
from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.discovery import discover_candidates


class FakeDataAPI:
    def __init__(self, leaderboard_addrs, large_trade_addrs):
        self._lb = leaderboard_addrs
        self._lt = large_trade_addrs

    async def leaderboard(self, limit=100):
        from pmct.polymarket.data_api import LeaderboardEntry
        return [LeaderboardEntry(address=a, pnl=1.0) for a in self._lb]

    async def large_trades(self, min_usdc, limit=500):
        return list(self._lt)


async def test_discover_merges_sources_and_persists(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    api = FakeDataAPI(["0xA", "0xB"], ["0xB", "0xC"])
    async with connect(db_path) as db:
        candidates = await discover_candidates(
            api, db, large_trade_min_usdc=300.0, limit=10,
            now="2026-06-30T00:00:00",
        )
        await db.commit()
        rows = await db.execute_fetchall(
            "SELECT address, source FROM accounts ORDER BY address"
        )
    assert set(candidates) == {"0xA", "0xB", "0xC"}
    # 0xB seen first via leaderboard => source stays 'leaderboard'
    assert dict(rows) == {
        "0xA": "leaderboard", "0xB": "leaderboard", "0xC": "large_trade"
    }
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_discovery.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.discovery'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/discovery.py`:
```python
import aiosqlite

from pmct.store import repo


async def discover_candidates(
    data_api, db: aiosqlite.Connection, *, large_trade_min_usdc: float,
    limit: int, now: str,
) -> list[str]:
    """Seed candidates from leaderboard then large-trade activity.

    Leaderboard is processed first, so an address appearing in both keeps
    source='leaderboard' (upsert_account is first-write-wins).
    """
    candidates: list[str] = []

    lb = await data_api.leaderboard(limit=limit)
    for entry in lb:
        await repo.upsert_account(db, entry.address, "leaderboard", now)
        if entry.address not in candidates:
            candidates.append(entry.address)

    large = await data_api.large_trades(min_usdc=large_trade_min_usdc)
    for addr in large:
        await repo.upsert_account(db, addr, "large_trade", now)
        if addr not in candidates:
            candidates.append(addr)

    return candidates
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_discovery.py -v`
Expected: 1 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/discovery.py tests/test_discovery.py
git commit -m "feat: discovery orchestrator (leaderboard + large-trade seeding)"
```

---

### Task 5: Scorer orchestrator

**Files:**
- Create: `src/pmct/scorer.py`
- Test: `tests/test_scorer.py`

- [ ] **Step 1: Write the failing test**

`tests/test_scorer.py`:
```python
from datetime import datetime

from pmct.polymarket.data_api import Position
from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.scorer import run_scorer


class FakeDataAPI:
    def __init__(self, by_addr):
        self._by_addr = by_addr

    async def positions(self, address):
        return self._by_addr.get(address, [])


def _resolved(market, pnl, cost):
    return Position(market_id=market, side="YES", cost_usdc=cost,
                    realized_pnl=pnl, resolved=True,
                    resolved_at="2026-06-25T00:00:00")


async def test_run_scorer_tracks_only_eligible(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    # 0xGOOD: 25 resolved, positive roi -> tracked
    # 0xFEW: 5 resolved -> filtered by min_resolved
    api = FakeDataAPI({
        "0xGOOD": [_resolved(f"g{i}", pnl=10, cost=100) for i in range(25)],
        "0xFEW": [_resolved(f"f{i}", pnl=10, cost=100) for i in range(5)],
    })
    async with connect(db_path) as db:
        tracked = await run_scorer(
            api, db, candidates=["0xGOOD", "0xFEW"],
            min_resolved=20, min_roi=0.0, window_days=90,
            now=datetime(2026, 6, 30), scored_at="2026-06-30T00:00:00",
        )
        await db.commit()
        active = await repo.get_tracked(db)
        score_rows = await db.execute_fetchall(
            "SELECT address FROM account_scores ORDER BY address"
        )
    assert tracked == ["0xGOOD"]
    assert active == ["0xGOOD"]
    # both candidates are scored & persisted, even the filtered one
    assert {r[0] for r in score_rows} == {"0xGOOD", "0xFEW"}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_scorer.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.scorer'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/scorer.py`:
```python
from datetime import datetime

import aiosqlite

from pmct.scoring import score_account, rank_and_select
from pmct.store import repo


async def run_scorer(
    data_api, db: aiosqlite.Connection, *, candidates: list[str],
    min_resolved: int, min_roi: float, window_days: int,
    now: datetime, scored_at: str,
) -> list[str]:
    """Score every candidate, persist all scores, set tracked = eligible set.

    Returns the tracked addresses (ranked order).
    """
    window = f"{window_days}d"
    scores = []
    for addr in candidates:
        positions = await data_api.positions(addr)
        scores.append(score_account(addr, positions, window_days, now))

    selected = rank_and_select(scores, min_resolved, min_roi)
    selected_addrs = {s.address for s in selected}

    # Persist every score; rank only meaningful for selected (0 otherwise).
    for s in scores:
        await repo.save_score(
            db, address=s.address, window=window,
            resolved_win_rate=s.resolved_win_rate, roi=s.roi,
            n_resolved=s.n_resolved, recency_pnl=s.recency_pnl,
            rank=s.rank if s.address in selected_addrs else 0,
            scored_at=scored_at,
        )

    ranked_addrs = [s.address for s in selected]
    await repo.replace_tracked(db, ranked_addrs, scored_at)
    return ranked_addrs
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_scorer.py -v`
Expected: 1 passed.

- [ ] **Step 5: Run the full suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all tests pass (Plan 1 + Plan 2).

- [ ] **Step 6: Commit**

```bash
git add src/pmct/scorer.py tests/test_scorer.py
git commit -m "feat: scorer orchestrator (score -> rank -> persist tracked set)"
```

---

## Self-Review

**Spec coverage (Discovery + Scorer slice):**
- Hybrid discovery: leaderboard + large-trade seeding → Task 1 (`large_trades`) + Task 4. ✓
- Resolved-market metrics (win rate, ROI, n_resolved), recency PnL secondary → Task 2. ✓
- Cutoffs (min resolved, min ROI) + ranking → Task 2 `rank_and_select`. ✓
- Persistence: `accounts`, `account_scores`, `tracked` → Task 3 + wired in Tasks 4/5. ✓
- First-source-wins on `accounts` (leaderboard precedence) → Task 3 `upsert_account` + Task 4 ordering. ✓
- Out of scope here (later plans): watcher/classification, notifier/api, executor/lifecycle.

**Placeholder scan:** No TBD/TODO; every code step has complete code. Endpoint field-name caveats are explicit notes with fixed return types, not placeholders.

**Type consistency:** `Position(market_id, side, cost_usdc, realized_pnl, resolved, resolved_at)` defined in Task 1, used identically in Tasks 2 & 5. `AccountScore(address, resolved_win_rate, roi, n_resolved, recency_pnl, rank=0)` defined in Task 2, used in Task 5. `repo.upsert_account/save_score/replace_tracked/get_tracked` signatures match call sites in Tasks 4 & 5. `score_account`/`rank_and_select` signatures match scorer usage.
