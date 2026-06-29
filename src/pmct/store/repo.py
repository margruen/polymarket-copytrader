import aiosqlite

from pmct.polymarket.data_api import Trade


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


_POSITION_SIGN = {"BUY": 1.0, "SPLIT": 1.0, "SELL": -1.0, "REDEEM": -1.0, "MERGE": -1.0}


async def record_trade(db: aiosqlite.Connection, trade: Trade) -> None:
    await db.execute(
        "INSERT INTO seen_trades (address, trade_id, market_id, side, action, "
        "size, price, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(trade_id) DO NOTHING",
        (trade.address, trade.trade_id, trade.market_id, trade.side,
         trade.action, trade.size, trade.price, trade.ts),
    )


async def position_from_trades(
    db: aiosqlite.Connection, address: str, market_id: str, side: str
) -> float:
    rows = await db.execute_fetchall(
        "SELECT action, size FROM seen_trades "
        "WHERE address = ? AND market_id = ? AND side = ?",
        (address, market_id, side),
    )
    return sum(_POSITION_SIGN.get(action, 0.0) * size for action, size in rows)


async def get_cursor(
    db: aiosqlite.Connection, address: str
) -> tuple[str | None, str | None]:
    rows = await db.execute_fetchall(
        "SELECT last_trade_id, last_ts FROM watcher_cursor WHERE address = ?",
        (address,),
    )
    return (rows[0][0], rows[0][1]) if rows else (None, None)


async def set_cursor(
    db: aiosqlite.Connection, address: str, last_trade_id: str, last_ts: str
) -> None:
    await db.execute(
        "INSERT INTO watcher_cursor (address, last_trade_id, last_ts) "
        "VALUES (?, ?, ?) ON CONFLICT(address) DO UPDATE SET "
        "last_trade_id=excluded.last_trade_id, last_ts=excluded.last_ts",
        (address, last_trade_id, last_ts),
    )


async def insert_signal(
    db: aiosqlite.Connection, *, signal_id: str, type: str, source_address: str,
    market_id: str, side: str, source_trade_id: str, source_size: float,
    price: float | None, consensus_n: int, created_at: str,
) -> bool:
    """Insert a pending signal. Returns True if inserted, False if deduped."""
    cur = await db.execute(
        "INSERT INTO signals (id, type, source_address, market_id, side, "
        "source_trade_id, source_size, price, consensus_n, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?) "
        "ON CONFLICT(source_trade_id) DO NOTHING",
        (signal_id, type, source_address, market_id, side, source_trade_id,
         source_size, price, consensus_n, created_at),
    )
    return cur.rowcount == 1


async def get_copy(
    db: aiosqlite.Connection, market_id: str, side: str
) -> dict | None:
    rows = await db.execute_fetchall(
        "SELECT source_address, status FROM copied_positions "
        "WHERE market_id = ? AND side = ?",
        (market_id, side),
    )
    if not rows:
        return None
    return {"source_address": rows[0][0], "status": rows[0][1]}


async def count_entry_sources(
    db: aiosqlite.Connection, market_id: str, side: str
) -> int:
    rows = await db.execute_fetchall(
        "SELECT COUNT(DISTINCT source_address) FROM signals "
        "WHERE type = 'ENTRY' AND status != 'rejected' "
        "AND market_id = ? AND side = ?",
        (market_id, side),
    )
    return rows[0][0]


_SIGNAL_COLUMNS = (
    "id, type, source_address, market_id, side, source_trade_id, source_size, "
    "price, consensus_n, proposed_shares, proposed_size_usdc, nonce, status, "
    "created_at"
)


def _signal_row_to_dict(row) -> dict:
    keys = [c.strip() for c in _SIGNAL_COLUMNS.split(",")]
    return dict(zip(keys, row))


async def set_nonce(db: aiosqlite.Connection, signal_id: str, nonce: str) -> None:
    await db.execute(
        "UPDATE signals SET nonce = ? WHERE id = ?", (nonce, signal_id)
    )


async def get_signal(db: aiosqlite.Connection, signal_id: str) -> dict | None:
    rows = await db.execute_fetchall(
        f"SELECT {_SIGNAL_COLUMNS} FROM signals WHERE id = ?", (signal_id,)
    )
    return _signal_row_to_dict(rows[0]) if rows else None


async def list_pending(db: aiosqlite.Connection) -> list[dict]:
    rows = await db.execute_fetchall(
        f"SELECT {_SIGNAL_COLUMNS} FROM signals WHERE status = 'pending' "
        "ORDER BY created_at"
    )
    return [_signal_row_to_dict(r) for r in rows]


async def approve_signal(
    db: aiosqlite.Connection, signal_id: str, nonce: str,
    override_usdc: float | None = None,
) -> str:
    """Atomic approve. Returns approved|already_handled|bad_nonce|not_found."""
    rows = await db.execute_fetchall(
        "SELECT status, nonce FROM signals WHERE id = ?", (signal_id,)
    )
    if not rows:
        return "not_found"
    if rows[0][1] != nonce:
        return "bad_nonce"
    cur = await db.execute(
        "UPDATE signals SET status = 'approved', "
        "proposed_size_usdc = COALESCE(?, proposed_size_usdc) "
        "WHERE id = ? AND status = 'pending'",
        (override_usdc, signal_id),
    )
    return "approved" if cur.rowcount == 1 else "already_handled"


async def reject_signal(
    db: aiosqlite.Connection, signal_id: str, nonce: str
) -> str:
    """Atomic reject. Returns rejected|already_handled|bad_nonce|not_found."""
    rows = await db.execute_fetchall(
        "SELECT status, nonce FROM signals WHERE id = ?", (signal_id,)
    )
    if not rows:
        return "not_found"
    if rows[0][1] != nonce:
        return "bad_nonce"
    cur = await db.execute(
        "UPDATE signals SET status = 'rejected' "
        "WHERE id = ? AND status = 'pending'",
        (signal_id,),
    )
    return "rejected" if cur.rowcount == 1 else "already_handled"


async def get_halted(db: aiosqlite.Connection) -> bool:
    rows = await db.execute_fetchall(
        "SELECT value FROM app_state WHERE key = 'halted'"
    )
    return bool(rows) and rows[0][0] == "1"


async def set_halted(db: aiosqlite.Connection, halted: bool) -> None:
    await db.execute(
        "INSERT INTO app_state (key, value) VALUES ('halted', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        ("1" if halted else "0",),
    )
