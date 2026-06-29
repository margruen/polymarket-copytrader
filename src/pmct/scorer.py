from datetime import datetime

import aiosqlite

from pmct.scoring import score_account, rank_and_select
from pmct.store import repo


async def run_scorer(
    data_api, db: aiosqlite.Connection, *, candidates: list[str],
    min_resolved: int, min_roi: float, window_days: int,
    now: datetime, scored_at: str,
) -> list[str]:
    """Score every candidate, persist all scores, set tracked = eligible set.

    Returns the tracked addresses (ranked order).
    """
    window = f"{window_days}d"
    scores = []
    for addr in candidates:
        positions = await data_api.positions(addr)
        scores.append(score_account(addr, positions, window_days, now))

    selected = rank_and_select(scores, min_resolved, min_roi)
    selected_addrs = {s.address for s in selected}

    # Persist every score; rank only meaningful for selected (0 otherwise).
    for s in scores:
        await repo.save_score(
            db, address=s.address, window=window,
            resolved_win_rate=s.resolved_win_rate, roi=s.roi,
            n_resolved=s.n_resolved, recency_pnl=s.recency_pnl,
            rank=s.rank if s.address in selected_addrs else 0,
            scored_at=scored_at,
        )

    ranked_addrs = [s.address for s in selected]
    await repo.replace_tracked(db, ranked_addrs, scored_at)
    return ranked_addrs
