from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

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


@pytest.mark.parametrize("completed", [True, False, None])
def test_sync_status_reports_effective_selector_setting(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, completed: bool | None,
) -> None:
    selector = tmp_path / "example-selectors.yaml"
    setting = "" if completed is None else f"    include_completed: {str(completed).lower()}\n"
    selector.write_text(
        "extraction:\n  strategy_order: [api_fetch]\n  api_fetch:\n"
        "    endpoint: /api/demo/items\n    project_id: '9901'\n" + setting,
        encoding="utf-8",
    )
    monkeypatch.setenv("SHENBING_SELECTORS_FILE", str(selector))
    get_settings.cache_clear()
    result = client.get("/api/v1/sync/status")
    assert result.status_code == 200
    assert result.json()["selector"] == {
        "file": selector.name, "strategy": "api_fetch", "project_id": "9901",
        "include_completed": completed,
    }


@pytest.mark.parametrize(("strategy_order", "api_options"), [
    ("[api_fetch, xhr]", "    enabled: false\n    endpoint: /api/demo/items\n"),
    ("[api_fetch, xhr]", ""),
    ("[xhr, dom_evaluate]", "    endpoint: /api/demo/items\n"),
])
def test_sync_status_omits_completed_setting_for_inactive_api_fetch(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    strategy_order: str, api_options: str,
) -> None:
    selector = tmp_path / "selector.yaml"
    selector.write_text(
        f"extraction:\n  strategy_order: {strategy_order}\n  api_fetch:\n"
        + "    include_completed: true\n" + api_options, encoding="utf-8",
    )
    monkeypatch.setenv("SHENBING_SELECTORS_FILE", str(selector))
    get_settings.cache_clear()
    response = client.get("/api/v1/sync/status")
    assert response.status_code == 200
    assert response.json()["selector"] == {
        "file": selector.name, "strategy": "xhr", "project_id": None, "include_completed": None,
    }


def test_workload_filters_keep_collaboration_only_members_and_preserve_global_load(
    client: TestClient, db_session: Session,
) -> None:
    owner, reviewer, mixed, supporter = (
        UserIdentity(employee_id=f"WL-{role}", name=role, shenbing_account=f"wl-{role}")
        for role in ("owner", "reviewer", "mixed", "supporter")
    )
    versions = [Version(code=f"1.{minor}.0", name=f"版本 {minor}") for minor in (61, 62, 63)]
    db_session.add_all([owner, reviewer, mixed, supporter, *versions])
    db_session.flush()
    first, second, _ = versions
    for idx, version in enumerate(versions):
        db_session.add(Requirement(
            external_id=f"WL-MIX-{idx}", title="混合角色主责", current_stage="development",
            owner_id=mixed.id, version_id=version.id,
        ))
    for idx, version in enumerate((first, second)):
        db_session.add(Requirement(
            external_id=f"WL-DEV-{idx}", title="研发协同", current_stage="development",
            owner_id=owner.id, code_reviewer_id=reviewer.id, cross_tester_id=mixed.id,
            version_id=version.id,
        ))
    uat_req = Requirement(
        external_id="WL-UAT", title="验收联调", current_stage="uat_acceptance",
        owner_id=owner.id, version_id=second.id,
    )
    db_session.add(uat_req)
    db_session.flush()
    db_session.add_all([
        UatSupportItem(
            title="独立 UAT 支持", assignee_id=supporter.id, version_id=first.id, estimated_hours=3,
            category="env_setup",
        ),
        UatSupportItem(
            title="关联 UAT 支持", assignee_id=reviewer.id, version_id=second.id,
            requirement_id=uat_req.id, estimated_hours=8, category="qa_consult",
        ),
    ])
    db_session.commit()

    def cards(**filters: str | int) -> dict:
        response = client.get("/api/v1/workbench/workload", params=filters)
        assert response.status_code == 200
        return {card["developer"]["id"]: card for card in response.json()["developers"]}

    unfiltered = cards()
    assert unfiltered[reviewer.id]["collab_load_count"] == 3
    assert unfiltered[supporter.id]["open_uat_support_count"] == 1
    assert not unfiltered[reviewer.id]["active_requirements"]
    version_scope = cards(version_id=first.id)
    assert version_scope[reviewer.id]["code_reviewing_count"] == 1
    assert version_scope[reviewer.id]["open_uat_support_count"] == 0
    assert version_scope[reviewer.id]["collab_load_count"] == 1
    assert version_scope[reviewer.id]["is_overloaded"]
    assert version_scope[supporter.id]["open_uat_support_count"] == 1
    development = cards(stage="development")
    assert development[reviewer.id]["code_reviewing_count"] == 2
    assert development[reviewer.id]["open_uat_support_count"] == 0
    assert supporter.id not in development
    acceptance = cards(stage="uat_acceptance")
    assert acceptance[reviewer.id]["code_reviewing_count"] == 0
    assert acceptance[reviewer.id]["open_uat_support_count"] == 1
    assert acceptance[supporter.id]["open_uat_support_count"] == 1
    mixed_filtered = cards(version_id=first.id, stage="development")[mixed.id]
    assert mixed_filtered["cross_testing_count"] == mixed_filtered["collab_load_count"] == 1
    assert development[mixed.id]["cross_testing_count"] == 2
    assert len(mixed_filtered["active_requirements"]) == 1
    for key in ("active_wip_count", "spanning_unreleased_versions"):
        assert mixed_filtered[key] == unfiltered[mixed.id][key] == 3
    assert mixed_filtered["is_overloaded"]


