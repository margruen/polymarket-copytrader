import aiosqlite

from pmct.classify import ClassifyContext, classify_trade
from pmct.store import repo


async def run_watcher(
    data_api, gamma_api, db: aiosqlite.Connection, *, tracked: list[str],
    min_entry_usdc: float, now: str,
) -> None:
    """One watch cycle over all tracked accounts. Emits deduped signals."""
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

            resolved = await gamma_api.is_resolved(trade.market_id)
            copy = await repo.get_copy(db, trade.market_id, trade.side)
            ctx = ClassifyContext(
                source_prior_size=prior,
                we_hold=copy is not None,
                held_source=copy["source_address"] if copy else None,
                market_resolved=resolved,
                min_entry_usdc=min_entry_usdc,
            )
            signal_type = classify_trade(trade, ctx)
            if signal_type is not None:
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
            await repo.set_cursor(db, address, trade.trade_id, trade.ts)
