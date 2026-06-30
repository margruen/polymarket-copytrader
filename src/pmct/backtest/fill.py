def _clamp(p: float) -> float:
    return max(0.0, min(1.0, p))


def simulate_fill(
    *, source_price: float, arrival_price: float, action: str,
    haircut: float, max_chase: float,
) -> dict:
    """Return {'filled': bool, 'price': float}.

    BUY fills at arrival+haircut and MISSES if arrival ran > max_chase above the
    source price; SELL fills at arrival-haircut and always fills.
    """
    if action == "BUY":
        if arrival_price - source_price > max_chase:
            return {"filled": False, "price": 0.0}
        return {"filled": True, "price": _clamp(arrival_price + haircut)}
    # SELL
    return {"filled": True, "price": _clamp(arrival_price - haircut)}
