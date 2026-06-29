from dataclasses import dataclass

from pmct.polymarket.data_api import Trade

_EPS = 1e-9


@dataclass(frozen=True)
class ClassifyContext:
    source_prior_size: float   # source's position size in this market/side BEFORE this trade
    we_hold: bool              # do we hold a copy of this market/side
    held_source: str | None    # owning source of our copy (if any)
    market_resolved: bool
    min_entry_usdc: float


def classify_trade(trade: Trade, ctx: ClassifyContext) -> str | None:
    """Return signal type or None to ignore. Resolution-aware (see plan)."""
    if trade.action in ("REDEEM", "MERGE") or ctx.market_resolved:
        return None

    owns = ctx.we_hold and ctx.held_source == trade.address

    if trade.action == "BUY":
        if ctx.source_prior_size <= _EPS:
            notional = trade.size * (trade.price or 0.0)
            return "ENTRY" if notional >= ctx.min_entry_usdc else None
        return "ADD_HELD" if owns else None

    if trade.action == "SELL":
        if not owns:
            return None
        remaining = ctx.source_prior_size - trade.size
        return "EXIT_HELD" if remaining <= _EPS else "PARTIAL_EXIT_HELD"

    return None  # SPLIT or unknown actions are not signals
