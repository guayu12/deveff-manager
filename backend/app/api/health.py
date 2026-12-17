from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.constants import OPEN_UAT_SUPPORT_STATUSES, UNRELEASED_VERSION_STATUSES
from app.core.database import get_db
from app.core.platform_utils import get_runtime_platform_info
from app.core.security import ViewerRole, get_viewer_role
from app.models import Requirement, UatSupportItem, Version
from app.schemas import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def get_health(
    db: Session = Depends(get_db),
    viewer_role: ViewerRole = Depends(get_viewer_role),
) -> HealthResponse:
    settings = get_settings()
    bind = db.get_bind()
    dialect = bind.dialect.name
    journal_mode: str | None = None
    foreign_keys: int | None = None

    if dialect == "sqlite":
        journal_mode = db.execute(text("PRAGMA journal_mode;")).scalar()
        fk_val = db.execute(text("PRAGMA foreign_keys;")).scalar()
        foreign_keys = int(fk_val) if fk_val is not None else None

    unreleased_count = (
        db.scalar(
            select(func.count(Version.id)).where(Version.status.in_(UNRELEASED_VERSION_STATUSES))
        )
        or 0
    )
    req_count = (
        db.scalar(select(func.count(Requirement.id)).where(Requirement.is_archived.is_(False)))
        or 0
    )
    open_uat_count = (
        db.scalar(
            select(func.count(UatSupportItem.id)).where(
                UatSupportItem.status.in_(OPEN_UAT_SUPPORT_STATUSES)
            )
        )
        or 0
    )

    return HealthResponse(
        status="ok",
        database_dialect=dialect,
        sqlite_journal_mode=journal_mode,
        sqlite_foreign_keys=foreign_keys,
        viewer_role=viewer_role,
        unreleased_version_count=int(unreleased_count),
        requirement_count=int(req_count),
        open_uat_support_count=int(open_uat_count),
        acp_mode=settings.acp_mode,
        allow_mock_write=settings.effective_allow_mock_write,
        platform=get_runtime_platform_info(
            node_command=settings.mcp_node_command,
            npx_command=settings.mcp_playwright_command,
            opencode_command=settings.acp_opencode_command,
            offline_js_entry=settings.resolve_offline_mcp_js_entry(),
            selectors_path=settings.resolved_selectors_path,
            acp_sandbox_dir=settings.resolved_acp_working_dir,
        ),
    )
