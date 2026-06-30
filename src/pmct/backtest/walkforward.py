from datetime import datetime

from pmct.polymarket.data_api import Position
from pmct.scoring import score_account, rank_and_select
from pmct.backtest.engine import settle_group


def split_groups(groups: dict, split_ts: str) -> tuple[dict, dict]:
    """Partition {(account, market): [trades]} by first-trade time vs split_ts."""
    train, test = {}, {}
    for key, trades in groups.items():
        first_ts = min(t.ts for t in trades)
        (train if first_ts < split_ts else test)[key] = trades
    return train, test


def train_rank(
    train_groups: dict, *, resolutions: dict, arrival, lag, haircut, max_chase,
    default_usdc, fee_bps, min_resolved, min_roi, window_days, now, top_k,
) -> list[str]:
    """Score accounts on their OWN realized P&L over resolved pre-T markets, rank,
    return the top-K addresses. resolutions maps market_id -> (winning_outcome, resolved)."""
    by_account: dict[str, list[Position]] = {}
    for (account, market_id), trades in train_groups.items():
        win, resolved = resolutions.get(market_id, (None, False))
        if not resolved:
            continue
        recs = settle_group(
            trades, mode="A", winning_outcome=win, resolved=resolved,
            arrival=arrival, lag=lag, haircut=haircut, max_chase=max_chase,
            default_usdc=default_usdc, fee_bps=fee_bps,
        )
        for r in recs:
            if r.missed or r.open_unresolved:
                continue
            by_account.setdefault(account, []).append(Position(
                market_id=market_id, side=r.side, cost_usdc=r.capital_usdc,
                realized_pnl=r.pnl_usdc, resolved=True,
                resolved_at=now,   # pre-T; recency not the ranking driver here
            ))
    now_dt = datetime.fromisoformat(now)
    scores = [score_account(a, ps, window_days, now_dt)
              for a, ps in by_account.items()]
    selected = rank_and_select(scores, min_resolved, min_roi)
    return [s.address for s in selected[:top_k]]
