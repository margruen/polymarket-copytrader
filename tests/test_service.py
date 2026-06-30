from pmct.polymarket.data_api import Trade
from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.placer import PaperPlacer
from pmct.service import run_once


class Settings:
    mode = "paper"
    default_copy_usdc = 50.0
    max_slippage_bps = 500
    max_per_trade_usdc = 50.0
    max_daily_usdc = 200.0
    max_open_positions = 10
    min_entry_source_usdc = 500.0


class FakeData:
    async def activity(self, address, since=None):
        trades = [Trade(trade_id="01", address=address, market_id="m1",
                        side="YES", action="BUY", size=2000, price=0.5,
                        ts="2026-06-30T00:00:01")]
        if since is not None:
            trades = [t for t in trades if t.ts > since]
        return trades


class FakeGamma:
    async def is_resolved(self, market_id):
        return False


class FakeResolver:
    async def resolution(self, market_id):
        from pmct.polymarket.gamma_api import Resolution
        return Resolution(market_id, False, None, None, None)


async def _get_book(market_id, side):
    return {"asks": [(0.5, 10000.0)], "bids": [(0.49, 10000.0)]}


async def test_run_once_detects_notifies_then_executes_after_approval(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    sent = []

    async def send(signal, nonce):
        sent.append((signal["id"], nonce))

    async with connect(db_path) as db:
        await repo.replace_tracked(db, ["0xSRC"], "2026-06-30T00:00:00")
        await db.commit()

        # tick 1: watcher creates ENTRY signal, dispatch notifies it, nothing executes
        await run_once(db, data_api=FakeData(), gamma_api=FakeGamma(),
                       settle_resolver=FakeResolver(),
                       settings=Settings(), placer=PaperPlacer(),
                       get_book=_get_book, send=send, make_nonce=lambda: "N",
                       now="2026-06-30T01:00:00")
        await db.commit()
        sig = await repo.get_signal(db, "sig_01")
        assert sig["status"] == "pending" and sig["nonce"] == "N"
        assert sent == [("sig_01", "N")]

        # user approves
        await repo.approve_signal(db, "sig_01", "N", override_usdc=50.0)
        await db.commit()

        # tick 2: pump executes the approved signal, opens the copy
        await run_once(db, data_api=FakeData(), gamma_api=FakeGamma(),
                       settle_resolver=FakeResolver(),
                       settings=Settings(), placer=PaperPlacer(),
                       get_book=_get_book, send=send, make_nonce=lambda: "N2",
                       now="2026-06-30T02:00:00")
        await db.commit()
        sig2 = await repo.get_signal(db, "sig_01")
        copy = await repo.get_copy_full(db, "m1", "YES")
    assert sig2["status"] == "executed"
    assert copy["shares"] == 100.0 and copy["status"] == "open"
