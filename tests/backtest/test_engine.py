from pmct.polymarket.data_api import Trade
from pmct.backtest.engine import settle_group, CopyRecord


def _t(tid, action, size, price, ts):
    return Trade(trade_id=tid, address="0xS", market_id="m1", side="Yes",
                 action=action, size=size, price=price, ts=ts)


# arrival(ts) returns the market price the copier sees at ts+lag.
# Here we make arrival == the source's own trade price (lag=0, no drift) for clarity.
def _arrival_from(trades):
    by_ts = {t.ts: t.price for t in trades}
    return lambda ts: by_ts[ts]


def test_mode_b_winning_market_pays_out():
    trades = [_t("1", "BUY", 100, 0.50, "2026-06-01T00:00:00+00:00")]
    recs = settle_group(
        trades, mode="B", winning_outcome="Yes", resolved=True,
        arrival=_arrival_from(trades), lag=0, haircut=0.0, max_chase=1.0,
        default_usdc=50.0, fee_bps=0,
    )
    assert len(recs) == 1
    r = recs[0]
    # entry 50/0.50 = 100 shares; settle Yes-win at 1.0 -> 100*(1-0.5)=50 pnl
    assert r.shares == 100.0 and r.exit_price == 1.0
    assert round(r.pnl_usdc, 4) == 50.0


def test_mode_b_losing_market_loses_capital():
    trades = [_t("1", "BUY", 100, 0.50, "2026-06-01T00:00:00+00:00")]
    recs = settle_group(
        trades, mode="B", winning_outcome="No", resolved=True,
        arrival=_arrival_from(trades), lag=0, haircut=0.0, max_chase=1.0,
        default_usdc=50.0, fee_bps=0,
    )
    assert recs[0].exit_price == 0.0
    assert round(recs[0].pnl_usdc, 4) == -50.0   # 100*(0-0.5)


def test_mode_a_round_trip_uses_source_exit():
    trades = [
        _t("1", "BUY", 100, 0.50, "2026-06-01T00:00:00+00:00"),
        _t("2", "SELL", 100, 0.70, "2026-06-02T00:00:00+00:00"),
    ]
    recs = settle_group(
        trades, mode="A", winning_outcome="Yes", resolved=True,
        arrival=_arrival_from(trades), lag=0, haircut=0.0, max_chase=1.0,
        default_usdc=50.0, fee_bps=0,
    )
    # exit at source sell 0.70, not resolution; 100*(0.70-0.50)=20
    assert recs[0].exit_price == 0.70
    assert round(recs[0].pnl_usdc, 4) == 20.0
    assert recs[0].settled_at_resolution is False


def test_haircut_eats_pnl_on_both_legs():
    trades = [
        _t("1", "BUY", 100, 0.50, "2026-06-01T00:00:00+00:00"),
        _t("2", "SELL", 100, 0.70, "2026-06-02T00:00:00+00:00"),
    ]
    recs = settle_group(
        trades, mode="A", winning_outcome="Yes", resolved=True,
        arrival=_arrival_from(trades), lag=0, haircut=0.02, max_chase=1.0,
        default_usdc=50.0, fee_bps=0,
    )
    # buy at 0.52, sell at 0.68; shares = 50/0.52 = 96.153...; pnl=shares*(0.68-0.52)
    r = recs[0]
    assert round(r.entry_price, 4) == 0.52 and round(r.exit_price, 4) == 0.68
    assert round(r.pnl_usdc, 4) == round((50.0 / 0.52) * (0.68 - 0.52), 4)


def test_missed_entry_produces_no_position():
    # arrival ran far above source price -> BUY miss
    trades = [_t("1", "BUY", 100, 0.30, "2026-06-01T00:00:00+00:00")]
    recs = settle_group(
        trades, mode="B", winning_outcome="Yes", resolved=True,
        arrival=lambda ts: 0.60, lag=0, haircut=0.0, max_chase=0.10,
        default_usdc=50.0, fee_bps=0,
    )
    assert len(recs) == 1 and recs[0].missed is True and recs[0].pnl_usdc == 0.0


def test_unresolved_holding_is_dropped_not_settled():
    trades = [_t("1", "BUY", 100, 0.50, "2026-06-01T00:00:00+00:00")]
    recs = settle_group(
        trades, mode="B", winning_outcome=None, resolved=False,
        arrival=_arrival_from(trades), lag=0, haircut=0.0, max_chase=1.0,
        default_usdc=50.0, fee_bps=0,
    )
    assert recs[0].pnl_usdc == 0.0 and recs[0].open_unresolved is True
