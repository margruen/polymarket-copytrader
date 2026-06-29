from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class Market:
    market_id: str
    question: str
    resolved: bool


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

    async def token_id(self, market_id: str, side: str) -> str:
        resp = await self._client.get(f"{self._base}/markets/{market_id}")
        resp.raise_for_status()
        row = resp.json()
        outcomes = row["outcomes"]
        token_ids = row["clobTokenIds"]
        return token_ids[outcomes.index(side)]

    @staticmethod
    def _parse(row: dict) -> Market:
        status = (row.get("umaResolutionStatus") or "").lower()
        resolved = bool(row.get("closed")) and status == "resolved"
        return Market(
            market_id=str(row["id"]),
            question=row.get("question", ""),
            resolved=resolved,
        )