def test_schedule_tracks_capacity_until_uat_and_ends_at_test_or_freeze(
    client: TestClient, db_session: Session,
) -> None:
    def day(day_number: int) -> date:
        return date(2026, 12, day_number)

    owner = UserIdentity(
        name="排期样本开发", employee_id="D-SCHEDULE", shenbing_account="plan-demo",
    )
    first = Version(code="1.52.0", name="甲", status="active",
                    planned_freeze_date=day(21), planned_release_date=day(29))
    second = Version(code="1.53.0", name="乙", status="active", planned_freeze_date=day(19))
    third = Version(code="1.54.0", name="丙", status="active", planned_release_date=day(30))
    db_session.add_all([owner, first, second, third])
    db_session.flush()

    def make(code: str, version: Version, stage: str, test_day: int | None) -> Requirement:
        return Requirement(
            external_id=code, title=code, owner_id=owner.id, version_id=version.id,
            current_stage=stage, planned_start_date=day(15),
            planned_test_date=day(test_day) if test_day is not None else None,
        )

    in_dev = make("DEMO-DEV", first, "development", 18)
    inherited = make("DEMO-FREEZE", second, "development", None)
    uat = make("DEMO-UAT", second, "uat_test", 18)
    biz = make("DEMO-BIZ", third, "uat_acceptance", 18)
    prod = make("DEMO-PRD", third, "completed", 18)
    missing = make("DEMO-MISSING", third, "development", None)
    reversed_date = make("DEMO-REVERSED", first, "development", 14)
    db_session.add_all([in_dev, inherited, uat, biz, prod, missing, reversed_date])
    db_session.commit()
    endpoint = "/api/v1/workbench/schedule"
    params = {"start_date": "2026-12-14"}
    row, = client.get(endpoint, params=params).json()["rows"]
    bars = {item["external_id"]: item for item in row["bars"]}
    assert set(bars) == {"DEMO-DEV", "DEMO-FREEZE"} and row["has_parallel_version_conflict"]
    assert bars["DEMO-DEV"]["end_date"] == "2026-12-18"
    assert bars["DEMO-DEV"]["release_date"] == "2026-12-29"
    assert bars["DEMO-FREEZE"]["end_date"] == "2026-12-19"
    assert bars["DEMO-FREEZE"]["is_date_inherited"]
    assert row["released_to_uat_count"] == 2
    assert {item["reason"] for item in row["unscheduled_items"]} == {
        "缺少计划提测日期", "排期异常（计划提测早于开始日期）",
    }
    inherited.current_stage = "uat_test"
    db_session.commit()
    changed, = client.get(endpoint, params=params).json()["rows"]
    assert [item["external_id"] for item in changed["bars"]] == ["DEMO-DEV"]
    assert not changed["has_parallel_version_conflict"]
    assert changed["released_to_uat_count"] == 3 and changed["spanning_version_count"] == 2
    released_only, = client.get(endpoint, params={**params, "version_id": second.id}).json()["rows"]
    assert released_only["released_to_uat_count"] == 2 and not released_only["bars"]
    workload, = client.get("/api/v1/workbench/workload").json()["developers"]
    assert workload["total_owned_count"] == 6
    assert workload["spanning_unreleased_versions"] == 2
    assert workload["stage_distribution"]["uat_acceptance"] == 1


