from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.placer import PaperPlacer
from pmct.executor import execute_signal


class Settings:
    mode = "paper"
    default_copy_usdc = 50.0
    max_slippage_bps = 500
    max_per_trade_usdc = 50.0
    max_daily_usdc = 200.0
    max_open_positions = 10


def _book():
    return {"asks": [(0.50, 1000.0)], "bids": [(0.49, 1000.0)]}


async def _approved_entry(db, sid="sig_1"):
    await repo.insert_signal(
        db, signal_id=sid, type="ENTRY", source_address="0xSRC", market_id="m1",
        side="YES", source_trade_id=sid + "_t", source_size=100, price=0.5,
        consensus_n=1, created_at="2026-06-30T00:00:00")
    await repo.set_nonce(db, sid, "N")
    await repo.approve_signal(db, sid, "N", override_usdc=50.0)


async def test_entry_executes_and_opens_copy(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await _approved_entry(db)
        await db.commit()

        async def get_book(market_id, side):
            return _book()

        await execute_signal(db, "sig_1", settings=Settings(),
                             placer=PaperPlacer(), get_book=get_book,
                             now="2026-06-30T01:00:00")
        await db.commit()
        sig = await repo.get_signal(db, "sig_1")
        copy = await repo.get_copy_full(db, "m1", "YES")
        execs = await db.execute_fetchall("SELECT action, result FROM executions")
    assert sig["status"] == "executed"
    assert copy["shares"] == 100.0          # $50 / 0.50
    assert copy["copy_ratio"] == 1.0        # 100 filled / 100 source_size
    assert execs == [("BUY", "filled")]


async def test_halted_blocks_execution(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await _approved_entry(db)
        await repo.set_halted(db, True)
        await db.commit()

        async def get_book(market_id, side):
            return _book()

        await execute_signal(db, "sig_1", settings=Settings(),
                             placer=PaperPlacer(), get_book=get_book,
                             now="2026-06-30T01:00:00")
        await db.commit()
        sig = await repo.get_signal(db, "sig_1")
        execs = await db.execute_fetchall("SELECT id FROM executions")
    assert sig["status"] == "halted"
    assert execs == []


async def test_per_trade_cap_blocks(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)

    class Tiny(Settings):
        max_per_trade_usdc = 10.0

    async with connect(db_path) as db:
        await _approved_entry(db)   # $50 > $10 cap
        await db.commit()

        async def get_book(market_id, side):
            return _book()

        await execute_signal(db, "sig_1", settings=Tiny(),
                             placer=PaperPlacer(), get_book=get_book,
                             now="2026-06-30T01:00:00")
        await db.commit()
        sig = await repo.get_signal(db, "sig_1")
    assert sig["status"] == "failed"


async def test_exit_held_closes_copy(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.open_copy(db, market_id="m1", side="YES", source_address="0xSRC",
                             copy_ratio=1.0, shares=100, size_usdc=50,
                             entry_price=0.5, opened_at="2026-06-30T00:00:00")
        await repo.insert_signal(
            db, signal_id="sig_x", type="EXIT_HELD", source_address="0xSRC",
            market_id="m1", side="YES", source_trade_id="x_t", source_size=100,
            price=0.49, consensus_n=0, created_at="2026-06-30T00:00:00")
        await repo.set_nonce(db, "sig_x", "N")
        await repo.approve_signal(db, "sig_x", "N")
        await db.commit()

        async def get_book(market_id, side):
            return _book()

        await execute_signal(db, "sig_x", settings=Settings(),
                             placer=PaperPlacer(), get_book=get_book,
                             now="2026-06-30T02:00:00")
        await db.commit()
        copy = await repo.get_copy_full(db, "m1", "YES")
        execs = await db.execute_fetchall("SELECT action FROM executions")
    assert copy["status"] == "closed" and copy["shares"] == 0
    assert execs == [("SELL",)]
