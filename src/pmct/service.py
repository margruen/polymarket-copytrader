import aiosqlite

from pmct.watcher import run_watcher
from pmct.dispatch import dispatch_pending
from pmct.pump import pump_approved
from pmct.lifecycle import run_lifecycle
from pmct.store import repo


async def run_once(
    db: aiosqlite.Connection, *, data_api, gamma_api, settle_resolver, settings,
    placer, get_book, send, make_nonce, now: str, tags_api=None,
    include_categories=frozenset(), exclude_categories=frozenset(),
) -> None:
    """One orchestration tick: watch -> notify -> execute approved -> lifecycle.

    `gamma_api` resolves market open/closed for the watcher (is_resolved);
    `settle_resolver` resolves the WINNING outcome for settlement (resolution());
    `tags_api`/`exclude_categories` skip unpredictable market categories.
    """
    tracked = await repo.get_tracked(db)
    await run_watcher(
        data_api, gamma_api, db, tracked=tracked,
        min_entry_usdc=settings.min_entry_source_usdc, now=now,
        tags_api=tags_api, include_categories=include_categories,
        exclude_categories=exclude_categories,
    )
    await dispatch_pending(db, send=send, make_nonce=make_nonce, now=now)
    await pump_approved(
        db, settings=settings, placer=placer, get_book=get_book, now=now
    )
    await run_lifecycle(db, settle_resolver, mode=settings.mode, now=now)
