from dataclasses import dataclass


@dataclass
class OrderPlan:
    action: str        # BUY | SELL
    shares: float
    ref_price: float   # reference price for the slippage bound
    usdc: float        # notional at ref price


def order_for_signal(
    signal: dict, *, default_usdc: float, best_ask: float, best_bid: float,
    copy_ratio: float, our_holding: float,
) -> OrderPlan:
    stype = signal["type"]
    if stype == "ENTRY":
        usdc = signal.get("proposed_size_usdc") or default_usdc
        shares = usdc / best_ask if best_ask > 0 else 0.0
        return OrderPlan("BUY", shares, best_ask, usdc)

    if stype == "ADD_HELD":
        shares = signal["source_size"] * copy_ratio
        return OrderPlan("BUY", shares, best_ask, shares * best_ask)

    if stype == "PARTIAL_EXIT_HELD":
        shares = min(signal["source_size"] * copy_ratio, our_holding)
        return OrderPlan("SELL", shares, best_bid, shares * best_bid)

    if stype == "EXIT_HELD":
        return OrderPlan("SELL", our_holding, best_bid, our_holding * best_bid)

    raise ValueError(f"unknown signal type {stype}")
