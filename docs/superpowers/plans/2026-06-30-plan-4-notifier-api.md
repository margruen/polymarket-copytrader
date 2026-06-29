# Plan 4: Notifier + Approval API Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Push each pending signal to ntfy with nonce-authenticated Approve/Reject actions, and serve a FastAPI app that handles those callbacks atomically (no double-execute) plus a local dashboard with a kill-switch.

**Architecture:** Pure request-builders are unit-tested; the FastAPI app opens a short-lived `aiosqlite` connection per request via Plan 1's `connect()`. Approval/reject use conditional `UPDATE ... WHERE status='pending'` guarded by a stored per-signal nonce. A tiny `app_state` key/value table holds the kill-switch flag. Builds on Plans 1–3.

**Tech Stack:** Python 3.11+, `fastapi`, `uvicorn`, `httpx`, `respx`, `aiosqlite`, `pytest`.

---

## File Structure (this plan)

```
src/pmct/
  config.py                  # MODIFY: add public_base_url
  store/schema.sql           # MODIFY: add app_state table
  store/repo.py              # MODIFY: signal nonce/approve/reject/get/list + halted flag
  notifier.py                # CREATE: build_ntfy_request (pure) + notify()
  api.py                     # CREATE: FastAPI app (callbacks + dashboard + control)
tests/
  store/test_repo_approval.py
  test_notifier.py
  test_api.py
pyproject.toml               # MODIFY: add fastapi + uvicorn deps
```

> **Branch:** `git checkout -b build/notifier-api` before Task 1.

---

### Task 1: Approval repo helpers + kill-switch state

**Files:**
- Modify: `src/pmct/store/schema.sql` (add `app_state`)
- Modify: `src/pmct/store/repo.py`
- Test: `tests/store/test_repo_approval.py`

- [ ] **Step 1: Write the failing test**

`tests/store/test_repo_approval.py`:
```python
from pmct.store.db import init_db, connect
from pmct.store import repo


async def _seed_pending(db, signal_id="sig_1", nonce="N1"):
    await repo.insert_signal(
        db, signal_id=signal_id, type="ENTRY", source_address="0xSRC",
        market_id="m1", side="YES", source_trade_id=signal_id + "_t",
        source_size=100, price=0.5, consensus_n=1,
        created_at="2026-06-30T00:00:00")
    await repo.set_nonce(db, signal_id, nonce)


async def test_approve_with_good_nonce_then_double_is_already_handled(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await _seed_pending(db)
        r1 = await repo.approve_signal(db, "sig_1", "N1", override_usdc=25.0)
        r2 = await repo.approve_signal(db, "sig_1", "N1")
        await db.commit()
        row = await db.execute_fetchall(
            "SELECT status, proposed_size_usdc FROM signals WHERE id='sig_1'")
    assert r1 == "approved"
    assert r2 == "already_handled"
    assert row == [("approved", 25.0)]


async def test_approve_with_bad_nonce_rejected(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await _seed_pending(db)
        r = await repo.approve_signal(db, "sig_1", "WRONG")
        await db.commit()
        row = await db.execute_fetchall(
            "SELECT status FROM signals WHERE id='sig_1'")
    assert r == "bad_nonce"
    assert row == [("pending",)]


async def test_approve_unknown_is_not_found(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        assert await repo.approve_signal(db, "nope", "N1") == "not_found"


async def test_reject_sets_status(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await _seed_pending(db)
        r = await repo.reject_signal(db, "sig_1", "N1")
        await db.commit()
        row = await db.execute_fetchall(
            "SELECT status FROM signals WHERE id='sig_1'")
    assert r == "rejected"
    assert row == [("rejected",)]


async def test_halted_flag_round_trip(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        assert await repo.get_halted(db) is False
        await repo.set_halted(db, True)
        await db.commit()
        assert await repo.get_halted(db) is True
        await repo.set_halted(db, False)
        await db.commit()
        assert await repo.get_halted(db) is False


async def test_list_pending_and_get_signal(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await _seed_pending(db, "sig_1", "N1")
        await _seed_pending(db, "sig_2", "N2")
        await repo.reject_signal(db, "sig_2", "N2")
        await db.commit()
        pending = await repo.list_pending(db)
        one = await repo.get_signal(db, "sig_1")
    assert [s["id"] for s in pending] == ["sig_1"]
    assert one["type"] == "ENTRY" and one["status"] == "pending"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/store/test_repo_approval.py -v`
Expected: FAIL with `AttributeError: module 'pmct.store.repo' has no attribute 'set_nonce'`.

