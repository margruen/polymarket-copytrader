import httpx
import respx

from pmct.polymarket.data_api import DataAPI, Trade


@respx.mock
async def test_activity_parses_real_shape_ascending():
    respx.get("https://data-api.polymarket.com/activity").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "proxyWallet": "0xAAA", "timestamp": 1782768300,
                    "conditionId": "0xcond", "type": "TRADE", "size": 10,
                    "price": 0.6, "asset": "tok1", "side": "SELL",
                    "outcome": "Yes", "transactionHash": "0xhashB",
                },
                {
                    "proxyWallet": "0xAAA", "timestamp": 1782768200,
                    "conditionId": "0xcond", "type": "TRADE", "size": 20,
                    "price": 0.5, "asset": "tok1", "side": "BUY",
                    "outcome": "Yes", "transactionHash": "0xhashA",
                },
            ],
        )
    )
    api = DataAPI(base="https://data-api.polymarket.com")
    trades = await api.activity("0xAAA")
    await api.aclose()
    # sorted ascending by ts -> BUY (earlier) first
    assert [t.action for t in trades] == ["BUY", "SELL"]
    assert trades[0] == Trade(
        trade_id="0xhashA:tok1:BUY", address="0xAAA", market_id="0xcond",
        side="Yes", action="BUY", size=20.0, price=0.5,
        ts="2026-06-29T21:23:20+00:00",
    )


@respx.mock
async def test_activity_redeem_uses_type_as_action():
    respx.get("https://data-api.polymarket.com/activity").mock(
        return_value=httpx.Response(
            200,
            json=[{
                "proxyWallet": "0xAAA", "timestamp": 1782768200,
                "conditionId": "0xcond", "type": "REDEEM", "size": 100,
                "price": 1.0, "asset": "tok1", "side": "", "outcome": "Yes",
                "transactionHash": "0xhashR",
            }],
        )
    )
    api = DataAPI(base="https://data-api.polymarket.com")
    trades = await api.activity("0xAAA")
    await api.aclose()
    assert trades[0].action == "REDEEM"


@respx.mock
async def test_activity_since_filters_client_side():
    respx.get("https://data-api.polymarket.com/activity").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"proxyWallet": "0xAAA", "timestamp": 1782768200,
                 "conditionId": "c", "type": "TRADE", "size": 1, "price": 0.5,
                 "asset": "t", "side": "BUY", "outcome": "Yes",
                 "transactionHash": "0xold"},
                {"proxyWallet": "0xAAA", "timestamp": 1782768400,
                 "conditionId": "c", "type": "TRADE", "size": 1, "price": 0.5,
                 "asset": "t", "side": "BUY", "outcome": "Yes",
                 "transactionHash": "0xnew"},
            ],
        )
    )
    api = DataAPI(base="https://data-api.polymarket.com")
    cutoff = "2026-06-29T21:24:00+00:00"  # 1782768240
    trades = await api.activity("0xAAA", since=cutoff)
    await api.aclose()
    assert [t.trade_id for t in trades] == ["0xnew:t:BUY"]


@respx.mock
async def test_activity_passes_offset_param():
    route = respx.get("https://data-api.polymarket.com/activity").mock(
        return_value=httpx.Response(200, json=[]))
    api = DataAPI(base="https://data-api.polymarket.com")
    await api.activity("0xA", offset=500)
    await api.aclose()
    assert route.calls.last.request.url.params["offset"] == "500"


@respx.mock
async def test_activity_drops_rows_with_empty_market_or_outcome():
    respx.get("https://data-api.polymarket.com/activity").mock(
        return_value=httpx.Response(200, json=[
            {"proxyWallet": "0xA", "timestamp": 1782768200, "conditionId": "",
             "type": "TRADE", "size": 1, "price": 0.5, "asset": "t",
             "side": "BUY", "outcome": "Yes", "transactionHash": "0xh1"},
            {"proxyWallet": "0xA", "timestamp": 1782768201, "conditionId": "0xc",
             "type": "TRADE", "size": 1, "price": 0.5, "asset": "t",
             "side": "BUY", "outcome": "", "transactionHash": "0xh2"},
            {"proxyWallet": "0xA", "timestamp": 1782768202, "conditionId": "0xc",
             "type": "TRADE", "size": 1, "price": 0.5, "asset": "t",
             "side": "BUY", "outcome": "Yes", "transactionHash": "0xh3"},
        ]))
    api = DataAPI(base="https://data-api.polymarket.com")
    trades = await api.activity("0xA")
    await api.aclose()
    assert [t.trade_id for t in trades] == ["0xh3:t:BUY"]   # only the valid row
