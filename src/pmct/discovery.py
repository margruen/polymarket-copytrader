import aiosqlite

from pmct.store import repo


async def discover_candidates(
    data_api, db: aiosqlite.Connection, *, large_trade_min_usdc: float,
    now: str, pages: int = 1,
) -> list[str]:
    """Seed candidate accounts from large-trade activity.

    Polymarket exposes no public leaderboard endpoint, so candidates are sourced
    from the global trades feed: any account placing a trade above the notional
    threshold becomes a candidate. The scorer then re-ranks on resolved-market
    performance (see scoring.py).
    """
    candidates: list[str] = []
    addrs = await data_api.large_trades(min_usdc=large_trade_min_usdc, pages=pages)
    for addr in addrs:
        await repo.upsert_account(db, addr, "large_trade", now)
        if addr not in candidates:
            candidates.append(addr)
    return candidates
