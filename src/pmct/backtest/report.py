def _peak_concurrent(records: list) -> float:
    """Max simultaneously-deployed capital over the portfolio timeline."""
    events = []
    for r in records:
        if r.missed or r.entry_ts is None:
            continue
        events.append((r.entry_ts, r.capital_usdc))      # capital deployed
        close = r.exit_ts if r.exit_ts is not None else "9999"
        events.append((close, -r.capital_usdc))           # released
    events.sort(key=lambda e: e[0])
    running = peak = 0.0
    for _ts, delta in events:
        running += delta
        peak = max(peak, running)
    return peak


def aggregate(records: list) -> dict:
    copies = [r for r in records if not r.missed]
    misses = [r for r in records if r.missed]
    pnl = sum(r.pnl_usdc for r in copies)
    wins = sum(1 for r in copies if r.pnl_usdc > 0)
    peak = _peak_concurrent(records)
    volume = sum(r.capital_usdc for r in copies)
    return {
        "n_copies": len(copies),
        "n_misses": len(misses),
        "pnl_usdc": pnl,
        "win_rate": (wins / len(copies)) if copies else 0.0,
        "peak_capital": peak,
        "roi": (pnl / peak) if peak > 0 else 0.0,
        "total_volume": volume,
    }


def breakeven_haircut(sweep: dict) -> float | None:
    """Smallest haircut whose P&L is <= 0 (edge no longer survives). None if all > 0."""
    for h in sorted(sweep):
        if sweep[h] <= 0:
            return h
    return None


def coverage(retained: list, dropped: list) -> dict:
    return {
        "n_retained": len(retained),
        "n_dropped": len(dropped),
        "retained_volume": sum(v for _m, v in retained),
        "dropped_volume": sum(v for _m, v in dropped),
    }
