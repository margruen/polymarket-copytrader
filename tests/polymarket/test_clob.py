import httpx
import respx

from pmct.polymarket.clob import ClobAPI


@respx.mock
async def test_book_sorts_asks_ascending_bids_descending():
    respx.get("https://clob.polymarket.com/book").mock(
        return_value=httpx.Response(200, json={
            "asks": [{"price": "0.62", "size": "10"},
                     {"price": "0.60", "size": "5"}],
            "bids": [{"price": "0.58", "size": "8"},
                     {"price": "0.59", "size": "4"}],
        })
    )
    api = ClobAPI(base="https://clob.polymarket.com")
    book = await api.book("tok1")
    await api.aclose()
    assert book["asks"] == [(0.60, 5.0), (0.62, 10.0)]
    assert book["bids"] == [(0.59, 4.0), (0.58, 8.0)]


@respx.mock
async def test_is_resolved_reads_closed_flag():
    respx.get("https://clob.polymarket.com/markets/0xc1").mock(
        return_value=httpx.Response(200, json={
            "condition_id": "0xc1", "closed": True,
            "tokens": [{"token_id": "tY", "outcome": "Yes"},
                       {"token_id": "tN", "outcome": "No"}],
        })
    )
    api = ClobAPI(base="https://clob.polymarket.com")
    assert await api.is_resolved("0xc1") is True
    await api.aclose()


@respx.mock
async def test_token_id_maps_outcome_to_clob_token():
    respx.get("https://clob.polymarket.com/markets/0xc1").mock(
        return_value=httpx.Response(200, json={
            "condition_id": "0xc1", "closed": False,
            "tokens": [{"token_id": "tY", "outcome": "Yes"},
                       {"token_id": "tN", "outcome": "No"}],
        })
    )
    api = ClobAPI(base="https://clob.polymarket.com")
    assert await api.token_id("0xc1", "No") == "tN"
    await api.aclose()
