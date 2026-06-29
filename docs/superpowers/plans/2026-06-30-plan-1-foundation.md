# Plan 1: Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the project scaffold, typed config, SQLite store with the full schema, and read-only Polymarket Data + Gamma API clients — the foundation every later plan builds on.

**Architecture:** A single Python package `pmct` (Polymarket Copy-Trader). Config via `pydantic-settings`. State in SQLite created from a single `schema.sql`. HTTP clients wrap `httpx` and return plain dataclasses; all network calls are isolated behind thin client methods so later code (and tests) can mock them. No execution, no live keys in this plan.

**Tech Stack:** Python 3.11+, `httpx`, `pydantic` / `pydantic-settings`, `aiosqlite`, `pytest`, `pytest-asyncio`, `respx` (httpx mocking).

---

## File Structure (created in this plan)

```
polymarket-copytrader/
  pyproject.toml                 # package + deps + pytest config
  .env.example                   # documented config knobs
  src/pmct/
    __init__.py
    config.py                    # Settings (pydantic-settings)
    store/
      __init__.py
      schema.sql                 # full DB schema (all tables, used by every plan)
      db.py                      # init_db(), connect()
    polymarket/
      __init__.py
      data_api.py                # leaderboard(), activity()
      gamma_api.py               # market(), is_resolved()
  tests/
    __init__.py
    test_config.py
    store/test_db.py
    polymarket/test_data_api.py
    polymarket/test_gamma_api.py
```

> **Branch:** This repo's default branch is `master`. Before Task 1, create a working branch: `git checkout -b build/foundation`.

---

### Task 1: Project scaffold

**Files:**
- Create: `pyproject.toml`
- Create: `src/pmct/__init__.py`
- Create: `tests/__init__.py`

- [ ] **Step 1: Create the working branch**

```bash
git checkout -b build/foundation
```

- [ ] **Step 2: Write `pyproject.toml`**

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "pmct"
version = "0.1.0"
description = "Polymarket copy-trade screener"
requires-python = ">=3.11"
dependencies = [
    "httpx>=0.27",
    "pydantic>=2.6",
    "pydantic-settings>=2.2",
    "aiosqlite>=0.20",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0",
    "pytest-asyncio>=0.23",
    "respx>=0.21",
]

