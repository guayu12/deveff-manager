from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.report_service import build_report_context
from app.models import (
    CollaborationCredit,
    Defect,
    Deployment,
    Requirement,
    RequirementStageEvent,
    UatSupportItem,
    UserIdentity,
    Version,
)
from app.schemas.insights import InsightsOverviewResponse
from app.services.insights_service import (
    build_insights_overview,
    percentile,
    render_insights_markdown,
    replay_dwell_samples,
    resolve_insights_period,
)
from app.services.mirror_merge_service import change_requirement_version

NOW = datetime(2026, 3, 18, 4, 0, tzinfo=UTC)  # Wed 2026-03-18 12:00 Asia/Shanghai
EVIL = {"Origin": "http://evil.example.test"}
LOCAL = {"Origin": "http://127.0.0.1:5173"}


def bj(month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, second, tzinfo=UTC) - timedelta(hours=8)


def add_version(db: Session, code: str, **kw: Any) -> Version:
    version = Version(code=code, name=code, **kw)
    db.add(version)
    db.commit()
    return version


def add_req(db: Session, ext: str, version: Version | None = None, **kw: Any) -> Requirement:
    req = Requirement(
        external_id=ext, title=f"需求{ext}", version_id=version.id if version else None, **kw
    )
    db.add(req)
    db.commit()
    return req


def add_event(
    db: Session, req: Requirement, event_type: str, frm: str | None, to: str, at: datetime,
    **kw: Any,
) -> None:
    db.add(RequirementStageEvent(
        requirement_id=req.id, event_type=event_type, from_stage=frm, to_stage=to,
        occurred_at=at, observed_at=at, **kw,
    ))
    db.commit()


def forward(db: Session, req: Requirement, frm: str | None, to: str, at: datetime) -> None:
    if frm is not None:
        add_event(db, req, "exit", frm, to, at)
    add_event(db, req, "enter", frm, to, at)


def overview(db: Session, **kw: Any) -> InsightsOverviewResponse:
    return build_insights_overview(db, now=NOW, **kw)


def walk_keys(node: Any) -> list[str]:
    if isinstance(node, dict):
        return [str(k) for k in node] + [k for v in node.values() for k in walk_keys(v)]
    if isinstance(node, list):
        return [k for v in node for k in walk_keys(v)]
    return []


def test_period_resolution_and_boundaries(db_session: Session) -> None:
    assert resolve_insights_period("7d", date(2020, 1, 1), None, today=date(2026, 3, 18)) == (
        date(2026, 3, 12), date(2026, 3, 18),
    )
    start90, _ = resolve_insights_period("90d", None, None, today=date(2026, 3, 18))
    assert start90 == date(2025, 12, 19)
    with pytest.raises(ValueError):
        resolve_insights_period("custom", None, date(2026, 3, 1), today=date(2026, 3, 18))
    with pytest.raises(ValueError):
        resolve_insights_period(
            "custom", date(2026, 3, 5), date(2026, 3, 1), today=date(2026, 3, 18)
        )

    inside = [bj(3, 10), bj(3, 12, 23, 59, 59)]
    outside = [bj(3, 9, 23, 59, 59), bj(3, 13)]
    for i, at in enumerate(inside + outside):
        add_event(db_session, add_req(db_session, f"B{i}"), "enter", None, "new", at)
    result = overview(
        db_session, period="custom", start_date=date(2026, 3, 10), end_date=date(2026, 3, 12)
    )
    assert result.flow.throughput.entered_count == 2
    assert result.filters.utc_start == bj(3, 10)
    assert result.filters.utc_end_excl == bj(3, 13)
    seven = overview(db_session, period="7d")
    assert (seven.filters.start_date, seven.filters.end_date) == (
        date(2026, 3, 12), date(2026, 3, 18),
    )


def test_closed_backlog_scope(db_session: Session) -> None:
    normal = add_version(db_session, "2026.03.0")
    backlog = add_version(db_session, "2026.88.0", version_kind="closed_backlog")
    for ext, version in (("N", normal), ("K", backlog), ("U", None)):
        add_event(db_session, add_req(db_session, ext, version), "enter", None, "new", bj(3, 16))
    assert overview(db_session).flow.throughput.entered_count == 2
    assert overview(db_session, include_closed_backlog=True).flow.throughput.entered_count == 3
    picked = overview(db_session, version_id=backlog.id)
    assert picked.flow.throughput.entered_count == 1
    assert picked.filters.version_code == "2026.88.0"
    with pytest.raises(LookupError):
        overview(db_session, version_id=9999)


