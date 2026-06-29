from datetime import datetime

import aiosqlite

from pmct.discovery import discover_candidates
from pmct.scorer import run_scorer


async def refresh_tracked(
    data_api, db: aiosqlite.Connection, *, settings, now: datetime, now_iso: str
) -> list[str]:
    """Discover candidates then score/rank them into the tracked set."""
    candidates = await discover_candidates(
        data_api, db,
        large_trade_min_usdc=getattr(settings, "large_trade_min_usdc", 1000.0),
        limit=100, now=now_iso,
    )
    return await run_scorer(
        data_api, db, candidates=candidates,
        min_resolved=settings.scorer_min_resolved,
        min_roi=settings.scorer_min_roi,
        window_days=settings.scorer_window_days,
        now=now, scored_at=now_iso,
    )
