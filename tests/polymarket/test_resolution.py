import httpx
import respx

from pmct.polymarket.gamma_api import GammaAPI, Resolution


@respx.mock
async def test_resolution_picks_winning_outcome():
    respx.get("https://gamma-api.polymarket.com/markets").mock(
        return_value=httpx.Response(200, json=[{
            "conditionId": "0xc1", "closed": True,
            "outcomes": "[\"Yes\", \"No\"]",
            "outcomePrices": "[\"1\", \"0\"]",
            "volumeNum": 12345.0, "endDate": "2026-06-20T00:00:00Z",
        }])
    )
    api = GammaAPI(base="https://gamma-api.polymarket.com")
    r = await api.resolution("0xc1")
    await api.aclose()
    assert r == Resolution(market_id="0xc1", resolved=True,
                           winning_outcome="Yes", volume=12345.0,
                           end_date="2026-06-20T00:00:00Z")


@respx.mock
async def test_resolution_open_market_has_no_winner():
    respx.get("https://gamma-api.polymarket.com/markets").mock(
        return_value=httpx.Response(200, json=[{
            "conditionId": "0xc2", "closed": False,
            "outcomes": "[\"Yes\", \"No\"]",
            "outcomePrices": "[\"0.6\", \"0.4\"]",
            "volumeNum": 50.0, "endDate": "2026-12-31T00:00:00Z",
        }])
    )
    api = GammaAPI(base="https://gamma-api.polymarket.com")
    r = await api.resolution("0xc2")
    await api.aclose()
    assert r.resolved is False and r.winning_outcome is None


@respx.mock
async def test_resolution_missing_market_returns_unresolved():
    respx.get("https://gamma-api.polymarket.com/markets").mock(
        return_value=httpx.Response(200, json=[])
    )
    api = GammaAPI(base="https://gamma-api.polymarket.com")
    r = await api.resolution("0xmissing")
    await api.aclose()
    assert r == Resolution(market_id="0xmissing", resolved=False,
                           winning_outcome=None, volume=None, end_date=None)


async def test_resolution_empty_condition_id_is_unresolved_no_request():
    # must not hit the network for an empty condition id
    api = GammaAPI(base="https://gamma-api.polymarket.com")
    r = await api.resolution("")
    await api.aclose()
    assert r == Resolution(market_id="", resolved=False, winning_outcome=None,
                           volume=None, end_date=None)
