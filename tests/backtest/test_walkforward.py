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
    def grp(addr, mkt, win):
        ts = "2026-01-01T00:00:00+00:00"
        return [_t(addr, f"{addr}{mkt}", "BUY", 10, 0.5, ts, mkt)]
    train = {}
    res = {}
    for i in range(6):
        train[("0xWIN", f"w{i}")] = grp("0xWIN", f"w{i}", True)
        res[f"w{i}"] = ("Yes", True)      # winning_outcome, resolved
        train[("0xLOSE", f"l{i}")] = grp("0xLOSE", f"l{i}", False)
        res[f"l{i}"] = ("No", True)       # our Yes loses
    ranked = train_rank(
        train, resolutions=res, arrival=lambda ts: 0.5, lag=0, haircut=0.0,
        max_chase=1.0, default_usdc=50.0, fee_bps=0,
        min_resolved=5, min_roi=0.0, window_days=3650,
        now="2026-06-01T00:00:00+00:00", top_k=1,
    )
    assert ranked == ["0xWIN"]
