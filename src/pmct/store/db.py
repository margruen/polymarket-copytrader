from contextlib import asynccontextmanager
from importlib import resources

import aiosqlite


def _schema_sql() -> str:
    return resources.files("pmct.store").joinpath("schema.sql").read_text()


async def init_db(db_path: str) -> None:
    """Create all tables if they do not exist. Idempotent."""
    async with aiosqlite.connect(db_path) as db:
        await db.executescript(_schema_sql())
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
