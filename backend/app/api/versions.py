from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import begin_immediate_if_sqlite, get_db
from app.core.security import verify_local_mutation_origin
from app.core.time_utils import ensure_utc, utcnow
from app.core.version_utils import classify_version_code
from app.models import Version
from app.schemas import VersionBrief, VersionCreate, VersionPatch

router = APIRouter(prefix="/versions", tags=["versions"])


@router.get("", response_model=list[VersionBrief])
def list_versions(db: Session = Depends(get_db)) -> list[VersionBrief]:
    versions = list(
        db.scalars(
            select(Version).order_by(Version.planned_release_date.asc(), Version.code.asc())
        )
    )
    return [VersionBrief.model_validate(v) for v in versions]


def _validate_schedule(freeze: date | None, release: date | None) -> None:
    if freeze and release and freeze > release:
        raise HTTPException(422, f"计划封板 {freeze} 晚于 计划上线 {release}。")


@router.post("", status_code=201, dependencies=[Depends(verify_local_mutation_origin)])
def create_version(payload: VersionCreate, db: Session = Depends(get_db)) -> VersionBrief:
    _validate_schedule(payload.planned_freeze_date, payload.planned_release_date)
    kind, prefix = classify_version_code(payload.code)
    version = Version(
        **payload.model_dump(exclude={"version_kind"}),
        version_kind=payload.version_kind or kind,
        product_prefix=prefix,
    )
    db.add(version)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "该版本编号已存在。") from exc
    return VersionBrief.model_validate(version)


@router.patch("/{version_id}", dependencies=[Depends(verify_local_mutation_origin)])
def patch_version(
    version_id: int, payload: VersionPatch, db: Session = Depends(get_db),
) -> VersionBrief:
    with begin_immediate_if_sqlite(db):
        version = db.scalar(select(Version).where(Version.id == version_id).with_for_update())
        if version is None:
            raise HTTPException(404, "版本不存在。")
        if payload.expected_updated_at is not None and (
            ensure_utc(version.updated_at) != payload.expected_updated_at
        ):
            raise HTTPException(409, "版本已变化，请刷新后重新确认。")
        changes = payload.model_dump(exclude_unset=True, exclude={"expected_updated_at"})
        if {"planned_freeze_date", "planned_release_date"} & changes.keys():
            _validate_schedule(
                changes.get("planned_freeze_date", version.planned_freeze_date),
                changes.get("planned_release_date", version.planned_release_date),
            )
        for field, value in changes.items():
            setattr(version, field, value)
        if changes:
            version.updated_at = utcnow()
        db.commit()
    return VersionBrief.model_validate(version)
