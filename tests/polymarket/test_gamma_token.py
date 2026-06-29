from pmct.bookprovider import make_get_book


async def test_make_get_book_routes_via_token_id():
    """The book provider resolves (market, side) -> token_id, then fetches book.

    Its first arg is any object exposing token_id(condition_id, side); at runtime
    that is the ClobAPI (markets/{conditionId}.tokens)."""
    class FakeMarket:
        async def token_id(self, condition_id, side):
            return f"tok-{condition_id}-{side}"

    class FakeClob:
        def __init__(self):
            self.seen = None

        async def book(self, token_id):
            self.seen = token_id
            return {"asks": [(0.5, 10.0)], "bids": [(0.49, 10.0)]}

    clob = FakeClob()
    get_book = make_get_book(FakeMarket(), clob)
    book = await get_book("0xc1", "Yes")
    assert clob.seen == "tok-0xc1-Yes"
    assert book["asks"] == [(0.5, 10.0)]
