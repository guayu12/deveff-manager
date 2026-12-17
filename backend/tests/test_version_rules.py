from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.version_utils import classify_version_code
from app.models import Defect, Requirement, UserIdentity


@pytest.mark.parametrize(("code", "kind", "prefix"), [
    (" DEMO-SYS1.49.0 ", "monthly", "DEMO-SYS"),
    ("1.50.0", "monthly", None),
    ("OTHER-SYS1.12.0", "monthly", "OTHER-SYS"),
    ("OTHER-SYS -_2.13.0", "monthly", "OTHER-SYS"),
    ("DEMO-SYS1.48.2", "temp_emergency", "DEMO-SYS"),
    ("DEMO-SYS1.99.1", "temp_emergency", "DEMO-SYS"),
    ("DEMO-SYS1.99.0", "maintenance", "DEMO-SYS"),
    ("DEMO-SYS1.88.0", "closed_backlog", "DEMO-SYS"),
    ("1.88.0", "closed_backlog", None),
    ("1.99.0", "maintenance", None),
    ("V2.3", "other", None),
    ("2026Q4", "other", None),
    ("1.2.3.0", "other", None),
    ("2.49.0", "monthly", None),
    ("2.88.0", "closed_backlog", None),
    ("2.99.0", "maintenance", None),
    ("2.49.1", "temp_emergency", None),
    ("", "other", None),
    (None, "other", None),
])
def test_classify_version_code(code: str | None, kind: str, prefix: str | None) -> None:
    assert classify_version_code(code) == (kind, prefix)


def test_version_api_cap_workload_and_schedule(client: TestClient, db_session: Session) -> None:
    def create(code: str, **extra: str) -> dict:
        result = client.post("/api/v1/versions", json={"code": code, "name": code, **extra})
        assert result.status_code == 201, result.text
        return result.json()

    monthly = create("DEMO-SYS1.49.0")
    create("1.50.0")
    create("OTHER-SYS1.12.0")
    emergency = create("DEMO-SYS1.48.2")
    maintenance = create("DEMO-SYS1.99.0")
    backlog = create("DEMO-SYS1.88.0", status="frozen")
    other = create("X5.5.0", version_kind="other")
    assert other["version_kind"] == "other" and other["product_prefix"] == "X"
    assert client.post("/api/v1/versions", json={
        "code": "bad", "name": "invalid", "version_kind": "invalid",
    }).status_code == 422

    dev = UserIdentity(employee_id="DEV-T6", name="本地开发人", shenbing_account="task6")
    db_session.add(dev)
    db_session.flush()
    now = datetime(2026, 12, 17, 4, tzinfo=UTC)
    made = []
    for version in (monthly, emergency, maintenance, backlog):
        req = Requirement(
            title=version["code"], external_id=f"#{version['id']}", current_stage="development",
            stage_entered_at=now, version_id=version["id"], owner_id=dev.id,
            planned_start_date=date(2026, 12, 15), planned_test_date=date(2026, 12, 18),
            planned_release_date=date(2026, 12, 21),
        )
        db_session.add(req)
        made.append(req)
    db_session.flush()
    for rank in range(4):
        db_session.add(Defect(
            requirement_id=made[-1].id, version_id=backlog["id"],
            title=f"搁置缺陷 {rank}", stage_found="uat", severity="P1", status="open",
        ))
    db_session.commit()

    summary = client.get("/api/v1/workbench/summary").json()
    assert summary["parallel_version_count"] == 7
    assert summary["active_unreleased_monthly_versions"] == summary["monthly_versions_count"] == 3
    assert not summary["max_parallel_versions_exceeded"]
    assert not summary["parallel_version_limit_exceeded"]
    for kind in ("temp_emergency", "maintenance", "closed_backlog"):
        assert summary[f"{kind}_versions_count"] == 1
    backlog_card = next(row for row in summary["unreleased_versions"] if row["id"] == backlog["id"])
    assert backlog_card["p0_p1_open_defects"] == 4
    assert not backlog_card["defect_alert"] and not backlog_card["defect_redline_triggered"]
    assert backlog_card["defect_redline_reason"] is None
    assert backlog_card["stalled_count"] == summary["overall_open_p0_p1_defects"] == 0

    workload = client.get("/api/v1/workbench/workload").json()["developers"]
    card = next(row for row in workload if row["developer"]["id"] == dev.id)
    assert card["active_wip_count"] == card["spanning_unreleased_versions"] == 3
    live_codes = {monthly["code"], emergency["code"], maintenance["code"]}
    assert set(card["spanning_version_codes"]) == live_codes
    assert {row["version_code"] for row in card["active_requirements"]} == live_codes
    schedule = client.get("/api/v1/workbench/schedule?start_date=2026-12-14").json()
    assert {bar["version_code"] for row in schedule["rows"] for bar in row["bars"]} == live_codes
    assert backlog["code"] not in {v["code"] for v in schedule["versions"]}
    listed = client.get("/api/v1/requirements", params={"q": backlog["code"]}).json()
    assert any(row["id"] == made[-1].id for row in listed)

    fourth = create("DEMO-SYS1.51.0")
    summary = client.get("/api/v1/workbench/summary").json()
    assert summary["active_unreleased_monthly_versions"] == 4
    assert summary["max_parallel_versions_exceeded"] and summary["parallel_version_limit_exceeded"]
    db_session.add(Requirement(
        title="历史完成需求", external_id="#901", current_stage="prd_release",
        version_id=fourth["id"], stage_entered_at=now,
    ))
    db_session.commit()
    complete_card = next(row for row in client.get("/api/v1/workbench/summary").json()[
        "unreleased_versions"
    ] if row["id"] == fourth["id"])
    assert complete_card["total_requirements"] == 1 and complete_card["in_flight_requirements"] == 0
    endpoint = f"/api/v1/versions/{fourth['id']}"
    assert client.patch(
        endpoint, json={"status": "released"}, headers={"Origin": "https://invalid.example"},
    ).status_code == 403
    assert client.patch(endpoint, json={
        "status": "released", "expected_updated_at": fourth["updated_at"],
    }).status_code == 200
    assert client.patch(endpoint, json={
        "status": "active", "expected_updated_at": fourth["updated_at"],
    }).status_code == 409
    summary = client.get("/api/v1/workbench/summary").json()
    assert summary["active_unreleased_monthly_versions"] == 3
    assert summary["monthly_versions_count"] == 4
    assert not summary["max_parallel_versions_exceeded"]


