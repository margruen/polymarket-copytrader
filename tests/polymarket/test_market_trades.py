import httpx
import respx

from pmct.polymarket.data_api import DataAPI, MarketTrade


@respx.mock
async def test_market_trades_parses_rows():
    respx.get("https://data-api.polymarket.com/trades").mock(
        return_value=httpx.Response(200, json=[
            {"proxyWallet": "0xA", "side": "BUY", "outcome": "Yes",
             "price": "0.30", "timestamp": 1700000000, "conditionId": "0xc"},
            {"proxyWallet": "0xB", "side": "SELL", "outcome": "Yes",
             "price": "0.99", "timestamp": 1700000500, "conditionId": "0xc"},
        ])
    )
    api = DataAPI(base="https://data-api.polymarket.com")
    rows = await api.market_trades("0xc", limit=50, offset=0)
    await api.aclose()
    assert rows == [
        MarketTrade(address="0xA", side="BUY", outcome="Yes", price=0.30,
                    ts=1700000000),
        MarketTrade(address="0xB", side="SELL", outcome="Yes", price=0.99,
                    ts=1700000500),
    ]
