import pmct.backtest.__main__ as m


class FakeData:
    async def large_trades(self, min_usdc, limit=500, pages=1):
        return ["0xA", "0xB", "0xA"]


async def test_seed_candidates_dedups():
    out = await m.seed_candidates(FakeData(), min_usdc=500.0)
    assert out == ["0xA", "0xB"]


def test_entrypoint_imports():
    assert hasattr(m, "_main")


class PosData:
    def __init__(self, by_addr):
        self._by = by_addr

    async def positions(self, address):
        from pmct.polymarket.data_api import Position
        n = self._by.get(address, 0)
        return [Position(market_id=f"m{i}", side="Yes", cost_usdc=10,
                         realized_pnl=1, resolved=True, resolved_at=None)
                for i in range(n)]


async def test_select_with_resolved_keeps_only_accounts_with_history():
    data = PosData({"0xHAS": 3, "0xNONE": 0})
    keep = await m.select_with_resolved(data, ["0xHAS", "0xNONE"], min_resolved=1)
    assert keep == ["0xHAS"]
