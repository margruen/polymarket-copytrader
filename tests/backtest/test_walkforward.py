from pmct.polymarket.data_api import Trade
from pmct.backtest.walkforward import split_groups, train_rank


def _t(addr, tid, action, size, price, ts, market="m1"):
    return Trade(trade_id=tid, address=addr, market_id=market, side="Yes",
                 action=action, size=size, price=price, ts=ts)


def test_split_groups_partitions_on_entry_time():
    groups = {
        ("0xA", "m1"): [_t("0xA", "1", "BUY", 10, 0.5, "2026-01-01T00:00:00+00:00")],
        ("0xA", "m2"): [_t("0xA", "2", "BUY", 10, 0.5, "2026-09-01T00:00:00+00:00", "m2")],
    }
    train, test = split_groups(groups, split_ts="2026-06-01T00:00:00+00:00")
    assert list(train.keys()) == [("0xA", "m1")]
    assert list(test.keys()) == [("0xA", "m2")]


def test_train_rank_selects_profitable_accounts():
    # 0xWIN: 6 resolved winners pre-T; 0xLOSE: 6 resolved losers pre-T
    def grp(addr, mkt):
        ts = "2026-01-01T00:00:00+00:00"
        return [_t(addr, f"{addr}{mkt}", "BUY", 10, 0.5, ts, mkt)]
    train, res, arrivals = {}, {}, {}
    for i in range(6):
        train[("0xWIN", f"w{i}")] = grp("0xWIN", f"w{i}")
        # (winning_outcome, resolved, end_date) — resolved BEFORE T
        res[f"w{i}"] = ("Yes", True, "2026-02-01T00:00:00Z")
        arrivals[(f"w{i}", "Yes")] = lambda ts: 0.5
        train[("0xLOSE", f"l{i}")] = grp("0xLOSE", f"l{i}")
        res[f"l{i}"] = ("No", True, "2026-02-01T00:00:00Z")   # our Yes loses
        arrivals[(f"l{i}", "Yes")] = lambda ts: 0.5
    ranked = train_rank(
        train, resolutions=res, arrivals=arrivals,
        split_ts="2026-06-01T00:00:00+00:00", lag=0, haircut=0.0,
        max_chase=1.0, default_usdc=50.0, fee_bps=0,
        min_resolved=5, min_roi=0.0, window_days=3650,
        now="2026-06-01T00:00:00+00:00", top_k=1,
    )
    assert ranked == ["0xWIN"]


def test_train_rank_excludes_markets_resolved_after_T():
    # account traded pre-T but the market resolves AFTER T -> must NOT be used
    train = {("0xA", "m1"): [_t("0xA", "1", "BUY", 10, 0.5,
                                 "2026-01-01T00:00:00+00:00", "m1")]}
    res = {"m1": ("Yes", True, "2026-09-01T00:00:00Z")}   # resolves after T
    arrivals = {("m1", "Yes"): lambda ts: 0.5}
    ranked = train_rank(
        train, resolutions=res, arrivals=arrivals,
        split_ts="2026-06-01T00:00:00+00:00", lag=0, haircut=0.0,
        max_chase=1.0, default_usdc=50.0, fee_bps=0,
        min_resolved=1, min_roi=0.0, window_days=3650,
        now="2026-06-01T00:00:00+00:00", top_k=5,
    )
    assert ranked == []   # no look-ahead: post-T resolution excluded from training
