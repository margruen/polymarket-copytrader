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


async def record_execution(
    db: aiosqlite.Connection, *, exec_id: str, signal_id: str | None, mode: str,
    action: str, shares: float, size_usdc: float, price: float,
    order_id: str | None, result: str, ts: str,
) -> None:
    await db.execute(
        "INSERT INTO executions (id, signal_id, mode, action, shares, size_usdc, "
        "price, order_id, result, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (exec_id, signal_id, mode, action, shares, size_usdc, price, order_id,
         result, ts),
    )


async def daily_spent_usdc(db: aiosqlite.Connection, day_prefix: str) -> float:
    rows = await db.execute_fetchall(
        "SELECT COALESCE(SUM(size_usdc), 0) FROM executions "
        "WHERE action = 'BUY' AND result IN ('filled', 'partial') "
        "AND ts LIKE ?",
        (day_prefix + "%",),
    )
    return rows[0][0]


async def count_open_positions(db: aiosqlite.Connection) -> int:
    rows = await db.execute_fetchall(
        "SELECT COUNT(*) FROM copied_positions WHERE status = 'open'"
    )
    return rows[0][0]


async def open_copy(
    db: aiosqlite.Connection, *, market_id: str, side: str, source_address: str,
    copy_ratio: float, shares: float, size_usdc: float, entry_price: float,
    opened_at: str,
) -> None:
    await db.execute(
        "INSERT INTO copied_positions (market_id, side, source_address, "
        "copy_ratio, shares, size_usdc, entry_price, opened_at, status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open') "
        "ON CONFLICT(market_id, side) DO UPDATE SET "
        "shares = copied_positions.shares + excluded.shares, "
        "size_usdc = copied_positions.size_usdc + excluded.size_usdc, "
        "status = 'open'",
        (market_id, side, source_address, copy_ratio, shares, size_usdc,
         entry_price, opened_at),
    )


async def get_copy_full(
    db: aiosqlite.Connection, market_id: str, side: str
) -> dict | None:
    rows = await db.execute_fetchall(
        "SELECT market_id, side, source_address, copy_ratio, shares, size_usdc, "
        "entry_price, status, won, realized_pnl FROM copied_positions "
        "WHERE market_id = ? AND side = ?",
        (market_id, side),
    )
    if not rows:
        return None
    keys = ["market_id", "side", "source_address", "copy_ratio", "shares",
            "size_usdc", "entry_price", "status", "won", "realized_pnl"]
    return dict(zip(keys, rows[0]))


async def reduce_copy(
    db: aiosqlite.Connection, market_id: str, side: str, shares_removed: float
) -> None:
    await db.execute(
        "UPDATE copied_positions SET shares = shares - ? "
        "WHERE market_id = ? AND side = ?",
        (shares_removed, market_id, side),
    )


async def close_copy(
    db: aiosqlite.Connection, market_id: str, side: str, status: str = "closed"
) -> None:
    await db.execute(
        "UPDATE copied_positions SET status = ?, shares = 0 "
        "WHERE market_id = ? AND side = ?",
        (status, market_id, side),
    )


async def list_open_copies(db: aiosqlite.Connection) -> list[dict]:
    rows = await db.execute_fetchall(
        "SELECT market_id, side, source_address, copy_ratio, shares, size_usdc, "
        "entry_price, status FROM copied_positions WHERE status = 'open'"
    )
    keys = ["market_id", "side", "source_address", "copy_ratio", "shares",
            "size_usdc", "entry_price", "status"]
    return [dict(zip(keys, r)) for r in rows]


async def execute_pickup(db: aiosqlite.Connection, signal_id: str) -> bool:
    """Atomically flip approved -> executing. True if this caller won the race."""
    cur = await db.execute(
        "UPDATE signals SET status = 'executing' "
        "WHERE id = ? AND status = 'approved'",
        (signal_id,),
    )
    return cur.rowcount == 1


async def set_signal_status(
    db: aiosqlite.Connection, signal_id: str, status: str
) -> None:
    await db.execute(
        "UPDATE signals SET status = ? WHERE id = ?", (status, signal_id)
    )


async def list_pending_unnotified(db: aiosqlite.Connection) -> list[dict]:
    rows = await db.execute_fetchall(
        f"SELECT {_SIGNAL_COLUMNS} FROM signals "
        "WHERE status = 'pending' AND nonce IS NULL ORDER BY created_at"
    )
    return [_signal_row_to_dict(r) for r in rows]


async def list_approved(db: aiosqlite.Connection) -> list[dict]:
    rows = await db.execute_fetchall(
        f"SELECT {_SIGNAL_COLUMNS} FROM signals WHERE status = 'approved' "
        "ORDER BY created_at"
    )
    return [_signal_row_to_dict(r) for r in rows]


async def list_accounts(db: aiosqlite.Connection) -> list[str]:
    rows = await db.execute_fetchall("SELECT address FROM accounts ORDER BY address")
    return [r[0] for r in rows]


