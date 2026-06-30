from pmct.polymarket.gamma_api import ResolvedMarket
from pmct.polymarket.data_api import MarketTrade
from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.winners import resolved_markets, winning_buyers, discover_winners


class FakeGamma:
    async def list_resolved(self, *, limit=100, offset=0):
        return [
            ResolvedMarket("mPolWin", "Yes", 9000.0, "2026-08-01T00:00:00Z"),
            ResolvedMarket("mSport", "Yes", 8000.0, "2026-08-01T00:00:00Z"),
            ResolvedMarket("mPolOld", "Yes", 7000.0, "2026-02-01T00:00:00Z"),
        ] if offset == 0 else []


class FakeClob:
    async def tags(self, condition_id):
        return {"mPolWin": ["Politics"], "mSport": ["Sports"],
                "mPolOld": ["Economy"]}.get(condition_id, [])


class FakeData:
    def __init__(self):
        self._by = {
            "mPolWin": [MarketTrade("0xW", "BUY", "Yes", 0.3, 1),    # pre-res winning buy
                        MarketTrade("0xW", "SELL", "Yes", 0.9, 5),
                        MarketTrade("0xLate", "BUY", "Yes", 0.99, 9999999999)],  # post-res
            "mPolOld": [MarketTrade("0xW", "BUY", "Yes", 0.4, 1)],
        }

    async def market_trades(self, condition_id, *, limit=500, offset=0):
        return self._by.get(condition_id, []) if offset == 0 else []


async def test_resolved_markets_filters_category_and_window():
    out = await resolved_markets(
        FakeGamma(), FakeClob(), categories=frozenset({"politics", "economy"}),
        cutoff_ts="2026-06-01T00:00:00Z", top_n=10, scan_pages=1)
    assert out == [("mPolWin", "Yes", "2026-08-01T00:00:00Z")]


async def test_winning_buyers_keeps_preresolution_winning_buys():
    res = await winning_buyers(
        FakeData(), "mPolWin", "Yes", resolution_ts=1000, max_pages=1, page_size=500)
    assert res == {"0xW": 0.3}


async def test_discover_winners_end_to_end(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)

    class TwoMktData(FakeData):
        def __init__(self):
            super().__init__()
            self._by["mPolWin"] = [MarketTrade("0xW", "BUY", "Yes", 0.3, 10)]  # train
            self._by["mPolOld"] = [MarketTrade("0xW", "BUY", "Yes", 0.4, 10)]  # holdout

    class WindowGamma:
        async def list_resolved(self, *, limit=100, offset=0):
            return [ResolvedMarket("mPolWin", "Yes", 9000.0, "2026-03-01T00:00:00Z"),
                    ResolvedMarket("mPolOld", "Yes", 7000.0, "2026-09-01T00:00:00Z")] if offset == 0 else []

    async with connect(db_path) as db:
        ranked = await discover_winners(
            WindowGamma(), FakeClob(), TwoMktData(), db,
            categories=frozenset({"politics", "economy"}),
            cutoff_ts="2026-01-01T00:00:00Z", split_ts="2026-06-01T00:00:00Z",
            top_n=10, scan_pages=1, max_pages=1, top_k=10,
            min_train_markets=1, min_holdout_markets=1, min_holdout=0.0,
            now="2026-10-01T00:00:00Z")
        await db.commit()
        stats = await repo.winner_stats(db)
        acct_src = await db.execute_fetchall(
            "SELECT source FROM accounts WHERE address='0xW'")
    assert ranked == ["0xW"]
    assert stats["0xW"]["correct_markets"] == 2
    assert acct_src == [("winner",)]
