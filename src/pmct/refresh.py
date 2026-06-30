from datetime import datetime

import aiosqlite

from pmct.discovery import discover_candidates
from pmct.scorer import run_scorer
from pmct.store import repo


async def refresh_tracked(
    data_api, db: aiosqlite.Connection, *, settings, now: datetime, now_iso: str
) -> list[str]:
    """Discover a wide candidate batch (paginated trades feed), then score/rank it.

    Scoring the freshly-discovered batch (now hundreds of accounts via pagination)
    keeps each refresh bounded while covering a broad pool; the accounts table
    still accumulates for history.
    """
    candidates = await discover_candidates(
        data_api, db,
        large_trade_min_usdc=getattr(settings, "large_trade_min_usdc", 1000.0),
        pages=getattr(settings, "large_trade_pages", 1),
        now=now_iso,
    )
    return await run_scorer(
        data_api, db, candidates=candidates,
        min_resolved=settings.scorer_min_resolved,
        min_roi=settings.scorer_min_roi,
        window_days=settings.scorer_window_days,
        now=now, scored_at=now_iso,
    )
