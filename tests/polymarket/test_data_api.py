import httpx
import respx

from pmct.polymarket.data_api import DataAPI, Trade, LeaderboardEntry


@respx.mock
async def test_leaderboard_parses_entries():
    respx.get("https://data-api.polymarket.com/leaderboard").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"proxyWallet": "0xAAA", "pnl": "1234.5"},
                {"proxyWallet": "0xBBB", "pnl": "678.0"},
            ],
        )
    )
    api = DataAPI(base="https://data-api.polymarket.com")
    entries = await api.leaderboard(limit=2)
    await api.aclose()
    assert entries == [
        LeaderboardEntry(address="0xAAA", pnl=1234.5),
        LeaderboardEntry(address="0xBBB", pnl=678.0),
    ]


@respx.mock
async def test_activity_parses_trades_in_ascending_ts():
    respx.get("https://data-api.polymarket.com/activity").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": "t2", "market": "m1", "outcome": "YES",
                    "side": "SELL", "size": "10", "price": "0.6",
                    "timestamp": "2026-06-30T01:00:00",
                },
                {
                    "id": "t1", "market": "m1", "outcome": "YES",
                    "side": "BUY", "size": "20", "price": "0.5",
                    "timestamp": "2026-06-30T00:00:00",
                },
            ],
        )
    )
    api = DataAPI(base="https://data-api.polymarket.com")
    trades = await api.activity("0xAAA")
    await api.aclose()
    assert [t.trade_id for t in trades] == ["t1", "t2"]  # sorted ascending
    assert trades[0] == Trade(
        trade_id="t1", address="0xAAA", market_id="m1", side="YES",
        action="BUY", size=20.0, price=0.5, ts="2026-06-30T00:00:00",
    )
