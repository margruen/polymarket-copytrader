from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class LeaderboardEntry:
    address: str
    pnl: float


@dataclass(frozen=True)
class Trade:
    trade_id: str
    address: str
    market_id: str
    side: str        # outcome name, e.g. "YES"/"NO"
    action: str      # BUY|SELL|REDEEM|MERGE|SPLIT
    size: float
    price: float | None
    ts: str          # ISO timestamp string, sortable


@dataclass(frozen=True)
class Position:
    market_id: str
    side: str
    cost_usdc: float       # capital deployed (cost basis)
    realized_pnl: float    # USDC, realized on resolution/exit
    resolved: bool
    resolved_at: str | None


class DataAPI:
    """Read-only client for the Polymarket data API."""

    def __init__(self, base: str, client: httpx.AsyncClient | None = None):
        self._base = base.rstrip("/")
        self._client = client or httpx.AsyncClient(timeout=15.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def leaderboard(self, limit: int = 100) -> list[LeaderboardEntry]:
        resp = await self._client.get(
            f"{self._base}/leaderboard", params={"limit": limit}
        )
        resp.raise_for_status()
        return [self._parse_entry(row) for row in resp.json()]

    async def activity(self, address: str, since: str | None = None) -> list[Trade]:
        params: dict = {"user": address}
        if since is not None:
            params["since"] = since
        resp = await self._client.get(f"{self._base}/activity", params=params)
        resp.raise_for_status()
        trades = [self._parse_trade(row, address) for row in resp.json()]
        return sorted(trades, key=lambda t: (t.ts, t.trade_id))

    async def positions(self, address: str) -> list["Position"]:
        resp = await self._client.get(
            f"{self._base}/positions", params={"user": address}
        )
        resp.raise_for_status()
        return [self._parse_position(row) for row in resp.json()]

    async def large_trades(self, min_usdc: float, limit: int = 500) -> list[str]:
        resp = await self._client.get(
            f"{self._base}/trades", params={"limit": limit}
        )
        resp.raise_for_status()
        seen: list[str] = []
        for row in resp.json():
            notional = float(row["size"]) * float(row["price"])
            if notional >= min_usdc:
                addr = row["proxyWallet"]
                if addr not in seen:
                    seen.append(addr)
        return seen

    @staticmethod
    def _parse_position(row: dict) -> "Position":
        return Position(
            market_id=row["market"],
            side=row["outcome"],
            cost_usdc=float(row["initialValue"]),
            realized_pnl=float(row["realizedPnl"]),
            resolved=bool(row.get("redeemable")) or row.get("resolvedAt") is not None,
            resolved_at=row.get("resolvedAt"),
        )

    @staticmethod
    def _parse_entry(row: dict) -> LeaderboardEntry:
        return LeaderboardEntry(
            address=row["proxyWallet"], pnl=float(row["pnl"])
        )

    @staticmethod
    def _parse_trade(row: dict, address: str) -> Trade:
        price = row.get("price")
        return Trade(
            trade_id=str(row["id"]),
            address=address,
            market_id=row["market"],
            side=row["outcome"],
            action=row["side"],
            size=float(row["size"]),
            price=float(price) if price is not None else None,
            ts=row["timestamp"],
        )
