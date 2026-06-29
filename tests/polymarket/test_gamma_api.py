import httpx
import respx

from pmct.polymarket.gamma_api import GammaAPI, Market


@respx.mock
async def test_market_parses_resolution_fields():
    respx.get("https://gamma-api.polymarket.com/markets/m1").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "m1",
                "question": "Will X happen?",
                "closed": True,
                "umaResolutionStatus": "resolved",
            },
        )
    )
    api = GammaAPI(base="https://gamma-api.polymarket.com")
    m = await api.market("m1")
    await api.aclose()
    assert m == Market(market_id="m1", question="Will X happen?", resolved=True)


@respx.mock
async def test_is_resolved_false_for_open_market():
    respx.get("https://gamma-api.polymarket.com/markets/m2").mock(
        return_value=httpx.Response(
            200,
            json={"id": "m2", "question": "Open?", "closed": False,
                  "umaResolutionStatus": ""},
        )
    )
    api = GammaAPI(base="https://gamma-api.polymarket.com")
    assert await api.is_resolved("m2") is False
    await api.aclose()