- [ ] **Step 3: Add the `app_state` table to `src/pmct/store/schema.sql`**

Append to the end of the file:
```sql

CREATE TABLE IF NOT EXISTS app_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
```

- [ ] **Step 4: Append helpers to `src/pmct/store/repo.py`**

Append to the end of the file:
```python
_SIGNAL_COLUMNS = (
    "id, type, source_address, market_id, side, source_trade_id, source_size, "
    "price, consensus_n, proposed_shares, proposed_size_usdc, nonce, status, "
    "created_at"
)


def _signal_row_to_dict(row) -> dict:
    keys = [c.strip() for c in _SIGNAL_COLUMNS.split(",")]
    return dict(zip(keys, row))


async def set_nonce(db: aiosqlite.Connection, signal_id: str, nonce: str) -> None:
    await db.execute(
        "UPDATE signals SET nonce = ? WHERE id = ?", (nonce, signal_id)
    )


async def get_signal(db: aiosqlite.Connection, signal_id: str) -> dict | None:
    rows = await db.execute_fetchall(
        f"SELECT {_SIGNAL_COLUMNS} FROM signals WHERE id = ?", (signal_id,)
    )
    return _signal_row_to_dict(rows[0]) if rows else None


async def list_pending(db: aiosqlite.Connection) -> list[dict]:
    rows = await db.execute_fetchall(
        f"SELECT {_SIGNAL_COLUMNS} FROM signals WHERE status = 'pending' "
        "ORDER BY created_at"
    )
    return [_signal_row_to_dict(r) for r in rows]


async def approve_signal(
    db: aiosqlite.Connection, signal_id: str, nonce: str,
    override_usdc: float | None = None,
) -> str:
    """Atomic approve. Returns approved|already_handled|bad_nonce|not_found."""
    rows = await db.execute_fetchall(
        "SELECT status, nonce FROM signals WHERE id = ?", (signal_id,)
    )
    if not rows:
        return "not_found"
    if rows[0][1] != nonce:
        return "bad_nonce"
    cur = await db.execute(
        "UPDATE signals SET status = 'approved', "
        "proposed_size_usdc = COALESCE(?, proposed_size_usdc) "
        "WHERE id = ? AND status = 'pending'",
        (override_usdc, signal_id),
    )
    return "approved" if cur.rowcount == 1 else "already_handled"


async def reject_signal(
    db: aiosqlite.Connection, signal_id: str, nonce: str
) -> str:
    """Atomic reject. Returns rejected|already_handled|bad_nonce|not_found."""
    rows = await db.execute_fetchall(
        "SELECT status, nonce FROM signals WHERE id = ?", (signal_id,)
    )
    if not rows:
        return "not_found"
    if rows[0][1] != nonce:
        return "bad_nonce"
    cur = await db.execute(
        "UPDATE signals SET status = 'rejected' "
        "WHERE id = ? AND status = 'pending'",
        (signal_id,),
    )
    return "rejected" if cur.rowcount == 1 else "already_handled"


async def get_halted(db: aiosqlite.Connection) -> bool:
    rows = await db.execute_fetchall(
        "SELECT value FROM app_state WHERE key = 'halted'"
    )
    return bool(rows) and rows[0][0] == "1"


async def set_halted(db: aiosqlite.Connection, halted: bool) -> None:
    await db.execute(
        "INSERT INTO app_state (key, value) VALUES ('halted', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        ("1" if halted else "0",),
    )
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/store/test_repo_approval.py -v`
Expected: 6 passed.

- [ ] **Step 6: Commit**

```bash
git add src/pmct/store/schema.sql src/pmct/store/repo.py tests/store/test_repo_approval.py
git commit -m "feat: atomic approve/reject, nonce, kill-switch state in repo"
```

---

### Task 2: Notifier (ntfy request builder + send)

**Files:**
- Modify: `src/pmct/config.py` (add `public_base_url`)
- Create: `src/pmct/notifier.py`
- Test: `tests/test_notifier.py`

- [ ] **Step 1: Add `public_base_url` to `src/pmct/config.py`**

In the `# --- infra ---` block, after the `ntfy_token` field, add:
```python
    public_base_url: str = ""   # externally-reachable base (e.g. Tailscale) for callbacks
```

- [ ] **Step 2: Write the failing test**

