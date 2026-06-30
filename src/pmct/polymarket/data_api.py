from dataclasses import dataclass
from datetime import datetime, timezone

import httpx


@dataclass(frozen=True)
class Trade:
    trade_id: str
    address: str
    market_id: str   # Polymarket conditionId
    side: str        # outcome name, e.g. "Yes"/"No"
    action: str      # BUY|SELL|REDEEM|MERGE|SPLIT
    size: float
    price: float | None
    ts: str          # ISO timestamp string, sortable
    title: str = ""  # human-readable market question (from the activity feed)


@dataclass(frozen=True)
class MarketTrade:
    address: str
    side: str        # BUY|SELL
    outcome: str     # outcome name
    price: float
    ts: int          # unix seconds


@dataclass(frozen=True)
class Position:
    market_id: str   # conditionId
    side: str        # outcome name
    cost_usdc: float       # capital deployed (cost basis)
    realized_pnl: float    # USDC, realized on resolution/exit
    resolved: bool
    resolved_at: str | None


def _iso(unix_ts) -> str:
    return datetime.fromtimestamp(int(unix_ts), tz=timezone.utc).isoformat()


class DataAPI:
    """Read-only client for the Polymarket data API (data-api.polymarket.com)."""

    def __init__(self, base: str, client: httpx.AsyncClient | None = None):
        self._base = base.rstrip("/")
        self._client = client or httpx.AsyncClient(timeout=15.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def activity(
        self, address: str, since: str | None = None, limit: int = 500,
        offset: int = 0,
    ) -> list[Trade]:
        params: dict = {"user": address, "limit": limit}
        if offset:
            params["offset"] = offset
        resp = await self._client.get(f"{self._base}/activity", params=params)
        resp.raise_for_status()
        trades = [self._parse_trade(row, address) for row in resp.json()]
        trades = [t for t in trades if t is not None]
        if since is not None:
            trades = [t for t in trades if t.ts > since]
        return sorted(trades, key=lambda t: (t.ts, t.trade_id))

    async def positions(self, address: str, limit: int = 500) -> list[Position]:
        resp = await self._client.get(
            f"{self._base}/positions", params={"user": address, "limit": limit}
        )
        resp.raise_for_status()
        return [self._parse_position(row) for row in resp.json()]

    async def large_trades(
        self, min_usdc: float, limit: int = 500, pages: int = 1
    ) -> list[str]:
        """Unique accounts placing trades >= min_usdc notional, across `pages`
        of the global trades feed (offset-paginated for a wider candidate pool)."""
        seen: list[str] = []
        for page in range(pages):
            resp = await self._client.get(
                f"{self._base}/trades",
                params={"limit": limit, "offset": page * limit},
            )
            resp.raise_for_status()
            rows = resp.json()
            if not rows:
                break
            for row in rows:
                notional = float(row["size"]) * float(row["price"])
                if notional >= min_usdc:
                    addr = row["proxyWallet"]
                    if addr not in seen:
                        seen.append(addr)
            if len(rows) < limit:
                break
        return seen

    async def market_trades(
        self, condition_id: str, *, limit: int = 500, offset: int = 0
    ) -> list["MarketTrade"]:
        resp = await self._client.get(
            f"{self._base}/trades",
            params={"market": condition_id, "limit": limit, "offset": offset},
        )
        resp.raise_for_status()
        return [
            MarketTrade(
                address=r["proxyWallet"], side=r["side"], outcome=r["outcome"],
                price=float(r["price"]), ts=int(r["timestamp"]),
            )
            for r in resp.json()
        ]

    @staticmethod
    def _parse_trade(row: dict, address: str) -> Trade | None:
        # Activity 'type' is TRADE for buys/sells, otherwise the lifecycle action
        # (REDEEM/MERGE/SPLIT). For TRADE rows, 'side' carries BUY/SELL.
        atype = row.get("type", "TRADE")
        action = row["side"] if atype == "TRADE" else atype
        market_id = row.get("conditionId") or ""
        side = row.get("outcome") or ""
        if not market_id or not side:
            return None   # junk row (no market or no outcome) — unusable, drop it
        tx = row.get("transactionHash", "")
        asset = row.get("asset", "")
        price = row.get("price")
        return Trade(
            trade_id=f"{tx}:{asset}:{action}",
            address=row.get("proxyWallet", address),
            market_id=market_id,
            side=side,
            action=action,
            size=float(row["size"]),
            price=float(price) if price is not None else None,
            ts=_iso(row["timestamp"]),
            title=row.get("title", "") or "",
        )

    @staticmethod
    def _parse_position(row: dict) -> Position:
        # Use cashPnl (TOTAL p&l = realized + unrealized), not realizedPnl.
        # For a resolved/redeemable position cashPnl IS the final outcome;
        # realizedPnl only captures partial profit-taking and made big losers
        # (every share -> $0) look profitable, so the scorer tracked losers.
        return Position(
            market_id=row["conditionId"],
            side=row["outcome"],
            cost_usdc=float(row.get("initialValue", 0.0)),
            realized_pnl=float(row.get("cashPnl", 0.0) or 0.0),
            resolved=bool(row.get("redeemable")),
            resolved_at=row.get("endDate"),
        )
