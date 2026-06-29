# Plan 3: Watcher Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Per tracked account, read the append-only trades feed from a persisted cursor, classify each trade (resolution-aware) into ENTRY / ADD_HELD / PARTIAL_EXIT_HELD / EXIT_HELD or ignore, and persist deduped signals — with snapshot reconciliation as a drift check.

**Architecture:** A pure `classify_trade(trade, ctx)` function holds all detection rules and is exhaustively unit-tested. The watcher orchestrator reconstructs each trade's context from persisted `seen_trades` (source's prior position), `copied_positions` (do we hold it / who owns it), and Gamma resolution status, then emits signals. Dedup is on `source_trade_id`. Builds on Plan 1 (`DataAPI.activity`, `GammaAPI.is_resolved`, store) and Plan 2 (`repo`, tracked set).

**Tech Stack:** Python 3.11+, `aiosqlite`, `pytest`.

---

## File Structure (this plan)

```
src/pmct/
  classify.py            # CREATE: ClassifyContext + classify_trade (pure)
  reconcile.py           # CREATE: reconcile_position (pure drift check)
  watcher.py             # CREATE: run_watcher orchestrator
  store/repo.py          # MODIFY: trade/cursor/signal/copy helpers
tests/
  test_classify.py
  test_reconcile.py
  store/test_repo_watcher.py
  test_watcher.py
```

> **Branch:** `git checkout -b build/watcher` before Task 1.

---

### Task 1: Classification rules (pure)

**Files:**
- Create: `src/pmct/classify.py`
- Test: `tests/test_classify.py`

> **Rules:**
> - `REDEEM`/`MERGE` action, or market resolved → **IGNORE** (lifecycle, not a discretionary trade).
> - `BUY`, source had no prior position → **ENTRY** if notional (`size*price`) ≥ `min_entry_usdc`, else IGNORE.
> - `BUY`, source already had a position → **ADD_HELD** if we hold a copy owned by this source, else IGNORE.
> - `SELL`, we hold a copy owned by this source → **EXIT_HELD** if remaining (`prior - size`) ≤ 0, else **PARTIAL_EXIT_HELD**.
> - `SELL`, we don't hold from this source → IGNORE.

- [ ] **Step 1: Write the failing test**

`tests/test_classify.py`:
```python
from pmct.polymarket.data_api import Trade
from pmct.classify import ClassifyContext, classify_trade


def _trade(action, size=100.0, price=0.5):
    return Trade(trade_id="t1", address="0xSRC", market_id="m1", side="YES",
                 action=action, size=size, price=price, ts="2026-06-30T00:00:00")


def _ctx(**kw):
    base = dict(source_prior_size=0.0, we_hold=False, held_source=None,
                market_resolved=False, min_entry_usdc=500.0)
    base.update(kw)
    return ClassifyContext(**base)


def test_redeem_is_ignored():
    assert classify_trade(_trade("REDEEM"), _ctx()) is None


def test_resolved_market_decrease_is_ignored():
    assert classify_trade(_trade("SELL"), _ctx(market_resolved=True,
                                               we_hold=True, held_source="0xSRC",
                                               source_prior_size=100)) is None


def test_buy_new_position_above_threshold_is_entry():
    # 100 * 0.5 = 50 -> below 500 default; raise size
    assert classify_trade(_trade("BUY", size=2000, price=0.5), _ctx()) == "ENTRY"


def test_buy_new_position_below_threshold_ignored():
    assert classify_trade(_trade("BUY", size=100, price=0.5), _ctx()) is None


def test_buy_add_to_held_copy_is_add_held():
    assert classify_trade(
        _trade("BUY", size=100), _ctx(source_prior_size=500, we_hold=True,
                                      held_source="0xSRC")
    ) == "ADD_HELD"


def test_buy_add_when_not_held_is_ignored():
    assert classify_trade(
        _trade("BUY", size=100), _ctx(source_prior_size=500, we_hold=False)
    ) is None


def test_buy_add_when_held_by_other_source_is_ignored():
    assert classify_trade(
        _trade("BUY", size=100), _ctx(source_prior_size=500, we_hold=True,
                                      held_source="0xOTHER")
    ) is None


def test_sell_partial_of_held_copy():
    assert classify_trade(
        _trade("SELL", size=40), _ctx(source_prior_size=100, we_hold=True,
                                      held_source="0xSRC")
    ) == "PARTIAL_EXIT_HELD"


def test_sell_full_of_held_copy():
    assert classify_trade(
        _trade("SELL", size=100), _ctx(source_prior_size=100, we_hold=True,
                                       held_source="0xSRC")
    ) == "EXIT_HELD"


def test_sell_when_not_held_is_ignored():
    assert classify_trade(
        _trade("SELL", size=40), _ctx(source_prior_size=100, we_hold=False)
    ) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_classify.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.classify'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/classify.py`:
