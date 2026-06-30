from pmct.store.db import init_db, connect
from pmct.store import repo


async def test_settle_copy_records_outcome(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.open_copy(db, market_id="m1", side="Yes", source_address="0xA",
                             copy_ratio=1.0, shares=100, size_usdc=50,
                             entry_price=0.5, opened_at="2026-06-01T00:00:00")
        await repo.settle_copy(db, "m1", "Yes", won=True, realized_pnl=50.0)
        await db.commit()
        full = await repo.get_copy_full(db, "m1", "Yes")
        settled = await repo.list_settled_copies(db)
    assert full["status"] == "settled" and full["shares"] == 0
    assert settled == [{"market_id": "m1", "side": "Yes", "source_address": "0xA",
                        "size_usdc": 50.0, "won": 1, "realized_pnl": 50.0}]


async def test_account_overview_ties_scores_to_copy_outcomes(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.replace_tracked(db, ["0xA"], "2026-06-01T00:00:00")
        await repo.save_score(db, address="0xA", window="90d",
                              resolved_win_rate=0.7, roi=0.4, n_resolved=30,
                              recency_pnl=120.0, rank=1,
                              scored_at="2026-06-01T00:00:00")
        # one open copy, one settled winner
        await repo.open_copy(db, market_id="mOpen", side="Yes", source_address="0xA",
                             copy_ratio=1.0, shares=10, size_usdc=5,
                             entry_price=0.5, opened_at="2026-06-02T00:00:00")
        await repo.open_copy(db, market_id="mWon", side="Yes", source_address="0xA",
                             copy_ratio=1.0, shares=100, size_usdc=50,
                             entry_price=0.5, opened_at="2026-06-01T00:00:00")
        await repo.settle_copy(db, "mWon", "Yes", won=True, realized_pnl=50.0)
        await db.commit()
        ov = await repo.account_overview(db)
    assert len(ov) == 1
    a = ov[0]
    assert a["address"] == "0xA" and a["rank"] == 1
    assert a["resolved_win_rate"] == 0.7 and a["roi"] == 0.4
    assert a["n_open"] == 1 and a["n_settled"] == 1
    assert a["settled_wins"] == 1 and a["realized_pnl"] == 50.0
