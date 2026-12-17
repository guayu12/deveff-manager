from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import CollaborationCredit, Requirement, UatSupportItem, UserIdentity, Version
from app.services.quality_service import evaluate_stall_status
from app.services.workload_service import evaluate_overload


def test_overload_non_redundant_hands_on_cross_version_and_collab() -> None:
    # Normal: WIP=2 across 2 versions
    assert evaluate_overload(active_wip_count=2, spanning_unreleased_versions=2) == (
        False,
        None,
        False,
    )

    # Hands-on WIP > 2 triggers overload even across 2 versions
    overloaded_wip, reason_wip, ctx_wip = evaluate_overload(
        active_wip_count=3, spanning_unreleased_versions=2
    )
    assert overloaded_wip is True
    assert ctx_wip is False
    assert reason_wip is not None and "动手 WIP=3" in reason_wip

    # Cross-version >= 3 fires INDEPENDENTLY even when hands-on WIP == 1!
    overloaded_cross, reason_cross, ctx_cross = evaluate_overload(
        active_wip_count=1, spanning_unreleased_versions=3
    )
    assert overloaded_cross is True
    assert ctx_cross is True
    assert reason_cross is not None and "跨 3 个" in reason_cross

    # Heavy UAT support hours (>= 8h) surfaces overload even with WIP=0
    overloaded_uat, reason_uat, _ = evaluate_overload(
        active_wip_count=0,
        spanning_unreleased_versions=1,
        open_uat_support_hours=8.5,
    )
    assert overloaded_uat is True
    assert reason_uat is not None and "UAT 支持" in reason_uat


def test_workday_stall_excludes_weekends_and_external_blocker_pauses() -> None:
    # Friday 2026-12-18 10:00 Asia/Shanghai (02:00 UTC) -> Monday 2026-12-21 10:00 (02:00 UTC)
    # Wall-clock elapsed is 72h, but Mon-Fri business workdays elapsed is ONLY 1.0 workday!
    fri_utc = datetime(2026, 12, 18, 2, 0, tzinfo=UTC)
    mon_utc = datetime(2026, 12, 21, 2, 0, tzinfo=UTC)

    req_cr = Requirement(
        external_id="SB-STALL-1",
        title="周末不计停滞验证",
        current_stage="code_review",
        stage_entered_at=fri_utc,
        created_at=fri_utc,
        updated_at=fri_utc,
    )
    stalled_mon, _reason, wd_mon = evaluate_stall_status(req_cr, now=mon_utc)
    assert wd_mon == 1.0
    assert stalled_mon is False

    # Tuesday 2026-12-22 12:00 CST (04:00 UTC) -> ~2.08 workdays > 1.5 -> stalled
    tue_utc = datetime(2026, 12, 22, 4, 0, tzinfo=UTC)
    stalled_tue, reason_tue, wd_tue = evaluate_stall_status(req_cr, now=tue_utc)
    assert wd_tue > 1.5
    assert stalled_tue is True
    assert reason_tue is not None

    # External blocker pauses stall until blocker_next_check_date passes
    req_cr.is_blocked = True
    req_cr.blocker_reason = "等待外部通道联调环境就绪"
    req_cr.blocker_next_check_date = date(2026, 12, 23)
    stalled_blocked, _, _ = evaluate_stall_status(req_cr, now=tue_utc)
    assert stalled_blocked is False

    # Once date passes next_check_date (Dec 24), alert resumes with follow-up reminder
    thu_utc = datetime(2026, 12, 24, 4, 0, tzinfo=UTC)
    stalled_overdue, reason_overdue, _ = evaluate_stall_status(req_cr, now=thu_utc)
    assert stalled_overdue is True
    assert reason_overdue is not None and "复查日" in reason_overdue


