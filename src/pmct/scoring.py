from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from pmct.polymarket.data_api import Position


def _aware(dt: datetime) -> datetime:
    """Coerce a datetime to tz-aware UTC (assume UTC if naive)."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _parse_resolved_at(value: str) -> datetime | None:
    try:
        return _aware(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except (ValueError, AttributeError):
        return None


@dataclass
class AccountScore:
    address: str
    resolved_win_rate: float
    roi: float
    n_resolved: int
    recency_pnl: float
    rank: int = 0


def score_account(
    address: str, positions: list[Position], window_days: int, now: datetime
) -> AccountScore:
    resolved = [p for p in positions if p.resolved]
    n = len(resolved)
    if n == 0:
        return AccountScore(address, 0.0, 0.0, 0, 0.0)

    wins = sum(1 for p in resolved if p.realized_pnl > 0)
    total_pnl = sum(p.realized_pnl for p in resolved)
    total_cost = sum(p.cost_usdc for p in resolved)
    cutoff = _aware(now) - timedelta(days=window_days)
    recency = 0.0
    for p in resolved:
        if p.resolved_at is None:
            continue
        parsed = _parse_resolved_at(p.resolved_at)
        if parsed is not None and parsed >= cutoff:
            recency += p.realized_pnl
    return AccountScore(
        address=address,
        resolved_win_rate=wins / n,
        roi=(total_pnl / total_cost) if total_cost else 0.0,
        n_resolved=n,
        recency_pnl=recency,
    )


def rank_and_select(
    scores: list[AccountScore], min_resolved: int, min_roi: float
) -> list[AccountScore]:
    eligible = [
        s for s in scores if s.n_resolved >= min_resolved and s.roi >= min_roi
    ]
    eligible.sort(key=lambda s: (s.roi, s.resolved_win_rate), reverse=True)
    for i, s in enumerate(eligible, start=1):
        s.rank = i
    return eligible