[tool.setuptools.packages.find]
where = ["src"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
pythonpath = ["src"]
```

- [ ] **Step 3: Create empty package + test packages**

`src/pmct/__init__.py`:
```python
"""Polymarket copy-trade screener."""
```

`tests/__init__.py`:
```python
```

- [ ] **Step 4: Create and populate the virtualenv**

Run:
```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"
```
Expected: installs pmct in editable mode plus dev deps, ending in "Successfully installed".

- [ ] **Step 5: Verify pytest runs (collecting zero tests is fine)**

Run: `.venv/Scripts/python -m pytest -q`
Expected: `no tests ran` (exit code 5) — confirms config is valid.

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml src/pmct/__init__.py tests/__init__.py
git commit -m "chore: project scaffold (pmct package + pytest)"
```

---

### Task 2: Config module

**Files:**
- Create: `src/pmct/config.py`
- Create: `.env.example`
- Test: `tests/test_config.py`

- [ ] **Step 1: Write the failing test**

`tests/test_config.py`:
```python
from pmct.config import Settings


def test_defaults_are_paper_and_safe():
    s = Settings(_env_file=None)
    assert s.mode == "paper"
    assert s.max_per_trade_usdc > 0
    assert s.max_daily_usdc >= s.max_per_trade_usdc
    assert s.default_copy_usdc > 0


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("PMCT_MODE", "live")
    monkeypatch.setenv("PMCT_DEFAULT_COPY_USDC", "25")
    s = Settings(_env_file=None)
    assert s.mode == "live"
    assert s.default_copy_usdc == 25.0


def test_mode_is_validated(monkeypatch):
    monkeypatch.setenv("PMCT_MODE", "bogus")
    import pytest
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_config.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.config'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/config.py`:
```python
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. All values overridable via PMCT_* env vars or .env."""

    model_config = SettingsConfigDict(
        env_prefix="PMCT_", env_file=".env", extra="ignore"
    )

    # --- mode / safety ---
    mode: Literal["paper", "live"] = "paper"
    max_per_trade_usdc: float = 50.0
    max_daily_usdc: float = 200.0
    max_open_positions: int = 10

    # --- sizing ---
    default_copy_usdc: float = 50.0
    max_slippage_bps: int = 200  # 2% slippage bound on IOC fills

    # --- screener thresholds ---
    min_entry_source_usdc: float = 500.0   # ignore tiny source entries
    consensus_n: int = 2                    # >=N tracked accounts => consensus boost
    scorer_min_resolved: int = 20           # min resolved markets to be rankable
    scorer_min_roi: float = 0.0             # min ROI fraction to be tracked
    scorer_window_days: int = 90            # recency window for secondary PnL

    # --- infra ---
    db_path: str = "pmct.db"
    data_api_base: str = "https://data-api.polymarket.com"
    gamma_api_base: str = "https://gamma-api.polymarket.com"
    clob_api_base: str = "https://clob.polymarket.com"
    ntfy_base: str = "https://ntfy.sh"
    ntfy_topic: str = ""
    ntfy_token: str = ""

    # --- live key (never logged; only read when mode == live) ---
    private_key: str = ""
```

- [ ] **Step 4: Write `.env.example`**

`.env.example`:
```dotenv
# Mode: paper (default, no real orders) or live
PMCT_MODE=paper

# Safety caps (USDC)
PMCT_MAX_PER_TRADE_USDC=50
PMCT_MAX_DAILY_USDC=200
PMCT_MAX_OPEN_POSITIONS=10

# Sizing
PMCT_DEFAULT_COPY_USDC=50
PMCT_MAX_SLIPPAGE_BPS=200

# Screener thresholds
PMCT_MIN_ENTRY_SOURCE_USDC=500
PMCT_CONSENSUS_N=2
PMCT_SCORER_MIN_RESOLVED=20
PMCT_SCORER_MIN_ROI=0.0
PMCT_SCORER_WINDOW_DAYS=90

# Infra
PMCT_DB_PATH=pmct.db
PMCT_NTFY_TOPIC=
PMCT_NTFY_TOKEN=

# Live key — leave empty in paper mode. Provide via secret in live mode only.
PMCT_PRIVATE_KEY=
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_config.py -v`
Expected: 3 passed.

- [ ] **Step 6: Commit**

```bash
git add src/pmct/config.py .env.example tests/test_config.py
git commit -m "feat: typed Settings with paper-default and safety caps"
```

---

### Task 3: SQLite store (schema + init)

**Files:**
- Create: `src/pmct/store/__init__.py`
- Create: `src/pmct/store/schema.sql`
- Create: `src/pmct/store/db.py`
- Test: `tests/store/__init__.py`, `tests/store/test_db.py`

- [ ] **Step 1: Write the failing test**

`tests/store/__init__.py`:
```python
```

`tests/store/test_db.py`:
```python
import aiosqlite

from pmct.store.db import init_db, connect

EXPECTED_TABLES = {
    "accounts",
    "account_scores",
    "tracked",
    "seen_trades",
    "watcher_cursor",
    "position_snapshots",
    "signals",
    "copied_positions",
    "executions",
}


async def test_init_db_creates_all_tables(tmp_path):
    db_path = tmp_path / "t.db"
    await init_db(str(db_path))
    async with connect(str(db_path)) as db:
        rows = await db.execute_fetchall(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    names = {r[0] for r in rows}
    assert EXPECTED_TABLES <= names


async def test_init_db_is_idempotent(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    await init_db(db_path)  # must not raise


async def test_signals_source_trade_id_is_unique(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await db.execute(
            "INSERT INTO signals (id, type, source_address, market_id, side, "
            "source_trade_id, status, created_at) VALUES "
            "('s1','ENTRY','0xA','m1','YES','t1','pending','2026-06-30T00:00:00')"
        )
        await db.commit()
        import pytest
        with pytest.raises(aiosqlite.IntegrityError):
            await db.execute(
                "INSERT INTO signals (id, type, source_address, market_id, side, "
                "source_trade_id, status, created_at) VALUES "
                "('s2','ENTRY','0xA','m1','YES','t1','pending','2026-06-30T00:00:01')"
            )
            await db.commit()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/store/test_db.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.store.db'`.

- [ ] **Step 3: Write the schema**

`src/pmct/store/__init__.py`:
```python
```

`src/pmct/store/schema.sql`:
```sql
CREATE TABLE IF NOT EXISTS accounts (
    address     TEXT PRIMARY KEY,
    first_seen  TEXT NOT NULL,
    source      TEXT NOT NULL            -- 'leaderboard' | 'large_trade'
);

CREATE TABLE IF NOT EXISTS account_scores (
    address           TEXT NOT NULL,
    window            TEXT NOT NULL,
    resolved_win_rate REAL,
    roi               REAL,
    n_resolved        INTEGER,
    recency_pnl       REAL,
    rank              INTEGER,
    scored_at         TEXT NOT NULL,
    PRIMARY KEY (address, window, scored_at)
);

CREATE TABLE IF NOT EXISTS tracked (
    address   TEXT PRIMARY KEY,
    active    INTEGER NOT NULL DEFAULT 1,
    pinned    INTEGER NOT NULL DEFAULT 0,
    excluded  INTEGER NOT NULL DEFAULT 0,
    added_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS seen_trades (
    address    TEXT NOT NULL,
    trade_id   TEXT PRIMARY KEY,
    market_id  TEXT NOT NULL,
    side       TEXT NOT NULL,
    action     TEXT NOT NULL,           -- BUY|SELL|REDEEM|MERGE|SPLIT
    size       REAL NOT NULL,
    price      REAL,
    ts         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS watcher_cursor (
    address       TEXT PRIMARY KEY,
    last_trade_id TEXT,
    last_ts       TEXT
);

CREATE TABLE IF NOT EXISTS position_snapshots (
    address     TEXT NOT NULL,
    market_id   TEXT NOT NULL,
    side        TEXT NOT NULL,
    size        REAL NOT NULL,
    snapshot_at TEXT NOT NULL,
    PRIMARY KEY (address, market_id, side)
);

CREATE TABLE IF NOT EXISTS signals (
    id                TEXT PRIMARY KEY,
    type              TEXT NOT NULL,    -- ENTRY|ADD_HELD|PARTIAL_EXIT_HELD|EXIT_HELD
    source_address    TEXT NOT NULL,
    market_id         TEXT NOT NULL,
    side              TEXT NOT NULL,
    source_trade_id   TEXT UNIQUE,
    source_size       REAL,
    price             REAL,
    consensus_n       INTEGER DEFAULT 0,
    proposed_shares   REAL,
    proposed_size_usdc REAL,
    nonce             TEXT,
    status            TEXT NOT NULL,    -- pending|approved|rejected|executing|executed|failed|halted
    created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS copied_positions (
    market_id      TEXT NOT NULL,
    side           TEXT NOT NULL,
    source_address TEXT NOT NULL,
    copy_ratio     REAL NOT NULL,
    shares         REAL NOT NULL,
    size_usdc      REAL NOT NULL,
    entry_price    REAL NOT NULL,
    opened_at      TEXT NOT NULL,
    status         TEXT NOT NULL,       -- open|settled|closed
    PRIMARY KEY (market_id, side)
);

CREATE TABLE IF NOT EXISTS executions (
    id         TEXT PRIMARY KEY,
    signal_id  TEXT,
    mode       TEXT NOT NULL,           -- paper|live
    action     TEXT NOT NULL,           -- BUY|SELL|REDEEM
    shares     REAL,
    size_usdc  REAL,
    price      REAL,
    order_id   TEXT,
    result     TEXT NOT NULL,           -- filled|partial|failed|halted
    ts         TEXT NOT NULL
);
```

- [ ] **Step 4: Write `db.py`**

`src/pmct/store/db.py`:
```python
from contextlib import asynccontextmanager
from importlib import resources

import aiosqlite


def _schema_sql() -> str:
    return resources.files("pmct.store").joinpath("schema.sql").read_text()


async def init_db(db_path: str) -> None:
    """Create all tables if they do not exist. Idempotent."""
    async with aiosqlite.connect(db_path) as db:
        await db.executescript(_schema_sql())
        await db.commit()


@asynccontextmanager
async def connect(db_path: str):
    """Yield an aiosqlite connection with foreign keys + row access enabled."""
    db = await aiosqlite.connect(db_path)
    try:
        await db.execute("PRAGMA foreign_keys = ON")
        yield db
    finally:
        await db.close()
```

- [ ] **Step 5: Ensure schema.sql ships as package data**

Add to `pyproject.toml` under `[tool.setuptools]` (new top-level table):
```toml
[tool.setuptools.package-data]
"pmct.store" = ["schema.sql"]
```
Then re-install so the data file is picked up:
Run: `.venv/Scripts/python -m pip install -e ".[dev]"`
Expected: ends in "Successfully installed pmct-0.1.0".

- [ ] **Step 6: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/store/test_db.py -v`
Expected: 3 passed.

- [ ] **Step 7: Commit**

```bash
git add src/pmct/store tests/store pyproject.toml
git commit -m "feat: SQLite store with full schema + idempotent init_db"
```

---

### Task 4: Data API client

**Files:**
- Create: `src/pmct/polymarket/__init__.py`
- Create: `src/pmct/polymarket/data_api.py`
- Test: `tests/polymarket/__init__.py`, `tests/polymarket/test_data_api.py`

> **Note on endpoints:** The exact Polymarket data-api paths/field names are verified against current docs at implementation. This task pins the *shape* our code depends on (a `LeaderboardEntry` with an address + pnl, and an append-only `Trade` with a stable id, market, side, action, size, ts). If real field names differ, change only the parsing in `_parse_*`, not the return types.

- [ ] **Step 1: Write the failing test**

`tests/polymarket/__init__.py`:
```python
```

`tests/polymarket/test_data_api.py`:
```python
import httpx
import respx

from pmct.polymarket.data_api import DataAPI, Trade, LeaderboardEntry


@respx.mock
async def test_leaderboard_parses_entries():
    respx.get("https://data-api.polymarket.com/leaderboard").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"proxyWallet": "0xAAA", "pnl": "1234.5"},
                {"proxyWallet": "0xBBB", "pnl": "678.0"},
            ],
        )
    )
    api = DataAPI(base="https://data-api.polymarket.com")
    entries = await api.leaderboard(limit=2)
    await api.aclose()
    assert entries == [
        LeaderboardEntry(address="0xAAA", pnl=1234.5),
        LeaderboardEntry(address="0xBBB", pnl=678.0),
    ]


