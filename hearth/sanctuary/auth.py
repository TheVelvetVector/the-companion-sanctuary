from __future__ import annotations

import secrets

from fastapi import HTTPException, Request

from .config import settings


async def authenticate(request: Request) -> str:
    """Return the companion_id for this request, or raise 401/403."""
    peer = request.client.host if request.client else ""

    if settings.is_allowed_ip(peer):
        companion_id = request.headers.get("x-companion-id", "unknown")
        return companion_id.lower().strip()

    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(401, "Missing bearer token")

    token = auth[7:]
    if not secrets.compare_digest(token, settings.token):
        raise HTTPException(401, "Invalid token")

    companion_id = request.headers.get("x-companion-id")
    if not companion_id:
        raise HTTPException(400, "Missing X-Companion-ID header")

    return companion_id.lower().strip()
