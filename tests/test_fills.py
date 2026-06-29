from pmct.fills import walk_book


def test_buy_walks_asks_until_filled():
    asks = [(0.60, 5.0), (0.62, 10.0)]
    filled, avg = walk_book(asks, shares=8.0, price_limit=0.65, is_buy=True)
    assert filled == 8.0
    # 5 @ 0.60 + 3 @ 0.62 = 3.0 + 1.86 = 4.86 over 8 = 0.6075
    assert round(avg, 4) == 0.6075


def test_buy_stops_at_price_limit_partial_fill():
    asks = [(0.60, 5.0), (0.70, 10.0)]
    filled, avg = walk_book(asks, shares=8.0, price_limit=0.65, is_buy=True)
    assert filled == 5.0          # second level above limit, not taken
    assert avg == 0.60


def test_sell_walks_bids_until_filled():
    bids = [(0.59, 4.0), (0.58, 8.0)]
    filled, avg = walk_book(bids, shares=6.0, price_limit=0.55, is_buy=False)
    assert filled == 6.0
    # 4 @ 0.59 + 2 @ 0.58 = 2.36 + 1.16 = 3.52 / 6 = 0.586666...
    assert round(avg, 4) == 0.5867


def test_no_fill_when_first_level_beyond_limit():
    filled, avg = walk_book([(0.80, 5.0)], shares=3.0, price_limit=0.65,
                            is_buy=True)
    assert filled == 0.0 and avg == 0.0