def test_non_flow_events_do_not_count_or_produce_samples(db_session: Session) -> None:
    req = add_req(db_session, "F1")
    add_event(db_session, req, "baseline_import", None, "completed", bj(3, 10))
    add_event(db_session, req, "evidence_backfill", "completed", "completed", bj(3, 10, 1))
    add_event(db_session, req, "correction", "completed", "development", bj(3, 11))
    add_event(db_session, req, "enter", "development", "uat_test", bj(3, 13))
    add_event(db_session, req, "correction", "uat_test", "development", bj(3, 14))
    add_event(db_session, req, "baseline_import", "development", "uat_acceptance", bj(3, 16))
    add_event(db_session, req, "reopen", "uat_acceptance", "development", bj(3, 17))
    result = overview(db_session)
    flow = result.flow
    assert flow.throughput.entered_count == 0
    assert flow.throughput.completed_count == 0
    assert all(row.sample_count == 0 for row in flow.stages)
    assert result.quality.reopens.total == 1
    assert flow.predictability.release_vs_version_plan.population_count == 0


def test_replay_and_stage_statistics(db_session: Session) -> None:
    a = add_req(db_session, "A")
    forward(db_session, a, None, "tech_review", bj(3, 13, 12))
    forward(db_session, a, "tech_review", "development", bj(3, 16, 12))
    forward(db_session, a, "development", "uat_test", bj(3, 18, 12))
    b = add_req(db_session, "B")
    add_event(db_session, b, "enter", None, "development", bj(3, 16))
    add_event(db_session, b, "enter", "development", "uat_test", bj(3, 18))
    add_event(db_session, b, "enter", "uat_test", "uat_acceptance", bj(3, 18, 6))
    c = add_req(db_session, "C")
    add_event(db_session, c, "enter", None, "development", bj(3, 9))
    add_event(db_session, c, "enter", "development", "uat_test", bj(3, 16))
    flow = overview(db_session).flow
    rows = {r.stage: r for r in flow.stages}
    assert [r.stage for r in flow.stages][-1] == "completed"
    assert rows["completed"].category == "terminal" and rows["completed"].sample_count == 0
    dev = rows["development"]
    assert dev.sample_count == 3
    assert dev.workdays is not None and dev.hours is not None
    assert (dev.workdays.mean, dev.workdays.p50, dev.workdays.p85, dev.workdays.total) == (
        3.0, 2.0, 4.1, 9.0,
    )
    assert (dev.hours.mean, dev.hours.p50, dev.hours.p85) == (88.0, 48.0, 132.0)
    tech = rows["tech_review"]
    assert tech.workdays is not None and tech.hours is not None
    assert (tech.workdays.mean, tech.hours.mean) == (1.0, 72.0)
    assert rows["uat_test"].workdays is not None and rows["uat_test"].workdays.total == 0.25
    assert rows["new"].workdays is None and rows["new"].share_of_total is None
    assert dev.share_of_total == 0.878
    assert flow.efficiency.efficiency == 0.878
    assert flow.efficiency.active_workdays == 9.0
    assert flow.efficiency.waiting_workdays == 1.25
    assert flow.efficiency.bottleneck_stage == "tech_review"
    assert rows["tech_review"].is_bottleneck and not dev.is_bottleneck


def test_reopen_reentry_counts_two_samples(db_session: Session) -> None:
    req = add_req(db_session, "RE")
    add_event(db_session, req, "enter", None, "development", bj(3, 10))
    add_event(db_session, req, "enter", "development", "uat_test", bj(3, 11))
    add_event(db_session, req, "reopen", "uat_test", "development", bj(3, 12))
    add_event(db_session, req, "enter", "development", "uat_test", bj(3, 13))
    events = list(req.stage_events)
    samples = replay_dwell_samples(events)
    assert [s.stage for s in samples] == ["development", "uat_test", "development"]
    flow = overview(db_session).flow
    assert {r.stage: r.sample_count for r in flow.stages}["development"] == 2


