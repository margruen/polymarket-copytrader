from pmct.sizing import OrderPlan, order_for_signal


def _sig(type, source_size=100.0, override_usdc=None):
    return {"type": type, "source_size": source_size,
            "proposed_size_usdc": override_usdc}


def test_entry_sized_by_usdc_over_ask():
    plan = order_for_signal(_sig("ENTRY", override_usdc=50.0), default_usdc=40.0,
                            best_ask=0.5, best_bid=0.49, copy_ratio=0.0,
                            our_holding=0.0)
    assert plan == OrderPlan(action="BUY", shares=100.0, ref_price=0.5,
                             usdc=50.0)


def test_entry_uses_default_when_no_override():
    plan = order_for_signal(_sig("ENTRY"), default_usdc=40.0, best_ask=0.5,
                            best_bid=0.49, copy_ratio=0.0, our_holding=0.0)
    assert plan.usdc == 40.0 and plan.shares == 80.0


def test_add_held_uses_copy_ratio_on_source_size():
    plan = order_for_signal(_sig("ADD_HELD", source_size=200.0), default_usdc=40,
                            best_ask=0.5, best_bid=0.49, copy_ratio=0.1,
                            our_holding=20.0)
    assert plan.action == "BUY" and plan.shares == 20.0  # 200 * 0.1


def test_partial_exit_capped_at_holding():
    plan = order_for_signal(_sig("PARTIAL_EXIT_HELD", source_size=500.0),
                            default_usdc=40, best_ask=0.5, best_bid=0.49,
                            copy_ratio=0.1, our_holding=30.0)
    # 500 * 0.1 = 50, capped at our 30
    assert plan.action == "SELL" and plan.shares == 30.0 and plan.ref_price == 0.49


def test_exit_held_sells_entire_holding():
    plan = order_for_signal(_sig("EXIT_HELD"), default_usdc=40, best_ask=0.5,
                            best_bid=0.49, copy_ratio=0.1, our_holding=42.0)
    assert plan.action == "SELL" and plan.shares == 42.0
