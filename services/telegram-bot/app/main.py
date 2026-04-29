"""Two-headed entrypoint: FastAPI HTTP head + aiogram long-poll head.

We launch both in the same asyncio event loop via `asyncio.gather`. The bot
dispatcher is optional — when no `TELEGRAM_BOT_TOKEN` is set, we skip polling
entirely and run only the HTTP head (DRY_RUN mode is the default for demo).
"""

from __future__ import annotations

import asyncio
import contextlib
import signal

import uvicorn
from fastapi import FastAPI
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import PlainTextResponse, Response

from .api.send import router as send_router
from .db import close_pool, get_pool
from .observability import (
    PrometheusMiddleware,
    configure_logging,
    log,
    stub_mode_active,
)
from .settings import settings


def build_app() -> FastAPI:
    app = FastAPI(title="telegram-bot")
    app.add_middleware(PrometheusMiddleware)
    app.include_router(send_router)

    @app.get("/healthz", response_class=PlainTextResponse)
    async def healthz() -> str:
        return "ok"

    @app.get("/metrics")
    async def metrics_endpoint() -> Response:
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app


async def _run_uvicorn(app: FastAPI) -> None:
    config = uvicorn.Config(app, host="0.0.0.0", port=8000, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    await server.serve()


async def _run_polling(app: FastAPI) -> None:
    """Start aiogram polling. No-op when bot token is missing."""
    if not settings.polling_enabled or not settings.telegram_bot_token:
        log.warning(
            "telegram.polling_disabled",
            reason="missing TELEGRAM_BOT_TOKEN" if not settings.telegram_bot_token else "polling disabled",
        )
        # Sleep forever — we still want the HTTP head running.
        await asyncio.Event().wait()
        return

    from aiogram import Bot, Dispatcher

    from .handlers.commands import router as commands_router

    bot = Bot(token=settings.telegram_bot_token)
    dp = Dispatcher()
    dp.include_router(commands_router)
    app.state.bot = bot

    log.info("telegram.polling_started")
    try:
        await dp.start_polling(bot, handle_signals=False)
    finally:
        await bot.session.close()
        log.info("telegram.polling_stopped")


async def _amain() -> None:
    configure_logging()
    stub_mode_active.labels(component="telegram").set(1 if settings.telegram_dry_run else 0)
    log.info(
        "telegram.startup",
        dry_run=settings.telegram_dry_run,
        polling=bool(settings.telegram_bot_token),
        dry_run_path=settings.dry_run_path,
    )
    await get_pool()

    app = build_app()
    app.state.bot = None  # may get filled in by _run_polling

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    http_task = asyncio.create_task(_run_uvicorn(app), name="http")
    poll_task = asyncio.create_task(_run_polling(app), name="polling")

    done, pending = await asyncio.wait(
        {http_task, poll_task, asyncio.create_task(stop_event.wait(), name="stop")},
        return_when=asyncio.FIRST_COMPLETED,
    )
    for t in pending:
        t.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await t
    for t in done:
        if t.exception():
            log.error("telegram.task_failed", task=t.get_name(), error=str(t.exception()))

    await close_pool()
    log.info("telegram.shutdown")


def main() -> None:
    asyncio.run(_amain())


# Expose `app` for tooling that imports it directly (uvicorn app.main:app).
app = build_app()


if __name__ == "__main__":
    main()
