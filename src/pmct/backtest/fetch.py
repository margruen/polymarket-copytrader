from datetime import datetime, timezone

import aiosqlite
import httpx

from pmct.backtest import store

# Per-(market,side) failures we tolerate by skipping that group and continuing
# the fetch: token not on CLOB (empty/odd outcome, delisted) or transient errors.
_SKIPPABLE = (httpx.HTTPStatusError, httpx.RequestError, KeyError, ValueError)


async def fetch_account(data_api, db: aiosqlite.Connection, address: str) -> int:
    """Fetch an account's activity since its cursor; upsert; advance cursor.

    Returns the number of trades fetched this call. Resumable: re-running only
    pulls trades newer than the stored cursor.
    """
    cursor = await store.get_cursor(db, address)
    trades = await data_api.activity(address, since=cursor)
    for t in trades:
        await store.upsert_trade(
            db, address=t.address, trade_id=t.trade_id, market_id=t.market_id,
            side=t.side, action=t.action, size=t.size, price=t.price, ts=t.ts,
        )
    if trades:
        newest = max(t.ts for t in trades)
        await store.set_cursor(db, address, newest)
    return len(trades)


def _epoch(iso_ts: str) -> int:
    dt = datetime.fromisoformat(iso_ts)
    if dt.tzinfo is None:          # assume UTC for naive strings (not local time)
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


async def fetch_all(
    data_api, gamma_api, clob_api, db: aiosqlite.Connection, *,
    candidates: list[str],
) -> None:
    """Full fetch: each candidate's activity, then per-market resolution +
    per-token price series spanning that token's trades."""
    # Commit after each account so the cursor survives a later crash — the whole
    # point of resumability. The bulk activity work is durable before the
    # per-market API phase begins.
    for address in candidates:
        await fetch_account(data_api, db, address)
        await db.commit()

    # distinct (market_id, side) and their trade-time spans, from the cache
    rows = await db.execute_fetchall(
        "SELECT market_id, side, MIN(ts), MAX(ts) FROM bt_trades GROUP BY market_id, side"
    )
    seen_markets: set[str] = set()
    for market_id, side, min_ts, max_ts in rows:
        try:
            if market_id not in seen_markets:
                res = await gamma_api.resolution(market_id)
                await store.upsert_resolution(
                    db, market_id=res.market_id, resolved=res.resolved,
                    winning_outcome=res.winning_outcome, volume=res.volume,
                    end_date=res.end_date,
                )
                seen_markets.add(market_id)
            token_id = await clob_api.token_id(market_id, side)
            await store.upsert_token_map(db, market_id, side, token_id)
            series = await clob_api.prices_history(
                token_id, start_ts=_epoch(min_ts), end_ts=_epoch(max_ts) + 3600,
                fidelity=1,
            )
            await store.insert_price_points(db, token_id, series)
            await db.commit()   # checkpoint each market's resolution + series
        except _SKIPPABLE:
            # market/side not resolvable on CLOB (e.g. empty outcome, delisted,
            # transient API error): skip this group, keep the fetch going.
            continue
