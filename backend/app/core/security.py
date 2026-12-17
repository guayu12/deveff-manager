from __future__ import annotations

import hmac
from typing import Literal

from fastapi import Header, HTTPException, Request, status

from app.core.config import get_settings

ViewerRole = Literal["member", "manager"]


def get_viewer_role(
    x_deveff_role: str | None = Header(default=None, alias="X-DevEff-Role"),
    x_deveff_manager_token: str | None = Header(default=None, alias="X-DevEff-Manager-Token"),
) -> ViewerRole:
    """Resolve local viewer role (`member` vs `manager`) without trusting forged client headers.

    Security policy:
    1. If `DEVEFF_MANAGER_TOKEN` is configured, `manager` role requires a constant-time token match
       via `X-DevEff-Manager-Token`.
    2. Otherwise, server-side `DEVEFF_DEFAULT_ROLE` governs the role.
    3. Arbitrary client `X-DevEff-Role: manager` headers are ignored unless explicitly opted-in via
       `DEVEFF_TRUST_ROLE_HEADER=true` (local unit-test compatibility only).
    """
    settings = get_settings()
    configured_token = settings.deveff_manager_token.strip()
    if configured_token:
        if x_deveff_manager_token and hmac.compare_digest(
            x_deveff_manager_token.strip(), configured_token
        ):
            return "manager"
        return "member"

    if settings.deveff_default_role == "manager":
        return "manager"

    if (
        settings.deveff_trust_role_header
        and x_deveff_role
        and x_deveff_role.strip().lower() == "manager"
    ):
        return "manager"

    return "member"


def require_manager_role(
    x_deveff_role: str | None = Header(default=None, alias="X-DevEff-Role"),
    x_deveff_manager_token: str | None = Header(default=None, alias="X-DevEff-Manager-Token"),
) -> ViewerRole:
    role = get_viewer_role(
        x_deveff_role=x_deveff_role,
        x_deveff_manager_token=x_deveff_manager_token,
    )
    if role != "manager":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Manager role required: personal 4-dimension calibration profiles are strictly "
                "restricted to verified manager access (anti-gaming & privacy guardrail)."
            ),
        )
    return role


def verify_local_mutation_origin(request: Request) -> None:
    """Reject cross-origin browser CSRF mutations against 127.0.0.1 API endpoints."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    origin = request.headers.get("origin")
    if not origin:
        return
    allowed = {o.rstrip("/").lower() for o in get_settings().cors_origin_list}
    if origin.rstrip("/").lower() not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Origin '{origin}' is not allowed to mutate local DevEff data.",
        )
