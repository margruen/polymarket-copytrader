from datetime import datetime, timezone

from pmct.polymarket.data_api import Position
from pmct.scoring import score_account, rank_and_select
from pmct.backtest.engine import settle_group


def _epoch(ts: str) -> int:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def _resolved_before(end_date: str | None, split_ts: str) -> bool:
    """True only if the market's resolution time is strictly before T.

    This is the walk-forward guard: a market entered pre-T but resolved AFTER T
    must NOT inform the ranking, or its future outcome leaks into training.
    """
    if not end_date:
        return False
    return _epoch(end_date) < _epoch(split_ts)


def split_groups(groups: dict, split_ts: str) -> tuple[dict, dict]:
    """Partition {(account, market): [trades]} by first-trade time vs split_ts."""
    train, test = {}, {}
    for key, trades in groups.items():
        first_ts = min(t.ts for t in trades)
        (train if first_ts < split_ts else test)[key] = trades
    return train, test


def train_rank(
    train_groups: dict, *, resolutions: dict, arrivals: dict, split_ts: str,
    lag, haircut, max_chase, default_usdc, fee_bps, min_resolved, min_roi,
    window_days, now, top_k,
) -> list[str]:
    """Rank accounts on their OWN realized P&L over markets **resolved before T**,
    using each market's own price series for fills, and return the top-K.

    `resolutions` maps market_id -> (winning_outcome, resolved, end_date).
    `arrivals` maps (market_id, side) -> arrival(iso_ts) -> price.
    """
    by_account: dict[str, list[Position]] = {}
    for (account, market_id), trades in train_groups.items():
        win, resolved, end_date = resolutions.get(market_id, (None, False, None))
        if not resolved or not _resolved_before(end_date, split_ts):
            continue
        recs = settle_group(
            trades, mode="A", winning_outcome=win, resolved=True,
            arrival=arrivals[(market_id, trades[0].side)], lag=lag,
            haircut=haircut, max_chase=max_chase, default_usdc=default_usdc,
            fee_bps=fee_bps,
        )
        for r in recs:
            if r.missed or r.open_unresolved:
                continue
            by_account.setdefault(account, []).append(Position(
                market_id=market_id, side=r.side, cost_usdc=r.capital_usdc,
                realized_pnl=r.pnl_usdc, resolved=True, resolved_at=now,
            ))
    now_dt = datetime.fromisoformat(now)
    scores = [score_account(a, ps, window_days, now_dt)
              for a, ps in by_account.items()]
    selected = rank_and_select(scores, min_resolved, min_roi)
    return [s.address for s in selected[:top_k]]