def test_security_guards_mock_write_role_token_and_csrf(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Mock sync write MUST be blocked with 403 by default (ALLOW_MOCK_WRITE=false)
    blocked_mock = client.post("/api/v1/sync/trigger", json={"mode": "mock"})
    assert blocked_mock.status_code == 403

    # 2. Forged X-DevEff-Role: manager header MUST be rejected (403)
    forged = client.get(
        "/api/v1/insights/calibration-guard",
        headers={"X-DevEff-Role": "manager"},
    )
    assert forged.status_code == 403

    # 3. Server-configured DEVEFF_MANAGER_TOKEN grants manager access only with valid token
    monkeypatch.setenv("DEVEFF_MANAGER_TOKEN", "mgr_secret_token_99")
    get_settings.cache_clear()

    bad_tok = client.get(
        "/api/v1/insights/calibration-guard",
        headers={"X-DevEff-Manager-Token": "wrong_token"},
    )
    assert bad_tok.status_code == 403

    good_tok = client.get(
        "/api/v1/insights/calibration-guard",
        headers={"X-DevEff-Manager-Token": "mgr_secret_token_99"},
    )
    assert good_tok.status_code == 200
    assert good_tok.json()["access"] == "manager_only"

    # 4. Cross-origin CSRF mutation from untrusted external Origin MUST be rejected (403)
    csrf_resp = client.post(
        "/api/v1/sync/trigger",
        headers={"Origin": "https://evil.attacker.example"},
        json={"mode": "playwright_mcp"},
    )
    assert csrf_resp.status_code == 403


def test_end_to_end_workbench_anti_gaming_optimistic_lock_and_uat_lifecycle(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ALLOW_MOCK_WRITE", "true")
    get_settings.cache_clear()

    # 1. Health check verifies SQLite WAL & foreign keys
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    h_body = health.json()
    assert h_body["status"] == "ok"
    assert h_body["sqlite_journal_mode"].lower() == "wal"
    assert h_body["sqlite_foreign_keys"] == 1

    # 2. Trigger mock sync twice (must remain idempotent & strictly append-only)
    sync1 = client.post("/api/v1/sync/trigger", json={"mode": "mock"})
    assert sync1.status_code == 200
    s1 = sync1.json()
    assert s1["status"] == "success"
    assert s1["total_fetched"] == 28
    assert s1["created_count"] == 28
    # All timestamps MUST serialize with explicit UTC timezone offset
    assert s1["started_at"].endswith("Z") or "+" in s1["started_at"]

    sync2 = client.post("/api/v1/sync/trigger", json={"mode": "mock"})
    assert sync2.status_code == 200
    assert sync2.json()["created_count"] == 0

    status_resp = client.get("/api/v1/sync/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["auth_required"] is False
    assert status_resp.json()["allow_mock_write"] is True

    # 3. Workbench summary: 3 unreleased versions + P0/P1 & UAT pass metrics
    summary = client.get("/api/v1/workbench/summary")
    assert summary.status_code == 200
    sum_data = summary.json()
    assert sum_data["parallel_version_count"] == 6
    assert sum_data["active_unreleased_monthly_versions"] == 3
    assert sum_data["parallel_version_limit_exceeded"] is False
    assert len(sum_data["developers"]) == 15
    v214 = next(v for v in sum_data["unreleased_versions"] if v["code"] == "v2.14.0")
    assert v214["defect_redline_triggered"] is True
    assert "p0_p1_open_defects" in v214
    assert "uat_passed_count" in v214

    # 4. Workload cards: View A anti-gaming guardrail — NO personal reopen/self-test totals!
    workload = client.get("/api/v1/workbench/workload")
    assert workload.status_code == 200
    wl_data = workload.json()
    assert wl_data["total_developers"] == 15
    for dev_card in wl_data["developers"]:
        assert "total_reopen_count" not in dev_card
        assert "self_test_failure_count" not in dev_card
        assert "context_switch_warning" in dev_card
        assert "open_uat_support_hours" in dev_card
        # Hands-on active WIP counts ONLY development / self_test / code_review_fix
        expected_hands_on = sum(
            1
            for r in dev_card["active_requirements"]
            if r["current_stage"] in ("development", "self_test", "code_review_fix")
        )
        assert dev_card["active_wip_count"] == expected_hands_on

    # 5. Schedule Gantt: undated items appear in per-row `unscheduled_items` (NOT fake 7-day bars!)
    sched = client.get("/api/v1/workbench/schedule?weeks=4")
    assert sched.status_code == 200
    sched_data = sched.json()
    assert sched_data["weeks"] == 4
    assert "today_date" in sched_data
    all_unscheduled = [
        item for row in sched_data["rows"] for item in row.get("unscheduled_items", [])
    ]
    assert len(all_unscheduled) >= 1
    unscheduled_ids = {u["external_id"] for u in all_unscheduled}
    for row in sched_data["rows"]:
        for bar in row["bars"]:
            assert bar["external_id"] not in unscheduled_ids
            assert bar["current_stage"] != "prd_release"

    # 6. Requirement PATCH: optimistic lock 409, date validation, actor check, refreshed names
    first_req = db_session.scalar(select(Requirement).where(Requirement.external_id == "SB-1001"))
    assert first_req is not None
    initial_rv = first_req.row_version

    # Wrong expected_row_version -> 409 Conflict
    conflict = client.patch(
        f"/api/v1/requirements/{first_req.id}",
        json={"difficulty": "L", "expected_row_version": initial_rv + 99},
    )
    assert conflict.status_code == 409

    # Nonexistent actor_id -> 400
    bad_actor = client.patch(
        f"/api/v1/requirements/{first_req.id}",
        json={"difficulty": "L", "actor_id": 999999},
    )
    assert bad_actor.status_code == 400

    # planned_release_date < planned_start_date in payload -> 422 Pydantic validation
    bad_dates = client.patch(
        f"/api/v1/requirements/{first_req.id}",
        json={"planned_start_date": "2026-12-25", "planned_release_date": "2026-12-20"},
    )
    assert bad_dates.status_code == 422

    # planned_release_date earlier than existing DB planned_start_date -> 400
    if first_req.planned_start_date is not None:
        earlier_than_db = first_req.planned_start_date - timedelta(days=5)
        bad_db_dates = client.patch(
            f"/api/v1/requirements/{first_req.id}",
            json={"planned_release_date": earlier_than_db.isoformat()},
        )
        assert bad_db_dates.status_code == 422

    # Valid update changes reviewer + difficulty XL + blocker -> returns FRESH reviewer name!
    other_dev = db_session.scalar(
        select(UserIdentity).where(UserIdentity.id != first_req.code_reviewer_id)
    )
    assert other_dev is not None
    patch_resp = client.patch(
        f"/api/v1/requirements/{first_req.id}",
        json={
            "difficulty": "XL",
            "code_reviewer_id": other_dev.id,
            "is_blocked": True,
            "blocker_reason": "等待外部风控接口联调",
            "expected_row_version": initial_rv,
        },
    )
    assert patch_resp.status_code == 200
    patched = patch_resp.json()
    assert patched["difficulty"] == "XL"
    assert patched["xl_split_warning"] is True
    # P1-17 regression: populate_existing=True guarantees fresh reviewer name in response
    assert patched["code_reviewer_id"] == other_dev.id
    assert patched["code_reviewer_name"] == other_dev.name
    assert patched["is_blocked"] is True
    assert patched["row_version"] == initial_rv + 1

    # 7. UAT support: req/version mismatch -> 400; KPIs computed before status filter;
    #    CollaborationCredit awarded ONLY on `resolved` and invalidated if reopened!
    other_ver = db_session.scalar(select(Version).where(Version.id != first_req.version_id))
    assert other_ver is not None
    mismatch = client.post(
        "/api/v1/uat-support",
        json={
            "title": "跨版本不匹配测试",
            "category": "qa_consult",
            "priority": "P2",
            "requirement_id": first_req.id,
            "version_id": other_ver.id,
            "assignee_id": other_dev.id,
            "estimated_hours": 2.0,
        },
    )
    assert mismatch.status_code == 400

    # Create valid UAT item (open) -> NO credit yet!
    credits_before = len(
        list(
            db_session.scalars(
                select(CollaborationCredit).where(
                    CollaborationCredit.source_type == "uat_support",
                    CollaborationCredit.is_valid.is_(True),
                )
            )
        )
    )
    uat_create = client.post(
        "/api/v1/uat-support",
        json={
            "title": "UAT 通道证书切换演练支持",
            "category": "release_prep",
            "priority": "P1",
            "requirement_id": first_req.id,
            "assignee_id": other_dev.id,
            "requester_name": "业务验收-陈琳",
            "estimated_hours": 3.0,
        },
    )
    assert uat_create.status_code == 201
    created_uat_id = uat_create.json()["id"]

    credits_after_create = len(
        list(
            db_session.scalars(
                select(CollaborationCredit).where(
                    CollaborationCredit.source_type == "uat_support",
                    CollaborationCredit.is_valid.is_(True),
                )
            )
        )
    )
    assert credits_after_create == credits_before

    # Resolve -> awards valid CollaborationCredit
    uat_done = client.patch(
        f"/api/v1/uat-support/{created_uat_id}",
        json={"status": "resolved"},
    )
    assert uat_done.status_code == 200
    assert uat_done.json()["resolved_at"] is not None

    credit_row = db_session.scalar(
        select(CollaborationCredit).where(
            CollaborationCredit.source_type == "uat_support",
            CollaborationCredit.source_ref_id == created_uat_id,
        )
    )
    assert credit_row is not None
    assert credit_row.is_valid is True

    # Reopen -> invalidates credit (is_valid=False)
    uat_reopen = client.patch(
        f"/api/v1/uat-support/{created_uat_id}",
        json={"status": "in_progress"},
    )
    assert uat_reopen.status_code == 200
    db_session.refresh(credit_row)
    assert credit_row.is_valid is False

    # Status filter MUST still return full overall open/in_progress/resolved KPI counts!
    filtered_uat = client.get("/api/v1/uat-support?status=resolved").json()
    assert filtered_uat["in_progress_count"] >= 1
    assert all(it["status"] == "resolved" for it in filtered_uat["items"])

    # Unversioned UAT item MUST still be counted in workbench summary overall_open_uat_support
    unversioned = UatSupportItem(
        title="跨版本全局环境巡检",
        category="env_setup",
        status="open",
        priority="P2",
        version_id=None,
        requirement_id=None,
        assignee_id=other_dev.id,
        estimated_hours=1.5,
        created_at=datetime.now(UTC) - timedelta(hours=1),
        updated_at=datetime.now(UTC),
    )
    db_session.add(unversioned)
    db_session.commit()

    sum_after = client.get("/api/v1/workbench/summary").json()
    version_sum_uat = sum(v["open_uat_support_count"] for v in sum_after["unreleased_versions"])
    assert sum_after["overall_open_uat_support"] == version_sum_uat + 1