`tests/test_notifier.py`:
```python
import httpx
import respx

from pmct.notifier import build_ntfy_request, notify


def _signal():
    return {
        "id": "sig_1", "type": "ENTRY", "source_address": "0xSRC",
        "market_id": "m1", "side": "YES", "source_size": 100.0,
        "price": 0.5, "consensus_n": 2, "proposed_size_usdc": 50.0,
    }


def test_build_request_has_nonce_actions_and_auth():
    req = build_ntfy_request(
        _signal(), ntfy_base="https://ntfy.sh", topic="mytopic",
        token="tok", public_base_url="https://host", nonce="N1",
    )
    assert req["url"] == "https://ntfy.sh/mytopic"
    assert req["headers"]["Authorization"] == "Bearer tok"
    actions = req["headers"]["Actions"]
    assert "https://host/signals/sig_1/approve?nonce=N1" in actions
    assert "https://host/signals/sig_1/reject?nonce=N1" in actions
    assert "ENTRY" in req["data"] and "m1" in req["data"]


def test_build_request_omits_auth_without_token():
    req = build_ntfy_request(
        _signal(), ntfy_base="https://ntfy.sh", topic="t", token="",
        public_base_url="https://host", nonce="N1",
    )
    assert "Authorization" not in req["headers"]


@respx.mock
async def test_notify_posts_to_ntfy():
    route = respx.post("https://ntfy.sh/mytopic").mock(
        return_value=httpx.Response(200, json={"id": "x"})
    )
    async with httpx.AsyncClient() as client:
        ok = await notify(
            client, _signal(), ntfy_base="https://ntfy.sh", topic="mytopic",
            token="tok", public_base_url="https://host", nonce="N1",
        )
    assert ok is True
    assert route.called
    sent = route.calls.last.request
    assert sent.headers["Authorization"] == "Bearer tok"
```

- [ ] **Step 3: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_notifier.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.notifier'`.

- [ ] **Step 4: Write minimal implementation**

`src/pmct/notifier.py`:
```python
import httpx


def build_ntfy_request(
    signal: dict, *, ntfy_base: str, topic: str, token: str,
    public_base_url: str, nonce: str,
) -> dict:
    """Build the ntfy publish request (url, headers, body) for a signal.

    Approve/Reject are ntfy 'http' action buttons whose URLs carry the nonce;
    the callback server requires it, so a leaked topic alone can't approve.
    """
    sid = signal["id"]
    approve = f"{public_base_url}/signals/{sid}/approve?nonce={nonce}"
    reject = f"{public_base_url}/signals/{sid}/reject?nonce={nonce}"
    actions = (
        f"http, Approve, {approve}, method=POST; "
        f"http, Reject, {reject}, method=POST"
    )
    headers = {
        "Title": f"{signal['type']} signal",
        "Tags": "money_with_wings",
        "Actions": actions,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = (
        f"{signal['type']} {signal['side']} in {signal['market_id']}\n"
        f"source {signal['source_address']} size {signal['source_size']} "
        f"@ {signal['price']}\n"
        f"consensus={signal['consensus_n']} "
        f"proposed=${signal.get('proposed_size_usdc')}"
    )
    return {"url": f"{ntfy_base}/{topic}", "headers": headers, "data": body}


async def notify(
    client: httpx.AsyncClient, signal: dict, *, ntfy_base: str, topic: str,
    token: str, public_base_url: str, nonce: str,
) -> bool:
    req = build_ntfy_request(
        signal, ntfy_base=ntfy_base, topic=topic, token=token,
        public_base_url=public_base_url, nonce=nonce,
    )
    resp = await client.post(
        req["url"], headers=req["headers"], content=req["data"].encode("utf-8")
    )
    resp.raise_for_status()
    return True
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_notifier.py -v`
Expected: 3 passed.

- [ ] **Step 6: Commit**

```bash
git add src/pmct/config.py src/pmct/notifier.py tests/test_notifier.py
git commit -m "feat: ntfy notifier with nonce-authenticated approve/reject actions"
```

---

### Task 3: FastAPI app — callbacks (atomic, nonce-checked)

**Files:**
- Modify: `pyproject.toml` (add `fastapi`, `uvicorn`)
- Create: `src/pmct/api.py`
- Test: `tests/test_api.py`

- [ ] **Step 1: Add deps to `pyproject.toml`**

In `[project].dependencies`, add:
```toml
    "fastapi>=0.110",
    "uvicorn>=0.29",
```
Then install:
Run: `.venv/Scripts/python -m pip install -q -e ".[dev]"`
Expected: ends in "Successfully installed".

- [ ] **Step 2: Write the failing test**

