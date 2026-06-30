import asyncio
import secrets
from datetime import datetime, timezone

import httpx
import uvicorn

from pmct.api import create_app
from pmct.bookprovider import make_get_book
from pmct.config import Settings
from pmct.notifier import notify
from pmct.placer import PaperPlacer, LivePlacer
from pmct.polymarket.clob import ClobAPI
from pmct.polymarket.data_api import DataAPI
from pmct.polymarket.gamma_api import GammaAPI
from pmct.category import parse_categories
from pmct.refresh import refresh_tracked
from pmct.service import run_once
from pmct.store.db import connect, init_db

WATCH_INTERVAL_S = 30
REFRESH_INTERVAL_S = 24 * 3600


def _now_iso() -> str:  # pragma: no cover - trivial clock
    return datetime.now(timezone.utc).isoformat()


async def _scheduler(settings: Settings):  # pragma: no cover - long-running loop
    data = DataAPI(settings.data_api_base)
    clob = ClobAPI(settings.clob_api_base)
    # CLOB serves open/closed (watcher) and book routing (markets/{conditionId}
    # .closed / .tokens). Gamma serves the WINNING outcome for settlement.
    gamma = GammaAPI(settings.gamma_api_base)
    get_book = make_get_book(clob, clob)
    placer = (
        LivePlacer(settings.private_key, settings.clob_api_base)
        if settings.mode == "live"
        else PaperPlacer()
    )

    async def send(signal, nonce):
        if not settings.ntfy_topic:
            return  # no ntfy configured: approve from the dashboard instead
        async with httpx.AsyncClient(timeout=15.0) as client:
            await notify(
                client, signal, ntfy_base=settings.ntfy_base,
                topic=settings.ntfy_topic, token=settings.ntfy_token,
                public_base_url=settings.public_base_url, nonce=nonce,
            )

    elapsed = REFRESH_INTERVAL_S  # force a refresh on first tick
    while True:
        now = _now_iso()
        async with connect(settings.db_path) as db:
            if elapsed >= REFRESH_INTERVAL_S:
                await refresh_tracked(
                    data, db, settings=settings,
                    now=datetime.now(timezone.utc), now_iso=now,
                    gamma_api=gamma, clob_api=clob, winner_data_api=data,
                    include_categories=parse_categories(settings.include_categories),
                )
                elapsed = 0.0
            await run_once(
                db, data_api=data, gamma_api=clob, settle_resolver=gamma,
                settings=settings, placer=placer, get_book=get_book, send=send,
                make_nonce=lambda: secrets.token_urlsafe(16), now=now,
                tags_api=clob,
                include_categories=parse_categories(settings.include_categories),
                exclude_categories=parse_categories(settings.exclude_categories),
            )
            await db.commit()
        await asyncio.sleep(WATCH_INTERVAL_S)
        elapsed += WATCH_INTERVAL_S


async def _main():  # pragma: no cover - process entrypoint
    settings = Settings()
    await init_db(settings.db_path)
    config = uvicorn.Config(
        create_app(settings.db_path, mode=settings.mode,
                   default_usdc=settings.default_copy_usdc),
        host="127.0.0.1", port=8000,
        log_level="info",
    )
    server = uvicorn.Server(config)
    await asyncio.gather(server.serve(), _scheduler(settings))


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(_main())
