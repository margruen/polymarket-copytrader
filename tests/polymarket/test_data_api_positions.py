import httpx
import respx

from pmct.polymarket.data_api import DataAPI, Position


@respx.mock
async def test_positions_parses_real_shape():
    respx.get("https://data-api.polymarket.com/positions").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "proxyWallet": "0xAAA", "conditionId": "0xc1",
                    "outcome": "Yes", "initialValue": "100",
                    "realizedPnl": "40", "redeemable": True,
                    "endDate": "2026-06-20T00:00:00Z",
                },
                {
                    "proxyWallet": "0xAAA", "conditionId": "0xc2",
                    "outcome": "No", "initialValue": "50",
                    "realizedPnl": "0", "redeemable": False,
                    "endDate": "2026-12-31T00:00:00Z",
                },
            ],
        )
    )
    api = DataAPI(base="https://data-api.polymarket.com")
    positions = await api.positions("0xAAA")
    await api.aclose()
    assert positions == [
        Position(market_id="0xc1", side="Yes", cost_usdc=100.0,
                 realized_pnl=40.0, resolved=True,
                 resolved_at="2026-06-20T00:00:00Z"),
        Position(market_id="0xc2", side="No", cost_usdc=50.0,
                 realized_pnl=0.0, resolved=False,
                 resolved_at="2026-12-31T00:00:00Z"),
    ]


@respx.mock
async def test_large_trades_returns_unique_addresses_over_threshold():
    respx.get("https://data-api.polymarket.com/trades").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"proxyWallet": "0xBIG", "size": "1000", "price": "0.5"},   # $500
                {"proxyWallet": "0xBIG", "size": "400", "price": "0.5"},    # $200 (dup addr)
                {"proxyWallet": "0xSMALL", "size": "10", "price": "0.5"},   # $5
            ],
        )
    )
    api = DataAPI(base="https://data-api.polymarket.com")
    addrs = await api.large_trades(min_usdc=300.0)
    await api.aclose()
    assert addrs == ["0xBIG"]   # unique, only >= $300 notional