`tests/test_api.py`:
```python
from fastapi.testclient import TestClient

from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.api import create_app


async def _seed(db_path, signal_id="sig_1", nonce="N1"):
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.insert_signal(
            db, signal_id=signal_id, type="ENTRY", source_address="0xSRC",
            market_id="m1", side="YES", source_trade_id=signal_id + "_t",
            source_size=100, price=0.5, consensus_n=1,
            created_at="2026-06-30T00:00:00")
        await repo.set_nonce(db, signal_id, nonce)
        await db.commit()


def test_healthz(tmp_path):
    db_path = str(tmp_path / "t.db")
    import asyncio
    asyncio.run(init_db(db_path))
    client = TestClient(create_app(db_path))
    assert client.get("/healthz").json() == {"status": "ok"}


def test_approve_with_good_nonce(tmp_path):
    db_path = str(tmp_path / "t.db")
    import asyncio
    asyncio.run(_seed(db_path))
    client = TestClient(create_app(db_path))
    r = client.post("/signals/sig_1/approve", params={"nonce": "N1", "size": 25})
    assert r.status_code == 200
    assert r.json()["result"] == "approved"
    # double-approve is idempotent
    r2 = client.post("/signals/sig_1/approve", params={"nonce": "N1"})
    assert r2.json()["result"] == "already_handled"


def test_approve_bad_nonce_is_403(tmp_path):
    db_path = str(tmp_path / "t.db")
    import asyncio
    asyncio.run(_seed(db_path))
    client = TestClient(create_app(db_path))
    r = client.post("/signals/sig_1/approve", params={"nonce": "WRONG"})
    assert r.status_code == 403


def test_reject(tmp_path):
    db_path = str(tmp_path / "t.db")
    import asyncio
    asyncio.run(_seed(db_path))
    client = TestClient(create_app(db_path))
    r = client.post("/signals/sig_1/reject", params={"nonce": "N1"})
    assert r.json()["result"] == "rejected"
```

- [ ] **Step 3: Run test to verify it fails**

Run: `.venv/Scripts/python -m pytest tests/test_api.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pmct.api'`.

- [ ] **Step 4: Write minimal implementation**

`src/pmct/api.py`:
```python
from fastapi import FastAPI, HTTPException

from pmct.store.db import connect
from pmct.store import repo


def create_app(db_path: str) -> FastAPI:
    app = FastAPI(title="pmct")

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.post("/signals/{signal_id}/approve")
    async def approve(signal_id: str, nonce: str, size: float | None = None):
        async with connect(db_path) as db:
            result = await repo.approve_signal(db, signal_id, nonce, size)
            await db.commit()
        if result == "not_found":
            raise HTTPException(status_code=404, detail="unknown signal")
        if result == "bad_nonce":
            raise HTTPException(status_code=403, detail="bad nonce")
        return {"result": result}

    @app.post("/signals/{signal_id}/reject")
    async def reject(signal_id: str, nonce: str):
        async with connect(db_path) as db:
            result = await repo.reject_signal(db, signal_id, nonce)
            await db.commit()
        if result == "not_found":
            raise HTTPException(status_code=404, detail="unknown signal")
        if result == "bad_nonce":
            raise HTTPException(status_code=403, detail="bad nonce")
        return {"result": result}

    return app
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_api.py -v`
Expected: 4 passed.

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml src/pmct/api.py tests/test_api.py
git commit -m "feat: FastAPI approve/reject callbacks (nonce-checked, atomic)"
```

---

### Task 4: Dashboard + kill-switch control

**Files:**
- Modify: `src/pmct/api.py`
- Test: `tests/test_api.py` (add cases)

- [ ] **Step 1: Add the failing tests**

Append to `tests/test_api.py`:
```python
def test_dashboard_lists_pending_signal(tmp_path):
    db_path = str(tmp_path / "t.db")
    import asyncio
    asyncio.run(_seed(db_path))
    client = TestClient(create_app(db_path))
    html = client.get("/").text
    assert "sig_1" in html
    assert "ENTRY" in html


