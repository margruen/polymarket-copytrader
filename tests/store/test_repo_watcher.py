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
