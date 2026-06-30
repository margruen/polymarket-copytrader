import bisect

import aiosqlite


def price_at(series: list[tuple[int, float]], t: int) -> float | None:
    """Step lookup: price in effect at time t = last point at or before t."""
    if not series:
        return None
    times = [pt[0] for pt in series]
    idx = bisect.bisect_right(times, t) - 1
    if idx < 0:
        return None
    return series[idx][1]


async def load_series(
    db: aiosqlite.Connection, token_id: str
) -> list[tuple[int, float]]:
    rows = await db.execute_fetchall(
        "SELECT t, p FROM bt_price_series WHERE token_id = ? ORDER BY t",
        (token_id,),
    )
    return [(int(t), float(p)) for t, p in rows]
