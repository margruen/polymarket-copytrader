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
