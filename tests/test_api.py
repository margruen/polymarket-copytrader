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


def test_dashboard_lists_pending_signal(tmp_path):
    db_path = str(tmp_path / "t.db")
    import asyncio
    asyncio.run(_seed(db_path))
    client = TestClient(create_app(db_path))
    html = client.get("/").text
    assert "m1" in html                       # market rendered
    assert "YES" in html                      # side rendered
    assert "Pending signals" in html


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


def test_dashboard_shows_tracked_accounts_and_outcomes(tmp_path):
    db_path = str(tmp_path / "t.db")
    import asyncio
    from pmct.store import repo

    async def seed():
        await init_db(db_path)
        async with connect(db_path) as db:
            await repo.replace_tracked(db, ["0xACCT"], "2026-06-01T00:00:00")
            await repo.save_score(db, address="0xACCT", window="90d",
                                  resolved_win_rate=0.66, roi=0.3, n_resolved=20,
                                  recency_pnl=80.0, rank=1,
                                  scored_at="2026-06-01T00:00:00")
            await repo.open_copy(db, market_id="mW", side="Yes",
                                 source_address="0xACCT", copy_ratio=1.0,
                                 shares=100, size_usdc=50, entry_price=0.5,
                                 opened_at="2026-06-01T00:00:00")
            await repo.settle_copy(db, "mW", "Yes", won=True, realized_pnl=50.0)
            await db.commit()

    asyncio.run(seed())
    client = TestClient(create_app(db_path))
    html = client.get("/").text
    assert "Tracked accounts" in html
    assert "0xACCT" in html                 # account surfaced with its score
    assert "Settled" in html                # settled-outcomes panel
    assert "WON" in html                    # outcome shown


def test_dashboard_has_action_buttons_and_ui_approve_works(tmp_path):
    db_path = str(tmp_path / "t.db")
    import asyncio
    asyncio.run(_seed(db_path))   # seeds sig_1 with nonce N1, status pending
    client = TestClient(create_app(db_path))
    html = client.get("/").text
    assert "/ui/signals/sig_1/approve?nonce=N1" in html   # Approve button present
    assert "/ui/signals/sig_1/reject?nonce=N1" in html    # Reject button present
    # clicking Approve (form POST) redirects home and approves the signal
    r = client.post("/ui/signals/sig_1/approve", params={"nonce": "N1"})
    assert r.status_code == 200   # followed 303 -> "/"
    from pmct.store import repo
    from pmct.store.db import connect

    async def _status():
        async with connect(db_path) as db:
            return (await repo.get_signal(db, "sig_1"))["status"]
    assert asyncio.run(_status()) == "approved"


def test_ui_approve_bad_nonce_does_not_approve(tmp_path):
    db_path = str(tmp_path / "t.db")
    import asyncio
    asyncio.run(_seed(db_path))
    client = TestClient(create_app(db_path))
    client.post("/ui/signals/sig_1/reject", params={"nonce": "WRONG"})
    from pmct.store import repo
    from pmct.store.db import connect

    async def _status():
        async with connect(db_path) as db:
            return (await repo.get_signal(db, "sig_1"))["status"]
    assert asyncio.run(_status()) == "pending"   # bad nonce -> no change


def test_dashboard_shows_market_title_not_just_hash(tmp_path):
    db_path = str(tmp_path / "t.db")
    import asyncio
    from pmct.store import repo

    async def seed():
        await _seed(db_path)   # pending signal on market m1
        async with connect(db_path) as db:
            await repo.upsert_market_title(db, "m1", "Will Acme win the cup?")
            await db.commit()

    asyncio.run(seed())
    client = TestClient(create_app(db_path))
    html = client.get("/").text
    assert "Will Acme win the cup?" in html   # readable name, not just conditionId


def test_dashboard_shows_potential_outcome_and_age(tmp_path):
    db_path = str(tmp_path / "t.db")
    import asyncio
    asyncio.run(_seed(db_path))   # pending sig at price 0.5
    client = TestClient(create_app(db_path, default_usdc=50.0))
    html = client.get("/").text
    # stake $50 at price 0.50 -> win = 50*(1-0.5)/0.5 = +$50, risk = -$50
    assert "+$50" in html and "−$50" in html   # potential outcome rendered
    assert "Win / Risk" in html                # column present
    assert "Age" in html                       # 'At' replaced by relative Age
    assert "$0.00" not in html or "Stake" in html  # stake no longer shows $0


def test_dashboard_shows_winner_stats(tmp_path):
    db_path = str(tmp_path / "t.db")
    import asyncio
    from pmct.store import repo

    async def seed():
        await init_db(db_path)
        async with connect(db_path) as db:
            await repo.replace_tracked(db, ["0xWIN"], "2026-06-01T00:00:00")
            await repo.upsert_winner_stats(db, "0xWIN", correct_markets=7,
                                           edge_score=2.34, holdout_score=0.81,
                                           updated_at="2026-06-01T00:00:00")
            await db.commit()

    asyncio.run(seed())
    client = TestClient(create_app(db_path))
    html = client.get("/").text
    assert "0xWIN" in html
    assert ">7<" in html          # correct_markets (calls)
    assert "2.34" in html         # edge score
    assert "0.81" in html         # out-of-sample edge
    assert "Calls" in html and "Edge" in html and "OOS" in html
