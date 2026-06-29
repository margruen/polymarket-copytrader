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
