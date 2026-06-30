from contextlib import asynccontextmanager

import aiosqlite

CACHE_SCHEMA = """
CREATE TABLE IF NOT EXISTS bt_trades (
    address    TEXT NOT NULL,
    trade_id   TEXT PRIMARY KEY,
    market_id  TEXT NOT NULL,
    side       TEXT NOT NULL,
    action     TEXT NOT NULL,
    size       REAL NOT NULL,
    price      REAL,
    ts         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bt_resolutions (
    market_id       TEXT PRIMARY KEY,
    resolved        INTEGER NOT NULL,
    winning_outcome TEXT,
    volume          REAL,
    end_date        TEXT
);
CREATE TABLE IF NOT EXISTS bt_price_series (
    token_id TEXT NOT NULL,
    t        INTEGER NOT NULL,
    p        REAL NOT NULL,
    PRIMARY KEY (token_id, t)
);
CREATE TABLE IF NOT EXISTS bt_fetch_cursor (
    address TEXT PRIMARY KEY,
    last_ts TEXT
);
CREATE TABLE IF NOT EXISTS bt_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bt_token_map (
    market_id TEXT NOT NULL,
    side      TEXT NOT NULL,
    token_id  TEXT NOT NULL,
    PRIMARY KEY (market_id, side)
);
"""


async def init_cache(db_path: str) -> None:
    """Create all cache tables if absent. Idempotent."""
    async with aiosqlite.connect(db_path) as db:
        await db.executescript(CACHE_SCHEMA)
        await db.commit()


@asynccontextmanager
async def connect(db_path: str):
    db = await aiosqlite.connect(db_path)
    try:
        yield db
    finally:
        await db.close()


async def upsert_trade(
    db: aiosqlite.Connection, *, address: str, trade_id: str, market_id: str,
    side: str, action: str, size: float, price: float | None, ts: str,
) -> None:
    await db.execute(
        "INSERT INTO bt_trades (address, trade_id, market_id, side, action, "
        "size, price, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(trade_id) DO NOTHING",
        (address, trade_id, market_id, side, action, size, price, ts),
    )


async def count_trades(db: aiosqlite.Connection) -> int:
    rows = await db.execute_fetchall("SELECT COUNT(*) FROM bt_trades")
    return rows[0][0]


async def get_cursor(db: aiosqlite.Connection, address: str) -> str | None:
    rows = await db.execute_fetchall(
        "SELECT last_ts FROM bt_fetch_cursor WHERE address = ?", (address,))
    return rows[0][0] if rows else None


async def set_cursor(db: aiosqlite.Connection, address: str, last_ts: str) -> None:
    await db.execute(
        "INSERT INTO bt_fetch_cursor (address, last_ts) VALUES (?, ?) "
        "ON CONFLICT(address) DO UPDATE SET last_ts = excluded.last_ts",
        (address, last_ts),
    )


async def upsert_resolution(
    db: aiosqlite.Connection, *, market_id: str, resolved: bool,
    winning_outcome: str | None, volume: float | None, end_date: str | None,
) -> None:
    await db.execute(
        "INSERT INTO bt_resolutions (market_id, resolved, winning_outcome, "
        "volume, end_date) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(market_id) DO UPDATE SET resolved=excluded.resolved, "
        "winning_outcome=excluded.winning_outcome, volume=excluded.volume, "
        "end_date=excluded.end_date",
        (market_id, 1 if resolved else 0, winning_outcome, volume, end_date),
    )


async def insert_price_points(
    db: aiosqlite.Connection, token_id: str, points: list[tuple[int, float]]
) -> None:
    await db.executemany(
        "INSERT INTO bt_price_series (token_id, t, p) VALUES (?, ?, ?) "
        "ON CONFLICT(token_id, t) DO NOTHING",
        [(token_id, t, p) for t, p in points],
    )


async def upsert_token_map(
    db: aiosqlite.Connection, market_id: str, side: str, token_id: str
) -> None:
    await db.execute(
        "INSERT INTO bt_token_map (market_id, side, token_id) VALUES (?, ?, ?) "
        "ON CONFLICT(market_id, side) DO UPDATE SET token_id = excluded.token_id",
        (market_id, side, token_id),
    )


async def load_token_map(db: aiosqlite.Connection) -> dict:
    """Return {(market_id, side): token_id} for backtest book/series routing."""
    rows = await db.execute_fetchall(
        "SELECT market_id, side, token_id FROM bt_token_map")
    return {(m, s): t for m, s, t in rows}