@respx.mock
async def test_activity_parses_trades_in_ascending_ts():
    respx.get("https://data-api.polymarket.com/activity").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": "t2", "market": "m1", "outcome": "YES",
                    "side": "SELL", "size": "10", "price": "0.6",
                    "timestamp": "2026-06-30T01:00:00",
                },
                {
                    "id": "t1", "market": "m1", "outcome": "YES",
                    "side": "BUY", "size": "20", "price": "0.5",
                    "timestamp": "2026-06-30T00:00:00",
                },
            ],
        )
    )
    api = DataAPI(base="https://data-api.polymarket.com")
    trades = await api.activity("0xAAA")
    await api.aclose()
    assert [t.trade_id for t in trades] == ["t1", "t2"]  # sorted ascending
    assert trades[0] == Trade(
        trade_id="t1", address="0xAAA", market_id="m1", side="YES",
        action="BUY", size=20.0, price=0.5, ts="2026-06-30T00:00:00",
    )
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/polymarket/test_data_api.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.polymarket.data_api'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/polymarket/__init__.py`:
```python
```

`src/pmct/polymarket/data_api.py`:
```python
from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class LeaderboardEntry:
    address: str
    pnl: float


@dataclass(frozen=True)
class Trade:
    trade_id: str
    address: str
    market_id: str
    side: str        # outcome name, e.g. "YES"/"NO"
    action: str      # BUY|SELL|REDEEM|MERGE|SPLIT
    size: float
    price: float | None
    ts: str          # ISO timestamp string, sortable


class DataAPI:
    """Read-only client for the Polymarket data API."""

    def __init__(self, base: str, client: httpx.AsyncClient | None = None):
        self._base = base.rstrip("/")
        self._client = client or httpx.AsyncClient(timeout=15.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def leaderboard(self, limit: int = 100) -> list[LeaderboardEntry]:
        resp = await self._client.get(
            f"{self._base}/leaderboard", params={"limit": limit}
        )
        resp.raise_for_status()
        return [self._parse_entry(row) for row in resp.json()]

    async def activity(self, address: str, since: str | None = None) -> list[Trade]:
        params: dict = {"user": address}
        if since is not None:
            params["since"] = since
        resp = await self._client.get(f"{self._base}/activity", params=params)
        resp.raise_for_status()
        trades = [self._parse_trade(row, address) for row in resp.json()]
        return sorted(trades, key=lambda t: (t.ts, t.trade_id))

    @staticmethod
    def _parse_entry(row: dict) -> LeaderboardEntry:
        return LeaderboardEntry(
            address=row["proxyWallet"], pnl=float(row["pnl"])
        )

    @staticmethod
    def _parse_trade(row: dict, address: str) -> Trade:
        price = row.get("price")
        return Trade(
            trade_id=str(row["id"]),
            address=address,
            market_id=row["market"],
            side=row["outcome"],
            action=row["side"],
            size=float(row["size"]),
            price=float(price) if price is not None else None,
            ts=row["timestamp"],
        )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/polymarket/test_data_api.py -v`
