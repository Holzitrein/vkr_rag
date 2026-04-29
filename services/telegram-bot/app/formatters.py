"""Render an IncidentReport as Telegram-flavored HTML.

We follow §5.4 of the spec: severity emoji prefix, optional ⚠ marker when
`llm_failed=true`, sections for hypotheses / actions / blast radius.
"""

from __future__ import annotations

import html
from typing import Any

SEVERITY_EMOJI = {
    "sev1": "🔴",
    "sev2": "🟠",
    "sev3": "🟡",
    "sev4": "🟢",
}

RISK_EMOJI = {"low": "🟢", "medium": "🟡", "high": "🔴"}


def _esc(s: Any) -> str:
    return html.escape(str(s) if s is not None else "")


def render_report(incident_id: int, report: dict) -> str:
    """Build HTML payload for `bot.send_message(parse_mode="HTML")`."""
    sev = report.get("severity_assessment", "sev3")
    emoji = SEVERITY_EMOJI.get(sev, "⚪")
    failed = bool(report.get("llm_failed"))
    confidence = float(report.get("overall_confidence", 0.0))

    header = f"{emoji} <b>Инцидент #{incident_id}</b> — {sev.upper()}"
    if failed:
        header = f"⚠ <i>Низкая уверенность</i> · {header}"

    parts = [
        header,
        f"<i>Уверенность отчёта: {confidence:.0%}</i>",
        "",
        "<b>Резюме</b>",
        _esc(report.get("summary", "")),
    ]

    hypotheses = report.get("hypotheses") or []
    if hypotheses:
        parts.extend(["", "<b>Гипотезы</b>"])
        for i, h in enumerate(hypotheses, 1):
            conf = float(h.get("confidence", 0.0))
            parts.append(f"{i}. <b>{_esc(h.get('title'))}</b> — {conf:.0%}")
            parts.append(_esc(h.get("explanation"))[:600])
            srcs = h.get("sources") or []
            if srcs:
                src_str = ", ".join(f"{s.get('kind')}: {_esc(s.get('ref'))}" for s in srcs[:3])
                parts.append(f"   <i>Источники: {src_str}</i>")

    actions = report.get("recommended_actions") or []
    if actions:
        parts.extend(["", "<b>Рекомендуемые действия</b>"])
        for i, a in enumerate(actions, 1):
            risk = a.get("risk", "medium")
            risk_e = RISK_EMOJI.get(risk, "⚪")
            parts.append(f"{i}. {risk_e} <b>{_esc(a.get('title'))}</b>")
            parts.append(_esc(a.get("details"))[:400])
            cmd = a.get("command")
            if cmd:
                parts.append(f"   <code>{_esc(cmd)}</code>")

    blast = report.get("blast_radius") or {}
    affected = blast.get("affected_services") or []
    impact = blast.get("user_impact")
    if affected or impact:
        parts.extend(["", "<b>Зона поражения</b>"])
        if affected:
            parts.append("Сервисы: " + ", ".join(_esc(s) for s in affected[:10]))
        if impact:
            parts.append(_esc(impact)[:300])

    return "\n".join(parts)
