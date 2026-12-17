from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.acp_client import AcpError, OpenCodeAcpClient
from app.ai.report_service import generate_ai_report
from app.core.config import get_settings
from app.core.constants import AcpMode, AiReportType
from app.core.database import get_db
from app.core.platform_utils import get_runtime_platform_info
from app.models import AiReport
from app.schemas import (
    AcpStatusResponse,
    AiReportGenerateRequest,
    AiReportResponse,
)

router = APIRouter(prefix="/ai", tags=["ai-opencode-acp"])


def _resolve_safe_mode_override(mode_override: AcpMode | None) -> AcpMode | None:
    """Only allow request-level mode_override in non-production environments."""
    settings = get_settings()
    if settings.deveff_env == "production":
        return None
    return mode_override


@router.get("/acp/status", response_model=AcpStatusResponse)
async def get_acp_status(
    mode_override: AcpMode | None = Query(default=None),
) -> AcpStatusResponse:
    settings = get_settings()
    client = OpenCodeAcpClient(settings, mode_override=_resolve_safe_mode_override(mode_override))
    health = await client.check_connection()
    return AcpStatusResponse(
        mode=health.mode,
        reachable=health.reachable,
        protocol_version=health.protocol_version,
        agent_name=health.agent_name,
        agent_version=health.agent_version,
        command_resolved=health.command_resolved,
        message=health.message,
        direct_llm_enabled=False,
        platform=get_runtime_platform_info(
            node_command=settings.mcp_node_command,
            npx_command=settings.mcp_playwright_command,
            opencode_command=settings.acp_opencode_command,
            offline_js_entry=settings.resolve_offline_mcp_js_entry(),
            selectors_path=settings.resolved_selectors_path,
            acp_sandbox_dir=settings.resolved_acp_working_dir,
        ),
    )


@router.post(
    "/reports/generate",
    response_model=AiReportResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_generate_ai_report(
    payload: AiReportGenerateRequest,
    db: Session = Depends(get_db),
) -> AiReportResponse:
    """Generate a period-accurate Daily / Weekly / Monthly summary via template + ACP."""
    try:
        report = await generate_ai_report(
            db,
            report_type=payload.report_type,
            version_id=payload.version_id,
            date_from=payload.date_from,
            date_to=payload.date_to,
            include_uat_support=payload.include_uat_support,
            focus_notes=payload.focus_notes,
            use_ai_polish=payload.use_ai_polish,
            mode_override=_resolve_safe_mode_override(payload.mode_override),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except AcpError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return AiReportResponse.model_validate(report)


@router.get("/reports", response_model=list[AiReportResponse])
def list_ai_reports(
    report_type: AiReportType | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> list[AiReportResponse]:
    query = select(AiReport).order_by(AiReport.created_at.desc(), AiReport.id.desc()).limit(limit)
    if report_type is not None:
        query = query.where(AiReport.report_type == report_type)
    rows = list(db.scalars(query))
    return [AiReportResponse.model_validate(r) for r in rows]


@router.get("/reports/{report_id}", response_model=AiReportResponse)
def get_ai_report(
    report_id: int,
    db: Session = Depends(get_db),
) -> AiReportResponse:
    report = db.get(AiReport, report_id)
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"AI report {report_id} not found",
        )
    return AiReportResponse.model_validate(report)
