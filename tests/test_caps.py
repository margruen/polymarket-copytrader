from pmct.caps import check_caps


def test_within_caps_is_ok():
    assert check_caps(50, daily_spent=100, open_count=3,
                      max_per_trade=50, max_daily=200, max_open=10) == "ok"


def test_per_trade_cap():
    assert check_caps(51, daily_spent=0, open_count=0,
                      max_per_trade=50, max_daily=200, max_open=10) == "per_trade"


def test_daily_cap():
    assert check_caps(50, daily_spent=180, open_count=0,
                      max_per_trade=50, max_daily=200, max_open=10) == "daily"


def test_open_positions_cap():
    assert check_caps(10, daily_spent=0, open_count=10,
                      max_per_trade=50, max_daily=200, max_open=10) == "max_open"
