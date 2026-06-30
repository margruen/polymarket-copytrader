from pmct.backtest.store import (
    init_cache, connect, upsert_trade, upsert_resolution, insert_price_points)
from pmct.backtest.run import load_groups, run_backtest

_FLAT_SERIES = [(0, 0.5), (4102444800, 0.5)]   # 0.5 from epoch 0 to year 2100


async def test_load_groups_groups_by_account_market(tmp_path):
    db_path = str(tmp_path / "bt.db")
    await init_cache(db_path)
    async with connect(db_path) as db:
        await upsert_trade(db, address="0xA", trade_id="t1", market_id="m1",
                           side="Yes", action="BUY", size=100, price=0.5,
                           ts="2026-09-01T00:00:00+00:00")
        await db.commit()
        groups = await load_groups(db)
    assert list(groups.keys()) == [("0xA", "m1")]
    assert groups[("0xA", "m1")][0].trade_id == "t1"


async def _seed_walk_forward(db):
    # pre-T resolved winner (training data so 0xA gets ranked)
    await upsert_trade(db, address="0xA", trade_id="tr1", market_id="mtrain",
                       side="Yes", action="BUY", size=100, price=0.5,
                       ts="2026-01-01T00:00:00+00:00")
    await upsert_resolution(db, market_id="mtrain", resolved=True,
                            winning_outcome="Yes", volume=1000.0,
                            end_date="2026-02-01T00:00:00Z")
    await insert_price_points(db, "mtrain|Yes", _FLAT_SERIES)
    # post-T resolved winner (the market we copy in the test window)
    await upsert_trade(db, address="0xA", trade_id="t1", market_id="m1",
                       side="Yes", action="BUY", size=100, price=0.5,
                       ts="2026-09-01T00:00:00+00:00")
    await upsert_resolution(db, market_id="m1", resolved=True,
                            winning_outcome="Yes", volume=1000.0,
                            end_date="2026-10-01T00:00:00Z")
    await insert_price_points(db, "m1|Yes", _FLAT_SERIES)


async def test_run_backtest_produces_cells(tmp_path):
    db_path = str(tmp_path / "bt.db")
    await init_cache(db_path)
    async with connect(db_path) as db:
        await _seed_walk_forward(db)
        await db.commit()
        result = await run_backtest(
            db, split_dates=["2026-06-01T00:00:00+00:00"], lags=[0],
            haircuts=[0.0], top_k=5, default_usdc=50.0, fee_bps=0,
            max_chase=1.0, min_resolved=1, min_roi=0.0, window_days=3650,
            token_key=lambda m, s: f"{m}|{s}",
        )
    cells = result["cells"]
    assert result["per_t_topk"]["2026-06-01T00:00:00+00:00"] == ["0xA"]
    key = ("A", "2026-06-01T00:00:00+00:00", 0, 0.0)
    assert key in cells
    assert cells[key]["n_copies"] == 1
    assert round(cells[key]["pnl_usdc"], 4) == 50.0   # 100 shares Yes-win from $50
    assert result["coverage"]["n_retained"] == 2
