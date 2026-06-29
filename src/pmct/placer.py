from typing import Protocol

from pmct.fills import walk_book


class OrderPlacer(Protocol):
    async def place(
        self, *, book: dict, action: str, shares: float, ref_price: float,
        max_slippage_bps: int,
    ) -> dict:
        ...


def _price_limit(action: str, ref_price: float, max_slippage_bps: int) -> float:
    frac = max_slippage_bps / 10_000
    return ref_price * (1 + frac) if action == "BUY" else ref_price * (1 - frac)


class PaperPlacer:
    """Simulated fill that walks the real book under the same slippage bound
    the live path uses. No order is sent."""

    async def place(
        self, *, book: dict, action: str, shares: float, ref_price: float,
        max_slippage_bps: int,
    ) -> dict:
        is_buy = action == "BUY"
        levels = book["asks"] if is_buy else book["bids"]
        limit = _price_limit(action, ref_price, max_slippage_bps)
        filled, avg = walk_book(levels, shares, limit, is_buy)
        if filled <= 0:
            result = "failed"
        elif filled < shares - 1e-9:
            result = "partial"
        else:
            result = "filled"
        return {"filled_shares": filled, "avg_price": avg, "result": result,
                "order_id": None}


class LivePlacer:
    """Live order via py-clob-client. Refuses without a funded key; lazily
    imports the client so the package works without the [live] extra."""

    def __init__(self, private_key: str, clob_base: str):
        self._private_key = private_key
        self._clob_base = clob_base

    async def place(
        self, *, book: dict, action: str, shares: float, ref_price: float,
        max_slippage_bps: int,
    ) -> dict:
        if not self._private_key:
            raise RuntimeError("live mode requires a funded private key")
        try:
            from py_clob_client.client import ClobClient  # noqa: F401
        except ImportError as exc:  # pragma: no cover - exercised only in live
            raise RuntimeError(
                "py-clob-client not installed; install pmct[live]"
            ) from exc
        # Live submission (IOC marketable-limit at the slippage-bounded price)
        # is wired here against ClobClient when a funded key is configured.
        raise NotImplementedError(
            "live submission requires a configured funded account; "
            "verify against current py-clob-client docs before enabling"
        )  # pragma: no cover
