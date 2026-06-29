from pmct.polymarket.data_api import Trade
from pmct.classify import ClassifyContext, classify_trade


def _trade(action, size=100.0, price=0.5):
    return Trade(trade_id="t1", address="0xSRC", market_id="m1", side="YES",
                 action=action, size=size, price=price, ts="2026-06-30T00:00:00")


def _ctx(**kw):
    base = dict(source_prior_size=0.0, we_hold=False, held_source=None,
                market_resolved=False, min_entry_usdc=500.0)
    base.update(kw)
    return ClassifyContext(**base)


def test_redeem_is_ignored():
    assert classify_trade(_trade("REDEEM"), _ctx()) is None


def test_resolved_market_decrease_is_ignored():
    assert classify_trade(_trade("SELL"), _ctx(market_resolved=True,
                                               we_hold=True, held_source="0xSRC",
                                               source_prior_size=100)) is None


def test_buy_new_position_above_threshold_is_entry():
    # 100 * 0.5 = 50 -> below 500 default; raise size
    assert classify_trade(_trade("BUY", size=2000, price=0.5), _ctx()) == "ENTRY"


def test_buy_new_position_below_threshold_ignored():
    assert classify_trade(_trade("BUY", size=100, price=0.5), _ctx()) is None


def test_buy_add_to_held_copy_is_add_held():
    assert classify_trade(
        _trade("BUY", size=100), _ctx(source_prior_size=500, we_hold=True,
                                      held_source="0xSRC")
    ) == "ADD_HELD"


def test_buy_add_when_not_held_is_ignored():
    assert classify_trade(
        _trade("BUY", size=100), _ctx(source_prior_size=500, we_hold=False)
    ) is None


def test_buy_add_when_held_by_other_source_is_ignored():
    assert classify_trade(
        _trade("BUY", size=100), _ctx(source_prior_size=500, we_hold=True,
                                      held_source="0xOTHER")
    ) is None


def test_sell_partial_of_held_copy():
    assert classify_trade(
        _trade("SELL", size=40), _ctx(source_prior_size=100, we_hold=True,
                                      held_source="0xSRC")
    ) == "PARTIAL_EXIT_HELD"


def test_sell_full_of_held_copy():
    assert classify_trade(
        _trade("SELL", size=100), _ctx(source_prior_size=100, we_hold=True,
                                       held_source="0xSRC")
    ) == "EXIT_HELD"


def test_sell_when_not_held_is_ignored():
    assert classify_trade(
        _trade("SELL", size=40), _ctx(source_prior_size=100, we_hold=False)
    ) is None
