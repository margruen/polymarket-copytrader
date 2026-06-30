from datetime import datetime

import aiosqlite

from pmct.polymarket.data_api import Position, Trade
from pmct.backtest.pricing import price_at, load_series
from pmct.backtest.engine import settle_group
from pmct.backtest.report import aggregate, coverage
from pmct.backtest.walkforward import split_groups
from pmct.scoring import score_account, rank_and_select


async def load_groups(db: aiosqlite.Connection) -> dict:
    rows = await db.execute_fetchall(
        "SELECT address, trade_id, market_id, side, action, size, price, ts "
        "FROM bt_trades ORDER BY ts, trade_id")
    groups: dict = {}
    for address, tid, mkt, side, action, size, price, ts in rows:
        groups.setdefault((address, mkt), []).append(Trade(
            trade_id=tid, address=address, market_id=mkt, side=side,
            action=action, size=float(size),
            price=float(price) if price is not None else None, ts=ts))
    return groups


async def _resolutions(db: aiosqlite.Connection) -> dict:
    rows = await db.execute_fetchall(
        "SELECT market_id, resolved, winning_outcome, volume FROM bt_resolutions")
    return {m: (win, bool(res), vol) for m, res, win, vol in rows}


async def _build_arrival(db, token_key, market_id, side):
    """Return arrival(iso_ts) -> price for one market/side via its cached series."""
    series = await load_series(db, token_key(market_id, side))

    def arrival(iso_ts: str):
        return price_at(series, int(datetime.fromisoformat(iso_ts).timestamp()))

    return arrival


def _train_rank(train, res_for_engine, arrivals, *, lag, haircut, max_chase,
                default_usdc, fee_bps, min_resolved, min_roi, window_days,
                now, top_k):
    """Rank accounts on their own realized P&L over resolved pre-T markets,
    using each market's own price series for fills."""
    by_account: dict[str, list[Position]] = {}
    for (account, market_id), trades in train.items():
        win, resolved = res_for_engine.get(market_id, (None, False))
        if not resolved:
            continue
        recs = settle_group(
            trades, mode="A", winning_outcome=win, resolved=resolved,
            arrival=arrivals[(market_id, trades[0].side)], lag=lag,
            haircut=haircut, max_chase=max_chase, default_usdc=default_usdc,
            fee_bps=fee_bps)
        for r in recs:
            if r.missed or r.open_unresolved:
                continue
            by_account.setdefault(account, []).append(Position(
                market_id=market_id, side=r.side, cost_usdc=r.capital_usdc,
                realized_pnl=r.pnl_usdc, resolved=True, resolved_at=now))
    now_dt = datetime.fromisoformat(now)
    scores = [score_account(a, ps, window_days, now_dt)
              for a, ps in by_account.items()]
    selected = rank_and_select(scores, min_resolved, min_roi)
    return [s.address for s in selected[:top_k]]


async def run_backtest(
    db, *, split_dates, lags, haircuts, top_k, default_usdc, fee_bps,
    max_chase, min_resolved, min_roi, window_days, token_key,
) -> dict:
    groups = await load_groups(db)
    res_map = await _resolutions(db)            # market -> (win, resolved, vol)
    res_for_engine = {m: (w, r) for m, (w, r, _v) in res_map.items()}

    # coverage: which traded markets are resolvable
    traded = {m for (_a, m) in groups}
    retained = [(m, res_map[m][2] or 0.0) for m in traded
                if m in res_map and res_map[m][1]]
    dropped = [(m, (res_map.get(m, (None, False, 0.0))[2] or 0.0)) for m in traded
               if m not in res_map or not res_map[m][1]]

    # precompute an arrival per (market, side)
    arrivals = {}
    for (_a, m), trades in groups.items():
        s = trades[0].side
        arrivals[(m, s)] = await _build_arrival(db, token_key, m, s)

    cells = {}
    per_t_topk = {}
    for T in split_dates:
        train, test = split_groups(groups, T)
        topk = _train_rank(
            train, res_for_engine, arrivals, lag=lags[0], haircut=haircuts[0],
            max_chase=max_chase, default_usdc=default_usdc, fee_bps=fee_bps,
            min_resolved=min_resolved, min_roi=min_roi, window_days=window_days,
            now=T, top_k=top_k)
        per_t_topk[T] = topk
        for lag in lags:
            for hc in haircuts:
                for mode in ("A", "B"):
                    recs = []
                    for (acct, m), trades in test.items():
                        if acct not in topk:
                            continue
                        win, resolved = res_for_engine.get(m, (None, False))
                        recs += settle_group(
                            trades, mode=mode, winning_outcome=win,
                            resolved=resolved,
                            arrival=arrivals[(m, trades[0].side)],
                            lag=lag, haircut=hc, max_chase=max_chase,
                            default_usdc=default_usdc, fee_bps=fee_bps)
                    cells[(mode, T, lag, hc)] = aggregate(recs)
    return {"cells": cells, "per_t_topk": per_t_topk,
            "coverage": coverage(retained, dropped)}
