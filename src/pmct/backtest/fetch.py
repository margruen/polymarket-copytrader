from datetime import datetime, timezone

import aiosqlite
import httpx

from pmct.backtest import store

# Per-(market,side) failures we tolerate by skipping that group and continuing
# the fetch: token not on CLOB (empty/odd outcome, delisted) or transient errors.
_SKIPPABLE = (httpx.HTTPStatusError, httpx.RequestError, KeyError, ValueError)


async def fetch_account(
    data_api, db: aiosqlite.Connection, address: str, *,
    max_pages: int = 1, page_size: int = 500,
) -> int:
    """Fetch an account's activity, paginating backward in time via offset to
    reach older (resolved) markets. Returns the number of NEW trades stored.

    Stops early when a page adds no new trades (already cached) or returns fewer
    than `page_size` rows (end of history). The cursor records the newest ts.
    """
    newest = await store.get_cursor(db, address)
    total_new = 0
    for page in range(max_pages):
        trades = await data_api.activity(
            address, limit=page_size, offset=page * page_size)
        if not trades:
            break
        before = await store.count_trades(db)
        for t in trades:
            await store.upsert_trade(
                db, address=t.address, trade_id=t.trade_id,
                market_id=t.market_id, side=t.side, action=t.action,
                size=t.size, price=t.price, ts=t.ts,
            )
        added = await store.count_trades(db) - before
        total_new += added
        page_max = max(t.ts for t in trades)
        if newest is None or page_max > newest:
            newest = page_max
        if added == 0 or len(trades) < page_size:
            break   # caught up to cache, or reached the end of history
    if newest is not None:
        await store.set_cursor(db, address, newest)
    return total_new


def _epoch(iso_ts: str) -> int:
    dt = datetime.fromisoformat(iso_ts)
    if dt.tzinfo is None:          # assume UTC for naive strings (not local time)
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


async def fetch_all(
    data_api, gamma_api, clob_api, db: aiosqlite.Connection, *,
    candidates: list[str], max_pages: int = 1,
) -> None:
    """Full fetch: each candidate's activity (paginated `max_pages` deep), then
    per-market resolution + per-token price series spanning that token's trades."""
    # Commit after each account so the cursor survives a later crash — the whole
    # point of resumability. The bulk activity work is durable before the
    # per-market API phase begins.
    for address in candidates:
        await fetch_account(data_api, db, address, max_pages=max_pages)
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
