import aiosqlite

from pmct.store import repo


async def run_lifecycle(
    db: aiosqlite.Connection, gamma_api, *, mode: str, now: str
) -> int:
    """Settle/redeem open copies whose market has resolved. Returns count settled."""
    settled = 0
    for copy in await repo.list_open_copies(db):
        if not await gamma_api.is_resolved(copy["market_id"]):
            continue
        exec_id = f"redeem_{copy['market_id']}_{copy['side']}"
        await repo.record_execution(
            db, exec_id=exec_id, signal_id=None, mode=mode, action="REDEEM",
            shares=copy["shares"], size_usdc=copy["size_usdc"],
            price=copy["entry_price"], order_id=None, result="filled", ts=now,
        )
        await repo.close_copy(db, copy["market_id"], copy["side"],
                              status="settled")
        settled += 1
    return settled
