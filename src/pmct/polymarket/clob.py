import httpx


class ClobAPI:
    """Read-only client for the Polymarket CLOB.

    Markets are keyed by conditionId (what the data-api returns as `market`).
    `/markets/{condition_id}` provides both resolution status (`closed`) and the
    per-outcome token ids, so one call serves both resolution and book routing.
    """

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

    async def market(self, condition_id: str) -> dict:
        resp = await self._client.get(f"{self._base}/markets/{condition_id}")
        resp.raise_for_status()
        return resp.json()

    async def is_resolved(self, condition_id: str) -> bool:
        return bool((await self.market(condition_id)).get("closed"))

    async def tags(self, condition_id: str) -> list[str]:
        """Category tags for a market, e.g. ['Politics','Geopolitics'] or
        ['Sports','MLB']. Used to filter out unpredictable categories."""
        return list((await self.market(condition_id)).get("tags") or [])

    async def token_id(self, condition_id: str, side: str) -> str:
        tokens = (await self.market(condition_id)).get("tokens", [])
        for tok in tokens:
            if tok.get("outcome") == side:
                return tok["token_id"]
        raise KeyError(f"no token for outcome {side!r} in {condition_id}")

    async def prices_history(
        self, token_id: str, *, start_ts: int, end_ts: int, fidelity: int = 1
    ) -> list[tuple[int, float]]:
        resp = await self._client.get(
            f"{self._base}/prices-history",
            params={"market": token_id, "startTs": start_ts,
                    "endTs": end_ts, "fidelity": fidelity},
        )
        resp.raise_for_status()
        return [(int(pt["t"]), float(pt["p"]))
                for pt in resp.json().get("history", [])]