```python
from dataclasses import dataclass

from pmct.polymarket.data_api import Trade

_EPS = 1e-9


@dataclass(frozen=True)
class ClassifyContext:
    source_prior_size: float   # source's position size in this market/side BEFORE this trade
    we_hold: bool              # do we hold a copy of this market/side
    held_source: str | None    # owning source of our copy (if any)
    market_resolved: bool
    min_entry_usdc: float


def classify_trade(trade: Trade, ctx: ClassifyContext) -> str | None:
    """Return signal type or None to ignore. Resolution-aware (see plan)."""
    if trade.action in ("REDEEM", "MERGE") or ctx.market_resolved:
        return None

    owns = ctx.we_hold and ctx.held_source == trade.address

    if trade.action == "BUY":
        if ctx.source_prior_size <= _EPS:
            notional = trade.size * (trade.price or 0.0)
            return "ENTRY" if notional >= ctx.min_entry_usdc else None
        return "ADD_HELD" if owns else None

    if trade.action == "SELL":
        if not owns:
            return None
        remaining = ctx.source_prior_size - trade.size
        return "EXIT_HELD" if remaining <= _EPS else "PARTIAL_EXIT_HELD"

    return None  # SPLIT or unknown actions are not signals
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_classify.py -v`
Expected: 10 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/classify.py tests/test_classify.py
git commit -m "feat: resolution-aware trade classification (pure)"
```

---

### Task 2: Repo helpers — trades, cursor, signals, copies

**Files:**
- Modify: `src/pmct/store/repo.py`
- Test: `tests/store/test_repo_watcher.py`

> **`position_from_trades` sign convention:** BUY/SPLIT add size; SELL/REDEEM/MERGE subtract size. Used to reconstruct the source's prior position from persisted `seen_trades`.

- [ ] **Step 1: Write the failing test**

`tests/store/test_repo_watcher.py`:
```python
from pmct.polymarket.data_api import Trade
from pmct.store.db import init_db, connect
from pmct.store import repo


def _trade(tid, action, size, market="m1", side="YES", addr="0xSRC"):
    return Trade(trade_id=tid, address=addr, market_id=market, side=side,
                 action=action, size=size, price=0.5, ts=f"2026-06-30T00:00:{tid}")


