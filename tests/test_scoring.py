from datetime import datetime, timezone

from pmct.polymarket.data_api import Position
from pmct.scoring import AccountScore, score_account, rank_and_select


def _pos(market, pnl, cost, resolved=True, resolved_at="2026-06-25T00:00:00"):
    return Position(market_id=market, side="YES", cost_usdc=cost,
                    realized_pnl=pnl, resolved=resolved, resolved_at=resolved_at)


def test_score_account_computes_metrics():
    now = datetime(2026, 6, 30)
    positions = [
        _pos("m1", pnl=40, cost=100),                  # win
        _pos("m2", pnl=-20, cost=100),                 # loss
        _pos("m3", pnl=60, cost=100),                  # win
        _pos("m4", pnl=0, cost=50, resolved=False, resolved_at=None),  # open: excluded
    ]
    s = score_account("0xAAA", positions, window_days=90, now=now)
    assert s.n_resolved == 3
    assert s.resolved_win_rate == 2 / 3
    assert s.roi == (40 - 20 + 60) / 300        # 0.2666...
    assert s.recency_pnl == 80                   # all 3 within 90 days


def test_score_account_recency_window_excludes_old():
    now = datetime(2026, 6, 30)
    positions = [
        _pos("m1", pnl=100, cost=100, resolved_at="2026-06-29T00:00:00"),  # in window
        _pos("m2", pnl=100, cost=100, resolved_at="2026-01-01T00:00:00"),  # too old
    ]
    s = score_account("0xAAA", positions, window_days=30, now=now)
    assert s.n_resolved == 2
    assert s.recency_pnl == 100


def test_score_account_handles_no_resolved():
    now = datetime(2026, 6, 30)
    positions = [_pos("m1", 0, 0, resolved=False, resolved_at=None)]
    s = score_account("0xAAA", positions, window_days=90, now=now)
    assert s.n_resolved == 0
    assert s.resolved_win_rate == 0.0
    assert s.roi == 0.0
    assert s.recency_pnl == 0.0


def test_score_account_handles_tz_aware_resolved_at_with_aware_now():
    # live data: endDate has a 'Z' suffix (tz-aware); now is tz-aware UTC
    now = datetime(2026, 6, 30, tzinfo=timezone.utc)
    positions = [
        Position(market_id="m1", side="Yes", cost_usdc=100, realized_pnl=50,
                 resolved=True, resolved_at="2026-06-25T00:00:00Z"),
        Position(market_id="m2", side="Yes", cost_usdc=100, realized_pnl=10,
                 resolved=True, resolved_at=None),  # unparseable/missing -> skipped
    ]
    s = score_account("0xAAA", positions, window_days=90, now=now)
    assert s.n_resolved == 2
    assert s.recency_pnl == 50   # only the parseable in-window one counts


def test_rank_and_select_filters_and_orders():
    scores = [
        AccountScore("0xLOW_N", 1.0, 0.9, n_resolved=5, recency_pnl=10),
        AccountScore("0xBEST", 0.7, 0.5, n_resolved=40, recency_pnl=100),
        AccountScore("0xMID", 0.6, 0.3, n_resolved=30, recency_pnl=50),
        AccountScore("0xNEG", 0.4, -0.1, n_resolved=25, recency_pnl=-5),
    ]
    selected = rank_and_select(scores, min_resolved=20, min_roi=0.0)
    # 0xLOW_N filtered (n<20); 0xNEG filtered (roi<0). Ordered by roi desc.
    assert [s.address for s in selected] == ["0xBEST", "0xMID"]
    assert [s.rank for s in selected] == [1, 2]