def test_percentile_linear_interpolation() -> None:
    assert percentile([5.0], 0.85) == 5.0
    assert percentile([1.0, 2.0, 3.0, 4.0], 0.5) == 2.5
    assert percentile([2.0, 2.0, 5.0], 0.85) == pytest.approx(4.1)


def test_throughput_and_predictability(db_session: Session) -> None:
    version = add_version(db_session, "2026.03.0", planned_release_date=date(2026, 3, 17))
    r1 = add_req(
        db_session, "T1", version, difficulty="M",
        initial_planned_test_date=date(2026, 3, 16), planned_test_date=date(2026, 3, 16),
    )
    r2 = add_req(
        db_session, "T2", version,
        initial_planned_test_date=date(2026, 3, 16), planned_test_date=date(2026, 3, 20),
    )
    r3 = add_req(db_session, "T3", version, difficulty="S")
    for req, day in ((r1, 10), (r2, 11), (r3, 12)):
        add_event(db_session, req, "enter", None, "new", bj(3, day))
    add_event(db_session, r1, "enter", "development", "uat_test", bj(3, 16, 10))
    add_event(db_session, r1, "enter", "uat_acceptance", "completed", bj(3, 17, 9))
    add_event(db_session, r2, "enter", "development", "uat_test", bj(3, 18, 10))
    add_event(db_session, r3, "enter", "development", "uat_test", bj(3, 17))
    t4 = add_req(db_session, "T4", version)
    add_event(db_session, t4, "baseline_import", None, "completed", bj(3, 12))
    flow = overview(db_session).flow
    assert (flow.throughput.entered_count, flow.throughput.completed_count) == (3, 1)
    tiers = {r.tier: (r.entered_count, r.completed_count) for r in flow.throughput.difficulty}
    assert list(tiers) == ["XS", "S", "M", "L", "XL", "unassessed"]
    assert tiers["M"] == (1, 1) and tiers["S"] == (1, 0) and tiers["unassessed"] == (1, 0)
    pred = flow.predictability
    base = pred.test_vs_baseline
    assert (base.population_count, base.sample_count, base.missing_date_count) == (3, 2, 1)
    assert (base.on_time_count, base.late_count, base.on_time_rate) == (1, 1, 0.5)
    cur = pred.test_vs_current_plan
    assert (cur.sample_count, cur.missing_date_count, cur.on_time_rate) == (2, 1, 1.0)
    assert pred.plan_changed_count == 1
    rel = pred.release_vs_version_plan
    assert (rel.population_count, rel.on_time_count, rel.on_time_rate) == (1, 1, 1.0)


def test_unknown_first_observation_excluded_from_predictability(db_session: Session) -> None:
    version = add_version(db_session, "2026.03.0", planned_release_date=date(2026, 3, 20))
    uat = add_req(db_session, "U1", version, initial_planned_test_date=date(2026, 3, 16))
    done = add_req(db_session, "U2", version)
    add_event(db_session, uat, "enter", None, "uat_test", bj(3, 16))
    add_event(db_session, done, "enter", None, "completed", bj(3, 17))
    flow = overview(db_session).flow
    assert flow.throughput.entered_count == 2 and flow.throughput.completed_count == 1
    assert flow.predictability.test_vs_baseline.population_count == 0
    assert flow.predictability.test_vs_baseline.on_time_rate is None
    assert flow.predictability.release_vs_version_plan.population_count == 0


def test_aged_defect_with_requirement_outside_scope(db_session: Session) -> None:
    normal = add_version(db_session, "2026.03.0")
    backlog = add_version(db_session, "2026.88.0", version_kind="closed_backlog")
    req = add_req(db_session, "X1", backlog)
    db_session.add(Defect(
        requirement_id=req.id, version_id=normal.id, stage_found="uat_test", severity="P0",
        title="老化缺陷", created_at=bj(3, 9, 12),
    ))
    db_session.commit()
    funnel = overview(db_session).quality.defects
    assert funnel.aged_high_priority_open_count == 1
    assert funnel.aged_high_priority_defects[0].requirement_external_id == "X1"


