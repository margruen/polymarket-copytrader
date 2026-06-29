import pmct.backtest.__main__ as m


class FakeData:
    async def large_trades(self, min_usdc, limit=500):
        return ["0xA", "0xB", "0xA"]


async def test_seed_candidates_dedups():
    out = await m.seed_candidates(FakeData(), min_usdc=500.0)
    assert out == ["0xA", "0xB"]


def test_entrypoint_imports():
    assert hasattr(m, "_main")
