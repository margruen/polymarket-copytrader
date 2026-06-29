import aiosqlite

from pmct.caps import check_caps
from pmct.sizing import order_for_signal
from pmct.store import repo


async def execute_signal(
    db: aiosqlite.Connection, signal_id: str, *, settings, placer, get_book,
    now: str,
) -> str:
    """Execute one approved signal. Returns the terminal signal status."""
    if not await repo.execute_pickup(db, signal_id):
        return "skipped"  # not approved, or already picked up

    signal = await repo.get_signal(db, signal_id)

    if await repo.get_halted(db):
        await repo.set_signal_status(db, signal_id, "halted")
        return "halted"

    book = await get_book(signal["market_id"], signal["side"])
    best_ask = book["asks"][0][0] if book.get("asks") else 0.0
    best_bid = book["bids"][0][0] if book.get("bids") else 0.0

    existing = await repo.get_copy_full(db, signal["market_id"], signal["side"])
    copy_ratio = existing["copy_ratio"] if existing else 0.0
    holding = existing["shares"] if existing else 0.0

    plan = order_for_signal(
        signal, default_usdc=settings.default_copy_usdc, best_ask=best_ask,
        best_bid=best_bid, copy_ratio=copy_ratio, our_holding=holding,
    )

    if plan.action == "BUY":
        day = now[:10]
        daily = await repo.daily_spent_usdc(db, day)
        open_count = await repo.count_open_positions(db)
        verdict = check_caps(
            plan.usdc, daily, open_count,
            max_per_trade=settings.max_per_trade_usdc,
            max_daily=settings.max_daily_usdc,
            max_open=settings.max_open_positions,
        )
        if verdict != "ok":
            await repo.set_signal_status(db, signal_id, "failed")
            return "failed"

    fill = await placer.place(
        book=book, action=plan.action, shares=plan.shares,
        ref_price=plan.ref_price, max_slippage_bps=settings.max_slippage_bps,
    )

    exec_id = f"ex_{signal_id}"
    filled = fill["filled_shares"]
    notional = filled * fill["avg_price"]
    await repo.record_execution(
        db, exec_id=exec_id, signal_id=signal_id, mode=settings.mode,
        action=plan.action, shares=filled, size_usdc=notional,
        price=fill["avg_price"], order_id=fill["order_id"],
        result=fill["result"], ts=now,
    )

    if fill["result"] == "failed":
        await repo.set_signal_status(db, signal_id, "failed")
        return "failed"

    if plan.action == "BUY":
        ratio = (filled / signal["source_size"]) if signal["type"] == "ENTRY" \
            else copy_ratio
        await repo.open_copy(
            db, market_id=signal["market_id"], side=signal["side"],
            source_address=signal["source_address"], copy_ratio=ratio,
            shares=filled, size_usdc=notional, entry_price=fill["avg_price"],
            opened_at=now,
        )
    else:  # SELL
        if signal["type"] == "EXIT_HELD" or filled >= holding - 1e-9:
            await repo.close_copy(db, signal["market_id"], signal["side"])
        else:
            await repo.reduce_copy(db, signal["market_id"], signal["side"], filled)

    await repo.set_signal_status(db, signal_id, "executed")
    return "executed"
