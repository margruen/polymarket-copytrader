import pytest

from pmct.placer import PaperPlacer, LivePlacer


async def test_paper_placer_walks_book_with_slippage():
    placer = PaperPlacer()
    book = {"asks": [(0.60, 5.0), (0.62, 10.0)], "bids": [(0.59, 8.0)]}
    fill = await placer.place(book=book, action="BUY", shares=8.0,
                              ref_price=0.60, max_slippage_bps=500)
    # limit = 0.60 * 1.05 = 0.63 -> both levels in; 8 shares filled
    assert fill["filled_shares"] == 8.0
    assert round(fill["avg_price"], 4) == 0.6075
    assert fill["result"] == "filled"


async def test_paper_placer_partial_when_book_thin():
    placer = PaperPlacer()
    book = {"asks": [(0.60, 3.0), (0.90, 10.0)], "bids": []}
    fill = await placer.place(book=book, action="BUY", shares=8.0,
                              ref_price=0.60, max_slippage_bps=200)
    assert fill["filled_shares"] == 3.0
    assert fill["result"] == "partial"


async def test_live_placer_refuses_without_key():
    placer = LivePlacer(private_key="", clob_base="https://clob.polymarket.com")
    with pytest.raises(RuntimeError, match="private key"):
        await placer.place(book={}, action="BUY", shares=1.0, ref_price=0.5,
                           max_slippage_bps=200)