def _quality_fixture(db: Session) -> None:
    v1 = add_version(db, "2026.03.0")
    v2 = add_version(db, "2026.04.0")
    tags = [
        {"id": "1", "tag": "cross_test", "recorded_at": bj(3, 17, 9).isoformat(), "note": ""},
        {"id": "2", "tag": "cross_test", "recorded_at": bj(3, 17, 10).isoformat(), "note": ""},
        {"id": "3", "tag": "code_review", "recorded_at": bj(3, 1).isoformat(), "note": ""},
        {"id": "4", "tag": "uat_test", "recorded_at": bj(2, 1).isoformat(), "note": ""},
    ]
    q1 = add_req(db, "Q1", v1, rework_tags_json=tags)
    q2 = add_req(db, "Q2", v2)
    q3 = add_req(db, "Q3", v1)
    for at in (bj(3, 10), bj(3, 12)):
        add_event(db, q1, "reopen", "uat_test", "development", at)
    add_event(db, q2, "reopen", "uat_acceptance", "uat_test", bj(3, 13))
    add_event(db, q3, "reopen", "development", "tech_review", bj(3, 13))

    def defect(
        req: Requirement, version: Version, stage: str, sev: str, created: datetime, **kw: Any,
    ) -> None:
        db.add(Defect(
            requirement_id=req.id, version_id=version.id, stage_found=stage, severity=sev,
            title=f"缺陷-{stage}-{sev}", created_at=created, **kw,
        ))
        db.commit()

    defect(q1, v1, "prod_7d", "P1", bj(3, 17, 12), is_hotfix=True)
    defect(q1, v1, "cross_test", "P0", bj(3, 10), status="closed", resolved_at=bj(3, 17))
    defect(q2, v2, "cross_test", "P2", bj(3, 12), is_hotfix=True)
    defect(q3, v1, "cross_test", "P0", bj(2, 1))
    defect(q3, v1, "uat_test", "P1", bj(3, 11, 12))
    defect(q3, v1, "uat_test", "P1", bj(3, 13, 12))


def test_rework_tags_reopens(db_session: Session) -> None:
    _quality_fixture(db_session)
    quality = overview(db_session).quality
    tags = quality.rework_tags
    assert tags.total == 3
    assert tags.counts == {"cross_test": 2, "code_review": 1, "uat_test": 0, "uat_acceptance": 0}
    assert tags.bucket_granularity == "week"
    assert [(b.bucket_start, b.bucket_end, b.total) for b in tags.trend] == [
        (date(2026, 2, 17), date(2026, 2, 23), 0),
        (date(2026, 2, 24), date(2026, 3, 2), 1),
        (date(2026, 3, 3), date(2026, 3, 9), 0),
        (date(2026, 3, 10), date(2026, 3, 16), 0),
        (date(2026, 3, 17), date(2026, 3, 18), 2),
    ]
    assert [(r.version_code, r.total) for r in tags.by_version] == [("2026.03.0", 3)]
    daily = overview(db_session, period="7d").quality.rework_tags
    assert daily.bucket_granularity == "day" and len(daily.trend) == 7
    assert [b.total for b in daily.trend][-2:] == [2, 0]
    assert quality.reopens.total == 4
    assert [(t.from_stage, t.to_stage, t.count) for t in quality.reopens.transitions] == [
        ("uat_test", "development", 2),
        ("development", "tech_review", 1),
        ("uat_acceptance", "uat_test", 1),
    ]


