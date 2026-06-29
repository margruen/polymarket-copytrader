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
