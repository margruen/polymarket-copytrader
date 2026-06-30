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
    return list(dict.fromkeys(addrs))   # de-dupe, preserve first-seen order


async def select_with_resolved(data_api, addrs, *, min_resolved: int = 1) -> list[str]:
    """Keep only candidates with >= min_resolved RESOLVED positions.

    Recent big traders from /trades are often fresh accounts with no settled
    history; the backtest can only learn from accounts whose markets resolved,
    so bias the cache toward them. Accounts whose positions can't be fetched are
    dropped (not fatal)."""
    keep = []
    for a in addrs:
        try:
            positions = await data_api.positions(a)
        except Exception:
            continue
        if sum(1 for p in positions if p.resolved) >= min_resolved:
            keep.append(a)
    return keep


async def _main():  # pragma: no cover - network entrypoint
    settings = Settings()
    await init_cache(CACHE_DB)
    data = DataAPI(settings.data_api_base)
    gamma = GammaAPI(settings.gamma_api_base)
    clob = ClobAPI(settings.clob_api_base)
    seeded = await seed_candidates(data, min_usdc=settings.large_trade_min_usdc)
    # Keep only accounts that actually have resolved history (otherwise the
    # backtest has nothing to learn from), then fetch deep (offset pagination)
    # so the cache reaches those resolved markets. ~8 pages * 500/account.
    candidates = await select_with_resolved(data, seeded)
    print(f"seeded {len(seeded)} -> {len(candidates)} with resolved history; "
          f"fetching deep into {CACHE_DB} ...")
    async with connect(CACHE_DB) as db:
        await bt_fetch.fetch_all(data, gamma, clob, db, candidates=candidates,
                                 max_pages=8)
        await db.commit()
    await data.aclose(); await gamma.aclose(); await clob.aclose()
    print("fetch complete")


async def _run_cli():  # pragma: no cover - reads cache, prints report
    from pmct.backtest.run import run_backtest
    from pmct.backtest.report import write_csv
    from pmct.backtest.store import connect, load_token_map

    haircuts = [0.0, 0.01, 0.02, 0.03]
    lags = [0, 60, 300]
    async with connect("backtest.db") as db:
        # real (market, side) -> CLOB token id, cached during fetch
        tmap = await load_token_map(db)
        result = await run_backtest(
            db, split_dates=["2026-03-01T00:00:00+00:00",
                             "2026-05-01T00:00:00+00:00"],
            lags=lags, haircuts=haircuts, top_k=20, default_usdc=50.0,
            fee_bps=0, max_chase=0.10, min_resolved=5, min_roi=0.0,
            window_days=3650, token_key=lambda m, s: tmap.get((m, s)))
    out_path = "reports/backtest/results.csv"
    write_csv(result["cells"], out_path)
    print(f"wrote {len(result['cells'])} cells to {out_path}")
    print("per-T top-K:", result["per_t_topk"])
    print("coverage:", result["coverage"])


if __name__ == "__main__":  # pragma: no cover
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "run":
        asyncio.run(_run_cli())
    else:
        asyncio.run(_main())
