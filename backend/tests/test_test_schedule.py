from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api import requirements as requirements_api
from app.models import Requirement, RequirementStageEvent, UserIdentity, Version
from app.services import schedule_service, workload_service
from app.services.stage_diff_service import apply_stage_transition
from app.services.test_schedule_service import evaluate_test_schedule


def day(number: int) -> date:
    return date(2026, 12, number)


def instant(number: int) -> datetime:
    return datetime(2026, 12, number, 16, tzinfo=UTC)


def test_workbench_test_schedule_live_scope_and_midnight(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = instant(26) - timedelta(seconds=1)
    for module in (requirements_api, schedule_service, workload_service):
        monkeypatch.setattr(module, "utcnow", lambda: now)
    owner = UserIdentity(employee_id="R15", name="示例", shenbing_account="r15")
    active = Version(code="1.41.0", name="甲", status="active", planned_freeze_date=day(24))
    released = Version(code="1.42.0", name="乙", status="released")
    backlog = Version(code="1.88.0", name="搁置池", status="active", version_kind="closed_backlog")
    db_session.add_all([owner, active, released, backlog])
    db_session.flush()

    def make(code: str, **overrides: object) -> Requirement:
        fields = {
            "owner_id": owner.id, "version_id": active.id, "current_stage": "new",
            "planned_start_date": day(23), "planned_test_date": day(26),
            "stage_entered_at": instant(25), "initial_planned_test_date": day(23),
        } | overrides
        record = Requirement(external_id=code, title=code, **fields)
        db_session.add(record)
        return record

    due = make("DUE")
    make("FUTURE", planned_test_date=day(28))
    make("UNASSIGNED", owner_id=None, planned_start_date=None, current_stage="tech_review")
    make("BLOCKED", is_blocked=True, reopen_count=1, current_stage="development",
         planned_test_date=day(25), planned_start_date=None)
    no_date = make("FREEZE-ONLY", planned_test_date=None)
    archived = make("ARCHIVED", is_archived=True)
    reversed_plan = make("REVERSED", planned_start_date=day(28))
    excluded = [no_date, archived, reversed_plan, make("RELEASED", version_id=released.id),
                make("BACKLOG", version_id=backlog.id)]
    db_session.commit()

    def read(path: str, **params: str | int) -> dict:
        response = client.get("/api/v1/" + path, params=params)
        assert response.status_code == 200
        return response.json()

    def detail(req: Requirement) -> dict:
        return read(f"requirements/{req.id}/timeline")["requirement"]

    due_detail = detail(due)
    assert due_detail["test_schedule"] == {
        "status": "due", "planned_date": "2026-12-26", "actual_date": None,
        "days": 0, "segment_start": None, "segment_end": None, "actual_test_at": None,
        "planned_days": 4, "elapsed_days": 4, "returned_from_uat": False,
    }
    assert not due_detail["is_stalled"]
    for req in excluded:
        assert detail(req)["test_schedule"]["status"] == "pending"
    scope = read("workbench/workload", alerts_only="true", version_id=active.id, stage="new")
    card, = scope["developers"]
    alert, = card["active_requirements"]
    assert alert["id"] == due.id and alert["test_schedule"] == due_detail["test_schedule"]
    assert not scope["unassigned_requirements"]
    unassigned = read("workbench/workload", alerts_only="true", stage="tech_review")
    assert not unassigned["developers"]
    assert [r["test_schedule"]["status"] for r in unassigned["unassigned_requirements"]] == ["due"]
    assert not read("workbench/workload", alerts_only="true", version_id=released.id)[
        "developers"
    ]

    # Local Saturday becomes Sunday at 16:00 UTC. Even blocked items advance by natural day.
    now = instant(26)
    schedule = read("workbench/schedule", start_date="2026-12-27")
    owned, waiting = schedule["rows"]
    assert schedule["today_date"] == "2026-12-27"
    assert waiting["developer"] is None and not waiting["bars"]
    assert waiting["unscheduled_items"][0]["test_schedule"]["days"] == 1
    delay = next(bar for bar in owned["bars"] if bar["requirement_id"] == due.id)
    assert delay["end_date"] == "2026-12-26"
    assert delay["test_schedule"] == detail(due)["test_schedule"]
    assert delay["test_schedule"]["segment_start"] == delay["test_schedule"]["segment_end"]
    assert owned["scheduled_count"] == 1  # future plan only
    blocked = next(r for r in owned["unscheduled_items"] if r["external_id"] == "BLOCKED")
    assert blocked["test_schedule"]["days"] == 2
    assert next(r for r in read("workbench/workload")["developers"][0]["active_requirements"]
                if r["external_id"] == "BLOCKED")["is_stalled"] is False
    assert detail(due)["row_version"] == due_detail["row_version"]
    assert db_session.scalar(select(func.count()).select_from(RequirementStageEvent)) == 0

    response = client.patch(f"/api/v1/requirements/{due.id}", json={
        "planned_test_date": "2026-12-29", "expected_row_version": due_detail["row_version"],
    })
    assert response.status_code == 200
    assert response.json()["test_schedule"]["status"] == "pending"
    assert detail(due)["initial_planned_test_date"] == "2026-12-23"


def test_first_test_handoff_deviation_and_capacity(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = instant(28)
    for module in (requirements_api, schedule_service, workload_service):
        monkeypatch.setattr(module, "utcnow", lambda: now)
    owner = UserIdentity(employee_id="R15-H", name="历史示例", shenbing_account="r15-history")
    version = Version(code="1.45.0", name="样本甲", status="active")
    other = Version(code="1.46.0", name="样本乙", status="active")
    db_session.add_all([owner, version, other])
    db_session.flush()

    def make(code: str, version_id: int, planned: date, start: date | None) -> Requirement:
        req = Requirement(external_id=code, title=code, owner_id=owner.id,
                          version_id=version_id, current_stage="development",
                          stage_entered_at=instant(16), planned_start_date=start,
                          planned_test_date=planned)
        db_session.add(req)
        db_session.flush()
        return req

    early = make("EARLY", version.id, day(26), start=None)
    late = make("LATE", version.id, day(22), start=None)
    same = make("SAME", version.id, day(23), start=day(17))
    running = make("RUNNING", other.id, day(28), start=day(17))
    for req, stamp in ((early, instant(20)), (late, instant(25)), (same, instant(22))):
        apply_stage_transition(db_session, req, "uat_test", source="manual",
                               occurred_at=stamp, observed_at=stamp, data_confidence="confirmed")
        db_session.flush()
    apply_stage_transition(db_session, early, "uat_acceptance", source="manual",
                           observed_at=instant(23), data_confidence="confirmed")
    db_session.flush()
    apply_stage_transition(db_session, early, "uat_test", source="manual",
                           observed_at=instant(23), data_confidence="confirmed")
    db_session.flush()
    apply_stage_transition(db_session, early, "uat_acceptance", source="manual",
                           observed_at=instant(23), data_confidence="confirmed")
    db_session.flush()
    apply_stage_transition(db_session, early, "completed", source="manual",
                           observed_at=instant(24), data_confidence="confirmed")
    db_session.commit()

    def plan(**kwargs: str) -> dict:
        return client.get("/api/v1/workbench/schedule",
                          params={"start_date": "2026-12-22", **kwargs}).json()["rows"][0]

    def status(req: Requirement) -> dict | None:
        return client.get(f"/api/v1/requirements/{req.id}/timeline").json()[
            "requirement"
        ]["test_schedule"]

    row = plan()
    assert row["scheduled_count"] == row["spanning_version_count"] == 1
    assert row["released_to_uat_count"] == 2
    assert [bar["requirement_id"] for bar in row["bars"]] == [running.id]
    assert not row["unscheduled_items"]
    assert not row["has_parallel_version_conflict"]
    deviations = {item["requirement_id"]: item["test_schedule"] for item in row["first_tests"]}
    assert deviations == {early.id: status(early), late.id: status(late), same.id: status(same)}
    assert (deviations[early.id]["actual_date"], deviations[early.id]["days"]) == ("2026-12-21", 5)
    assert (deviations[early.id]["segment_start"], deviations[early.id]["segment_end"]) == (
        "2026-12-22", "2026-12-26",
    )
    assert (deviations[late.id]["actual_date"], deviations[late.id]["days"]) == ("2026-12-26", 4)
    assert (deviations[late.id]["segment_start"], deviations[late.id]["segment_end"]) == (
        "2026-12-23", "2026-12-26",
    )
    same_status = status(same)
    assert same_status and same_status["status"] == "on_time" and not same_status["segment_start"]
    assert not plan(version_id=str(other.id))["first_tests"]
    card, = client.get("/api/v1/workbench/workload").json()["developers"]
    assert card["active_wip_count"] == card["spanning_unreleased_versions"] == 1

    apply_stage_transition(db_session, late, "tech_review", source="manual",
                           observed_at=instant(26), data_confidence="confirmed")
    db_session.commit()
    live = status(late)
    assert live and live["status"] == "late" and live["actual_date"] == "2026-12-26"
    assert live["returned_from_uat"]
    reopened = plan()
    assert reopened["scheduled_count"] == 1
    unscheduled, = reopened["unscheduled_items"]
    assert unscheduled["requirement_id"] == late.id and unscheduled["test_schedule"] == live
    assert late.id in {item["requirement_id"] for item in reopened["first_tests"]}
    apply_stage_transition(db_session, late, "uat_test", source="manual",
                           observed_at=instant(27), data_confidence="confirmed")
    db_session.commit()
    assert (status(late) or {})["actual_date"] == "2026-12-26"
    assert (status(late) or {})["days"] == 4
    now = instant(29)
    assert (status(late) or {})["days"] == 4


@pytest.mark.parametrize(("case", "expected"), [
    ("trusted_activity", day(22)),
    ("observed_diff", None),
    ("source_without_dynamic", None),
    ("source_only_confirmation", None),
    ("unpaired_enter", None),
    ("baseline", None),
    ("correction", None),
    ("direct_jump", None),
])
def test_actual_date_rejects_non_handoff_history(
    db_session: Session, case: str, expected: date | None,
) -> None:
    req = Requirement(external_id=case, title=case, current_stage="development",
                      stage_entered_at=instant(20), planned_test_date=day(24))
    db_session.add(req)
    db_session.flush()

    if case == "unpaired_enter":
        req.current_stage = "uat_test"
        db_session.add(RequirementStageEvent(
            requirement_id=req.id, event_type="enter", source="manual", data_confidence="confirmed",
            from_stage="development", to_stage="uat_test", occurred_at=instant(21),
            observed_at=instant(22),
        ))
    else:
        apply_stage_transition(
            db_session, req, "uat_acceptance" if case == "direct_jump" else "uat_test",
            source="shenbing_diff" if case.startswith(("source", "trusted")) else "manual",
            observed_at=instant(22),
            occurred_at=instant(21) if case == "trusted_activity" else None,
            source_occurred_at=instant(21) if case == "trusted_activity" else (
                instant(22) if case == "source_only_confirmation" else None
            ),
            data_confidence="observed_diff" if case == "observed_diff" else "confirmed",
            baseline_import=case == "baseline", treat_as_correction=case == "correction",
        )
    if case == "baseline":
        db_session.add(RequirementStageEvent(
            requirement_id=req.id, event_type="evidence_backfill", from_stage="uat_test",
            to_stage="uat_test", source="shenbing_diff", data_confidence="confirmed",
            occurred_at=instant(23), observed_at=instant(23), source_occurred_at=instant(21),
        ))
    db_session.commit()
    timing = evaluate_test_schedule(req, today=day(27))
    assert timing.actual_date == expected
    if expected is None:
        assert timing.status == "unrecorded" and timing.segment_start is None


def test_first_test_edit_moves_report_sample_without_editing_events(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 26, 2, 15, tzinfo=UTC)
    for module in (requirements_api, schedule_service, workload_service):
        monkeypatch.setattr(module, "utcnow", lambda: now)
    owner = UserIdentity(employee_id="R16", name="首次提测样本", shenbing_account="r16")
    db_session.add(owner)
    db_session.flush()
    req = Requirement(
        external_id="#R16", title="计划和实际", owner_id=owner.id, current_stage="development",
        stage_entered_at=instant(16), planned_start_date=day(17), planned_test_date=day(21),
        initial_planned_start_date=day(17), initial_planned_test_date=day(21),
    )
    db_session.add(req)
    db_session.commit()
    endpoint = f"/api/v1/requirements/{req.id}"

    def patch(**fields: object) -> dict:
        revision = client.get(endpoint).json()["row_version"]
        response = client.patch(endpoint, json={"expected_row_version": revision, **fields})
        assert response.status_code == 200, response.text
        assert response.json()["row_version"] == revision + 1
        return response.json()

    def predict(month: str) -> dict:
        params = {
            "period": "custom", "start_date": f"2026-{month}-01",
            "end_date": f"2026-{month}-30",
        }
        overview = client.get("/api/v1/insights/overview", params=params).json()
        report = client.get("/api/v1/insights/calibration", params={**params, "user_id": owner.id})
        assert report.status_code == 200
        profile, = report.json()["profiles"]
        assert profile["predictability"] == overview["flow"]["predictability"]
        for path in ("overview/markdown", f"calibration/{owner.id}/markdown"):
            md = client.get(f"/api/v1/insights/{path}", params=params).json()["markdown"]
            assert "按已记录的首次实际提测统计" in md
        return profile["predictability"]

    first = patch(current_stage="uat_test")
    assert first["actual_test_at"] == "2026-12-26T02:15:00Z"
    projected = first["test_schedule"]
    assert [projected[k] for k in ("planned_days", "days", "elapsed_days")] == [5, 5, 10]
    assert projected["actual_date"] == "2026-12-26" and projected["status"] == "late"
    schedule = client.get("/api/v1/workbench/schedule", params={"start_date": "2026-12-14"}).json()
    row, = schedule["rows"]
    sample, = row["first_tests"]
    assert sample["test_schedule"] == projected and row["scheduled_count"] == 0
    assert (sample["first_plan_start"], sample["first_plan_end"]) == ("2026-12-17", "2026-12-21")
    assert predict("12")["test_vs_current_plan"]["late_count"] == 1

    before_events = client.get(f"{endpoint}/timeline").json()["events"]
    bad = client.patch(endpoint, json={"actual_test_at": "2026-12-27T00:00:00+08:00"})
    assert bad.status_code == 422
    stale = client.patch(endpoint, json={"actual_test_at": None, "expected_row_version": 1})
    assert stale.status_code == 409
    updated = patch(actual_test_at="2026-12-01T00:00:04+08:00")
    assert updated["actual_test_at"] == "2026-11-30T16:00:04Z"
    assert updated["test_schedule"]["actual_date"] == "2026-12-01"
    assert updated["test_schedule"]["elapsed_days"] is None
    assert client.get(f"{endpoint}/timeline").json()["events"] == before_events
    updated = patch(actual_test_at="2026-11-30T23:59:59+08:00", planned_test_date=None)
    assert updated["actual_test_at"] == "2026-11-30T15:59:59Z"
    assert updated["test_schedule"]["status"] == "recorded"
    assert predict("12")["test_vs_current_plan"]["population_count"] == 0
    current = predict("11")["test_vs_current_plan"]
    counts = ("population_count", "missing_date_count", "sample_count")
    assert [current[k] for k in counts] == [1, 1, 0]


@pytest.mark.parametrize("explicit", [None, "2026-12-26T00:01:00+08:00"])
def test_explicit_first_test_overrides_same_save_and_retest(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch,
    explicit: str | None,
) -> None:
    now = instant(26)
    monkeypatch.setattr(requirements_api, "utcnow", lambda: now)
    req = Requirement(external_id="OVERRIDE", title="同次补录", current_stage="tech_review",
                      stage_entered_at=instant(22), planned_test_date=day(23))
    db_session.add(req)
    db_session.commit()
    path = f"/api/v1/requirements/{req.id}"
    # A backward move within the pre-UAT stages does not make the first handoff unknown.
    assert client.patch(path, json={"current_stage": "development"}).status_code == 200
    assert client.patch(path, json={"current_stage": "tech_review"}).status_code == 200
    first = client.patch(path, json={"current_stage": "uat_test", "actual_test_at": explicit})
    assert first.status_code == 200, first.text
    expected = "2026-12-25T16:01:00Z" if explicit else None
    assert first.json()["actual_test_at"] == expected
    returned = client.patch(path, json={"current_stage": "development"})
    assert returned.json()["test_schedule"]["status"] == ("late" if explicit else "unrecorded")
    assert returned.json()["test_schedule"]["returned_from_uat"]
    repeated = client.patch(path, json={"current_stage": "uat_test"})
    assert repeated.json()["actual_test_at"] == expected
