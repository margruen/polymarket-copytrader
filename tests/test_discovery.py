from pmct.store.db import init_db, connect
from pmct.discovery import discover_candidates


class FakeDataAPI:
    def __init__(self, large_trade_addrs):
        self._lt = large_trade_addrs

    async def large_trades(self, min_usdc, limit=500, pages=1):
        return list(self._lt)


async def test_discover_seeds_from_large_trades(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    api = FakeDataAPI(["0xB", "0xC", "0xB"])  # includes a duplicate
    async with connect(db_path) as db:
        candidates = await discover_candidates(
            api, db, large_trade_min_usdc=300.0, now="2026-06-30T00:00:00",
        )
        await db.commit()
        rows = await db.execute_fetchall(
            "SELECT address, source FROM accounts ORDER BY address"
        )
    assert candidates == ["0xB", "0xC"]   # de-duped, order preserved
    assert dict(rows) == {"0xB": "large_trade", "0xC": "large_trade"}
