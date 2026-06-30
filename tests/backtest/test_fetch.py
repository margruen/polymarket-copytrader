from datetime import datetime, timezone

from pmct.polymarket.data_api import Trade
from pmct.polymarket.gamma_api import Resolution
from pmct.backtest.store import init_cache, connect
from pmct.backtest import fetch as bt_fetch


class FakeData:
    def __init__(self):
        self.calls = []

    async def activity(self, address, since=None, limit=500):
        self.calls.append((address, since))
        return [
            Trade(trade_id="t1", address=address, market_id="m1", side="Yes",
                  action="BUY", size=10, price=0.5,
                  ts="2026-06-30T00:00:01+00:00"),
            Trade(trade_id="t2", address=address, market_id="m1", side="Yes",
                  action="SELL", size=10, price=0.6,
                  ts="2026-06-30T00:00:02+00:00"),
        ]


class FakeGamma:
    async def resolution(self, condition_id):
        return Resolution(condition_id, True, "Yes", 999.0, "2026-06-29T00:00:00Z")


class FakeClob:
    async def token_id(self, condition_id, side):
        return f"tok-{condition_id}-{side}"

    async def prices_history(self, token_id, *, start_ts, end_ts, fidelity=1):
        return [(start_ts, 0.5), (end_ts, 0.6)]


async def test_fetch_account_records_trades_and_advances_cursor(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    data = FakeData()
    async with connect(db) as c:
        n = await bt_fetch.fetch_account(data, c, "0xA")
        await c.commit()
        from pmct.backtest.store import get_cursor, count_trades
        assert n == 2
        assert await count_trades(c) == 2
        assert await get_cursor(c, "0xA") == "2026-06-30T00:00:02+00:00"


async def test_fetch_all_populates_resolutions_and_series(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    async with connect(db) as c:
        await bt_fetch.fetch_all(FakeData(), FakeGamma(), FakeClob(), c,
                                 candidates=["0xA"])
        await c.commit()
        res = await c.execute_fetchall(
            "SELECT market_id, winning_outcome FROM bt_resolutions")
        series = await c.execute_fetchall(
            "SELECT DISTINCT token_id FROM bt_price_series")
        from pmct.backtest.store import load_token_map
        tmap = await load_token_map(c)
    assert res == [("m1", "Yes")]
    assert series == [("tok-m1-Yes",)]
    assert tmap == {("m1", "Yes"): "tok-m1-Yes"}   # mapping persisted at fetch


class FlakyClob:
    """token_id raises for the empty-outcome side, succeeds otherwise."""
    async def token_id(self, condition_id, side):
        if side == "":
            raise KeyError(f"no token for outcome '' in {condition_id}")
        return f"tok-{condition_id}-{side}"

    async def prices_history(self, token_id, *, start_ts, end_ts, fidelity=1):
        return [(start_ts, 0.5)]


class TwoSideData:
    async def activity(self, address, since=None, limit=500):
        return [
            Trade(trade_id="g1", address=address, market_id="m1", side="Yes",
                  action="BUY", size=10, price=0.5, ts="2026-06-30T00:00:01+00:00"),
            Trade(trade_id="b1", address=address, market_id="m1", side="",
                  action="BUY", size=10, price=0.5, ts="2026-06-30T00:00:02+00:00"),
        ]


async def test_fetch_all_skips_unresolvable_side_and_continues(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    async with connect(db) as c:
        # must not raise despite the empty-outcome side failing token lookup
        await bt_fetch.fetch_all(TwoSideData(), FakeGamma(), FlakyClob(), c,
                                 candidates=["0xA"])
        await c.commit()
        from pmct.backtest.store import load_token_map
        tmap = await load_token_map(c)
    assert tmap == {("m1", "Yes"): "tok-m1-Yes"}   # good side mapped, bad side skipped


class CountingGamma:
    def __init__(self):
        self.calls = 0

    async def resolution(self, condition_id):
        self.calls += 1
        return Resolution(condition_id, True, "Yes", 1.0, "2026-06-29T00:00:00Z")


class TwoAccountData:
    async def activity(self, address, since=None, limit=500):
        # both accounts trade the SAME market m1
        return [Trade(trade_id=f"{address}-t1", address=address, market_id="m1",
                      side="Yes", action="BUY", size=10, price=0.5,
                      ts="2026-06-30T00:00:01+00:00")]


async def test_fetch_all_resolves_shared_market_once(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    gamma = CountingGamma()
    async with connect(db) as c:
        await bt_fetch.fetch_all(TwoAccountData(), gamma, FakeClob(), c,
                                 candidates=["0xA", "0xB"])
        await c.commit()
        n = (await c.execute_fetchall(
            "SELECT COUNT(*) FROM bt_resolutions"))[0][0]
    assert gamma.calls == 1   # shared market m1 resolved once across accounts
    assert n == 1
