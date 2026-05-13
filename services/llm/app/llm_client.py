"""Wraps the OpenAI structured-output call with a stub-mode fallback.

Two modes:
- **real**: `chat.completions.create(..., response_format={"type":"json_schema",...})`.
- **stub**: assemble a deterministic IncidentReport from the supplied bundle —
  uses the top-1 RAG chunk + the alert summary, so the demo stays *meaningful*
  even with no API key. Marked `llm_failed=False` because the result is intended
  output, just generated locally.

Errors from the real path are caught and converted to a graceful fallback
report with `llm_failed=true`, so the pipeline never breaks at this stage.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass

from .observability import (
    llm_calls_total,
    llm_input_tokens_total,
    llm_latency_seconds,
    llm_output_tokens_total,
    log,
    stub_mode_active,
)
from .schemas import ContextBundle
from .settings import settings
from .validator import load_schema


def _stub_mode() -> bool:
    if settings.openai_stub_mode:
        return True
    key = settings.openai_api_key.strip() or os.environ.get("OPENAI_API_KEY", "").strip()
    return not key or key in {"sk-stub", "stub", "dummy"}


@dataclass
class LLMResult:
    report_dict: dict
    input_tokens: int
    output_tokens: int
    latency_ms: int
    model: str
    used_stub: bool
    error: str | None = None


# ---------- Stub path ----------


def _build_stub_report(bundle: ContextBundle) -> dict:
    """Compose a believable report from the bundle. Must satisfy IncidentReport schema."""
    incident = bundle.incident
    top = bundle.rag_chunks[0] if bundle.rag_chunks else None

    sources_for_h1: list[dict] = []
    if top:
        sources_for_h1.append({"kind": "runbook", "ref": f"{top.source_path} #chunk{top.chunk_index}"})
    if bundle.metrics:
        sources_for_h1.append({"kind": "metric", "ref": bundle.metrics[0].metric})
    if not sources_for_h1:
        sources_for_h1.append({"kind": "log", "ref": f"alert.summary: {incident.summary[:80]}"})

    h1_explanation = (
        f"На сервисе {incident.service} зафиксирован инцидент severity={incident.severity}. "
        f"Поднятый runbook предполагает: {top.content[:300]}…"
        if top
        else f"Срабатывает алерт «{incident.summary}» на {incident.service}; "
        f"runbook'ов в RAG-индексе по теме не найдено — анализ ведётся только по метрикам и логам."
    )

    h2_explanation = (
        f"Метрики показывают изменение паттерна на {incident.service}. "
        f"Подозрение на деградацию в зависимом компоненте; проверьте upstream-сервисы."
    )

    actions: list[dict] = [
        {
            "title": "Снять активные хаос-флаги (если демо-стенд)",
            "details": (
                "Если событие воспроизведено в демо-окружении, выполните `make recover` "
                "или вручную POST /_chaos/reset на затронутый сервис."
            ),
            "risk": "low",
            "command": f"curl -X POST http://{incident.service}:8000/_chaos/reset",
        },
        {
            "title": "Проверить логи последних 5 минут",
            "details": (
                "В Grafana → Loki выполнить запрос "
                f'`{{service="{incident.service}"}} | json | level="error"` для поиска '
                "первого падающего вызова и корреляции с алертом."
            ),
            "risk": "low",
        },
    ]
    if top:
        actions.append(
            {
                "title": f"Применить митигацию из runbook'а «{top.title}»",
                "details": (
                    f"Релевантный runbook: {top.source_path}. "
                    "Откройте секцию «Митигация» и выполните рекомендованные шаги."
                ),
                "risk": "medium",
            },
        )

    return {
        "summary": (
            f"[STUB-РЕЖИМ] Инцидент на {incident.service} ({incident.severity}/{incident.status}): "
            f"{incident.summary}. Этот отчёт сгенерирован локально без вызова LLM "
            "(OPENAI_STUB_MODE=1 или ключ отсутствует). Для полноценного анализа "
            "включите реальный ключ OpenAI."
        )[:990],
        "severity_assessment": {
            "critical": "sev1",
            "warning": "sev2",
            "info": "sev3",
        }.get(incident.severity, "sev3"),
        "hypotheses": [
            {
                "title": (top.title if top else f"Деградация {incident.service}"),
                "explanation": h1_explanation[:1490],
                "confidence": 0.6 if top else 0.4,
                "sources": sources_for_h1,
            },
            {
                "title": "Возможное влияние upstream-зависимости",
                "explanation": h2_explanation,
                "confidence": 0.35,
                "sources": [
                    {"kind": "metric", "ref": (bundle.metrics[0].metric if bundle.metrics else "n/a")},
                ],
            },
        ],
        "recommended_actions": actions,
        "blast_radius": {
            "affected_services": sorted(
                {incident.service, *(s for s in incident.labels.values() if "-" in s)}
            ),
            "user_impact": (
                "Пользовательский поток checkout может задерживаться. "
                "Точная оценка требует данных из real-LLM анализа."
            ),
        },
        "overall_confidence": 0.55 if top else 0.35,
        "llm_failed": False,
    }


# ---------- Real path ----------


def _build_fallback_report(bundle: ContextBundle, error: str) -> dict:
    """Marker report when the real LLM path fails — `llm_failed=true`."""
    incident = bundle.incident
    return {
        "summary": (
            f"⚠ Не удалось сгенерировать отчёт автоматически: {error}. "
            f"Алерт: «{incident.summary}» на сервисе {incident.service} "
            f"({incident.severity}/{incident.status}). Откройте Grafana и Loki вручную."
        )[:990],
        "severity_assessment": "sev2",
        "hypotheses": [
            {
                "title": "LLM недоступен — анализ не выполнен",
                "explanation": (
                    f"Сервис llm не смог завершить генерацию отчёта (причина: {error}). "
                    "Используйте контекст вручную — он сохранён в context_bundle."
                ),
                "confidence": 0.0,
                "sources": [{"kind": "log", "ref": f"llm.error: {error[:200]}"}],
            },
        ],
        "recommended_actions": [
            {
                "title": "Проверить здоровье llm-сервиса",
                "details": (
                    "docker compose logs --tail=100 llm — посмотреть стек последней ошибки. "
                    "Если 401/429 — проблема с ключом, см. runbook 010."
                ),
                "risk": "low",
                "command": "docker compose logs --tail=100 llm",
            },
        ],
        "blast_radius": {
            "affected_services": [incident.service],
            "user_impact": "Команда не получит автоматический анализ; реакция вручную.",
        },
        "overall_confidence": 0.0,
        "llm_failed": True,
    }


def _real_call(messages: list[dict[str, str]]) -> tuple[dict, int, int]:
    """Returns (parsed_json, input_tokens, output_tokens)."""
    from openai import OpenAI

    base_url = settings.openai_base_url or os.environ.get("OPENAI_BASE_URL") or None
    client = OpenAI(
        api_key=settings.openai_api_key or os.environ.get("OPENAI_API_KEY"),
        base_url=base_url,
        timeout=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
    )
    schema = load_schema()
    response = client.chat.completions.create(
        model=settings.llm_model,
        messages=messages,
        temperature=settings.llm_temperature,
        response_format={
            "type": "json_schema",
            "json_schema": {
                "name": "IncidentReport",
                "schema": schema,
                "strict": True,
            },
        },
    )
    raw = response.choices[0].message.content or "{}"
    parsed = json.loads(raw)
    usage = response.usage
    return parsed, getattr(usage, "prompt_tokens", 0), getattr(usage, "completion_tokens", 0)


# ---------- Entry point ----------


def generate(bundle: ContextBundle, messages: list[dict[str, str]], est_input_tokens: int) -> LLMResult:
    """Entry point — picks stub or real and returns a uniform LLMResult."""
    start = time.perf_counter()

    if _stub_mode():
        stub_mode_active.labels(component="llm").set(1)
        report = _build_stub_report(bundle)
        latency_ms = int((time.perf_counter() - start) * 1000)
        out_tokens = max(1, len(json.dumps(report)) // 4)
        llm_calls_total.labels(status="stub").inc()
        llm_input_tokens_total.inc(est_input_tokens)
        llm_output_tokens_total.inc(out_tokens)
        llm_latency_seconds.observe(time.perf_counter() - start)
        log.warning("llm.stub_used", model="stub", latency_ms=latency_ms)
        return LLMResult(
            report_dict=report,
            input_tokens=est_input_tokens,
            output_tokens=out_tokens,
            latency_ms=latency_ms,
            model="stub",
            used_stub=True,
        )

    stub_mode_active.labels(component="llm").set(0)
    try:
        parsed, in_tok, out_tok = _real_call(messages)
        latency_ms = int((time.perf_counter() - start) * 1000)
        llm_calls_total.labels(status="ok").inc()
        llm_input_tokens_total.inc(in_tok or est_input_tokens)
        llm_output_tokens_total.inc(out_tok)
        llm_latency_seconds.observe(time.perf_counter() - start)
        log.info(
            "llm.ok", model=settings.llm_model, in_tokens=in_tok, out_tokens=out_tok, latency_ms=latency_ms
        )
        return LLMResult(
            report_dict=parsed,
            input_tokens=in_tok or est_input_tokens,
            output_tokens=out_tok,
            latency_ms=latency_ms,
            model=settings.llm_model,
            used_stub=False,
        )
    except Exception as exc:  # noqa: BLE001 — graceful fallback by design
        latency_ms = int((time.perf_counter() - start) * 1000)
        llm_calls_total.labels(status="api_error").inc()
        llm_latency_seconds.observe(time.perf_counter() - start)
        log.error("llm.api_error", model=settings.llm_model, error=str(exc), latency_ms=latency_ms)
        return LLMResult(
            report_dict=_build_fallback_report(bundle, str(exc)[:200]),
            input_tokens=est_input_tokens,
            output_tokens=0,
            latency_ms=latency_ms,
            model=settings.llm_model,
            used_stub=False,
            error=str(exc)[:500],
        )
