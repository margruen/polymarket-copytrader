import httpx


class ClobAPI:
    """Read-only client for the Polymarket CLOB order book."""

    def __init__(self, base: str, client: httpx.AsyncClient | None = None):
        self._base = base.rstrip("/")
        self._client = client or httpx.AsyncClient(timeout=15.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def book(self, token_id: str) -> dict:
        resp = await self._client.get(
            f"{self._base}/book", params={"token_id": token_id}
        )
        resp.raise_for_status()
        data = resp.json()
        asks = sorted(
            ((float(l["price"]), float(l["size"])) for l in data.get("asks", [])),
            key=lambda x: x[0],
        )
        bids = sorted(
            ((float(l["price"]), float(l["size"])) for l in data.get("bids", [])),
            key=lambda x: x[0], reverse=True,
        )
        return {"asks": asks, "bids": bids}
