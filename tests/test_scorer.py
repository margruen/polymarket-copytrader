from datetime import datetime

from pmct.polymarket.data_api import Position
from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.scorer import run_scorer


class FakeDataAPI:
    def __init__(self, by_addr):
        self._by_addr = by_addr

    async def positions(self, address):
        return self._by_addr.get(address, [])


def _resolved(market, pnl, cost):
    return Position(market_id=market, side="YES", cost_usdc=cost,
                    realized_pnl=pnl, resolved=True,
                    resolved_at="2026-06-25T00:00:00")


async def test_run_scorer_tracks_only_eligible(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    # 0xGOOD: 25 resolved, positive roi -> tracked
    # 0xFEW: 5 resolved -> filtered by min_resolved
    api = FakeDataAPI({
        "0xGOOD": [_resolved(f"g{i}", pnl=10, cost=100) for i in range(25)],
        "0xFEW": [_resolved(f"f{i}", pnl=10, cost=100) for i in range(5)],
    })
    async with connect(db_path) as db:
        tracked = await run_scorer(
            api, db, candidates=["0xGOOD", "0xFEW"],
            min_resolved=20, min_roi=0.0, window_days=90,
            now=datetime(2026, 6, 30), scored_at="2026-06-30T00:00:00",
        )
        await db.commit()
        active = await repo.get_tracked(db)
        score_rows = await db.execute_fetchall(
            "SELECT address FROM account_scores ORDER BY address"
        )
    assert tracked == ["0xGOOD"]
    assert active == ["0xGOOD"]
    # both candidates are scored & persisted, even the filtered one
    assert {r[0] for r in score_rows} == {"0xGOOD", "0xFEW"}