def test_six_stage_transitions_and_defect_detection_credit(
    client: TestClient, db_session: Session,
) -> None:
    reporter = UserIdentity(name="评审开发", employee_id="D-REVIEW", shenbing_account="review-demo")
    db_session.add(reporter)
    db_session.commit()
    req = client.post("/api/v1/requirements", json={
        "title": "业务验收回归", "current_stage": "uat_test",
    }).json()
    endpoint = f"/api/v1/requirements/{req['id']}"
    acceptance = client.patch(endpoint, json={
        "current_stage": "uat_acceptance", "expected_row_version": req["row_version"],
    })
    assert acceptance.status_code == 200
    assert acceptance.json()["current_stage"] == "uat_acceptance"
    for stage in ("code_review", "uat_acceptance", "uat_test"):
        defect = client.post(f"{endpoint}/defects", json={
            "title": "流程发现的缺陷", "stage_found": stage, "severity": "P2",
            "reporter_id": reporter.id,
        })
        assert defect.status_code == 201
        assert defect.json()["stage_found"] == stage
    credit, = db_session.scalars(select(CollaborationCredit))
    assert credit.credit_type == "defect_detection" and "代码评审检出" in credit.description
    reopened = client.patch(endpoint, json={
        "current_stage": "development",
        "expected_row_version": client.get(endpoint).json()["row_version"],
    })
    assert reopened.status_code == 200 and reopened.json()["reopen_count"] == 1
    timeline = client.get(f"{endpoint}/timeline").json()
    assert any(e["from_stage"] == "uat_acceptance" and e["event_type"] == "reopen"
               for e in timeline["events"])
    assert len(timeline["stage_durations_hours"]) == 6


def test_rework_tags_lock_undo_and_requirement_only_counts(
    client: TestClient, db_session: Session,
) -> None:
    from app.ai.report_service import build_report_context
    from app.core.time_utils import business_today

    owner = UserIdentity(name="样本研发", employee_id="D-TAG", shenbing_account="tag-demo")
    db_session.add(owner)
    db_session.commit()
    req = client.post("/api/v1/requirements", json={
        "title": "返工记录样本", "owner_id": owner.id, "current_stage": "development",
    }).json()
    endpoint = f"/api/v1/requirements/{req['id']}/rework-tags"
    payload = {
        "tag": "cross_test", "expected_row_version": req["row_version"], "note": " 边界修正 ",
    }
    assert client.post(
        endpoint, json=payload, headers={"Origin": "https://untrusted.example.test"},
    ).status_code == 403
    first = client.post(endpoint, json=payload)
    assert first.status_code == 201
    assert first.json()["rework_tag_counts"] == {
        "cross_test": 1, "code_review": 0, "uat_test": 0, "uat_acceptance": 0,
    }
    first_record, = first.json()["rework_tag_records"]
    assert first_record["note"] == "边界修正" and first_record["recorded_at"].endswith("Z")
    assert client.post(endpoint, json=payload).status_code == 409
    second = client.post(endpoint, json={
        **payload, "expected_row_version": first.json()["row_version"],
    }).json()
    second_record = second["rework_tag_records"][-1]
    other = client.post(endpoint, json={
        "tag": "uat_acceptance", "expected_row_version": second["row_version"],
    }).json()
    params = {"expected_row_version": other["row_version"]}
    assert client.delete(f"{endpoint}/{first_record['id']}", params=params).status_code == 409
    assert client.delete(
        f"{endpoint}/{second_record['id']}", params={"expected_row_version": req["row_version"]},
    ).status_code == 409
    undone = client.delete(f"{endpoint}/{second_record['id']}", params=params)
    assert undone.status_code == 200
    assert undone.json()["row_version"] == other["row_version"] + 1
    assert undone.json()["rework_tag_counts"]["cross_test"] == 1
    assert undone.json()["rework_tag_counts"]["uat_acceptance"] == 1
    workload, = client.get("/api/v1/workbench/workload").json()["developers"]
    assert "rework_tag_counts" not in workload and "rework_tag_records" not in workload
    counts = undone.json()["rework_tag_counts"]
    assert workload["active_requirements"][0]["rework_tag_counts"] == counts
    assert client.post(endpoint, json={"tag": "prod_7d"}).status_code == 422
    today = business_today()
    report = build_report_context(
        db_session, report_type="daily", period_start=today, period_end=today,
    )
    assert report["period_delta"]["rework_tag_counts"] == counts
    assert "边界修正" not in str(report)


