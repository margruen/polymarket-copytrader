import aiosqlite

from pmct.store import repo


async def dispatch_pending(
    db: aiosqlite.Connection, *, send, make_nonce, now: str
) -> int:
    """Assign a nonce and notify each un-notified pending signal.

    `send(signal_dict, nonce)` is an injected coroutine (real wiring posts to
    ntfy). Returns the number of signals dispatched.
    """
    pending = await repo.list_pending_unnotified(db)
    for signal in pending:
        nonce = make_nonce()
        await repo.set_nonce(db, signal["id"], nonce)
        await send(signal, nonce)
    return len(pending)
