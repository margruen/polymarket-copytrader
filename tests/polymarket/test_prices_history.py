import httpx
import respx

from pmct.polymarket.clob import ClobAPI


@respx.mock
async def test_prices_history_parses_series():
    respx.get("https://clob.polymarket.com/prices-history").mock(
        return_value=httpx.Response(200, json={"history": [
            {"t": 100, "p": 0.50}, {"t": 160, "p": 0.55}]})
    )
    api = ClobAPI(base="https://clob.polymarket.com")
    series = await api.prices_history("tok1", start_ts=0, end_ts=200, fidelity=1)
    await api.aclose()
    assert series == [(100, 0.50), (160, 0.55)]
