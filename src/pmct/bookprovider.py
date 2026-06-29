def make_get_book(gamma_api, clob_api):
    """Return an async get_book(market_id, side) -> book dict."""
    async def get_book(market_id: str, side: str) -> dict:
        token_id = await gamma_api.token_id(market_id, side)
        return await clob_api.book(token_id)

    return get_book
