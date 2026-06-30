from pmct.store.db import init_db, connect
from pmct.store import repo


async def test_winner_stats_round_trip(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.upsert_winner_stats(db, "0xA", correct_markets=12,
                                       edge_score=4.2, holdout_score=1.1,
                                       updated_at="2026-06-30T00:00:00")
        await repo.upsert_winner_stats(db, "0xA", correct_markets=15,
                                       edge_score=5.0, holdout_score=1.4,
                                       updated_at="2026-06-30T01:00:00")  # upsert
        await db.commit()
        rows = await repo.winner_stats(db)
    assert rows == {"0xA": {"correct_markets": 15, "edge_score": 5.0,
                            "holdout_score": 1.4}}