def test_defect_funnel_and_bad_cases(db_session: Session) -> None:
    _quality_fixture(db_session)
    quality = overview(db_session).quality
    funnel = quality.defects
    assert (funnel.created_total, funnel.closed_total, funnel.open_total) == (5, 1, 5)
    assert funnel.escaped_count == 1 and funnel.escape_rate == 0.2
    assert funnel.hotfix_count == 2
    stages = {r.stage_found: r for r in funnel.stages}
    assert len(funnel.stages) == 7 and len(funnel.severities) == 4
    assert (stages["cross_test"].created_count, stages["cross_test"].closed_count,
            stages["cross_test"].open_count) == (2, 1, 2)
    assert stages["prod_7d"].created_by_severity["P1"] == 1
    sev = {r.severity: r for r in funnel.severities}
    assert (sev["P0"].created_count, sev["P0"].closed_count, sev["P0"].open_count) == (1, 1, 1)
    assert sev["P1"].created_count == 3 and sev["P3"].open_count == 0
    # P1 created Wed 11th 12:00 is 5.0 workdays old (aged); Fri 13th 12:00 is exactly 3.0 (not aged)
    aged = funnel.aged_high_priority_defects
    assert funnel.aged_high_priority_open_count == 2
    assert [(d.severity, d.stage_found) for d in aged] == [("P0", "cross_test"), ("P1", "uat_test")]
    assert aged[0].requirement_external_id == "Q3" and aged[0].age_workdays > aged[1].age_workdays

    assert quality.bad_case_total == 2
    first, second = quality.bad_cases
    assert first.external_id == "Q1" and first.version_code == "2026.03.0"
    assert first.reasons == ["multi_reopen", "multi_rework_tags", "prod_escape", "hotfix"]
    assert first.reopen_count == 2
    assert first.rework_tag_counts["cross_test"] == 2
    assert (first.defects.total, first.defects.open_count) == (2, 1)
    assert (first.defects.prod_escaped_count, first.defects.hotfix_count) == (1, 1)
    assert first.defects.by_severity == {"P0": 1, "P1": 1, "P2": 0, "P3": 0}
    assert first.defects.highlights == [
        "[P0·交叉测试] 缺陷-cross_test-P0", "[P1·线上7天] 缺陷-prod_7d-P1",
    ]
    assert second.external_id == "Q2" and second.reasons == ["hotfix"]
    assert second.current_stage == "new"


def test_dora_by_version(db_session: Session) -> None:
    v1 = add_version(db_session, "2026.03.0")
    v2 = add_version(db_session, "2026.02.0")
    rows = [
        (v1, "prod", True, bj(3, 10)), (v1, "prod", False, bj(3, 11)),
        (v1, "prod", False, bj(3, 12)), (v1, "staging", True, bj(3, 12)),
        (v2, "prod", False, bj(3, 13)),
        (v2, "prod", True, bj(1, 5)),
    ]
    for version, env, unplanned, at in rows:
        db_session.add(Deployment(
            version_id=version.id, environment=env, is_unplanned_rework=unplanned, deployed_at=at,
        ))
    db_session.commit()
    delivery = overview(db_session).delivery
    assert (delivery.deployments_total, delivery.unplanned_rework) == (4, 1)
    assert delivery.rework_rate == 0.25
    assert [(r.version_code, r.deployments_total, r.unplanned_rework, r.rework_rate)
            for r in delivery.by_version] == [("2026.02.0", 1, 0, 0.0), ("2026.03.0", 3, 1, 0.3333)]


def test_collaboration_uat_support_and_credits(db_session: Session) -> None:
    v1 = add_version(db_session, "2026.03.0")
    v2 = add_version(db_session, "2026.04.0")
    user = UserIdentity(employee_id="E1", name="某人", shenbing_account="acct1")
    db_session.add(user)
    db_session.commit()
    req = add_req(db_session, "C1", v1)
    items = [
        (v1, "qa_consult", "resolved", 3.0, bj(3, 10), bj(3, 12)),
        (v1, "qa_consult", "open", 2.0, bj(3, 11), None),
        (v2, "env_setup", "in_progress", 4.0, bj(3, 11), None),
        (v2, "env_setup", "completed", 1.5, bj(1, 1), bj(1, 2)),
    ]
    for version, cat, st, hours, created, resolved in items:
        db_session.add(UatSupportItem(
            version_id=version.id, title="t", category=cat, status=st, estimated_hours=hours,
            created_at=created, resolved_at=resolved,
        ))
    credits = [
        ("cross_test", 1.5, True, req.id), ("cross_test", 1.0, False, req.id),
        ("code_review", 2.0, True, None), ("cross_test", 1.0, True, None),
    ]
    for ctype, weight, valid, req_id in credits:
        db_session.add(CollaborationCredit(
            user_id=user.id, requirement_id=req_id, credit_type=ctype, weight=weight,
            is_valid=valid, recorded_at=bj(3, 12),
        ))
    db_session.commit()
    collab = overview(db_session).collaboration
    uat = collab.uat_support
    assert (uat.created_count, uat.resolved_count, uat.resolved_hours) == (3, 1, 3.0)
    assert (uat.open_count, uat.open_estimated_hours) == (2, 6.0)
    cats = {c.category: c for c in uat.by_category}
    assert len(uat.by_category) == 4 and cats["qa_consult"].label == "UAT 验收答疑"
    assert cats["env_setup"].open_estimated_hours == 4.0 and cats["issue_triage"].created_count == 0
    assert [(r.version_code, r.category) for r in uat.rows] == [
        ("2026.03.0", "qa_consult"), ("2026.04.0", "env_setup"),
    ]
    assert (collab.credits.count, collab.credits.weight_total) == (3, 4.5)
    assert [(c.credit_type, c.count, c.weight_total) for c in collab.credits.by_type] == [
        ("code_review", 1, 2.0), ("cross_test", 2, 2.5),
    ]


