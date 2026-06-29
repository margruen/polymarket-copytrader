import aiosqlite


async def upsert_account(
    db: aiosqlite.Connection, address: str, source: str, first_seen: str
) -> None:
    await db.execute(
        "INSERT INTO accounts (address, first_seen, source) VALUES (?, ?, ?) "
        "ON CONFLICT(address) DO NOTHING",
        (address, first_seen, source),
    )


async def save_score(
    db: aiosqlite.Connection, *, address: str, window: str,
    resolved_win_rate: float, roi: float, n_resolved: int,
    recency_pnl: float, rank: int, scored_at: str,
) -> None:
    await db.execute(
        "INSERT INTO account_scores (address, window, resolved_win_rate, roi, "
        "n_resolved, recency_pnl, rank, scored_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(address, window, scored_at) DO UPDATE SET "
        "resolved_win_rate=excluded.resolved_win_rate, roi=excluded.roi, "
        "n_resolved=excluded.n_resolved, recency_pnl=excluded.recency_pnl, "
        "rank=excluded.rank",
        (address, window, resolved_win_rate, roi, n_resolved, recency_pnl,
         rank, scored_at),
    )


async def replace_tracked(
    db: aiosqlite.Connection, addresses: list[str], added_at: str
) -> None:
    """Make `addresses` the active tracked set: deactivate others, upsert these."""
    await db.execute("UPDATE tracked SET active = 0")
    for addr in addresses:
        await db.execute(
            "INSERT INTO tracked (address, active, added_at) VALUES (?, 1, ?) "
            "ON CONFLICT(address) DO UPDATE SET active = 1",
            (addr, added_at),
        )


async def get_tracked(db: aiosqlite.Connection) -> list[str]:
    rows = await db.execute_fetchall(
        "SELECT address FROM tracked WHERE active = 1 AND excluded = 0"
    )
    return [r[0] for r in rows]
