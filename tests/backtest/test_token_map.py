from pmct.backtest.store import (
    init_cache, connect, upsert_token_map, load_token_map)


async def test_token_map_round_trip_and_dedup(tmp_path):
    db = str(tmp_path / "bt.db")
    await init_cache(db)
    async with connect(db) as c:
        await upsert_token_map(c, "m1", "Yes", "tok123")
        await upsert_token_map(c, "m1", "Yes", "tok123")   # dup -> upsert
        await upsert_token_map(c, "m1", "No", "tok999")
        await c.commit()
        tm = await load_token_map(c)
    assert tm == {("m1", "Yes"): "tok123", ("m1", "No"): "tok999"}
