import csv
import os
from datetime import datetime, timezone

_OPEN_SENTINEL = "9999-12-31T23:59:59+00:00"   # sorts after any real ISO close


def _epoch(ts: str) -> int:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def _peak_concurrent(records: list) -> float:
    """Max simultaneously-deployed capital over the portfolio timeline."""
    events = []
    for r in records:
        if r.missed or r.entry_ts is None:
            continue
        events.append((r.entry_ts, r.capital_usdc))      # capital deployed
        close = r.exit_ts if r.exit_ts is not None else _OPEN_SENTINEL
        events.append((close, -r.capital_usdc))           # released
    events.sort(key=lambda e: e[0])
    running = peak = 0.0
    for _ts, delta in events:
        running += delta
        peak = max(peak, running)
    return peak


def _avg_hold_seconds(copies: list) -> float:
    holds = [_epoch(r.exit_ts) - _epoch(r.entry_ts)
             for r in copies if r.entry_ts and r.exit_ts]
    return (sum(holds) / len(holds)) if holds else 0.0


def aggregate(records: list) -> dict:
    copies = [r for r in records if not r.missed]
    misses = [r for r in records if r.missed]
    pnl = sum(r.pnl_usdc for r in copies)
    wins = sum(1 for r in copies if r.pnl_usdc > 0)
    peak = _peak_concurrent(records)
    # total volume = sum of entry NOTIONAL (shares * entry price), fee-exclusive
    volume = sum(r.shares * r.entry_price for r in copies if r.entry_price)
    return {
        "n_copies": len(copies),
        "n_misses": len(misses),
        "pnl_usdc": pnl,
        "win_rate": (wins / len(copies)) if copies else 0.0,
        "peak_capital": peak,
        "roi": (pnl / peak) if peak > 0 else 0.0,
        "total_volume": volume,
        "avg_hold_seconds": _avg_hold_seconds(copies),
    }


def breakeven_haircut(sweep: dict) -> float | None:
    """Smallest haircut whose P&L is <= 0 (edge no longer survives). None if all > 0."""
    for h in sorted(sweep):
        if sweep[h] <= 0:
            return h
    return None


def breakeven_lag(sweep: dict) -> int | None:
    """Smallest lag whose P&L is <= 0. None if all > 0."""
    for lag in sorted(sweep):
        if sweep[lag] <= 0:
            return lag
    return None


def write_csv(cells: dict, path: str) -> None:
    """Write one row per (mode, T, lag, haircut) cell to a CSV at `path`."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    metric_keys = ["n_copies", "n_misses", "pnl_usdc", "win_rate",
                   "peak_capital", "roi", "total_volume", "avg_hold_seconds"]
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["mode", "split_date", "lag", "haircut"] + metric_keys)
        for (mode, T, lag, hc), m in sorted(cells.items(), key=lambda kv: str(kv[0])):
            w.writerow([mode, T, lag, hc] + [m[k] for k in metric_keys])


def coverage(retained: list, dropped: list) -> dict:
    return {
        "n_retained": len(retained),
        "n_dropped": len(dropped),
        "retained_volume": sum(v for _m, v in retained),
        "dropped_volume": sum(v for _m, v in dropped),
    }