async def settle_copy(
    db: aiosqlite.Connection, market_id: str, side: str, *, won: bool,
    realized_pnl: float,
) -> None:
    """Mark a copy settled at resolution, recording win/loss + realized P&L."""
    await db.execute(
        "UPDATE copied_positions SET status='settled', shares=0, won=?, "
        "realized_pnl=? WHERE market_id=? AND side=?",
        (1 if won else 0, realized_pnl, market_id, side),
    )


async def list_settled_copies(
    db: aiosqlite.Connection, limit: int = 50
) -> list[dict]:
    rows = await db.execute_fetchall(
        "SELECT market_id, side, source_address, size_usdc, won, realized_pnl "
        "FROM copied_positions WHERE status='settled' ORDER BY opened_at DESC "
        "LIMIT ?", (limit,))
    keys = ["market_id", "side", "source_address", "size_usdc", "won",
            "realized_pnl"]
    return [dict(zip(keys, r)) for r in rows]


async def account_overview(db: aiosqlite.Connection) -> list[dict]:
    """Per active tracked account: latest score + copy counts/outcomes.

    The instrument for setting screener params from observed behaviour —
    which accounts are tracked, their quality, and how their copies resolve.
    """
    out = []
    for address in await get_tracked(db):
        srows = await db.execute_fetchall(
            "SELECT resolved_win_rate, roi, n_resolved, recency_pnl, rank "
            "FROM account_scores WHERE address=? ORDER BY scored_at DESC LIMIT 1",
            (address,))
        score = (dict(zip(
            ["resolved_win_rate", "roi", "n_resolved", "recency_pnl", "rank"],
            srows[0])) if srows else {})
        crows = await db.execute_fetchall(
            "SELECT status, COUNT(*) FROM copied_positions WHERE source_address=? "
            "GROUP BY status", (address,))
        counts = {st: n for st, n in crows}
        wrows = await db.execute_fetchall(
            "SELECT COALESCE(SUM(won),0), COALESCE(SUM(realized_pnl),0) "
            "FROM copied_positions WHERE source_address=? AND status='settled'",
            (address,))
        wins, realized = wrows[0]
        # winner-discovery stats (primary path populates these, not account_scores)
        wnrows = await db.execute_fetchall(
            "SELECT correct_markets, edge_score, holdout_score FROM winner_stats "
            "WHERE address=?", (address,))
        wn = (dict(zip(["correct_markets", "edge_score", "holdout_score"], wnrows[0]))
              if wnrows else {})
        out.append({
            "address": address,
            "rank": score.get("rank"),
            "resolved_win_rate": score.get("resolved_win_rate"),
            "roi": score.get("roi"),
            "n_resolved": score.get("n_resolved"),
            "recency_pnl": score.get("recency_pnl"),
            "correct_markets": wn.get("correct_markets"),
            "edge_score": wn.get("edge_score"),
            "holdout_score": wn.get("holdout_score"),
            "n_open": counts.get("open", 0),
            "n_settled": counts.get("settled", 0),
            "settled_wins": wins,
            "realized_pnl": realized,
        })
    return out


async def upsert_market_title(
    db: aiosqlite.Connection, market_id: str, title: str
) -> None:
    if not title:
        return
    await db.execute(
        "INSERT INTO market_titles (market_id, title) VALUES (?, ?) "
        "ON CONFLICT(market_id) DO UPDATE SET title = excluded.title",
        (market_id, title),
    )


async def market_titles(db: aiosqlite.Connection) -> dict:
    rows = await db.execute_fetchall("SELECT market_id, title FROM market_titles")
    return {m: t for m, t in rows}


async def upsert_winner_stats(
    db: aiosqlite.Connection, address: str, *, correct_markets: int,
    edge_score: float, holdout_score: float | None, updated_at: str,
) -> None:
    await db.execute(
        "INSERT INTO winner_stats (address, correct_markets, edge_score, "
        "holdout_score, updated_at) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(address) DO UPDATE SET correct_markets=excluded.correct_markets, "
        "edge_score=excluded.edge_score, holdout_score=excluded.holdout_score, "
        "updated_at=excluded.updated_at",
        (address, correct_markets, edge_score, holdout_score, updated_at),
    )


async def winner_stats(db: aiosqlite.Connection) -> dict:
    rows = await db.execute_fetchall(
        "SELECT address, correct_markets, edge_score, holdout_score FROM winner_stats")
    return {a: {"correct_markets": cm, "edge_score": es, "holdout_score": hs}
            for a, cm, es, hs in rows}


async def set_account_source(
    db: aiosqlite.Connection, address: str, source: str
) -> None:
    """Force an account's discovery source (e.g. promote to 'winner' even if it
    was previously seeded by another path). upsert_account is first-write-wins."""
    await db.execute(
        "UPDATE accounts SET source = ? WHERE address = ?", (source, address))
