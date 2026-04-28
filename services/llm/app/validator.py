"""JSON Schema + business-rule validation for LLM-produced reports."""
from __future__ import annotations

import json
import pathlib
from functools import lru_cache

from jsonschema import Draft202012Validator

from .settings import settings


@lru_cache(maxsize=1)
def load_schema() -> dict:
    path = pathlib.Path(settings.prompts_dir) / "response_schema_v1.json"
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def get_validator() -> Draft202012Validator:
    return Draft202012Validator(load_schema())


def validate(report_dict: dict) -> list[str]:
    """Returns a list of human-readable error strings. Empty list = valid."""
    errors: list[str] = []
    for err in get_validator().iter_errors(report_dict):
        path = ".".join(str(p) for p in err.absolute_path) or "<root>"
        errors.append(f"{path}: {err.message}")

    # --- Business rules beyond JSON Schema ---
    hypotheses = report_dict.get("hypotheses") or []
    for i, h in enumerate(hypotheses):
        sources = h.get("sources") or []
        if not sources:
            errors.append(f"hypotheses[{i}].sources: must contain at least one source")
        for j, s in enumerate(sources):
            if not s.get("ref", "").strip():
                errors.append(f"hypotheses[{i}].sources[{j}].ref: must be non-empty")

    # Confidence sanity: overall_confidence shouldn't exceed max hypothesis confidence by much.
    if hypotheses:
        max_h = max(float(h.get("confidence", 0)) for h in hypotheses)
        overall = float(report_dict.get("overall_confidence", 0))
        if overall - max_h > 0.4:
            errors.append(
                f"overall_confidence={overall:.2f} much higher than max hypothesis "
                f"confidence={max_h:.2f}",
            )

    return errors
