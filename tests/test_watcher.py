from pmct.polymarket.data_api import Trade
from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.watcher import run_watcher


class FakeData:
    def __init__(self, by_addr):
        self._by_addr = by_addr

    async def activity(self, address, since=None):
        trades = self._by_addr.get(address, [])
        if since is not None:
            trades = [t for t in trades if t.ts > since]
        return sorted(trades, key=lambda t: (t.ts, t.trade_id))


class FakeGamma:
    def __init__(self, resolved=None):
        self._resolved = resolved or {}

    async def is_resolved(self, market_id):
        return self._resolved.get(market_id, False)


def _t(tid, action, size, addr="0xSRC", market="m1", side="YES", ts=None):
    return Trade(trade_id=tid, address=addr, market_id=market, side=side,
                 action=action, size=size, price=0.5,
                 ts=ts or f"2026-06-30T00:00:{tid}")


async def test_watcher_emits_entry_for_large_new_buy(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    data = FakeData({"0xSRC": [_t("01", "BUY", 2000)]})   # 2000*0.5 = $1000
    gamma = FakeGamma()
    async with connect(db_path) as db:
        await run_watcher(data, gamma, db, tracked=["0xSRC"],
                          min_entry_usdc=500.0, now="2026-06-30T01:00:00")
        await db.commit()
        rows = await db.execute_fetchall(
            "SELECT id, type, consensus_n FROM signals")
        cursor = await repo.get_cursor(db, "0xSRC")
    assert rows == [("sig_01", "ENTRY", 1)]
    assert cursor == ("01", "2026-06-30T00:00:01")


async def test_watcher_ignores_small_buy_and_resolved(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    data = FakeData({"0xSRC": [_t("01", "BUY", 100),                 # $50 < 500
                               _t("02", "SELL", 50, market="mR")]})  # resolved mkt
    gamma = FakeGamma(resolved={"mR": True})
    async with connect(db_path) as db:
        await run_watcher(data, gamma, db, tracked=["0xSRC"],
                          min_entry_usdc=500.0, now="2026-06-30T01:00:00")
        await db.commit()
        rows = await db.execute_fetchall("SELECT id FROM signals")
    assert rows == []


async def test_watcher_emits_exit_for_held_copy(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    # source bought 100 earlier (seeded), we hold a copy owned by 0xSRC, now sells all
    async with connect(db_path) as db:
        await repo.record_trade(db, _t("01", "BUY", 100))
        await db.execute(
            "INSERT INTO copied_positions (market_id, side, source_address, "
            "copy_ratio, shares, size_usdc, entry_price, opened_at, status) "
            "VALUES ('m1','YES','0xSRC',0.1,10,5,0.5,'2026-06-30T00:00:00','open')")
        await repo.set_cursor(db, "0xSRC", "01", "2026-06-30T00:00:01")
        await db.commit()
        data = FakeData({"0xSRC": [_t("01", "BUY", 100),
                                   _t("02", "SELL", 100)]})
        await run_watcher(data, FakeGamma(), db, tracked=["0xSRC"],
                          min_entry_usdc=500.0, now="2026-06-30T01:00:00")
        await db.commit()
        rows = await db.execute_fetchall("SELECT id, type FROM signals")
    assert rows == [("sig_02", "EXIT_HELD")]


class Boom404Gamma:
    async def is_resolved(self, market_id):
        import httpx
        raise httpx.HTTPStatusError(
            "404", request=httpx.Request("GET", "http://x"),
            response=httpx.Response(404),
        )


async def test_watcher_skips_trade_when_market_lookup_fails(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    data = FakeData({"0xSRC": [_t("01", "BUY", 2000)]})
    async with connect(db_path) as db:
        # must not raise despite the 404 on resolution lookup
        await run_watcher(data, Boom404Gamma(), db, tracked=["0xSRC"],
                          min_entry_usdc=500.0, now="2026-06-30T01:00:00")
        await db.commit()
        signals = await db.execute_fetchall("SELECT id FROM signals")
        seen = await db.execute_fetchall("SELECT trade_id FROM seen_trades")
        cursor = await repo.get_cursor(db, "0xSRC")
    assert signals == []                         # no signal emitted
    assert seen == [("01",)]                     # trade still recorded
    assert cursor == ("01", "2026-06-30T00:00:01")  # cursor advanced


async def test_watcher_is_idempotent_on_replay(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    data = FakeData({"0xSRC": [_t("01", "BUY", 2000)]})
    async with connect(db_path) as db:
        await run_watcher(data, FakeGamma(), db, tracked=["0xSRC"],
                          min_entry_usdc=500.0, now="2026-06-30T01:00:00")
        await db.commit()
        # replay from scratch (cursor advanced, since-filter yields nothing new)
        await run_watcher(data, FakeGamma(), db, tracked=["0xSRC"],
                          min_entry_usdc=500.0, now="2026-06-30T02:00:00")
        await db.commit()
        rows = await db.execute_fetchall("SELECT id FROM signals")
    assert rows == [("sig_01",)]  # exactly one, not duplicated


class TagsApi:
    def __init__(self, by_market):
        self._by = by_market

    async def tags(self, market_id):
        return self._by.get(market_id, [])


async def test_watcher_skips_excluded_category(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    data = FakeData({"0xSRC": [_t("01", "BUY", 2000, market="mSport")]})
    tags = TagsApi({"mSport": ["Sports", "MLB"]})
    async with connect(db_path) as db:
        await run_watcher(data, FakeGamma(), db, tracked=["0xSRC"],
                          min_entry_usdc=500.0, now="2026-06-30T01:00:00",
                          tags_api=tags, exclude_categories=frozenset({"sports"}))
        await db.commit()
        rows = await db.execute_fetchall("SELECT id FROM signals")
    assert rows == []   # sports market -> no signal


async def test_watcher_keeps_non_excluded_category(tmp_path):
    db_path = str(tmp_path / "t.db")
    from pmct.store.db import init_db
    await init_db(db_path)
    data = FakeData({"0xSRC": [_t("01", "BUY", 2000, market="mPol")]})
    tags = TagsApi({"mPol": ["Politics", "Geopolitics"]})
    async with connect(db_path) as db:
        await run_watcher(data, FakeGamma(), db, tracked=["0xSRC"],
                          min_entry_usdc=500.0, now="2026-06-30T01:00:00",
                          tags_api=tags, exclude_categories=frozenset({"sports"}))
        await db.commit()
        rows = await db.execute_fetchall("SELECT id FROM signals")
    assert rows == [("sig_01",)]   # politics market -> signal kept


async def test_watcher_allow_list_keeps_only_included(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    data = FakeData({"0xSRC": [_t("01", "BUY", 2000, market="mPol"),
                               _t("02", "BUY", 2000, market="mWeather")]})
    tags = TagsApi({"mPol": ["Politics"], "mWeather": ["Weather"]})
    async with connect(db_path) as db:
        await run_watcher(data, FakeGamma(), db, tracked=["0xSRC"],
                          min_entry_usdc=500.0, now="2026-06-30T01:00:00",
                          tags_api=tags,
                          include_categories=frozenset({"politics", "economy"}))
        await db.commit()
        rows = await db.execute_fetchall("SELECT id FROM signals")
    assert rows == [("sig_01",)]   # politics kept, weather dropped (not allowed)
