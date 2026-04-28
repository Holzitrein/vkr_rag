from __future__ import annotations

from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import PlainTextResponse, Response

from .db import close_pool, get_pool
from .llm_client import generate
from .observability import (
    PrometheusMiddleware,
    configure_logging,
    llm_calls_total,
    log,
    stub_mode_active,
)
from .persistence import save_report
from .prompt_builder import build_messages
from .schemas import GenerateRequest, GenerateResponse, IncidentReport
from .settings import settings
from .validator import validate


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    log.info("llm.startup", model=settings.llm_model, prompt_version=settings.prompt_version)
    stub_mode_active.labels(component="llm").set(1 if settings.openai_stub_mode else 0)
    await get_pool()
    try:
        yield
    finally:
        await close_pool()
        log.info("llm.shutdown")


app = FastAPI(title="llm-service", lifespan=lifespan)
app.add_middleware(PrometheusMiddleware)


@app.get("/healthz", response_class=PlainTextResponse)
async def healthz() -> str:
    return "ok"


@app.get("/metrics")
async def metrics_endpoint() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


async def _hand_off_to_telegram(incident_id: int, report: dict) -> None:
    """Best-effort POST to telegram-bot. Failures are logged, not raised."""
    if not settings.telegram_send_enabled:
        return
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.post(
                settings.telegram_send_url,
                json={"incident_id": incident_id, "report": report},
            )
            r.raise_for_status()
        log.info("llm.telegram_dispatched", incident_id=incident_id)
    except Exception as exc:  # noqa: BLE001 — never block the response on Telegram
        log.warning("llm.telegram_dispatch_failed", incident_id=incident_id, error=str(exc))


@app.post("/generate", response_model=GenerateResponse)
async def generate_endpoint(req: GenerateRequest) -> GenerateResponse:
    bundle = req.context_bundle
    incident_id = req.incident_id

    messages, build_meta = build_messages(bundle)

    result = generate(bundle, messages, build_meta["estimated_input_tokens"])
    report_dict = result.report_dict

    # Validate; on validation failure, swap in fallback report and mark llm_failed.
    errors = validate(report_dict)
    if errors:
        llm_calls_total.labels(status="validation_failed").inc()
        log.warning(
            "llm.validation_failed",
            incident_id=incident_id,
            errors=errors[:5],
            used_stub=result.used_stub,
        )
        # Build a minimal valid fallback that keeps the original summary if it had one.
        report_dict = {
            "summary": (
                f"⚠ Сгенерированный отчёт не прошёл валидацию схемы "
                f"({len(errors)} ошиб.). Алерт: «{bundle.incident.summary}» "
                f"на {bundle.incident.service}."
            )[:990],
            "severity_assessment": "sev2",
            "hypotheses": [
                {
                    "title": "Невалидный ответ модели",
                    "explanation": (
                        "Модель вернула JSON, не удовлетворяющий схеме IncidentReport. "
                        f"Первые ошибки: {'; '.join(errors[:3])}."
                    ),
                    "confidence": 0.0,
                    "sources": [{"kind": "log", "ref": "llm.validation_failed"}],
                },
            ],
            "recommended_actions": [
                {
                    "title": "Проверить логи llm-сервиса",
                    "details": "docker compose logs --tail=50 llm — найти строку llm.validation_failed.",
                    "risk": "low",
                },
            ],
            "blast_radius": {
                "affected_services": [bundle.incident.service],
                "user_impact": "Пайплайн отчётов деградирован, ручной разбор инцидента.",
            },
            "overall_confidence": 0.0,
            "llm_failed": True,
        }

    # Round-trip through the Pydantic model for an extra layer of safety.
    report_obj = IncidentReport.model_validate(report_dict)
    final_dict = report_obj.model_dump(mode="json")

    try:
        report_id, created_at = await save_report(
            incident_id=incident_id,
            report=final_dict,
            llm_model=result.model,
            prompt_version=settings.prompt_version,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            latency_ms=result.latency_ms,
            llm_failed=bool(final_dict.get("llm_failed", False)),
        )
    except Exception as exc:
        log.error("llm.persist_failed", incident_id=incident_id, error=str(exc))
        raise HTTPException(status_code=500, detail=f"persistence failed: {exc}") from exc

    # Best-effort dispatch to Telegram.
    await _hand_off_to_telegram(incident_id, final_dict)

    return GenerateResponse(
        report_id=report_id,
        incident_id=incident_id,
        report=report_obj,
        meta={
            "model": result.model,
            "used_stub": result.used_stub,
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "latency_ms": result.latency_ms,
            "validation_errors": errors,
            "created_at": created_at,
        },
    )