def test_no_personal_dimensions_in_output(db_session: Session) -> None:
    person = UserIdentity(employee_id="E90017", name="张三丰", shenbing_account="zsf")
    db_session.add(person)
    db_session.commit()
    version = add_version(db_session, "2026.03.0")
    tag = {"id": "1", "tag": "cross_test", "recorded_at": bj(3, 16).isoformat(), "note": "张三丰"}
    req = add_req(
        db_session, "P1", version, owner_id=person.id, code_reviewer_id=person.id,
        rework_tags_json=[tag],
    )
    add_event(db_session, req, "enter", None, "new", bj(3, 16), actor_id=person.id)
    add_event(db_session, req, "reopen", "uat_test", "development", bj(3, 16))
    add_event(db_session, req, "reopen", "uat_test", "development", bj(3, 17))
    db_session.add(Defect(
        requirement_id=req.id, version_id=version.id, stage_found="prod_7d", severity="P1",
        title="缺陷", reporter_id=person.id, assignee_id=person.id, is_hotfix=True,
        created_at=bj(3, 16),
    ))
    db_session.add(UatSupportItem(
        version_id=version.id, title="支持", assignee_id=person.id, requester_name="张三丰",
        created_at=bj(3, 16),
    ))
    db_session.add(CollaborationCredit(
        user_id=person.id, requirement_id=req.id, credit_type="cross_test", recorded_at=bj(3, 16),
    ))
    db_session.commit()
    result = overview(db_session)
    payload = json.dumps(result.model_dump(mode="json"), ensure_ascii=False)
    markdown = render_insights_markdown(result)
    forbidden = (
        "owner", "assignee", "reporter", "actor", "user_id", "employee_id", "rank", "score",
        "leaderboard",
    )
    keys = walk_keys(json.loads(payload))
    assert result.quality.bad_case_total == 1
    assert not [k for k in keys if k.lower().startswith(forbidden)]
    for text in (payload, markdown):
        assert "张三丰" not in text and "E90017" not in text


def test_empty_database_overview_and_markdown(client: TestClient) -> None:
    response = client.get("/api/v1/insights/overview")
    assert response.status_code == 200
    body = response.json()
    assert body["filters"]["period"] == "30d"
    assert body["flow"]["efficiency"]["efficiency"] is None
    assert body["flow"]["efficiency"]["bottleneck_stage"] is None
    assert len(body["flow"]["stages"]) == 6
    stages = body["flow"]["stages"]
    assert all(s["workdays"] is None and s["share_of_total"] is None for s in stages)
    assert body["flow"]["predictability"]["test_vs_baseline"]["on_time_rate"] is None
    assert body["quality"]["defects"]["escape_rate"] is None
    assert body["quality"]["bad_cases"] == [] and body["delivery"]["rework_rate"] is None
    assert body["delivery"]["by_version"] == []
    assert len(body["quality"]["defects"]["stages"]) == 7
    assert len(body["collaboration"]["uat_support"]["by_category"]) == 4

    md = client.get("/api/v1/insights/overview/markdown")
    assert md.status_code == 200
    text = md.json()["markdown"]
    assert "待登记生产部署记录" in text and "样本不足" in text and "暂无数据" in text
    assert "0%" not in text


