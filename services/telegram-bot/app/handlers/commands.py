"""aiogram command handlers — /start /help /history /incident <id>."""

from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from ..formatters import render_report
from ..observability import commands_total, log
from ..repo import get_incident, get_latest_report, list_recent_incidents

router = Router(name="commands")


@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    commands_total.labels(command="start").inc()
    await message.answer(
        "👋 Я бот SRE-помощника для системы Alert-Fin.\n\n"
        "Я присылаю структурированные отчёты по инцидентам, как только LLM их сгенерирует.\n"
        "Команды:\n"
        "  /help — список команд\n"
        "  /history — последние 10 инцидентов\n"
        "  /incident &lt;id&gt; — детали по конкретному инциденту",
        parse_mode="HTML",
    )


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    commands_total.labels(command="help").inc()
    await message.answer(
        "<b>Команды</b>\n"
        "/start — приветствие\n"
        "/help — эта справка\n"
        "/history — последние 10 инцидентов с краткой сводкой\n"
        "/incident &lt;id&gt; — полный отчёт по инциденту",
        parse_mode="HTML",
    )


@router.message(Command("history"))
async def cmd_history(message: Message) -> None:
    commands_total.labels(command="history").inc()
    items = await list_recent_incidents(limit=10)
    if not items:
        await message.answer("История пуста — инциденты ещё не приходили.")
        return
    lines = ["<b>Последние инциденты</b>"]
    for it in items:
        sev = it["severity"]
        prefix = {"critical": "🔴", "warning": "🟠", "info": "🟡"}.get(sev, "⚪")
        marker = " ⚠" if it.get("llm_failed") else ""
        lines.append(
            f"{prefix} <b>#{it['id']}</b> {it['service']} · {sev}/{it['status']}{marker}\n"
            f"   {it['summary'][:120]}",
        )
    await message.answer("\n".join(lines), parse_mode="HTML")


@router.message(Command("incident"))
async def cmd_incident(message: Message, command: CommandObject) -> None:
    commands_total.labels(command="incident").inc()
    raw = (command.args or "").strip()
    if not raw or not raw.isdigit():
        await message.answer("Использование: <code>/incident 42</code>", parse_mode="HTML")
        return
    incident_id = int(raw)

    incident = await get_incident(incident_id)
    if incident is None:
        await message.answer(f"Инцидент #{incident_id} не найден.")
        return

    report_row = await get_latest_report(incident_id)
    if report_row is None:
        await message.answer(
            f"Инцидент #{incident_id} ({incident['service']}, {incident['severity']}) — "
            f"отчёт ещё не сгенерирован.",
        )
        return

    log.info("telegram.incident_lookup", incident_id=incident_id)
    text = render_report(incident_id, report_row["report"])
    await message.answer(text, parse_mode="HTML", disable_web_page_preview=True)
