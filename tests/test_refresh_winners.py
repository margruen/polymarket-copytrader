from datetime import datetime, timezone

from pmct.polymarket.gamma_api import ResolvedMarket
from pmct.polymarket.data_api import MarketTrade
from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.refresh import refresh_tracked


class Settings:
    winner_top_n = 10; winner_scan_pages = 1; winner_max_pages = 1; winner_top_k = 10
    winner_scan_window_days = 365; winner_split_days = 120
    winner_min_train_markets = 1; winner_min_holdout_markets = 1; winner_min_holdout = 0.0
    discovery_trades_fallback = False
    large_trade_min_usdc = 1000.0; large_trade_pages = 1
    scorer_min_resolved = 5; scorer_min_roi = 0.0; scorer_window_days = 90


class WinGamma:
    async def list_resolved(self, *, limit=100, offset=0):
        return [ResolvedMarket("mA", "Yes", 9000.0, "2026-01-01T00:00:00Z"),
                ResolvedMarket("mB", "Yes", 8000.0, "2026-06-15T00:00:00Z")] if offset == 0 else []


class WinClob:
    async def tags(self, condition_id):
        return ["Politics"]


class WinData:
    async def market_trades(self, condition_id, *, limit=500, offset=0):
        if offset:
            return []
        return [MarketTrade("0xW", "BUY", "Yes", 0.3, 10)]


async def test_refresh_uses_winners_as_primary(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    now = datetime(2026, 7, 1, tzinfo=timezone.utc)
    async with connect(db_path) as db:
        tracked = await refresh_tracked(
            None, db, settings=Settings(), now=now, now_iso=now.isoformat(),
            gamma_api=WinGamma(), clob_api=WinClob(), winner_data_api=WinData(),
            include_categories=frozenset({"politics"}))
        await db.commit()
        active = await repo.get_tracked(db)
    assert tracked == ["0xW"]
    assert active == ["0xW"]
