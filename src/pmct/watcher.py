import aiosqlite
import httpx

from pmct.classify import ClassifyContext, classify_trade
from pmct.category import keep_market
from pmct.store import repo

# Per-trade failures we tolerate by skipping the signal (market not in CLOB,
# transient API error). The trade is still recorded and the cursor still advances
# so the cycle never crashes and never reprocesses the bad trade forever.
_SKIPPABLE = (httpx.HTTPStatusError, httpx.RequestError, KeyError)


async def run_watcher(
    data_api, gamma_api, db: aiosqlite.Connection, *, tracked: list[str],
    min_entry_usdc: float, now: str, tags_api=None,
    include_categories=frozenset(), exclude_categories=frozenset(),
) -> None:
    """One watch cycle over all tracked accounts. Emits deduped signals.

    If `tags_api` is given, only markets whose tags pass the category policy are
    signalled: `include_categories` is an allow-list (keep only these —
    politics/economy/crypto/etc.), `exclude_categories` a block-list. Copy edge
    only exists in analytically-predictable categories.
    """
    # Trades cluster into a few markets; cache CLOB lookups for this cycle so we
    # hit the API once per market, not once per trade.
    resolution_cache: dict[str, bool] = {}
    blocked_cache: dict[str, bool] = {}

    async def _resolved(market_id: str) -> bool:
        if market_id not in resolution_cache:
            resolution_cache[market_id] = await gamma_api.is_resolved(market_id)
        return resolution_cache[market_id]

    async def _blocked(market_id: str) -> bool:
        if not tags_api or (not include_categories and not exclude_categories):
            return False
        if market_id not in blocked_cache:
            tags = await tags_api.tags(market_id)
            blocked_cache[market_id] = not keep_market(
                tags, include_categories, exclude_categories)
        return blocked_cache[market_id]

    for address in tracked:
        _last_id, last_ts = await repo.get_cursor(db, address)
        trades = await data_api.activity(address, since=last_ts)
        for trade in trades:
            # prior position is reconstructed from already-persisted trades,
            # BEFORE recording this one.
            prior = await repo.position_from_trades(
                db, trade.address, trade.market_id, trade.side
            )
            await repo.record_trade(db, trade)
            await repo.upsert_market_title(db, trade.market_id, trade.title)

            try:
                resolved = await _resolved(trade.market_id)
                copy = await repo.get_copy(db, trade.market_id, trade.side)
                ctx = ClassifyContext(
                    source_prior_size=prior,
                    we_hold=copy is not None,
                    held_source=copy["source_address"] if copy else None,
                    market_resolved=resolved,
                    min_entry_usdc=min_entry_usdc,
                )
                signal_type = classify_trade(trade, ctx)
                if signal_type is not None and not await _blocked(trade.market_id):
                    consensus = 0
                    if signal_type == "ENTRY":
                        consensus = await repo.count_entry_sources(
                            db, trade.market_id, trade.side
                        ) + 1
                    await repo.insert_signal(
                        db, signal_id=f"sig_{trade.trade_id}", type=signal_type,
                        source_address=trade.address, market_id=trade.market_id,
                        side=trade.side, source_trade_id=trade.trade_id,
                        source_size=trade.size, price=trade.price,
                        consensus_n=consensus, created_at=now,
                    )
            except _SKIPPABLE:
                # market unresolvable / transient API error: skip emitting, but
                # still advance the cursor below so we don't crash or re-loop.
                pass
            await repo.set_cursor(db, address, trade.trade_id, trade.ts)
