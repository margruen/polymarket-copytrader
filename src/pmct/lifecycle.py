import aiosqlite

from pmct.store import repo


async def run_lifecycle(
    db: aiosqlite.Connection, resolver, *, mode: str, now: str
) -> int:
    """Settle open copies whose market has resolved, recording win/loss + P&L.

    `resolver.resolution(market_id)` returns an object with `.resolved` and
    `.winning_outcome`. A copy on the winning outcome pays 1.0/share, else 0.0.
    Returns the count settled.
    """
    settled = 0
    for copy in await repo.list_open_copies(db):
        res = await resolver.resolution(copy["market_id"])
        if not res.resolved:
            continue
        payout = 1.0 if copy["side"] == res.winning_outcome else 0.0
        realized = copy["shares"] * payout - copy["size_usdc"]
        exec_id = f"redeem_{copy['market_id']}_{copy['side']}"
        await repo.record_execution(
            db, exec_id=exec_id, signal_id=None, mode=mode, action="REDEEM",
            shares=copy["shares"], size_usdc=copy["size_usdc"], price=payout,
            order_id=None, result="filled", ts=now,
        )
        await repo.settle_copy(db, copy["market_id"], copy["side"],
                               won=payout == 1.0, realized_pnl=realized)
        settled += 1
    return settled
