from __future__ import annotations

from typing import cast

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_manager_write_db
from app.core.time_utils import utcnow
from app.models import Deployment, Version
from app.schemas.insights import DeploymentCreate, DeploymentEnvironment, DeploymentResponse

router = APIRouter(prefix="/deployments", tags=["deployments"])


def _to_response(deployment: Deployment, version_code: str) -> DeploymentResponse:
    return DeploymentResponse(
        id=deployment.id,
        version_id=deployment.version_id,
        version_code=version_code,
        environment=cast(DeploymentEnvironment, deployment.environment),
        is_unplanned_rework=deployment.is_unplanned_rework,
        deployed_at=deployment.deployed_at,
        note=deployment.note,
    )


@router.get("", response_model=list[DeploymentResponse])
def list_deployments(
    version_id: int | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[DeploymentResponse]:
    stmt = (
        select(Deployment, Version.code)
        .join(Version, Version.id == Deployment.version_id)
        .order_by(Deployment.deployed_at.desc(), Deployment.id.desc())
        .limit(limit)
    )
    if version_id is not None:
        stmt = stmt.where(Deployment.version_id == version_id)
    return [_to_response(d, code) for d, code in db.execute(stmt)]


@router.post("", response_model=DeploymentResponse, status_code=201)
def create_deployment(
    payload: DeploymentCreate, db: Session = Depends(get_manager_write_db)
) -> DeploymentResponse:
    version = db.get(Version, payload.version_id)
    if version is None:
        raise HTTPException(404, "版本不存在。")
    now = utcnow()
    deployed_at = payload.deployed_at or now
    if deployed_at > now:
        raise HTTPException(422, "部署时间不能晚于当前时间。")
    deployment = Deployment(
        version_id=version.id,
        environment=payload.environment,
        is_unplanned_rework=payload.is_unplanned_rework,
        deployed_at=deployed_at,
        note=(payload.note or "").strip() or None,
    )
    db.add(deployment)
    db.commit()
    return _to_response(deployment, version.code)


@router.delete("/{deployment_id}", status_code=204)
def delete_deployment(deployment_id: int, db: Session = Depends(get_manager_write_db)) -> Response:
    deployment = db.get(Deployment, deployment_id)
    if deployment is None:
        raise HTTPException(404, "部署记录不存在。")
    db.delete(deployment)
    db.commit()
    return Response(status_code=204)
