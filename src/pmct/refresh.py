from datetime import datetime

import aiosqlite

from pmct.discovery import discover_candidates
from pmct.scorer import run_scorer
from pmct.store import repo


async def refresh_tracked(
    data_api, db: aiosqlite.Connection, *, settings, now: datetime, now_iso: str
) -> list[str]:
    """Discover new candidates, then score/rank the FULL accumulated universe.

    Discovery seeds the `accounts` table from the latest trades-feed batch; the
    scorer then ranks every account ever discovered (not just this batch), so the
    tracked universe grows as accounts accumulate across polls.
    """
    await discover_candidates(
        data_api, db,
        large_trade_min_usdc=getattr(settings, "large_trade_min_usdc", 1000.0),
        now=now_iso,
    )
    candidates = await repo.list_accounts(db)
    return await run_scorer(
        data_api, db, candidates=candidates,
        min_resolved=settings.scorer_min_resolved,
        min_roi=settings.scorer_min_roi,
        window_days=settings.scorer_window_days,
        now=now, scored_at=now_iso,
    )
