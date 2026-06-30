from pmct.polymarket.gamma_api import Resolution
from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.lifecycle import run_lifecycle


class FakeResolver:
    """Exposes .resolution(market_id) -> Resolution (resolved + winning_outcome)."""
    def __init__(self, by_market):
        self._by = by_market   # market_id -> (resolved, winning_outcome)

    async def resolution(self, market_id):
        resolved, winner = self._by.get(market_id, (False, None))
        return Resolution(market_id, resolved, winner, None, None)


async def test_lifecycle_settles_with_outcome_and_pnl(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        # mWin: our Yes wins -> payout 1; mLose: our Yes loses -> payout 0; mOpen: unresolved
        await repo.open_copy(db, market_id="mWin", side="Yes", source_address="0xS",
                             copy_ratio=1.0, shares=100, size_usdc=50,
                             entry_price=0.5, opened_at="2026-06-30T00:00:00")
        await repo.open_copy(db, market_id="mLose", side="Yes", source_address="0xS",
                             copy_ratio=1.0, shares=40, size_usdc=20,
                             entry_price=0.5, opened_at="2026-06-30T00:00:00")
        await repo.open_copy(db, market_id="mOpen", side="No", source_address="0xS",
                             copy_ratio=1.0, shares=10, size_usdc=5,
                             entry_price=0.5, opened_at="2026-06-30T00:00:00")
        await db.commit()
        resolver = FakeResolver({"mWin": (True, "Yes"), "mLose": (True, "No"),
                                 "mOpen": (False, None)})
        n = await run_lifecycle(db, resolver, mode="paper",
                                now="2026-06-30T05:00:00")
        await db.commit()
        win = await repo.get_copy_full(db, "mWin", "Yes")
        lose = await repo.get_copy_full(db, "mLose", "Yes")
        opn = await repo.get_copy_full(db, "mOpen", "No")
        execs = await db.execute_fetchall(
            "SELECT action, price FROM executions ORDER BY id")
    assert n == 2
    assert win["status"] == "settled" and win["won"] == 1
    assert round(win["realized_pnl"], 4) == 50.0       # 100*1 - 50
    assert lose["status"] == "settled" and lose["won"] == 0
    assert round(lose["realized_pnl"], 4) == -20.0     # 40*0 - 20
    assert opn["status"] == "open"
    # REDEEM recorded at the payout price (1.0 win, 0.0 loss)
    assert sorted(p for a, p in execs if a == "REDEEM") == [0.0, 1.0]
