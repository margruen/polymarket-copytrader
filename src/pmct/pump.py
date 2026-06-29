import aiosqlite

from pmct.executor import execute_signal
from pmct.store import repo


async def pump_approved(
    db: aiosqlite.Connection, *, settings, placer, get_book, now: str
) -> int:
    """Execute every approved signal. Returns the number processed."""
    approved = await repo.list_approved(db)
    for signal in approved:
        await execute_signal(
            db, signal["id"], settings=settings, placer=placer,
            get_book=get_book, now=now,
        )
    return len(approved)
