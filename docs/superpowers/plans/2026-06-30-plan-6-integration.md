# Plan 6: Integration / Service Wiring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Wire the tested subsystems into a runnable service — a token-id→book provider, nonce generation + ntfy dispatch for new signals, an approved-signal execution pump, a single orchestration tick, and a `python -m pmct` entrypoint that schedules the tick and serves the dashboard.

**Architecture:** Each piece of glue is a small testable function with dependencies injected. A pure-ish `run_once()` tick chains watcher → notify-dispatch → execute-pump → lifecycle and is integration-tested end to end with fakes. The `__main__` entrypoint builds real clients and runs the tick on intervals alongside uvicorn; the infinite loop/serving is not unit-tested (documented). Builds on Plans 1–5.

**Tech Stack:** Python 3.11+, `httpx`, `respx`, `aiosqlite`, `fastapi`/`uvicorn`, `pytest`; `secrets` for nonces, `datetime` for timestamps.

---

## File Structure (this plan)

```
src/pmct/
  polymarket/gamma_api.py   # MODIFY: add token_id(market_id, side)
  bookprovider.py           # CREATE: make_get_book(gamma, clob)
  dispatch.py               # CREATE: dispatch_pending (nonce + notify)
  pump.py                   # CREATE: pump_approved
  refresh.py                # CREATE: refresh_tracked (discovery + scorer)
  service.py                # CREATE: run_once tick
  store/repo.py             # MODIFY: list_pending_unnotified, list_approved
  __main__.py               # CREATE: entrypoint (build clients, schedule, serve)
tests/
  polymarket/test_gamma_token.py
  test_dispatch.py
  test_pump.py
  test_service.py
```

> **Branch:** `git checkout -b build/integration` before Task 1.

---

### Task 1: Gamma token-id + book provider

**Files:**
- Modify: `src/pmct/polymarket/gamma_api.py`
- Create: `src/pmct/bookprovider.py`
- Test: `tests/polymarket/test_gamma_token.py`

> A market exposes parallel `outcomes` and `clobTokenIds` arrays; the token id for a side is `clobTokenIds[outcomes.index(side)]`. The book provider maps `(market_id, side)` → CLOB book via that token id.

- [ ] **Step 1: Write the failing test**

`tests/polymarket/test_gamma_token.py`:
```python
import httpx
import respx

from pmct.polymarket.gamma_api import GammaAPI
from pmct.bookprovider import make_get_book


@respx.mock
async def test_token_id_maps_side_to_clob_token():
    respx.get("https://gamma-api.polymarket.com/markets/m1").mock(
        return_value=httpx.Response(200, json={
            "id": "m1", "question": "Q", "closed": False,
            "umaResolutionStatus": "",
            "outcomes": ["Yes", "No"],
            "clobTokenIds": ["tokYES", "tokNO"],
        })
    )
    api = GammaAPI(base="https://gamma-api.polymarket.com")
    assert await api.token_id("m1", "No") == "tokNO"
    await api.aclose()


async def test_make_get_book_uses_token_id():
    class FakeGamma:
        async def token_id(self, market_id, side):
            return f"tok-{market_id}-{side}"

    class FakeClob:
        def __init__(self):
            self.seen = None

        async def book(self, token_id):
            self.seen = token_id
            return {"asks": [(0.5, 10.0)], "bids": [(0.49, 10.0)]}

    clob = FakeClob()
    get_book = make_get_book(FakeGamma(), clob)
    book = await get_book("m1", "YES")
    assert clob.seen == "tok-m1-YES"
    assert book["asks"] == [(0.5, 10.0)]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/polymarket/test_gamma_token.py -v`
Expected: FAIL with `AttributeError: 'GammaAPI' object has no attribute 'token_id'` (and missing `bookprovider`).

- [ ] **Step 3: Add `token_id` to `src/pmct/polymarket/gamma_api.py`**

Add this method inside the `GammaAPI` class (after `is_resolved`):
```python
    async def token_id(self, market_id: str, side: str) -> str:
        resp = await self._client.get(f"{self._base}/markets/{market_id}")
        resp.raise_for_status()
        row = resp.json()
        outcomes = row["outcomes"]
        token_ids = row["clobTokenIds"]
        return token_ids[outcomes.index(side)]
```

- [ ] **Step 4: Write `src/pmct/bookprovider.py`**

