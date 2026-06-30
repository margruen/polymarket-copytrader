from pmct.backtest.fill import simulate_fill


def test_buy_fill_adds_haircut():
    f = simulate_fill(source_price=0.50, arrival_price=0.52, action="BUY",
                      haircut=0.01, max_chase=0.10)
    assert f["filled"] is True
    assert round(f["price"], 4) == 0.53   # 0.52 + 0.01


def test_sell_fill_subtracts_haircut():
    f = simulate_fill(source_price=0.50, arrival_price=0.48, action="SELL",
                      haircut=0.01, max_chase=0.10)
    assert f["filled"] is True
    assert round(f["price"], 4) == 0.47


def test_buy_miss_when_price_ran_past_max_chase():
    f = simulate_fill(source_price=0.30, arrival_price=0.45, action="BUY",
                      haircut=0.01, max_chase=0.10)   # ran 0.15 > 0.10
    assert f["filled"] is False


def test_sell_always_fills_even_past_max_chase():
    f = simulate_fill(source_price=0.50, arrival_price=0.20, action="SELL",
                      haircut=0.01, max_chase=0.10)
    assert f["filled"] is True


def test_price_clamped_to_unit_interval():
    f = simulate_fill(source_price=0.99, arrival_price=0.999, action="BUY",
                      haircut=0.05, max_chase=1.0)
    assert f["price"] <= 1.0
