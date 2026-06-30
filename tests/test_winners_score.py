from pmct.winners import Candidate, score_consistency


def _call(addr, mkt, ts, price):
    return (addr, mkt, ts, price)


def test_score_ranks_by_full_window_not_train():
    # T_split = 2026-06; before = train, after = holdout
    calls = [
        # 0xSTEADY: 2 train + 2 holdout, moderate edge -> high pooled
        _call("0xSTEADY", "m1", "2026-01", 0.5), _call("0xSTEADY", "m2", "2026-02", 0.5),
        _call("0xSTEADY", "m3", "2026-08", 0.5), _call("0xSTEADY", "m4", "2026-09", 0.5),
        # 0xTRAINHERO: huge train edge, barely-passing holdout -> ranks BELOW steady
        _call("0xTRAINHERO", "m5", "2026-01", 0.1), _call("0xTRAINHERO", "m6", "2026-02", 0.1),
        _call("0xTRAINHERO", "m7", "2026-08", 0.9),
    ]
    ranked, inactive = score_consistency(
        calls, split_ts="2026-06", min_train_markets=1,
        min_holdout_markets=1, min_holdout=0.0)
    # both pass the gate; steady's FULL-window edge (4*0.5=2.0) > trainhero (0.9*2+0.1=1.9)
    assert [c.address for c in ranked] == ["0xSTEADY", "0xTRAINHERO"]
    assert inactive == 0


def test_inactive_in_holdout_is_separate_from_wrong():
    calls = [
        _call("0xINACTIVE", "m1", "2026-01", 0.5),   # train only, no holdout calls
        _call("0xACTIVE", "m2", "2026-01", 0.5), _call("0xACTIVE", "m3", "2026-08", 0.5),
    ]
    ranked, inactive = score_consistency(
        calls, split_ts="2026-06", min_train_markets=1,
        min_holdout_markets=1, min_holdout=0.0)
    assert [c.address for c in ranked] == ["0xACTIVE"]   # inactive excluded
    assert inactive == 1                                  # but counted as inactive


def test_one_market_lucky_caller_rejected():
    calls = [_call("0xLUCKY", "m1", "2026-01", 0.5)]   # 1 train, 0 holdout
    ranked, inactive = score_consistency(
        calls, split_ts="2026-06", min_train_markets=2,
        min_holdout_markets=1, min_holdout=0.0)
    assert ranked == [] and inactive == 0   # fails train_markets gate, not inactive