```python
def make_get_book(gamma_api, clob_api):
    """Return an async get_book(market_id, side) -> book dict."""
    async def get_book(market_id: str, side: str) -> dict:
        token_id = await gamma_api.token_id(market_id, side)
        return await clob_api.book(token_id)

    return get_book
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/polymarket/test_gamma_token.py -v`
Expected: 2 passed.

- [ ] **Step 6: Commit**

```bash
git add src/pmct/polymarket/gamma_api.py src/pmct/bookprovider.py tests/polymarket/test_gamma_token.py
git commit -m "feat: Gamma token-id lookup + CLOB book provider"
```

---

### Task 2: Notify dispatch + repo queues

**Files:**
- Modify: `src/pmct/store/repo.py`
- Create: `src/pmct/dispatch.py`
- Test: `tests/test_dispatch.py`

> A pending signal with no nonce yet is "un-notified". Dispatch assigns a nonce, persists it, and sends the ntfy push via an injected `send(signal, nonce)` coroutine. The nonce both authenticates callbacks and marks the signal as notified (so it is not re-sent).

- [ ] **Step 1: Write the failing test**

`tests/test_dispatch.py`:
```python
from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.dispatch import dispatch_pending


async def test_dispatch_sets_nonce_notifies_once(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    sent = []

    async def fake_send(signal, nonce):
        sent.append((signal["id"], nonce))

    async with connect(db_path) as db:
        await repo.insert_signal(
            db, signal_id="sig_1", type="ENTRY", source_address="0xS",
            market_id="m1", side="YES", source_trade_id="t1", source_size=100,
            price=0.5, consensus_n=1, created_at="2026-06-30T00:00:00")
        await db.commit()
        n1 = await dispatch_pending(db, send=fake_send,
                                    make_nonce=lambda: "N1", now="x")
        await db.commit()
        # second pass: signal now has a nonce, so it is not re-sent
        n2 = await dispatch_pending(db, send=fake_send,
                                    make_nonce=lambda: "N2", now="x")
        await db.commit()
        sig = await repo.get_signal(db, "sig_1")
    assert n1 == 1 and n2 == 0
    assert sent == [("sig_1", "N1")]
    assert sig["nonce"] == "N1"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_dispatch.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.dispatch'`.

- [ ] **Step 3: Append repo queue helpers to `src/pmct/store/repo.py`**

```python
async def list_pending_unnotified(db: aiosqlite.Connection) -> list[dict]:
    rows = await db.execute_fetchall(
        f"SELECT {_SIGNAL_COLUMNS} FROM signals "
        "WHERE status = 'pending' AND nonce IS NULL ORDER BY created_at"
    )
    return [_signal_row_to_dict(r) for r in rows]


async def list_approved(db: aiosqlite.Connection) -> list[dict]:
    rows = await db.execute_fetchall(
        f"SELECT {_SIGNAL_COLUMNS} FROM signals WHERE status = 'approved' "
        "ORDER BY created_at"
    )
    return [_signal_row_to_dict(r) for r in rows]
```

- [ ] **Step 4: Write `src/pmct/dispatch.py`**

```python
import aiosqlite

from pmct.store import repo


async def dispatch_pending(
    db: aiosqlite.Connection, *, send, make_nonce, now: str
) -> int:
    """Assign a nonce and notify each un-notified pending signal.

    `send(signal_dict, nonce)` is an injected coroutine (real wiring posts to
    ntfy). Returns the number of signals dispatched.
    """
    pending = await repo.list_pending_unnotified(db)
    for signal in pending:
        nonce = make_nonce()
        await repo.set_nonce(db, signal["id"], nonce)
        await send(signal, nonce)
    return len(pending)
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_dispatch.py -v`
Expected: 1 passed.

- [ ] **Step 6: Commit**

```bash
git add src/pmct/store/repo.py src/pmct/dispatch.py tests/test_dispatch.py
git commit -m "feat: notify dispatch (nonce assign + send) + signal queues"
```

---

### Task 3: Execution pump + tracked refresh

**Files:**
- Create: `src/pmct/pump.py`
- Create: `src/pmct/refresh.py`
- Test: `tests/test_pump.py`

- [ ] **Step 1: Write the failing test**

