from datetime import datetime, timedelta

import aiosqlite

from pmct.discovery import discover_candidates
from pmct.scorer import run_scorer
from pmct.winners import discover_winners
from pmct.store import repo


async def refresh_tracked(
    data_api, db: aiosqlite.Connection, *, settings, now: datetime, now_iso: str,
    gamma_api=None, clob_api=None, winner_data_api=None,
    include_categories=frozenset(),
) -> list[str]:
    """Primary: winners-from-resolved-markets (validated, ranked) -> tracked.
    Fallback (config-gated): /trades seeding + cashPnl scorer."""
    if gamma_api is not None and clob_api is not None and winner_data_api is not None:
        cutoff = (now - timedelta(days=settings.winner_scan_window_days)).isoformat()
        split = (now - timedelta(days=settings.winner_split_days)).isoformat()
        winners = await discover_winners(
            gamma_api, clob_api, winner_data_api, db,
            categories=include_categories, cutoff_ts=cutoff, split_ts=split,
            top_n=settings.winner_top_n, scan_pages=settings.winner_scan_pages,
            max_pages=settings.winner_max_pages, top_k=settings.winner_top_k,
            min_train_markets=settings.winner_min_train_markets,
            min_holdout_markets=settings.winner_min_holdout_markets,
            min_holdout=settings.winner_min_holdout, now=now_iso)
        if winners:
            await repo.replace_tracked(db, winners, now_iso)
            return winners

    if not getattr(settings, "discovery_trades_fallback", True):
        await repo.replace_tracked(db, [], now_iso)
        return []

    candidates = await discover_candidates(
        data_api, db,
        large_trade_min_usdc=getattr(settings, "large_trade_min_usdc", 1000.0),
        pages=getattr(settings, "large_trade_pages", 1), now=now_iso)
    return await run_scorer(
        data_api, db, candidates=candidates,
        min_resolved=settings.scorer_min_resolved, min_roi=settings.scorer_min_roi,
        window_days=settings.scorer_window_days, now=now, scored_at=now_iso)
