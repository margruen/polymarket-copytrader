def check_caps(
    usdc: float, daily_spent: float, open_count: int, *,
    max_per_trade: float, max_daily: float, max_open: int,
) -> str:
    """Return 'ok' or the name of the first cap that would be breached."""
    if usdc > max_per_trade:
        return "per_trade"
    if daily_spent + usdc > max_daily:
        return "daily"
    if open_count >= max_open:
        return "max_open"
    return "ok"
