import httpx
import respx

from pmct.notifier import build_ntfy_request, notify


def _signal():
    return {
        "id": "sig_1", "type": "ENTRY", "source_address": "0xSRC",
        "market_id": "m1", "side": "YES", "source_size": 100.0,
        "price": 0.5, "consensus_n": 2, "proposed_size_usdc": 50.0,
    }


def test_build_request_has_nonce_actions_and_auth():
    req = build_ntfy_request(
        _signal(), ntfy_base="https://ntfy.sh", topic="mytopic",
        token="tok", public_base_url="https://host", nonce="N1",
    )
    assert req["url"] == "https://ntfy.sh/mytopic"
    assert req["headers"]["Authorization"] == "Bearer tok"
    actions = req["headers"]["Actions"]
    assert "https://host/signals/sig_1/approve?nonce=N1" in actions
    assert "https://host/signals/sig_1/reject?nonce=N1" in actions
    assert "ENTRY" in req["data"] and "m1" in req["data"]


def test_build_request_omits_auth_without_token():
    req = build_ntfy_request(
        _signal(), ntfy_base="https://ntfy.sh", topic="t", token="",
        public_base_url="https://host", nonce="N1",
    )
    assert "Authorization" not in req["headers"]


@respx.mock
async def test_notify_posts_to_ntfy():
    route = respx.post("https://ntfy.sh/mytopic").mock(
        return_value=httpx.Response(200, json={"id": "x"})
    )
    async with httpx.AsyncClient() as client:
        ok = await notify(
            client, _signal(), ntfy_base="https://ntfy.sh", topic="mytopic",
            token="tok", public_base_url="https://host", nonce="N1",
        )
    assert ok is True
    assert route.called
    sent = route.calls.last.request
    assert sent.headers["Authorization"] == "Bearer tok"