def test_kill_switch_toggle(tmp_path):
    db_path = str(tmp_path / "t.db")
    import asyncio
    asyncio.run(init_db(db_path))
    client = TestClient(create_app(db_path))
    assert client.get("/control/status").json()["halted"] is False
    client.post("/control/halt")
    assert client.get("/control/status").json()["halted"] is True
    client.post("/control/resume")
    assert client.get("/control/status").json()["halted"] is False
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/Scripts/python -m pytest tests/test_api.py -k "dashboard or kill_switch" -v`
Expected: FAIL (404 — routes not defined yet).

- [ ] **Step 3: Add routes to `src/pmct/api.py`**

Add this import at the top:
```python
from fastapi.responses import HTMLResponse
```

Add these routes inside `create_app`, before `return app`:
```python
    @app.get("/", response_class=HTMLResponse)
    async def dashboard():
        async with connect(db_path) as db:
            pending = await repo.list_pending(db)
            halted = await repo.get_halted(db)
            positions = await db.execute_fetchall(
                "SELECT market_id, side, source_address, shares, size_usdc, "
                "status FROM copied_positions ORDER BY opened_at DESC")
            execs = await db.execute_fetchall(
                "SELECT mode, action, size_usdc, price, result, ts "
                "FROM executions ORDER BY ts DESC LIMIT 50")
        rows = "".join(
            f"<tr><td>{s['id']}</td><td>{s['type']}</td><td>{s['side']}</td>"
            f"<td>{s['market_id']}</td><td>${s.get('proposed_size_usdc')}</td>"
            f"<td>consensus={s['consensus_n']}</td></tr>"
            for s in pending
        )
        pos_rows = "".join(
            f"<tr><td>{m}</td><td>{sd}</td><td>{src}</td><td>{sh}</td>"
            f"<td>${u}</td><td>{st}</td></tr>"
            for (m, sd, src, sh, u, st) in positions
        )
        exec_rows = "".join(
            f"<tr><td>{mode}</td><td>{act}</td><td>${u}</td><td>{pr}</td>"
            f"<td>{res}</td><td>{ts}</td></tr>"
            for (mode, act, u, pr, res, ts) in execs
        )
        banner = "HALTED" if halted else "running"
        return (
            f"<html><body><h1>pmct dashboard ({banner})</h1>"
            f"<h2>Pending signals</h2><table border=1>{rows}</table>"
            f"<h2>Copied positions</h2><table border=1>{pos_rows}</table>"
            f"<h2>Executions</h2><table border=1>{exec_rows}</table>"
            "</body></html>"
        )

    @app.get("/control/status")
    async def control_status():
        async with connect(db_path) as db:
            halted = await repo.get_halted(db)
        return {"halted": halted}

    @app.post("/control/halt")
    async def control_halt():
        async with connect(db_path) as db:
            await repo.set_halted(db, True)
            await db.commit()
        return {"halted": True}

    @app.post("/control/resume")
    async def control_resume():
        async with connect(db_path) as db:
            await repo.set_halted(db, False)
            await db.commit()
        return {"halted": False}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_api.py -v`
Expected: 6 passed.

- [ ] **Step 5: Run the full suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all tests pass (Plans 1–4).

- [ ] **Step 6: Commit**

```bash
git add src/pmct/api.py tests/test_api.py
git commit -m "feat: dashboard (signals/positions/executions) + kill-switch control"
```

---

## Self-Review

**Spec coverage (Notifier + API slice):**
- ntfy push with Approve/Reject actions + nonce + dashboard link → Task 2. ✓
- Per-signal nonce auth (leaked topic alone can't approve) → Task 1 (`set_nonce`) + Task 2 (URLs) + Task 3 (403 on bad nonce). ✓
- Atomic approval, no double-execute (conditional UPDATE `WHERE status='pending'`) → Task 1 `approve_signal`/`reject_signal` + Task 3 idempotency test. ✓
- Override size at approval time → Task 1 `override_usdc` + Task 3 `size` param. ✓
- Dashboard: pending signals, copied positions, executions, halted banner → Task 4. ✓
- Kill-switch state + toggle → Task 1 (`app_state`, get/set_halted) + Task 4 control routes. (Executor enforcement of the flag is Plan 5.) ✓
- Out of scope here (Plan 5): executor reading the halted flag, cancelling resting orders, sizing/caps, lifecycle.

**Placeholder scan:** No TBD/TODO; all code steps complete. Kill-switch *enforcement* is explicitly deferred to Plan 5 (the flag + toggle live here); not vague.

**Type consistency:** `repo.get_signal/list_pending` return dicts with keys from `_SIGNAL_COLUMNS`; the dashboard and notifier read those exact keys (`id`, `type`, `side`, `market_id`, `consensus_n`, `proposed_size_usdc`, `source_address`, `source_size`, `price`). `approve_signal`/`reject_signal` return the string set {approved, already_handled, bad_nonce, not_found, rejected} consumed identically by Task 3. `build_ntfy_request`/`notify` keyword signatures match between Task 2 code and tests. `create_app(db_path)` signature matches all Task 3/4 test usages.
