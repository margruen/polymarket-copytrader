import asyncio

from pmct.backtest import fetch as bt_fetch
from pmct.backtest.store import connect, init_cache
from pmct.config import Settings
from pmct.polymarket.clob import ClobAPI
from pmct.polymarket.data_api import DataAPI
from pmct.polymarket.gamma_api import GammaAPI

CACHE_DB = "backtest.db"


async def seed_candidates(data_api, *, min_usdc: float) -> list[str]:
    addrs = await data_api.large_trades(min_usdc=min_usdc)
    out: list[str] = []
    for a in addrs:
        if a not in out:
            out.append(a)
    return out


async def _main():  # pragma: no cover - network entrypoint
    settings = Settings()
    await init_cache(CACHE_DB)
    data = DataAPI(settings.data_api_base)
    gamma = GammaAPI(settings.gamma_api_base)
    clob = ClobAPI(settings.clob_api_base)
    candidates = await seed_candidates(
        data, min_usdc=settings.large_trade_min_usdc)
    print(f"seeded {len(candidates)} candidates; fetching into {CACHE_DB} ...")
    async with connect(CACHE_DB) as db:
        await bt_fetch.fetch_all(data, gamma, clob, db, candidates=candidates)
        await db.commit()
    await data.aclose(); await gamma.aclose(); await clob.aclose()
    print("fetch complete")


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(_main())