Expected: 2 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/polymarket/__init__.py src/pmct/polymarket/data_api.py tests/polymarket/__init__.py tests/polymarket/test_data_api.py
git commit -m "feat: read-only Polymarket data API client (leaderboard, activity)"
```

---

### Task 5: Gamma API client (resolution status)

**Files:**
- Create: `src/pmct/polymarket/gamma_api.py`
- Test: `tests/polymarket/test_gamma_api.py`

> **Why this matters:** Resolution status is the gate for the watcher's resolution-aware classification (spec). A market that is resolved means a source size decrease is a redemption, not a discretionary exit.

- [ ] **Step 1: Write the failing test**

`tests/polymarket/test_gamma_api.py`:
```python
import httpx
import respx

from pmct.polymarket.gamma_api import GammaAPI, Market


@respx.mock
async def test_market_parses_resolution_fields():
    respx.get("https://gamma-api.polymarket.com/markets/m1").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "m1",
                "question": "Will X happen?",
                "closed": True,
                "umaResolutionStatus": "resolved",
            },
        )
    )
    api = GammaAPI(base="https://gamma-api.polymarket.com")
    m = await api.market("m1")
    await api.aclose()
    assert m == Market(market_id="m1", question="Will X happen?", resolved=True)


@respx.mock
async def test_is_resolved_false_for_open_market():
    respx.get("https://gamma-api.polymarket.com/markets/m2").mock(
        return_value=httpx.Response(
            200,
            json={"id": "m2", "question": "Open?", "closed": False,
                  "umaResolutionStatus": ""},
        )
    )
    api = GammaAPI(base="https://gamma-api.polymarket.com")
    assert await api.is_resolved("m2") is False
    await api.aclose()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/polymarket/test_gamma_api.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.polymarket.gamma_api'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/polymarket/gamma_api.py`:
