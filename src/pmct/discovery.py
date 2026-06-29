import aiosqlite

from pmct.store import repo


async def discover_candidates(
    data_api, db: aiosqlite.Connection, *, large_trade_min_usdc: float,
    limit: int, now: str,
) -> list[str]:
    """Seed candidates from leaderboard then large-trade activity.

    Leaderboard is processed first, so an address appearing in both keeps
    source='leaderboard' (upsert_account is first-write-wins).
    """
    candidates: list[str] = []

    lb = await data_api.leaderboard(limit=limit)
    for entry in lb:
        await repo.upsert_account(db, entry.address, "leaderboard", now)
        if entry.address not in candidates:
            candidates.append(entry.address)

    large = await data_api.large_trades(min_usdc=large_trade_min_usdc)
    for addr in large:
        await repo.upsert_account(db, addr, "large_trade", now)
        if addr not in candidates:
            candidates.append(addr)

    return candidates
