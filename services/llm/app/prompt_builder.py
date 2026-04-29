"""Render the user prompt from a ContextBundle using Jinja2 templates.

The system prompt is shipped as a static file (one per `prompt_version`) and
the user prompt is rendered from `user_template_v<version>.md`. Filenames are
versioned so that an A/B prompt experiment can ship as a separate version
without rebuilding the image.
"""

from __future__ import annotations

import pathlib
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .schemas import ContextBundle
from .settings import settings


def _truncate_points(points: list[tuple[float, float]]) -> str:
    """Custom Jinja filter — show first/last/middle of a metric series compactly."""
    if not points:
        return "—"
    if len(points) <= 5:
        return ", ".join(f"{v:.3g}" for _, v in points)
    head = points[:2]
    tail = points[-2:]
    head_str = ", ".join(f"{v:.3g}" for _, v in head)
    tail_str = ", ".join(f"{v:.3g}" for _, v in tail)
    return f"{head_str}, … ({len(points) - 4} more) …, {tail_str}"


_env: Environment | None = None


def _get_env() -> Environment:
    global _env
    if _env is None:
        _env = Environment(
            loader=FileSystemLoader(settings.prompts_dir),
            autoescape=select_autoescape(disabled_extensions=("md", "txt")),
            trim_blocks=True,
            lstrip_blocks=True,
            keep_trailing_newline=False,
        )
        _env.filters["truncate_points"] = _truncate_points
    return _env


def load_system_prompt() -> str:
    path = pathlib.Path(settings.prompts_dir) / f"system_{settings.prompt_version}.md"
    return path.read_text(encoding="utf-8")


def render_user_prompt(bundle: ContextBundle) -> str:
    template_name = f"user_template_{settings.prompt_version}.md"
    template = _get_env().get_template(template_name)
    return template.render(
        incident=bundle.incident,
        logs=bundle.logs,
        metrics=bundle.metrics,
        rag_chunks=bundle.rag_chunks,
        meta=bundle.collection_meta,
    )


def estimate_tokens(text: str) -> int:
    """Char/4 heuristic — good enough for accounting; real tokens come from API."""
    return max(1, len(text) // 4)


def build_messages(bundle: ContextBundle) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """Returns (messages, meta) where messages is the OpenAI chat-completion shape."""
    system = load_system_prompt()
    user = render_user_prompt(bundle)
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    meta = {
        "prompt_version": settings.prompt_version,
        "system_chars": len(system),
        "user_chars": len(user),
        "estimated_input_tokens": estimate_tokens(system) + estimate_tokens(user),
    }
    return messages, meta