@pytest.mark.parametrize("closed_support_status", ["resolved", "completed"])
def test_backlog_risk_and_open_children_follow_requirement_version(
    client: TestClient, db_session: Session, closed_support_status: str,
) -> None:
    from datetime import timedelta

    from app.ai.report_service import build_report_context
    from app.models import UatSupportItem

    def version(code: str) -> int:
        return client.post("/api/v1/versions", json={"code": code, "name": code}).json()["id"]

    now = datetime.now(UTC)
    monthly, backlog = version("2.49.0"), version("2.88.0")
    req = Requirement(
        external_id="#900", title="合成待搁置", current_stage="development", version_id=monthly,
        stage_entered_at=now - timedelta(days=30),
    )
    db_session.add(req)
    db_session.flush()
    defects = [
        Defect(requirement_id=req.id, version_id=monthly, stage_found="uat", severity="P1",
               title=status, status=status) for status in ("open", "closed")
    ]
    supports = [
        UatSupportItem(requirement_id=req.id, version_id=monthly, category="env_setup",
                       title=status, status=status, estimated_hours=9)
        for status in ("open", closed_support_status)
    ]
    defects[1].resolved_at = supports[1].resolved_at = now
    db_session.add_all([*defects, *supports])
    db_session.commit()
    endpoint = f"/api/v1/requirements/{req.id}"

    assert client.get(endpoint).json()["is_stalled"] is True
    assert client.patch(endpoint, json={"version_id": backlog}).status_code == 200
    db_session.expire_all()
    assert [defect.version_id for defect in defects] == [backlog, monthly]
    assert [support.version_id for support in supports] == [backlog, monthly]
    assert client.get(endpoint).json()["is_stalled"] is False
    assert client.get("/api/v1/workbench/summary").json()["overall_open_uat_support"] == 0
    supports_url = "/api/v1/uat-support"
    assert client.get(supports_url).json()["open_count"] == 0
    assert client.get(supports_url, params={"version_id": backlog}).json()["open_count"] == 1
    report = build_report_context(
        db_session, report_type="daily", period_start=now.date(), period_end=now.date(),
    )
    assert report["period_snapshot"]["defects_open_p0_p1"] == 0
    assert report["period_snapshot"]["stalled_requirements"] == []
    assert report["uat_support_summary"]["open_count"] == 0
    historical = build_report_context(
        db_session, report_type="daily", period_start=now.date(), period_end=now.date(),
        version_id=monthly,
    )
    assert historical["period_delta"]["defects_resolved"] == 1
    assert historical["uat_support_summary"]["resolved_in_period"] == 1
    assert historical["uat_support_summary"]["resolved_hours_in_period"] == 9
    parked = build_report_context(
        db_session, report_type="daily", period_start=now.date(), period_end=now.date(),
        version_id=backlog,
    )
    assert parked["period_snapshot"]["defects_open_p0_p1"] == 0
    assert parked["uat_support_summary"]["open_count"] == 0
    closed_support = client.get(supports_url, params={"version_id": monthly, "status": "resolved"})
    assert closed_support.json()["resolved_count"] == 1
    assert closed_support.json()["items"][0]["id"] == supports[1].id
    assert client.patch(endpoint, json={
        "version_id": monthly, "migrate_open_children": False,
    }).status_code == 200
    db_session.expire_all()
    assert defects[0].version_id == supports[0].version_id == backlog
