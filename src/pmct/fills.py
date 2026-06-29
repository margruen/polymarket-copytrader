def walk_book(
    levels: list[tuple[float, float]], shares: float, price_limit: float,
    is_buy: bool,
) -> tuple[float, float]:
    """Walk price levels filling up to `shares`, respecting a price limit.

    Buys consume asks ascending while price <= limit; sells consume bids
    descending while price >= limit. Returns (filled_shares, vwap).
    """
    filled = 0.0
    cost = 0.0
    for price, size in levels:
        within = price <= price_limit if is_buy else price >= price_limit
        if not within:
            break
        take = min(size, shares - filled)
        if take <= 0:
            break
        filled += take
        cost += take * price
        if filled >= shares - 1e-9:
            break
    return filled, (cost / filled if filled > 0 else 0.0)