def test_version_schedule_updates_derived_release_in_all_requirement_views(
    client: TestClient, db_session: Session,
) -> None:
    owner = UserIdentity(name="排期开发", employee_id="D-RELEASE", shenbing_account="release-demo")
    db_session.add(owner)
    db_session.commit()
    version = client.post("/api/v1/versions", json={"code": "1.57.0", "name": "排期样本"}).json()
    created = client.post("/api/v1/requirements", json={
        "title": "随版本上线", "version_id": version["id"], "owner_id": owner.id,
        "current_stage": "development", "planned_start_date": "2026-12-15",
        "planned_test_date": "2026-12-17",
    }).json()
    assert created["planned_release_date"] is None
    endpoint = f"/api/v1/versions/{version['id']}"
    patch = {
        "planned_freeze_date": "2026-12-19", "planned_release_date": "2026-12-23",
        "expected_updated_at": version["updated_at"],
    }
    updated = client.patch(endpoint, json=patch)
    assert updated.status_code == 200
    assert client.patch(endpoint, json=patch).status_code == 409
    assert client.patch(endpoint, json={
        "planned_freeze_date": "2026-12-24",
        "expected_updated_at": updated.json()["updated_at"],
    }).status_code == 422
    detail = client.get(f"/api/v1/requirements/{created['id']}").json()
    assert detail["planned_release_date"] == "2026-12-23"
    assert detail["row_version"] == created["row_version"]
    workload, = client.get("/api/v1/workbench/workload").json()["developers"]
    assert workload["active_requirements"][0]["planned_release_date"] == "2026-12-23"
    result = client.get("/api/v1/workbench/schedule?start_date=2026-12-14").json()
    bar, = result["rows"][0]["bars"]
    assert bar["end_date"] == "2026-12-17" and bar["release_date"] == "2026-12-23"


def test_workday_stall_excludes_weekends_and_external_blocker_pauses() -> None:
    # Friday 2026-12-18 10:00 Asia/Shanghai (02:00 UTC) -> Monday 2026-12-21 10:00 (02:00 UTC)
    # Wall-clock elapsed is 72h, but Mon-Fri business workdays elapsed is ONLY 1.0 workday!
    fri_utc = datetime(2026, 12, 18, 2, 0, tzinfo=UTC)
    mon_utc = datetime(2026, 12, 21, 2, 0, tzinfo=UTC)

    req_cr = Requirement(
        external_id="SB-STALL-1",
        title="周末不计停滞验证",
        current_stage="tech_review",
        stage_entered_at=fri_utc,
        created_at=fri_utc,
        updated_at=fri_utc,
    )
    stalled_mon, _reason, wd_mon = evaluate_stall_status(req_cr, now=mon_utc)
    assert wd_mon == 1.0
    assert stalled_mon is False

    # Wednesday after three business days -> stalled
    wed_utc = datetime(2026, 12, 23, 4, 0, tzinfo=UTC)
    stalled_wed, reason_wed, wd_wed = evaluate_stall_status(req_cr, now=wed_utc)
    assert wd_wed > 3
    assert stalled_wed is True
    assert reason_wed is not None

    # External blocker pauses stall until blocker_next_check_date passes
    req_cr.is_blocked = True
    req_cr.blocker_reason = "等待外部通道联调环境就绪"
    req_cr.blocker_next_check_date = date(2026, 12, 23)
    stalled_blocked, _, _ = evaluate_stall_status(req_cr, now=wed_utc)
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
    assert s1["total_fetched"] == 25
    assert s1["created_count"] == 25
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
    assert sum_data["parallel_version_count"] == 3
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
        # Hands-on active WIP counts ONLY development
        expected_hands_on = sum(
            1
            for r in dev_card["active_requirements"]
            if r["current_stage"] == "development"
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
            assert bar["current_stage"] in ("new", "tech_review", "development")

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

    # planned_test_date < planned_start_date in payload -> 422 Pydantic validation
    bad_dates = client.patch(
        f"/api/v1/requirements/{first_req.id}",
        json={"planned_start_date": "2026-12-25", "planned_test_date": "2026-12-20"},
    )
    assert bad_dates.status_code == 422

    # planned_test_date earlier than the existing start date -> 422
    if first_req.planned_start_date is not None:
        earlier_than_db = first_req.planned_start_date - timedelta(days=5)
        bad_db_dates = client.patch(
            f"/api/v1/requirements/{first_req.id}",
            json={"planned_test_date": earlier_than_db.isoformat()},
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
