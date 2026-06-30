import httpx
import respx

from pmct.polymarket.gamma_api import GammaAPI, ResolvedMarket


@respx.mock
async def test_list_resolved_parses_winner_and_resolution_time():
    respx.get("https://gamma-api.polymarket.com/markets").mock(
        return_value=httpx.Response(200, json=[
            {"conditionId": "0xc1", "closed": True,
             "outcomes": "[\"Yes\", \"No\"]", "outcomePrices": "[\"1\", \"0\"]",
             "volumeNum": 5000.0, "endDate": "2024-11-05T12:00:00Z",
             "umaEndDate": "2024-11-06T15:00:00Z"},
            {"conditionId": "0xc2", "closed": True,
             "outcomes": "[\"A\", \"B\"]", "outcomePrices": "[\"0\", \"1\"]",
             "volumeNum": 100.0, "endDate": "2026-01-01T00:00:00Z",
             "umaEndDate": None},
        ])
    )
    api = GammaAPI(base="https://gamma-api.polymarket.com")
    out = await api.list_resolved(limit=10)
    await api.aclose()
    assert out == [
        ResolvedMarket(market_id="0xc1", winning_outcome="Yes", volume=5000.0,
                       resolution_time="2024-11-06T15:00:00Z"),  # umaEndDate
        ResolvedMarket(market_id="0xc2", winning_outcome="B", volume=100.0,
                       resolution_time="2026-01-01T00:00:00Z"),  # falls back to endDate
    ]
