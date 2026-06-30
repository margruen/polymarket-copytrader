from dataclasses import dataclass
import json

import httpx


@dataclass(frozen=True)
class Market:
    market_id: str
    question: str
    resolved: bool


@dataclass(frozen=True)
class Resolution:
    market_id: str
    resolved: bool
    winning_outcome: str | None
    volume: float | None
    end_date: str | None


@dataclass(frozen=True)
class ResolvedMarket:
    market_id: str
    winning_outcome: str | None
    volume: float
    resolution_time: str | None   # umaEndDate (actual resolution) or endDate


class GammaAPI:
    """Read-only client for Polymarket Gamma market metadata."""

    def __init__(self, base: str, client: httpx.AsyncClient | None = None):
        self._base = base.rstrip("/")
        self._client = client or httpx.AsyncClient(timeout=15.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def market(self, market_id: str) -> Market:
        resp = await self._client.get(f"{self._base}/markets/{market_id}")
        resp.raise_for_status()
        return self._parse(resp.json())

    async def is_resolved(self, market_id: str) -> bool:
        return (await self.market(market_id)).resolved

    async def list_resolved(
        self, *, limit: int = 100, offset: int = 0
    ) -> list["ResolvedMarket"]:
        resp = await self._client.get(
            f"{self._base}/markets",
            params={"closed": "true", "order": "volumeNum",
                    "ascending": "false", "limit": limit, "offset": offset},
        )
        resp.raise_for_status()
        out = []
        for row in resp.json():
            winner = None
            outcomes = json.loads(row.get("outcomes", "[]") or "[]")
            prices = json.loads(row.get("outcomePrices", "[]") or "[]")
            for name, price in zip(outcomes, prices):
                if float(price) >= 0.99:
                    winner = name
                    break
            vol = row.get("volumeNum")
            out.append(ResolvedMarket(
                market_id=row["conditionId"], winning_outcome=winner,
                volume=float(vol) if vol is not None else 0.0,
                resolution_time=row.get("umaEndDate") or row.get("endDate"),
            ))
        return out

    async def resolution(self, condition_id: str) -> "Resolution":
        if not condition_id:
            return Resolution(condition_id, False, None, None, None)
        resp = await self._client.get(
            f"{self._base}/markets", params={"condition_ids": condition_id}
        )
        resp.raise_for_status()
        rows = resp.json()
        if not rows:
            return Resolution(condition_id, False, None, None, None)
        row = rows[0]
        closed = bool(row.get("closed"))
        winner = None
        if closed:
            outcomes = json.loads(row.get("outcomes", "[]"))
            prices = json.loads(row.get("outcomePrices", "[]"))
            for name, price in zip(outcomes, prices):
                # resolved markets settle to 1/0; require ~1 so an "Invalid"
                # market (e.g. 0.5/0.5) yields no winner rather than a false Yes.
                if float(price) >= 0.99:
                    winner = name
                    break
        vol = row.get("volumeNum")
        return Resolution(
            market_id=condition_id, resolved=closed, winning_outcome=winner,
            volume=float(vol) if vol is not None else None,
            end_date=row.get("endDate"),
        )

    @staticmethod
    def _parse(row: dict) -> Market:
        # `closed` is the clean resolution signal on Gamma markets.
        return Market(
            market_id=str(row["id"]),
            question=row.get("question", ""),
            resolved=bool(row.get("closed")),
        )
