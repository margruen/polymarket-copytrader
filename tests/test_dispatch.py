from pmct.store.db import init_db, connect
from pmct.store import repo
from pmct.dispatch import dispatch_pending


async def test_dispatch_sets_nonce_notifies_once(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    sent = []

    async def fake_send(signal, nonce):
        sent.append((signal["id"], nonce))

    async with connect(db_path) as db:
        await repo.insert_signal(
            db, signal_id="sig_1", type="ENTRY", source_address="0xS",
            market_id="m1", side="YES", source_trade_id="t1", source_size=100,
            price=0.5, consensus_n=1, created_at="2026-06-30T00:00:00")
        await db.commit()
        n1 = await dispatch_pending(db, send=fake_send,
                                    make_nonce=lambda: "N1", now="x")
        await db.commit()
        # second pass: signal now has a nonce, so it is not re-sent
        n2 = await dispatch_pending(db, send=fake_send,
                                    make_nonce=lambda: "N2", now="x")
        await db.commit()
        sig = await repo.get_signal(db, "sig_1")
    assert n1 == 1 and n2 == 0
    assert sent == [("sig_1", "N1")]
    assert sig["nonce"] == "N1"
