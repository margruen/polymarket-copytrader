from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.lifecycle import run_lifecycle


class FakeGamma:
    def __init__(self, resolved):
        self._resolved = resolved

    async def is_resolved(self, market_id):
        return self._resolved.get(market_id, False)


async def test_lifecycle_settles_resolved_copies_only(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with connect(db_path) as db:
        await repo.open_copy(db, market_id="mR", side="YES", source_address="0xS",
                             copy_ratio=1.0, shares=100, size_usdc=50,
                             entry_price=0.5, opened_at="2026-06-30T00:00:00")
        await repo.open_copy(db, market_id="mO", side="NO", source_address="0xS",
                             copy_ratio=1.0, shares=40, size_usdc=20,
                             entry_price=0.5, opened_at="2026-06-30T00:00:00")
        await db.commit()
        gamma = FakeGamma({"mR": True, "mO": False})
        await run_lifecycle(db, gamma, mode="paper", now="2026-06-30T05:00:00")
        await db.commit()
        resolved_copy = await repo.get_copy_full(db, "mR", "YES")
        open_copy = await repo.get_copy_full(db, "mO", "NO")
        execs = await db.execute_fetchall(
            "SELECT action, result FROM executions")
    assert resolved_copy["status"] == "settled"
    assert open_copy["status"] == "open"
    assert execs == [("REDEEM", "filled")]
