from __future__ import annotations

import hashlib
import hmac

from fastapi import HTTPException, Request, status

from .settings import settings


async def verify_hmac(request: Request, body: bytes) -> None:
    """Optional HMAC-SHA256 verification, enabled only if WEBHOOK_SECRET is set."""
    secret = settings.webhook_secret
    if not secret:
        return

    provided = (
        request.headers.get("X-Signature")
        or request.headers.get("X-Hub-Signature-256", "").removeprefix("sha256=")
    )
    if not provided:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing signature")

    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="bad signature")
