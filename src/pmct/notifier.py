import httpx


def build_ntfy_request(
    signal: dict, *, ntfy_base: str, topic: str, token: str,
    public_base_url: str, nonce: str,
) -> dict:
    """Build the ntfy publish request (url, headers, body) for a signal.

    Approve/Reject are ntfy 'http' action buttons whose URLs carry the nonce;
    the callback server requires it, so a leaked topic alone can't approve.
    """
    sid = signal["id"]
    approve = f"{public_base_url}/signals/{sid}/approve?nonce={nonce}"
    reject = f"{public_base_url}/signals/{sid}/reject?nonce={nonce}"
    actions = (
        f"http, Approve, {approve}, method=POST; "
        f"http, Reject, {reject}, method=POST"
    )
    headers = {
        "Title": f"{signal['type']} signal",
        "Tags": "money_with_wings",
        "Actions": actions,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = (
        f"{signal['type']} {signal['side']} in {signal['market_id']}\n"
        f"source {signal['source_address']} size {signal['source_size']} "
        f"@ {signal['price']}\n"
        f"consensus={signal['consensus_n']} "
        f"proposed=${signal.get('proposed_size_usdc')}"
    )
    return {"url": f"{ntfy_base}/{topic}", "headers": headers, "data": body}


async def notify(
    client: httpx.AsyncClient, signal: dict, *, ntfy_base: str, topic: str,
    token: str, public_base_url: str, nonce: str,
) -> bool:
    req = build_ntfy_request(
        signal, ntfy_base=ntfy_base, topic=topic, token=token,
        public_base_url=public_base_url, nonce=nonce,
    )
    resp = await client.post(
        req["url"], headers=req["headers"], content=req["data"].encode("utf-8")
    )
    resp.raise_for_status()
    return True
