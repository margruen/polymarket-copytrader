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
