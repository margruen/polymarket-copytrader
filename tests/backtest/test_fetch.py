from datetime import datetime, timezone

from pmct.polymarket.data_api import Trade
from pmct.polymarket.gamma_api import Resolution
from pmct.backtest.store import init_cache, connect
from pmct.backtest import fetch as bt_fetch


class FakeData:
    def __init__(self):
        self.calls = []

    async def activity(self, address, since=None, limit=500, offset=0):
        self.calls.append((address, offset))
        if offset:                       # single short page -> no page 2
            return []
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
    async def activity(self, address, since=None, limit=500, offset=0):
        if offset:
            return []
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
    async def activity(self, address, since=None, limit=500, offset=0):
        if offset:
            return []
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


class PagedData:
    """Two pages of distinct trades, then empty. Records offsets requested."""
    def __init__(self):
        self.offsets = []

    async def activity(self, address, since=None, limit=500, offset=0):
        self.offsets.append(offset)
        if offset == 0:
            return [Trade(trade_id="p0", address=address, market_id="m1",
                          side="Yes", action="BUY", size=10, price=0.5,
                          ts="2026-06-30T00:10:00+00:00")] * 1 + [
                   Trade(trade_id=f"p0_{i}", address=address, market_id="m1",
                         side="Yes", action="BUY", size=1, price=0.5,
                         ts="2026-06-30T00:09:00+00:00") for i in range(499)]
        if offset == 500:
            return [Trade(trade_id="p1", address=address, market_id="m2",
                          side="Yes", action="BUY", size=10, price=0.5,
                          ts="2026-05-01T00:00:00+00:00")]   # older market
        return []


async def test_fetch_account_paginates_to_reach_older_trades(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    data = PagedData()
    async with connect(db) as c:
        n = await bt_fetch.fetch_account(data, c, "0xA", max_pages=3, page_size=500)
        await c.commit()
        markets = {r[0] for r in await c.execute_fetchall(
            "SELECT DISTINCT market_id FROM bt_trades")}
    assert data.offsets == [0, 500]      # page 0 full -> page 1; page 1 short -> stop
    assert markets == {"m1", "m2"}        # reached the older market via offset
    assert n == 501


class DupSecondPage:
    """Page 1 repeats page 0's trades (no new rows) -> must early-stop."""
    async def activity(self, address, since=None, limit=500, offset=0):
        # always the same full page of 500 distinct ids
        return [Trade(trade_id=f"d{i}", address=address, market_id="m1",
                      side="Yes", action="BUY", size=1, price=0.5,
                      ts="2026-06-30T00:00:00+00:00") for i in range(500)]


async def test_fetch_account_stops_when_page_adds_nothing_new(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    data = DupSecondPage()
    async with connect(db) as c:
        n = await bt_fetch.fetch_account(data, c, "0xA", max_pages=5, page_size=500)
        await c.commit()
        total = await __import__("pmct.backtest.store", fromlist=["count_trades"]).count_trades(c)
    assert n == 500 and total == 500      # page 2 was all dups -> stopped, no dups stored