`tests/test_pump.py`:
```python
from datetime import datetime

from pmct.polymarket.data_api import Position
from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.placer import PaperPlacer
from pmct.pump import pump_approved
from pmct.refresh import refresh_tracked


class Settings:
    mode = "paper"
    default_copy_usdc = 50.0
    max_slippage_bps = 500
    max_per_trade_usdc = 50.0
    max_daily_usdc = 200.0
    max_open_positions = 10
    min_entry_source_usdc = 500.0
    consensus_n = 2
    scorer_min_resolved = 20
    scorer_min_roi = 0.0
    scorer_window_days = 90
    large_trade_min_usdc = 1000.0


async def test_pump_executes_all_approved(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)

    async def get_book(market_id, side):
        return {"asks": [(0.5, 1000.0)], "bids": [(0.49, 1000.0)]}

    async with connect(db_path) as db:
        await repo.insert_signal(
            db, signal_id="sig_1", type="ENTRY", source_address="0xS",
            market_id="m1", side="YES", source_trade_id="t1", source_size=100,
            price=0.5, consensus_n=1, created_at="2026-06-30T00:00:00")
        await repo.set_nonce(db, "sig_1", "N")
        await repo.approve_signal(db, "sig_1", "N", override_usdc=50.0)
        await db.commit()
        n = await pump_approved(db, settings=Settings(), placer=PaperPlacer(),
                                get_book=get_book, now="2026-06-30T01:00:00")
        await db.commit()
        sig = await repo.get_signal(db, "sig_1")
    assert n == 1
    assert sig["status"] == "executed"


class FakeData:
    async def leaderboard(self, limit=100):
        from pmct.polymarket.data_api import LeaderboardEntry
        return [LeaderboardEntry(address="0xGOOD", pnl=1.0)]

    async def large_trades(self, min_usdc, limit=500):
        return []

    async def positions(self, address):
        return [Position(market_id=f"g{i}", side="YES", cost_usdc=100,
                         realized_pnl=10, resolved=True,
                         resolved_at="2026-06-25T00:00:00") for i in range(25)]


async def test_refresh_tracked_populates_tracked(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        tracked = await refresh_tracked(
            FakeData(), db, settings=Settings(),
            now=datetime(2026, 6, 30), now_iso="2026-06-30T00:00:00")
        await db.commit()
        active = await repo.get_tracked(db)
    assert tracked == ["0xGOOD"]
    assert active == ["0xGOOD"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_pump.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.pump'`.

- [ ] **Step 3: Write `src/pmct/pump.py`**

```python
import aiosqlite

from pmct.executor import execute_signal
from pmct.store import repo


async def pump_approved(
    db: aiosqlite.Connection, *, settings, placer, get_book, now: str
) -> int:
    """Execute every approved signal. Returns the number processed."""
    approved = await repo.list_approved(db)
    for signal in approved:
        await execute_signal(
            db, signal["id"], settings=settings, placer=placer,
            get_book=get_book, now=now,
        )
    return len(approved)
```

- [ ] **Step 4: Write `src/pmct/refresh.py`**

```python
from datetime import datetime

import aiosqlite

from pmct.discovery import discover_candidates
from pmct.scorer import run_scorer


async def refresh_tracked(
    data_api, db: aiosqlite.Connection, *, settings, now: datetime, now_iso: str
) -> list[str]:
    """Discover candidates then score/rank them into the tracked set."""
    candidates = await discover_candidates(
        data_api, db,
        large_trade_min_usdc=getattr(settings, "large_trade_min_usdc", 1000.0),
        limit=100, now=now_iso,
    )
    return await run_scorer(
        data_api, db, candidates=candidates,
        min_resolved=settings.scorer_min_resolved,
        min_roi=settings.scorer_min_roi,
        window_days=settings.scorer_window_days,
        now=now, scored_at=now_iso,
    )
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_pump.py -v`
Expected: 2 passed.

- [ ] **Step 6: Commit**

```bash
git add src/pmct/pump.py src/pmct/refresh.py tests/test_pump.py
git commit -m "feat: execution pump + tracked-set refresh (discovery+scorer)"
```

---

### Task 4: Orchestration tick + entrypoint

**Files:**
- Create: `src/pmct/service.py`
- Create: `src/pmct/__main__.py`
- Test: `tests/test_service.py`

> `run_once` is one full tick: watch → dispatch notifications → execute approved → lifecycle. The entrypoint builds real clients and runs `run_once` on an interval alongside uvicorn; that loop is not unit-tested.