```python
from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class Market:
    market_id: str
    question: str
    resolved: bool


class GammaAPI:
    """Read-only client for Polymarket Gamma market metadata."""

    def __init__(self, base: str, client: httpx.AsyncClient | None = None):
        self._base = base.rstrip("/")
        self._client = client or httpx.AsyncClient(timeout=15.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def market(self, market_id: str) -> Market:
        resp = await self._client.get(f"{self._base}/markets/{market_id}")
        resp.raise_for_status()
        return self._parse(resp.json())

    async def is_resolved(self, market_id: str) -> bool:
        return (await self.market(market_id)).resolved

    @staticmethod
    def _parse(row: dict) -> Market:
        status = (row.get("umaResolutionStatus") or "").lower()
        resolved = bool(row.get("closed")) and status == "resolved"
        return Market(
            market_id=str(row["id"]),
            question=row.get("question", ""),
            resolved=resolved,
        )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/polymarket/test_gamma_api.py -v`
Expected: 2 passed.

- [ ] **Step 5: Run the full suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all tests pass (config + db + data_api + gamma_api).

- [ ] **Step 6: Commit**

```bash
git add src/pmct/polymarket/gamma_api.py tests/polymarket/test_gamma_api.py
git commit -m "feat: Gamma API client with resolution-status parsing"
```

---

## Self-Review

**Spec coverage (Foundation slice):**
- Config / mode / caps / thresholds → Task 2. ✓
- SQLite data model (all 9 tables incl. `seen_trades`, `watcher_cursor`, `source_trade_id UNIQUE`, `copied_positions` w/ `source_address`+`copy_ratio`) → Task 3. ✓
- Data API read access (leaderboard, activity feed sorted ascending = detection source of truth) → Task 4. ✓
- Gamma resolution status (gate for resolution-aware classification) → Task 5. ✓
- Out of scope for this plan (later plans): discovery, scorer, watcher/classify, notifier/api, executor/lifecycle, CLOB client. Tracked in the 5-plan breakdown.

**Placeholder scan:** No TBD/TODO; every code step has complete code. The endpoint field-name caveats are explicit notes, not placeholders — return types are fully specified so downstream tasks are unaffected if parsing changes.

**Type consistency:** `Trade(trade_id, address, market_id, side, action, size, price, ts)` and `Market(market_id, question, resolved)` and `LeaderboardEntry(address, pnl)` are used identically across tasks and tests. `init_db`/`connect` signatures match the test usage. Schema column names match the spec's data model exactly.
