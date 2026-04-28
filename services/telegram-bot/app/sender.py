"""Outgoing-message abstraction. Real Telegram or DRY_RUN file append."""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
from datetime import datetime, timezone

from .formatters import render_report
from .observability import log, sends_total, stub_mode_active
from .settings import settings


_FILE_LOCK = asyncio.Lock()


async def _append_dry_run(payload: dict) -> None:
    """Append a single message record to the DRY_RUN file as a JSON array."""
    path = pathlib.Path(settings.dry_run_path)
    async with _FILE_LOCK:
        existing: list = []
        if path.exists():
            try:
                existing = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(existing, list):
                    existing = []
            except Exception:
                existing = []
        existing.append(payload)
        # Keep only the last 200 records to bound disk usage.
        if len(existing) > 200:
            existing = existing[-200:]
        path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")


async def send_report(incident_id: int, report: dict, *, bot=None) -> dict:
    """Render and dispatch a report.

    DRY_RUN mode appends to `settings.dry_run_path`. Real mode calls
    `bot.send_message(chat_id=settings.telegram_chat_id, ...)`.

    Returns a dict suitable for the HTTP response.
    """
    text = render_report(incident_id, report)
    timestamp = datetime.now(timezone.utc).isoformat()

    if settings.telegram_dry_run or not settings.telegram_bot_token:
        stub_mode_active.labels(component="telegram").set(1)
        record = {
            "ts": timestamp,
            "incident_id": incident_id,
            "chat_id": settings.telegram_chat_id or "DRY_RUN_CHANNEL",
            "html": text,
            "report": report,
        }
        try:
            await _append_dry_run(record)
            sends_total.labels(mode="dry_run", status="ok").inc()
            log.info("telegram.dry_run_sent", incident_id=incident_id, path=settings.dry_run_path)
            return {"mode": "dry_run", "path": settings.dry_run_path, "ts": timestamp}
        except Exception as exc:
            sends_total.labels(mode="dry_run", status="error").inc()
            log.error("telegram.dry_run_failed", incident_id=incident_id, error=str(exc))
            raise

    stub_mode_active.labels(component="telegram").set(0)
    if bot is None:
        from aiogram import Bot

        bot = Bot(token=settings.telegram_bot_token)

    try:
        msg = await bot.send_message(
            chat_id=settings.telegram_chat_id,
            text=text,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
        sends_total.labels(mode="real", status="ok").inc()
        log.info("telegram.sent", incident_id=incident_id, message_id=getattr(msg, "message_id", None))
        return {"mode": "real", "message_id": getattr(msg, "message_id", None), "ts": timestamp}
    except Exception as exc:
        sends_total.labels(mode="real", status="error").inc()
        log.error("telegram.send_failed", incident_id=incident_id, error=str(exc))
        raise


async def read_dry_run_log() -> list:
    """Used by tests to read the DRY_RUN file inside the container."""
    path = pathlib.Path(settings.dry_run_path)
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
