from dataclasses import dataclass
from datetime import datetime, timezone

import aiosqlite

from pmct.category import keep_market
from pmct.store import repo


@dataclass
class Candidate:
    address: str
    correct_markets: int   # full-window distinct correct markets
    edge_score: float      # full-window edge-weighted score
    holdout_score: float


def _canon_ts(ts: str) -> str:
    """Canonical, fixed-width UTC ISO ('+00:00', no microseconds) so lexical
    comparison is chronological regardless of source format ('Z' vs '+00:00')."""
    dt = datetime.fromisoformat((ts or "").replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def _epoch(iso_ts: str) -> int:
    dt = datetime.fromisoformat((iso_ts or "").replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def score_consistency(
    calls: list[tuple], split_ts: str, *, min_train_markets: int,
    min_holdout_markets: int, min_holdout: float,
) -> tuple[list["Candidate"], int]:
    """calls: (address, market_id, resolution_ts, entry_price). resolution_ts and
    split_ts are compared lexically — callers pass canonical timestamps (see
    `_canon_ts`). Returns (survivors ranked by full-window edge desc, inactive_count)."""
    acc: dict[str, dict] = {}
    for address, market_id, ts, price in calls:
        a = acc.setdefault(address, {"train": {}, "holdout": {}})
        period = "train" if ts < split_ts else "holdout"
        prev = a[period].get(market_id)
        if prev is None or price < prev:
            a[period][market_id] = price

    def edge(markets: dict) -> float:
        return sum(1.0 - p for p in markets.values())

    survivors, inactive = [], 0
    for address, a in acc.items():
        if len(a["train"]) < min_train_markets:
            continue
        if len(a["holdout"]) < min_holdout_markets:
            inactive += 1            # active in train, silent in holdout — not "wrong"
            continue
        if edge(a["holdout"]) < min_holdout:
            continue                 # active in holdout but edge didn't persist
        full = {**a["train"], **a["holdout"]}
        survivors.append(Candidate(
            address=address, correct_markets=len(full), edge_score=edge(full),
            holdout_score=edge(a["holdout"]),
        ))
    survivors.sort(key=lambda c: c.edge_score, reverse=True)
    return survivors, inactive


async def resolved_markets(
    gamma_api, clob_api, *, categories: frozenset, cutoff_ts: str, top_n: int,
    scan_pages: int = 1, page_size: int = 100,
) -> list[tuple]:
    """Volume-ordered resolved markets in allowed categories, resolved on/after
    cutoff_ts, capped at top_n. Returns (market_id, winning_outcome, resolution_ts)."""
    cutoff = _canon_ts(cutoff_ts)
    out = []
    for page in range(scan_pages):
        markets = await gamma_api.list_resolved(limit=page_size, offset=page * page_size)
        if not markets:
            break
        for m in markets:
            if m.winning_outcome is None or not m.resolution_time:
                continue
            if _canon_ts(m.resolution_time) < cutoff:
                continue
            try:
                tags = await clob_api.tags(m.market_id)
            except Exception:
                continue
            if categories and not keep_market(tags, categories, frozenset()):
                continue
            out.append((m.market_id, m.winning_outcome, m.resolution_time))
            if len(out) >= top_n:
                return out
    return out


async def winning_buyers(
    data_api, condition_id: str, winning_outcome: str, resolution_ts: int, *,
    max_pages: int, page_size: int = 500,
) -> dict:
    """Accounts that BOUGHT the winning outcome before resolution, with best
    (lowest) entry price. Deep offset paging reaches earlier (higher-edge) buys."""
    best: dict[str, float] = {}
    for page in range(max_pages):
        try:
            trades = await data_api.market_trades(
                condition_id, limit=page_size, offset=page * page_size)
        except Exception:
            break
        if not trades:
            break
        for t in trades:
            if (t.side == "BUY" and t.outcome == winning_outcome
                    and t.ts < resolution_ts):
                if t.address not in best or t.price < best[t.address]:
                    best[t.address] = t.price
        if len(trades) < page_size:
            break
    return best


async def discover_winners(
    gamma_api, clob_api, data_api, db: aiosqlite.Connection, *, categories,
    cutoff_ts: str, split_ts: str, top_n: int, scan_pages: int, max_pages: int,
    top_k: int, min_train_markets: int, min_holdout_markets: int,
    min_holdout: float, now: str,
) -> list[str]:
    markets = await resolved_markets(
        gamma_api, clob_api, categories=categories, cutoff_ts=cutoff_ts,
        top_n=top_n, scan_pages=scan_pages)
    calls = []
    for market_id, winner, res_ts in markets:
        buyers = await winning_buyers(
            data_api, market_id, winner, _epoch(res_ts), max_pages=max_pages)
        canon = _canon_ts(res_ts)
        for address, price in buyers.items():
            calls.append((address, market_id, canon, price))

    ranked, _inactive = score_consistency(
        calls, split_ts=_canon_ts(split_ts), min_train_markets=min_train_markets,
        min_holdout_markets=min_holdout_markets, min_holdout=min_holdout)
    ranked = ranked[:top_k]
    for c in ranked:
        await repo.upsert_account(db, c.address, "winner", now)
        await repo.set_account_source(db, c.address, "winner")
        await repo.upsert_winner_stats(
            db, c.address, correct_markets=c.correct_markets,
            edge_score=c.edge_score, holdout_score=c.holdout_score, updated_at=now)
    return [c.address for c in ranked]
