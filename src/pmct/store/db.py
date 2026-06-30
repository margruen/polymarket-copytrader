from contextlib import asynccontextmanager
from importlib import resources

import aiosqlite


def _schema_sql() -> str:
    return resources.files("pmct.store").joinpath("schema.sql").read_text()


# Columns added after the initial schema shipped. Applied idempotently on init
# so existing databases gain them without a manual migration.
_MIGRATIONS = [
    "ALTER TABLE copied_positions ADD COLUMN won INTEGER",
    "ALTER TABLE copied_positions ADD COLUMN realized_pnl REAL",
]


async def init_db(db_path: str) -> None:
    """Create all tables if they do not exist, then apply additive migrations.
    Idempotent."""
    async with aiosqlite.connect(db_path) as db:
        await db.executescript(_schema_sql())
        for stmt in _MIGRATIONS:
            try:
                await db.execute(stmt)
            except aiosqlite.OperationalError:
                pass   # column already exists
        await db.commit()


@asynccontextmanager
async def connect(db_path: str):
    """Yield an aiosqlite connection with foreign keys + row access enabled."""
    db = await aiosqlite.connect(db_path)
    try:
        await db.execute("PRAGMA foreign_keys = ON")
        yield db
    finally:
        await db.close()
