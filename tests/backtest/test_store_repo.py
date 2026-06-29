from pmct.backtest.store import (
    init_cache, connect, upsert_trade, get_cursor, set_cursor,
    upsert_resolution, insert_price_points, count_trades,
)


async def test_upsert_trade_dedups(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    async with connect(db) as c:
        await upsert_trade(c, address="0xA", trade_id="t1", market_id="m1",
                           side="Yes", action="BUY", size=10, price=0.5,
                           ts="2026-06-30T00:00:00+00:00")
        await upsert_trade(c, address="0xA", trade_id="t1", market_id="m1",
                           side="Yes", action="BUY", size=10, price=0.5,
                           ts="2026-06-30T00:00:00+00:00")  # dup
        await c.commit()
        assert await count_trades(c) == 1


async def test_cursor_round_trip(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    async with connect(db) as c:
        assert await get_cursor(c, "0xA") is None
        await set_cursor(c, "0xA", "2026-06-30T00:00:05+00:00")
        await c.commit()
        assert await get_cursor(c, "0xA") == "2026-06-30T00:00:05+00:00"


async def test_resolution_and_price_points(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    async with connect(db) as c:
        await upsert_resolution(c, market_id="m1", resolved=True,
                                winning_outcome="Yes", volume=12345.0,
                                end_date="2026-06-20T00:00:00Z")
        await insert_price_points(c, "tok1", [(100, 0.5), (160, 0.55)])
        await c.commit()
        res = await c.execute_fetchall(
            "SELECT resolved, winning_outcome FROM bt_resolutions WHERE market_id='m1'")
        pts = await c.execute_fetchall(
            "SELECT t, p FROM bt_price_series WHERE token_id='tok1' ORDER BY t")
    assert res == [(1, "Yes")]
    assert pts == [(100, 0.5), (160, 0.55)]