async def test_record_trade_dedups_and_reconstructs_position(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.record_trade(db, _trade("01", "BUY", 100))
        await repo.record_trade(db, _trade("01", "BUY", 100))  # dup id, ignored
        await repo.record_trade(db, _trade("02", "SELL", 30))
        await db.commit()
        size = await repo.position_from_trades(db, "0xSRC", "m1", "YES")
    assert size == 70  # 100 - 30, dup not double-counted


async def test_cursor_round_trip(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        assert await repo.get_cursor(db, "0xSRC") == (None, None)
        await repo.set_cursor(db, "0xSRC", "t05", "2026-06-30T00:00:05")
        await repo.set_cursor(db, "0xSRC", "t09", "2026-06-30T00:00:09")
        await db.commit()
        assert await repo.get_cursor(db, "0xSRC") == ("t09", "2026-06-30T00:00:09")


async def test_insert_signal_dedups_on_source_trade_id(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        first = await repo.insert_signal(
            db, signal_id="sig_t1", type="ENTRY", source_address="0xSRC",
            market_id="m1", side="YES", source_trade_id="t1", source_size=100,
            price=0.5, consensus_n=1, created_at="2026-06-30T00:00:00",
        )
        second = await repo.insert_signal(
            db, signal_id="sig_t1b", type="ENTRY", source_address="0xSRC",
            market_id="m1", side="YES", source_trade_id="t1", source_size=100,
            price=0.5, consensus_n=1, created_at="2026-06-30T00:00:01",
        )
        await db.commit()
        rows = await db.execute_fetchall("SELECT id FROM signals")
    assert first is True and second is False
    assert rows == [("sig_t1",)]


async def test_get_copy_returns_owner_or_none(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        assert await repo.get_copy(db, "m1", "YES") is None
        await db.execute(
            "INSERT INTO copied_positions (market_id, side, source_address, "
            "copy_ratio, shares, size_usdc, entry_price, opened_at, status) "
            "VALUES ('m1','YES','0xSRC',0.1,10,5,0.5,'2026-06-30T00:00:00','open')"
        )
        await db.commit()
        copy = await repo.get_copy(db, "m1", "YES")
    assert copy["source_address"] == "0xSRC" and copy["status"] == "open"


async def test_count_entry_sources(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.insert_signal(
            db, signal_id="s1", type="ENTRY", source_address="0xA",
            market_id="m1", side="YES", source_trade_id="t1", source_size=1,
            price=0.5, consensus_n=1, created_at="2026-06-30T00:00:00")
        await repo.insert_signal(
            db, signal_id="s2", type="ENTRY", source_address="0xB",
            market_id="m1", side="YES", source_trade_id="t2", source_size=1,
            price=0.5, consensus_n=1, created_at="2026-06-30T00:00:01")
        await db.commit()
        n = await repo.count_entry_sources(db, "m1", "YES")
    assert n == 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/store/test_repo_watcher.py -v`
Expected: FAIL with `AttributeError: module 'pmct.store.repo' has no attribute 'record_trade'`.

- [ ] **Step 3: Append to `src/pmct/store/repo.py`**

Add this import at the top of the file (below the existing `import aiosqlite`):
```python
from pmct.polymarket.data_api import Trade
```

Append these functions to the end of the file:
```python
_POSITION_SIGN = {"BUY": 1.0, "SPLIT": 1.0, "SELL": -1.0, "REDEEM": -1.0, "MERGE": -1.0}


async def record_trade(db: aiosqlite.Connection, trade: Trade) -> None:
    await db.execute(
        "INSERT INTO seen_trades (address, trade_id, market_id, side, action, "
        "size, price, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(trade_id) DO NOTHING",
        (trade.address, trade.trade_id, trade.market_id, trade.side,
         trade.action, trade.size, trade.price, trade.ts),
    )


async def position_from_trades(
    db: aiosqlite.Connection, address: str, market_id: str, side: str
) -> float:
    rows = await db.execute_fetchall(
        "SELECT action, size FROM seen_trades "
        "WHERE address = ? AND market_id = ? AND side = ?",
        (address, market_id, side),
    )
    return sum(_POSITION_SIGN.get(action, 0.0) * size for action, size in rows)


async def get_cursor(
    db: aiosqlite.Connection, address: str
) -> tuple[str | None, str | None]:
    rows = await db.execute_fetchall(
        "SELECT last_trade_id, last_ts FROM watcher_cursor WHERE address = ?",
        (address,),
    )
    return (rows[0][0], rows[0][1]) if rows else (None, None)


async def set_cursor(
    db: aiosqlite.Connection, address: str, last_trade_id: str, last_ts: str
) -> None:
    await db.execute(
        "INSERT INTO watcher_cursor (address, last_trade_id, last_ts) "
        "VALUES (?, ?, ?) ON CONFLICT(address) DO UPDATE SET "
        "last_trade_id=excluded.last_trade_id, last_ts=excluded.last_ts",
        (address, last_trade_id, last_ts),
    )


async def insert_signal(
    db: aiosqlite.Connection, *, signal_id: str, type: str, source_address: str,
    market_id: str, side: str, source_trade_id: str, source_size: float,
    price: float | None, consensus_n: int, created_at: str,
) -> bool:
    """Insert a pending signal. Returns True if inserted, False if deduped."""
    cur = await db.execute(
        "INSERT INTO signals (id, type, source_address, market_id, side, "
        "source_trade_id, source_size, price, consensus_n, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?) "
        "ON CONFLICT(source_trade_id) DO NOTHING",
        (signal_id, type, source_address, market_id, side, source_trade_id,
         source_size, price, consensus_n, created_at),
    )
    return cur.rowcount == 1


async def get_copy(
    db: aiosqlite.Connection, market_id: str, side: str
) -> dict | None:
    rows = await db.execute_fetchall(
        "SELECT source_address, status FROM copied_positions "
        "WHERE market_id = ? AND side = ?",
        (market_id, side),
    )
    if not rows:
        return None
    return {"source_address": rows[0][0], "status": rows[0][1]}


async def count_entry_sources(
    db: aiosqlite.Connection, market_id: str, side: str
) -> int:
    rows = await db.execute_fetchall(
        "SELECT COUNT(DISTINCT source_address) FROM signals "
        "WHERE type = 'ENTRY' AND status != 'rejected' "
        "AND market_id = ? AND side = ?",
        (market_id, side),
    )
    return rows[0][0]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/store/test_repo_watcher.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/store/repo.py tests/store/test_repo_watcher.py
git commit -m "feat: repo helpers for trades, cursor, signals, copies"
```

---

### Task 3: Reconciliation (pure drift check)

**Files:**
- Create: `src/pmct/reconcile.py`
- Test: `tests/test_reconcile.py`

> Reconciliation compares the position reconstructed from the trades feed against the venue snapshot. A mismatch beyond tolerance means we missed feed events → caller logs/warns and re-pulls. It never emits trade signals.

- [ ] **Step 1: Write the failing test**

`tests/test_reconcile.py`:
```python
from pmct.reconcile import reconcile_position


def test_within_tolerance_is_ok():
    assert reconcile_position(reconstructed=100.0, snapshot=100.05,
                              tolerance=0.1) is True


def test_beyond_tolerance_is_drift():
    assert reconcile_position(reconstructed=100.0, snapshot=120.0,
                              tolerance=0.1) is False


def test_exact_match_is_ok():
    assert reconcile_position(reconstructed=0.0, snapshot=0.0,
                              tolerance=0.1) is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_reconcile.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.reconcile'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/reconcile.py`:
```python
def reconcile_position(
    reconstructed: float, snapshot: float, tolerance: float
) -> bool:
    """True if feed-reconstructed position matches the snapshot within tolerance.

    tolerance is a fraction of the snapshot magnitude (with a small absolute
    floor so a zero snapshot still tolerates tiny reconstructed noise).
    """
    allowed = max(abs(snapshot) * tolerance, 1e-6)
    return abs(reconstructed - snapshot) <= allowed
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_reconcile.py -v`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add src/pmct/reconcile.py tests/test_reconcile.py
git commit -m "feat: position reconciliation drift check (pure)"
```

---

### Task 4: Watcher orchestrator

**Files:**
- Create: `src/pmct/watcher.py`
- Test: `tests/test_watcher.py`

> For each tracked account: read activity since cursor (ascending), and for each trade — reconstruct the source's prior position from `seen_trades` BEFORE recording the trade, look up whether we hold a copy and who owns it, fetch market resolution, classify, insert a deduped signal (ENTRY signals carry a consensus count), then advance the cursor. Signal id is `sig_<trade_id>` (deterministic, unique, dedup-friendly).

- [ ] **Step 1: Write the failing test**

`tests/test_watcher.py`:
```python
from pmct.polymarket.data_api import Trade
from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.watcher import run_watcher


class FakeData:
    def __init__(self, by_addr):
        self._by_addr = by_addr

    async def activity(self, address, since=None):
        trades = self._by_addr.get(address, [])
        if since is not None:
            trades = [t for t in trades if t.ts > since]
        return sorted(trades, key=lambda t: (t.ts, t.trade_id))


class FakeGamma:
    def __init__(self, resolved=None):
        self._resolved = resolved or {}

    async def is_resolved(self, market_id):
        return self._resolved.get(market_id, False)


def _t(tid, action, size, addr="0xSRC", market="m1", side="YES", ts=None):
    return Trade(trade_id=tid, address=addr, market_id=market, side=side,
                 action=action, size=size, price=0.5,
                 ts=ts or f"2026-06-30T00:00:{tid}")


async def test_watcher_emits_entry_for_large_new_buy(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    data = FakeData({"0xSRC": [_t("01", "BUY", 2000)]})   # 2000*0.5 = $1000
    gamma = FakeGamma()
    async with connect(db_path) as db:
        await run_watcher(data, gamma, db, tracked=["0xSRC"],
                          min_entry_usdc=500.0, now="2026-06-30T01:00:00")
        await db.commit()
        rows = await db.execute_fetchall(
            "SELECT id, type, consensus_n FROM signals")
        cursor = await repo.get_cursor(db, "0xSRC")
    assert rows == [("sig_01", "ENTRY", 1)]
    assert cursor == ("01", "2026-06-30T00:00:01")


async def test_watcher_ignores_small_buy_and_resolved(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    data = FakeData({"0xSRC": [_t("01", "BUY", 100),                 # $50 < 500
                               _t("02", "SELL", 50, market="mR")]})  # resolved mkt
    gamma = FakeGamma(resolved={"mR": True})
    async with connect(db_path) as db:
        await run_watcher(data, gamma, db, tracked=["0xSRC"],
                          min_entry_usdc=500.0, now="2026-06-30T01:00:00")
        await db.commit()
        rows = await db.execute_fetchall("SELECT id FROM signals")
    assert rows == []


async def test_watcher_emits_exit_for_held_copy(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    # source bought 100 earlier (seeded), we hold a copy owned by 0xSRC, now sells all
    async with connect(db_path) as db:
        await repo.record_trade(db, _t("01", "BUY", 100))
        await db.execute(
            "INSERT INTO copied_positions (market_id, side, source_address, "
            "copy_ratio, shares, size_usdc, entry_price, opened_at, status) "
            "VALUES ('m1','YES','0xSRC',0.1,10,5,0.5,'2026-06-30T00:00:00','open')")
        await repo.set_cursor(db, "0xSRC", "01", "2026-06-30T00:00:01")
        await db.commit()
        data = FakeData({"0xSRC": [_t("01", "BUY", 100),
                                   _t("02", "SELL", 100)]})
        await run_watcher(data, FakeGamma(), db, tracked=["0xSRC"],
                          min_entry_usdc=500.0, now="2026-06-30T01:00:00")
        await db.commit()
        rows = await db.execute_fetchall("SELECT id, type FROM signals")
    assert rows == [("sig_02", "EXIT_HELD")]


async def test_watcher_is_idempotent_on_replay(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    data = FakeData({"0xSRC": [_t("01", "BUY", 2000)]})
    async with connect(db_path) as db:
        await run_watcher(data, FakeGamma(), db, tracked=["0xSRC"],
                          min_entry_usdc=500.0, now="2026-06-30T01:00:00")
        await db.commit()
        # replay from scratch (cursor advanced, since-filter yields nothing new)
        await run_watcher(data, FakeGamma(), db, tracked=["0xSRC"],
                          min_entry_usdc=500.0, now="2026-06-30T02:00:00")
        await db.commit()
        rows = await db.execute_fetchall("SELECT id FROM signals")
    assert rows == [("sig_01",)]  # exactly one, not duplicated
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_watcher.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.watcher'`.

- [ ] **Step 3: Write minimal implementation**

`src/pmct/watcher.py`:
```python
import aiosqlite

from pmct.classify import ClassifyContext, classify_trade
from pmct.store import repo


async def run_watcher(
    data_api, gamma_api, db: aiosqlite.Connection, *, tracked: list[str],
    min_entry_usdc: float, now: str,
) -> None:
    """One watch cycle over all tracked accounts. Emits deduped signals."""
    for address in tracked:
        _last_id, last_ts = await repo.get_cursor(db, address)
        trades = await data_api.activity(address, since=last_ts)
        for trade in trades:
            # prior position is reconstructed from already-persisted trades,
            # BEFORE recording this one.
            prior = await repo.position_from_trades(
                db, trade.address, trade.market_id, trade.side
            )
            await repo.record_trade(db, trade)

            resolved = await gamma_api.is_resolved(trade.market_id)
            copy = await repo.get_copy(db, trade.market_id, trade.side)
            ctx = ClassifyContext(
                source_prior_size=prior,
                we_hold=copy is not None,
                held_source=copy["source_address"] if copy else None,
                market_resolved=resolved,
                min_entry_usdc=min_entry_usdc,
            )
            signal_type = classify_trade(trade, ctx)
            if signal_type is not None:
                consensus = 0
                if signal_type == "ENTRY":
                    consensus = await repo.count_entry_sources(
                        db, trade.market_id, trade.side
                    ) + 1
                await repo.insert_signal(
                    db, signal_id=f"sig_{trade.trade_id}", type=signal_type,
                    source_address=trade.address, market_id=trade.market_id,
                    side=trade.side, source_trade_id=trade.trade_id,
                    source_size=trade.size, price=trade.price,
                    consensus_n=consensus, created_at=now,
                )
            await repo.set_cursor(db, address, trade.trade_id, trade.ts)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_watcher.py -v`
Expected: 4 passed.

- [ ] **Step 5: Run the full suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all tests pass (Plans 1–3).

- [ ] **Step 6: Commit**

```bash
git add src/pmct/watcher.py tests/test_watcher.py
git commit -m "feat: watcher orchestrator (trades-feed detection -> deduped signals)"
```

---

## Self-Review

**Spec coverage (Watcher slice):**
- Trades feed as detection source of truth, cursor-driven, replay-safe → Task 2 (cursor + dedup) + Task 4. ✓
- Resolution-aware classification (REDEEM/MERGE/resolved → ignore) → Task 1 + wired via Gamma in Task 4. ✓
- Signal types ENTRY/ADD_HELD/PARTIAL_EXIT_HELD/EXIT_HELD with owning-source gating → Task 1. ✓
- Dedup on `source_trade_id` → Task 2 `insert_signal` + Task 4 idempotency test. ✓
- Provenance (adjustments only for owning source) → Task 1 `owns` check + `get_copy`. ✓
- Consensus count on ENTRY → Task 2 `count_entry_sources` + Task 4. ✓
- Reconciliation drift check → Task 3 (wiring of periodic snapshot fetch + warn is deferred to the orchestration/main plan; the pure check + repo `position_from_trades` exist now). ✓
- Out of scope here (later plans): notifier/ntfy, approval api/dashboard, executor/lifecycle.

**Placeholder scan:** No TBD/TODO; all code steps complete. Reconciliation's periodic-fetch wiring is explicitly deferred to the main/orchestration plan, not left vague — the testable unit is delivered.

**Type consistency:** `ClassifyContext(source_prior_size, we_hold, held_source, market_resolved, min_entry_usdc)` and `classify_trade(trade, ctx) -> str | None` used identically in Tasks 1 & 4. `repo.record_trade/position_from_trades/get_cursor/set_cursor/insert_signal/get_copy/count_entry_sources` signatures match call sites in Task 4. `insert_signal` returns `bool` (used by dedup test). Signal id format `sig_<trade_id>` consistent across Task 4 code and tests.