- [ ] **Step 1: Write the failing test**

`tests/test_service.py`:
```python
from pmct.polymarket.data_api import Trade
from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.placer import PaperPlacer
from pmct.service import run_once


class Settings:
    mode = "paper"
    default_copy_usdc = 50.0
    max_slippage_bps = 500
    max_per_trade_usdc = 50.0
    max_daily_usdc = 200.0
    max_open_positions = 10
    min_entry_source_usdc = 500.0


class FakeData:
    async def activity(self, address, since=None):
        trades = [Trade(trade_id="01", address=address, market_id="m1",
                        side="YES", action="BUY", size=2000, price=0.5,
                        ts="2026-06-30T00:00:01")]
        if since is not None:
            trades = [t for t in trades if t.ts > since]
        return trades


class FakeGamma:
    async def is_resolved(self, market_id):
        return False


async def _get_book(market_id, side):
    return {"asks": [(0.5, 10000.0)], "bids": [(0.49, 10000.0)]}


async def test_run_once_detects_notifies_then_executes_after_approval(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    sent = []

    async def send(signal, nonce):
        sent.append((signal["id"], nonce))

    async with connect(db_path) as db:
        await repo.replace_tracked(db, ["0xSRC"], "2026-06-30T00:00:00")
        await db.commit()

        # tick 1: watcher creates ENTRY signal, dispatch notifies it, nothing executes
        await run_once(db, data_api=FakeData(), gamma_api=FakeGamma(),
                       settings=Settings(), placer=PaperPlacer(),
                       get_book=_get_book, send=send, make_nonce=lambda: "N",
                       now="2026-06-30T01:00:00")
        await db.commit()
        sig = await repo.get_signal(db, "sig_01")
        assert sig["status"] == "pending" and sig["nonce"] == "N"
        assert sent == [("sig_01", "N")]

        # user approves
        await repo.approve_signal(db, "sig_01", "N", override_usdc=50.0)
        await db.commit()

        # tick 2: pump executes the approved signal, opens the copy
        await run_once(db, data_api=FakeData(), gamma_api=FakeGamma(),
                       settings=Settings(), placer=PaperPlacer(),
                       get_book=_get_book, send=send, make_nonce=lambda: "N2",
                       now="2026-06-30T02:00:00")
        await db.commit()
        sig2 = await repo.get_signal(db, "sig_01")
        copy = await repo.get_copy_full(db, "m1", "YES")
    assert sig2["status"] == "executed"
    assert copy["shares"] == 100.0 and copy["status"] == "open"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_service.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.service'`.

- [ ] **Step 3: Write `src/pmct/service.py`**

```python
import aiosqlite

from pmct.watcher import run_watcher
from pmct.dispatch import dispatch_pending
from pmct.pump import pump_approved
from pmct.lifecycle import run_lifecycle
from pmct.store import repo


async def run_once(
    db: aiosqlite.Connection, *, data_api, gamma_api, settings, placer,
    get_book, send, make_nonce, now: str,
) -> None:
    """One orchestration tick: watch -> notify -> execute approved -> lifecycle."""
    tracked = await repo.get_tracked(db)
    await run_watcher(
        data_api, gamma_api, db, tracked=tracked,
        min_entry_usdc=settings.min_entry_source_usdc, now=now,
    )
    await dispatch_pending(db, send=send, make_nonce=make_nonce, now=now)
    await pump_approved(
        db, settings=settings, placer=placer, get_book=get_book, now=now
    )
    await run_lifecycle(db, gamma_api, mode=settings.mode, now=now)
```

- [ ] **Step 4: Write `src/pmct/__main__.py`**