def test_markdown_content_and_api_errors(client: TestClient, db_session: Session) -> None:
    _quality_fixture(db_session)
    version = db_session.scalars(select(Version).where(Version.code == "2026.03.0")).one()
    db_session.add(
        Deployment(version_id=version.id, environment="prod", deployed_at=bj(3, 12))
    )
    db_session.commit()
    window = {"period": "custom", "start_date": "2026-02-17", "end_date": "2026-03-18"}
    resp = client.get(
        "/api/v1/insights/overview/markdown", params={**window, "version_id": version.id}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["filename"].startswith("view-b-review-")
    assert body["filename"].endswith(f"-v{version.id}.md")
    text = body["markdown"]
    for heading in (
        "# 视图 B 团队复盘摘要", "## 数据口径", "## 1. 流动与瓶颈", "## 2. 返工、缺陷与 BadCase",
        "## 3. DORA 部署返工率", "## 4. 非编码协同与 UAT 支持",
    ):
        assert heading in text
    assert "#Q1" in text and "生产部署 1 次" in text
    assert text.rstrip().endswith("本摘要仅含团队 / 版本 / 需求事项级聚合，不含任何个人排名。")

    assert client.get("/api/v1/insights/overview", params={"period": "custom"}).status_code == 422
    bad = client.get(
        "/api/v1/insights/overview",
        params={"period": "custom", "start_date": "2026-03-05", "end_date": "2026-03-01"},
    )
    assert bad.status_code == 422
    assert client.get("/api/v1/insights/overview", params={"version_id": 9999}).status_code == 404
    plain = client.get("/api/v1/insights/overview/markdown", params=window)
    assert plain.json()["filename"] == "view-b-review-2026-02-17_2026-03-18.md"
    assert client.get("/api/v1/insights/calibration-guard").status_code == 403


def test_markdown_bad_case_table(db_session: Session) -> None:
    version = add_version(db_session, "2026.03.0")
    pipe = add_req(db_session, "#9001", version, difficulty="M")
    plain = add_req(db_session, "9002", version)
    for req in (pipe, plain):
        for at in (bj(3, 10), bj(3, 12)):
            add_event(db_session, req, "reopen", "uat_test", "development", at)
    pipe.title = "含|竖线"
    db_session.add(Defect(
        requirement_id=pipe.id, version_id=version.id, stage_found="prod_7d", severity="P1",
        title="线上|问题", created_at=bj(3, 12),
    ))
    db_session.commit()
    text = render_insights_markdown(overview(db_session))
    assert "| 单号 | 标题 | 版本 | 命中原因 | 返工标签 | 缺陷摘要 |" in text
    row = next(line for line in text.splitlines() if "含\\|竖线" in line)
    assert row.startswith("| #9001 |") and "##" not in row
    assert "多次打回、线上逃逸缺陷" in row and "| — |" in row
    assert "共 1（未闭环 1 / 线上逃逸 1 / 热修 0）；[P1·线上7天] 线上\\|问题" in row
    assert any(line.startswith("| #9002 |") and "| — | — |" in line for line in text.splitlines())
    assert "难度分布（新进入/完成）：XS 0/0、S 0/0、M 0/0" in text and "未评估 0/0" in text
    assert "multi_reopen" not in text
    assert "- 按级别（新增/已闭环/未闭环）：P0 0/0/0、P1 1/0/1、P2 0/0/0、P3 0/0/0" in text


def utcnow_minus(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


def test_deployments_crud_and_csrf(client: TestClient, db_session: Session) -> None:
    v1 = add_version(db_session, "2026.03.0")
    v2 = add_version(db_session, "2026.04.0")
    created = client.post(
        "/api/v1/deployments", json={"version_id": v1.id, "note": "  上线  "}, headers=LOCAL
    )
    assert created.status_code == 201
    first = created.json()
    assert (first["environment"], first["is_unplanned_rework"]) == ("prod", False)
    assert first["note"] == "上线"
    assert first["version_code"] == "2026.03.0" and first["deployed_at"]
    blank = client.post("/api/v1/deployments", json={"version_id": v1.id, "note": "   "}).json()
    assert blank["note"] is None
    stamp = utcnow_minus(2).replace(microsecond=0)
    older = client.post("/api/v1/deployments", json={
        "version_id": v2.id, "environment": "staging", "is_unplanned_rework": True,
        "deployed_at": stamp.isoformat(),
    }).json()
    assert older["environment"] == "staging" and older["is_unplanned_rework"] is True

    listing = client.get("/api/v1/deployments").json()
    assert [d["id"] for d in listing] == [blank["id"], first["id"], older["id"]]
    only = client.get("/api/v1/deployments", params={"version_id": v2.id}).json()
    assert [d["id"] for d in only] == [older["id"]]
    assert len(client.get("/api/v1/deployments", params={"limit": 1}).json()) == 1
    assert client.get("/api/v1/deployments", params={"limit": 0}).status_code == 422
    assert client.get("/api/v1/deployments", params={"limit": 201}).status_code == 422

    def post(payload: dict[str, Any], **kw: Any) -> int:
        return client.post("/api/v1/deployments", json=payload, **kw).status_code

    assert post({"version_id": 9999}) == 404
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert post({"version_id": v1.id, "deployed_at": future}) == 422
    assert post({"version_id": v1.id, "owner": "x"}) == 422
    assert post({"version_id": v1.id}, headers=EVIL) == 403
    assert client.delete(f"/api/v1/deployments/{first['id']}", headers=EVIL).status_code == 403
    assert client.delete(f"/api/v1/deployments/{first['id']}", headers=LOCAL).status_code == 204
    assert client.delete(f"/api/v1/deployments/{first['id']}").status_code == 404


def test_bad_case_follows_requirement_across_versions(db_session: Session) -> None:
    a = add_version(db_session, "2026.03.0")
    b = add_version(db_session, "2026.04.0")
    backlog = add_version(db_session, "2026.88.0", version_kind="closed_backlog")
    req = add_req(db_session, "M1", a)
    db_session.add(Defect(
        requirement_id=req.id, version_id=a.id, stage_found="prod_7d", severity="P1",
        title="线上热修", is_hotfix=True, status="closed", created_at=bj(3, 16),
        resolved_at=bj(3, 17),
    ))
    db_session.commit()
    change_requirement_version(db_session, req, b, migrate_open_children=True)
    db_session.commit()

    def view(**kw: Any) -> tuple[int, int]:
        quality = overview(db_session, **kw).quality
        return quality.defects.escaped_count, quality.bad_case_total

    assert view() == (1, 1)
    assert view(version_id=a.id) == (1, 0)
    assert view(version_id=b.id) == (0, 1)
    moved = overview(db_session, version_id=b.id)
    item = moved.quality.bad_cases[0]
    assert item.reasons == ["prod_escape", "hotfix"]
    assert (item.defects.total, item.defects.prod_escaped_count, item.defects.hotfix_count) == (
        1, 1, 1,
    )
    assert item.defects.highlights == ["[P1·线上7天] 线上热修"]
    row = "| #M1 | 需求M1 | 2026.04.0 | 线上逃逸缺陷、热修关联 |"
    assert row in render_insights_markdown(moved)

    change_requirement_version(db_session, req, backlog, migrate_open_children=True)
    db_session.commit()
    assert view() == (1, 0)
    assert view(include_closed_backlog=True) == (1, 1)
    assert view(version_id=backlog.id) == (0, 1)

    change_requirement_version(db_session, req, None, migrate_open_children=True)
    db_session.commit()
    assert view() == (1, 1)
    assert view(version_id=a.id) == (1, 0)


def test_markdown_labels_credit_types_and_estimated_hours(db_session: Session) -> None:
    user = UserIdentity(employee_id="E2", name="协作者", shenbing_account="acct2")
    db_session.add(user)
    db_session.commit()
    for ctype in ("defect_detection", "uat_support", "clarification_risk"):
        db_session.add(CollaborationCredit(
            user_id=user.id, credit_type=ctype, weight=1.0, recorded_at=bj(3, 16),
        ))
    db_session.commit()
    text = render_insights_markdown(overview(db_session))
    assert "  - 缺陷检出：1 条" in text and "  - UAT 支持：1 条" in text
    assert "  - clarification_risk：1 条" in text
    assert "defect_detection" not in text and "  - uat_support" not in text
    assert "已完成预估工时 0 小时" in text


def test_weekly_report_counts_resolved_defects_as_closed(db_session: Session) -> None:
    version = add_version(db_session, "2026.03.0")
    req = add_req(db_session, "W1", version)
    for status, resolved in (("resolved", bj(3, 16)), ("closed", bj(3, 17)), ("open", None)):
        db_session.add(Defect(
            requirement_id=req.id, version_id=version.id, stage_found="uat_test",
            severity="P2", title=f"缺陷-{status}", status=status, created_at=bj(3, 13),
            resolved_at=resolved,
        ))
    db_session.commit()
    ctx = build_report_context(
        db_session, report_type="weekly",
        period_start=date(2026, 3, 12), period_end=date(2026, 3, 18),
    )
    assert ctx["period_delta"]["defects_resolved"] == 2
