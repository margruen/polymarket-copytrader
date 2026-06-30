from pmct.backtest.pricing import price_at


def test_price_at_returns_last_at_or_before():
    series = [(100, 0.50), (160, 0.55), (220, 0.60)]
    assert price_at(series, 100) == 0.50
    assert price_at(series, 159) == 0.50
    assert price_at(series, 160) == 0.55
    assert price_at(series, 999) == 0.60


def test_price_at_before_first_point_is_none():
    assert price_at([(100, 0.5)], 50) is None


def test_price_at_empty_series_is_none():
    assert price_at([], 100) is None