```python
import asyncio
import secrets
from datetime import datetime, timezone

import httpx
import uvicorn

from pmct.api import create_app
from pmct.bookprovider import make_get_book
from pmct.config import Settings
from pmct.notifier import notify
from pmct.placer import PaperPlacer, LivePlacer
from pmct.polymarket.clob import ClobAPI
from pmct.polymarket.data_api import DataAPI
from pmct.polymarket.gamma_api import GammaAPI
from pmct.refresh import refresh_tracked
from pmct.service import run_once
from pmct.store.db import connect, init_db

WATCH_INTERVAL_S = 30
REFRESH_INTERVAL_S = 24 * 3600


def _now_iso() -> str:  # pragma: no cover - trivial clock
    return datetime.now(timezone.utc).isoformat()


async def _scheduler(settings: Settings):  # pragma: no cover - long-running loop
    data = DataAPI(settings.data_api_base)
    gamma = GammaAPI(settings.gamma_api_base)
    clob = ClobAPI(settings.clob_api_base)
    get_book = make_get_book(gamma, clob)
    placer = (
        LivePlacer(settings.private_key, settings.clob_api_base)
        if settings.mode == "live"
        else PaperPlacer()
    )

    async def send(signal, nonce):
        async with httpx.AsyncClient(timeout=15.0) as client:
            await notify(
                client, signal, ntfy_base=settings.ntfy_base,
                topic=settings.ntfy_topic, token=settings.ntfy_token,
                public_base_url=settings.public_base_url, nonce=nonce,
            )

    last_refresh = 0.0
    elapsed = REFRESH_INTERVAL_S  # force a refresh on first tick
    while True:
        now = _now_iso()
        async with connect(settings.db_path) as db:
            if elapsed >= REFRESH_INTERVAL_S:
                await refresh_tracked(
                    data, db, settings=settings,
                    now=datetime.now(timezone.utc), now_iso=now,
                )
                elapsed = 0.0
            await run_once(
                db, data_api=data, gamma_api=gamma, settings=settings,
                placer=placer, get_book=get_book, send=send,
                make_nonce=lambda: secrets.token_urlsafe(16), now=now,
            )
            await db.commit()
        await asyncio.sleep(WATCH_INTERVAL_S)
        elapsed += WATCH_INTERVAL_S


async def _main():  # pragma: no cover - process entrypoint
    settings = Settings()
    await init_db(settings.db_path)
    config = uvicorn.Config(
        create_app(settings.db_path), host="127.0.0.1", port=8000,
        log_level="info",
    )
    server = uvicorn.Server(config)
    await asyncio.gather(server.serve(), _scheduler(settings))


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(_main())
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_service.py -v`
Expected: 1 passed.

- [ ] **Step 6: Verify the entrypoint imports cleanly**

Run: `.venv/Scripts/python -c "import pmct.__main__; print('entrypoint import ok')"`
Expected: prints `entrypoint import ok` (no import errors).

- [ ] **Step 7: Run the full suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all tests pass (Plans 1–6).

- [ ] **Step 8: Commit**

```bash
git add src/pmct/service.py src/pmct/__main__.py tests/test_service.py
git commit -m "feat: run_once orchestration tick + python -m pmct entrypoint"
```

---

## Self-Review

**Spec coverage (Integration slice):**
- Real `get_book` provider (Gamma `clobTokenIds` → CLOB book) → Task 1. ✓
- Nonce generation + `notify()` on new signals → Task 2 (`dispatch_pending`) + entrypoint `send`. ✓
- Approved-signal execution → Task 3 (`pump_approved`). ✓
- Discovery+scorer scheduling (tracked refresh) → Task 3 (`refresh_tracked`) + entrypoint cadence. ✓
- Single async service: tick loop + FastAPI dashboard served together → Task 4 (`run_once` + `__main__`). ✓
- Paper default / live placer selection by `MODE` → entrypoint. ✓
- **Deliberately deferred (documented, not silently dropped):** periodic snapshot reconciliation wiring — the pure `reconcile_position` (Plan 3) exists, but full wiring needs a current-share-size field on `DataAPI.positions`, which is a follow-up; and the `LivePlacer` submission body, which requires a funded account to verify against `py-clob-client`. Both are isolated and tracked.

**Placeholder scan:** No TBD/TODO. The `__main__` loop and `LivePlacer` body are marked `pragma: no cover` deliberately (process entrypoint / requires funded account), not vague — `run_once` and all glue are fully tested.

**Type consistency:** `make_get_book` returns `get_book(market_id, side) -> book` matching the executor/pump signature. `dispatch_pending(db, *, send, make_nonce, now)` and `send(signal, nonce)` consistent across Task 2 and Task 4. `pump_approved(db, *, settings, placer, get_book, now)` and `run_once(...)` signatures match the entrypoint call. `refresh_tracked` returns `list[str]` (tracked addresses) like `run_scorer`. `GammaAPI.token_id(market_id, side) -> str` consumed by `make_get_book`.
