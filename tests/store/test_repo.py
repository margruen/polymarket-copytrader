from pmct.store.db import init_db, connect
from pmct.store import repo


async def test_upsert_account_is_idempotent(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.upsert_account(db, "0xAAA", "leaderboard", "2026-06-30T00:00:00")
        await repo.upsert_account(db, "0xAAA", "large_trade", "2026-06-30T01:00:00")
        await db.commit()
        rows = await db.execute_fetchall("SELECT address, source FROM accounts")
    assert rows == [("0xAAA", "leaderboard")]  # first_seen wins, no duplicate


async def test_replace_tracked_sets_active_set(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.replace_tracked(db, ["0xA", "0xB"], "2026-06-30T00:00:00")
        await db.commit()
        first = await repo.get_tracked(db)
        await repo.replace_tracked(db, ["0xB", "0xC"], "2026-06-30T02:00:00")
        await db.commit()
        second = await repo.get_tracked(db)
    assert set(first) == {"0xA", "0xB"}
    assert set(second) == {"0xB", "0xC"}   # 0xA dropped, 0xC added


async def test_save_score_round_trips(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.save_score(
            db, address="0xA", window="90d", resolved_win_rate=0.6,
            roi=0.3, n_resolved=30, recency_pnl=50.0, rank=1,
            scored_at="2026-06-30T00:00:00",
        )
        await db.commit()
        rows = await db.execute_fetchall(
            "SELECT address, roi, rank FROM account_scores"
        )
    assert rows == [("0xA", 0.3, 1)]
