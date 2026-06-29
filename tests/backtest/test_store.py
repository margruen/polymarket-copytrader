from pmct.backtest.store import init_cache, connect

EXPECTED = {"bt_trades", "bt_resolutions", "bt_price_series",
            "bt_fetch_cursor", "bt_meta"}


async def test_init_cache_creates_tables(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    async with connect(db) as c:
        rows = await c.execute_fetchall(
            "SELECT name FROM sqlite_master WHERE type='table'")
    assert EXPECTED <= {r[0] for r in rows}


async def test_init_cache_idempotent(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    await init_cache(db)  # must not raise
