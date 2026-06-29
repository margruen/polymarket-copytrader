import httpx
import respx

from pmct.polymarket.gamma_api import GammaAPI
from pmct.bookprovider import make_get_book


@respx.mock
async def test_token_id_maps_side_to_clob_token():
    respx.get("https://gamma-api.polymarket.com/markets/m1").mock(
        return_value=httpx.Response(200, json={
            "id": "m1", "question": "Q", "closed": False,
            "umaResolutionStatus": "",
            "outcomes": ["Yes", "No"],
            "clobTokenIds": ["tokYES", "tokNO"],
        })
    )
    api = GammaAPI(base="https://gamma-api.polymarket.com")
    assert await api.token_id("m1", "No") == "tokNO"
    await api.aclose()


async def test_make_get_book_uses_token_id():
    class FakeGamma:
        async def token_id(self, market_id, side):
            return f"tok-{market_id}-{side}"

    class FakeClob:
        def __init__(self):
            self.seen = None

        async def book(self, token_id):
            self.seen = token_id
            return {"asks": [(0.5, 10.0)], "bids": [(0.49, 10.0)]}

    clob = FakeClob()
    get_book = make_get_book(FakeGamma(), clob)
    book = await get_book("m1", "YES")
    assert clob.seen == "tok-m1-YES"
    assert book["asks"] == [(0.5, 10.0)]
