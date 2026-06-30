from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from pmct.classify import ClassifyContext, classify_trade
from pmct.backtest.fill import simulate_fill


@dataclass
class CopyRecord:
    account: str
    market_id: str
    side: str
    mode: str
    setup: str
    entry_ts: str
    entry_price: float
    exit_ts: str | None
    exit_price: float | None
    shares: float
    capital_usdc: float
    pnl_usdc: float
    missed: bool = False
    settled_at_resolution: bool = False
    open_unresolved: bool = False


def _iso_at(ts: str, lag: int) -> str:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (dt + timedelta(seconds=lag)).isoformat()


def settle_group(
    trades: list, *, mode: str, winning_outcome: str | None, resolved: bool,
    arrival, lag: int, haircut: float, max_chase: float, default_usdc: float,
    fee_bps: float,
) -> list["CopyRecord"]:
    """Simulate copying ONE account's trades in ONE market. Returns CopyRecords.

    `arrival(ts)` yields the market price at the copier's arrival (source ts + lag).
    """
    if not trades:
        return []
    account = trades[0].address
    market_id = trades[0].market_id
    side = trades[0].side
    fee = fee_bps / 10_000.0

    source_pos = 0.0
    our_shares = 0.0
    copy_ratio = 0.0
    entry_price = None
    entry_ts = None
    cost_basis = 0.0          # USDC paid into the position (incl. fees)
    realized = 0.0            # USDC realized from exits (net fees)
    exit_price_last = None
    exit_ts_last = None

    def fill(src_price, ts, action):
        a = arrival(_iso_at(ts, lag))
        if a is None:
            return None
        return simulate_fill(source_price=src_price, arrival_price=a,
                             action=action, haircut=haircut, max_chase=max_chase)

    for t in trades:
        prior = source_pos
        ctx = ClassifyContext(
            source_prior_size=prior, we_hold=our_shares > 1e-9,
            held_source=account, market_resolved=False,
            min_entry_usdc=0.0,   # entry-size filtering happens upstream (policy)
        )
        signal = classify_trade(t, ctx)
        # advance source position
        source_pos += t.size if t.action in ("BUY", "SPLIT") else -t.size

        if signal == "ENTRY":
            f = fill(t.price, t.ts, "BUY")
            if f is None or not f["filled"]:
                return [CopyRecord(account, market_id, side, mode, "ENTRY",
                                   t.ts, 0.0, None, None, 0.0, 0.0, 0.0,
                                   missed=True)]
            entry_price = f["price"]
            entry_ts = t.ts
            our_shares = default_usdc / entry_price
            copy_ratio = our_shares / t.size if t.size else 0.0
            cost_basis = default_usdc * (1 + fee)
        elif signal == "ADD_HELD":
            f = fill(t.price, t.ts, "BUY")
            if f and f["filled"]:
                add_shares = t.size * copy_ratio
                notional = add_shares * f["price"]
                our_shares += add_shares
                cost_basis += notional * (1 + fee)
        elif signal in ("PARTIAL_EXIT_HELD", "EXIT_HELD") and mode == "A":
            f = fill(t.price, t.ts, "SELL")
            if f and f["filled"]:
                sell_shares = (our_shares if signal == "EXIT_HELD"
                               else min(t.size * copy_ratio, our_shares))
                proceeds = sell_shares * f["price"]
                realized += proceeds * (1 - fee)
                our_shares -= sell_shares
                exit_price_last = f["price"]
                exit_ts_last = t.ts

    if entry_price is None:
        return []   # no qualifying entry in this group

    # settle any remaining shares
    settled_res = False
    open_unresolved = False
    if our_shares > 1e-9:
        if resolved and winning_outcome is not None:
            payout = 1.0 if side == winning_outcome else 0.0
            realized += our_shares * payout   # redemption has no taker fee
            exit_price_last = payout
            settled_res = True
            our_shares = 0.0
        else:
            open_unresolved = True

    pnl = realized - cost_basis
    return [CopyRecord(
        account=account, market_id=market_id, side=side, mode=mode,
        setup="ENTRY", entry_ts=entry_ts, entry_price=entry_price,
        exit_ts=exit_ts_last, exit_price=exit_price_last,
        shares=default_usdc / entry_price, capital_usdc=cost_basis,
        pnl_usdc=(0.0 if open_unresolved else pnl),
        settled_at_resolution=settled_res, open_unresolved=open_unresolved,
    )]
