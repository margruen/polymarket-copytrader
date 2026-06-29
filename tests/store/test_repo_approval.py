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
