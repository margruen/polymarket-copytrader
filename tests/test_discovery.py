from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.discovery import discover_candidates


class FakeDataAPI:
    def __init__(self, leaderboard_addrs, large_trade_addrs):
        self._lb = leaderboard_addrs
        self._lt = large_trade_addrs

    async def leaderboard(self, limit=100):
        from pmct.polymarket.data_api import LeaderboardEntry
        return [LeaderboardEntry(address=a, pnl=1.0) for a in self._lb]

    async def large_trades(self, min_usdc, limit=500):
        return list(self._lt)


async def test_discover_merges_sources_and_persists(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    api = FakeDataAPI(["0xA", "0xB"], ["0xB", "0xC"])
    async with connect(db_path) as db:
        candidates = await discover_candidates(
            api, db, large_trade_min_usdc=300.0, limit=10,
            now="2026-06-30T00:00:00",
        )
        await db.commit()
        rows = await db.execute_fetchall(
            "SELECT address, source FROM accounts ORDER BY address"
        )
    assert set(candidates) == {"0xA", "0xB", "0xC"}
    # 0xB seen first via leaderboard => source stays 'leaderboard'
    assert dict(rows) == {
        "0xA": "leaderboard", "0xB": "leaderboard", "0xC": "large_trade"
    }
