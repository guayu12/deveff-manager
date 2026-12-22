from __future__ import annotations

import hashlib
import re
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_insights_and_deployments import add_event, add_req, add_version, bj, walk_keys

from app.core.config import get_settings
from app.core.constants import NON_FLOW_EVENT_TYPES, REWORK_TAG_LABELS_ZH
from app.core.time_utils import business_today
from app.models import CollaborationCredit, Defect, DevExPulseResponse, UatSupportItem, UserIdentity
from app.services.phase3_service import build_calibration_overview

CAL = "/api/v1/insights/calibration"
PULSE = "/api/v1/insights/devex"
PERIOD = {"period": "custom", "start_date": "2026-03-10", "end_date": "2026-03-12"}
DENIED = re.compile(r"rank|total_score|overall_score|percentile|leaderboard|grade", re.I)
LOCAL = {"Origin": "http://127.0.0.1:5173"}


def member(db: Session, code: str, active: bool = True) -> UserIdentity:
    user = UserIdentity(
        employee_id=code, name="成员" + code, shenbing_account=code, is_active=active
    )
    db.add(user)
    db.commit()
    return user


def manager(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEVEFF_DEFAULT_ROLE", "manager")
    get_settings.cache_clear()


def test_access_and_export(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = member(db_session, "A")
    member(db_session, "B")
    md = f"{CAL}/{user.id}/markdown"
    for url in (CAL, md):
        assert client.get(url).status_code == 403
        assert client.get(url, headers={"X-DevEff-Role": "manager"}).status_code == 403
    manager(monkeypatch)
    for url in (CAL, md):
        assert client.get(url).status_code == 200
    for query, status in [
        ({"user_id": 999}, 404),
        ({"version_id": 999}, 404),
        ({"period": "custom"}, 422),
        ({**PERIOD, "end_date": "9999-12-31"}, 422),
        ({**PERIOD, "end_date": "2026-03-09"}, 422),
    ]:
        assert client.get(CAL, params=query).status_code == status
    assert client.get(CAL + "/999/markdown").status_code == 404
    assert client.get(md, params={"version_id": 999}).status_code == 404
    assert client.get(md, params={"period": "custom"}).status_code == 422
    monkeypatch.setenv("DEVEFF_MANAGER_TOKEN", "test-value")
    get_settings.cache_clear()
    headers = {"X-DevEff-Manager-Token": "test-value"}
    for url in (CAL, md):
        assert client.get(url, headers={"X-DevEff-Manager-Token": "wrong"}).status_code == 403
        assert client.get(url).status_code == 403
        response = client.get(url, headers=headers, params=PERIOD)
        assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    body = client.get(md, headers=headers, params=PERIOD).json()
    assert body["filename"] == "calibration-1on1-A-2026-03-10_2026-03-12.md"
    text = body["markdown"]
    for phrase in (
        "严禁排名",
        "末位淘汰",
        "复杂度加权交付",
        "工程质量与返工控制",
        "交付节奏与可预测性",
        "非编码团队协同贡献",
        "样本不足 / 暂无数据",
        "已完成预估工时",
    ):
        assert phrase in text
    assert not DENIED.search(text) and "0%" not in text and "成员B" not in text


def test_four_dimensions(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager(monkeypatch)
    db = db_session
    owner = member(db, "Z")
    partner = member(db, "B", False)
    other = member(db, "A")
    idle = member(db, "C", False)
    v = add_version(db, "1.03.0", planned_release_date=date(2026, 3, 12))
    old = add_version(db, "1.88.0", version_kind="closed_backlog")
    at = bj(3, 10)
    for i, tier in enumerate(["XS", "S", "M", "L", "XL", None]):
        r = add_req(
            db,
            str(i),
            v,
            owner_id=owner.id,
            difficulty=tier,
            current_stage="completed",
            code_reviewer_id=partner.id,
            cross_tester_id=partner.id if i == 1 else None,
        )
        if i == 0:
            r.initial_planned_test_date = date(2026, 3, 9)
            r.planned_test_date = date(2026, 3, 11)
            add_event(db, r, "enter", "development", "uat_test", at)
            add_event(db, r, "reopen", "uat_test", "development", bj(3, 11))
            db.add(
                Defect(
                    requirement_id=r.id,
                    version_id=old.id,
                    stage_found="prod_7d",
                    title="问题",
                    is_hotfix=True,
                    created_at=at,
                )
            )
            db.add(
                CollaborationCredit(
                    user_id=partner.id,
                    credit_type="code_review",
                    weight=1.25,
                    requirement_id=r.id,
                    recorded_at=at,
                )
            )
        if i == 1:
            r.rework_tags_json = [
                {"id": str(j), "tag": t, "recorded_at": at.isoformat()}
                for j, t in enumerate(REWORK_TAG_LABELS_ZH)
            ]
        add_event(db, r, "enter", "uat_acceptance", "completed", bj(3, 12))
    add_event(db, r, "enter", "uat_acceptance", "completed", bj(3, 12, 23, 59, 59))
    for who, version, when in [(owner, old, at), (other, v, at), (owner, v, bj(3, 13))]:
        req = add_req(
            db,
            "other" + str(who.id) + version.code,
            version,
            owner_id=who.id,
            current_stage="completed",
        )
        add_event(db, req, "enter", None, "completed", when)
    active = add_req(db, "active", v, owner_id=owner.id)
    add_req(db, "archive", v, owner_id=owner.id, is_archived=True)
    for kind in NON_FLOW_EVENT_TYPES:
        add_event(db, active, kind, None, "completed", at)
    for status in ("resolved", "open"):
        db.add(
            UatSupportItem(
                version_id=v.id,
                title="支持",
                assignee_id=partner.id,
                status=status,
                resolved_at=at,
                estimated_hours=2.35,
            )
        )
    for valid, rid in [(True, None), (False, r.id)]:
        db.add(
            CollaborationCredit(
                user_id=partner.id,
                credit_type="unknown",
                is_valid=valid,
                requirement_id=rid,
                recorded_at=at,
            )
        )
    db.commit()
    params = {**PERIOD, "version_id": v.id}
    data = client.get(CAL, params=params).json()
    assert not any(DENIED.search(key) for key in walk_keys(data))
    assert [p["employee_id"] for p in data["profiles"]] == ["A", "B", "Z"]
    a, b, z = data["profiles"]
    assert a["complexity_delivery"]["weighted_delivery"] is None
    d = z["complexity_delivery"]
    assert (
        d["completed_count"],
        d["active_count"],
        d["assessed_completed_count"],
        d["unassessed_completed_count"],
    ) == (6, 1, 5, 1)
    assert d["weighted_delivery"] == 11.3
    assert [x["count"] for x in d["difficulty_breakdown"]] == [1] * 6
    assert [x["difficulty"] for x in d["high_complexity_items"]] == ["L", "XL"]
    q = z["quality_rework"]
    assert (q["first_pass_count"], q["first_pass_rate"], q["reopen_events_count"]) == (4, 0.6667, 1)
    assert list(q["rework_tag_counts"].values()) == [1] * 4
    assert q["prod_escaped_defects_count"] == q["hotfix_defects_count"] == 1
    assert [x["external_id"] for x in q["context_items"]] == ["0", "1"]
    assert b["quality_rework"]["first_pass_rate"] is None
    p = z["predictability"]
    assert p["test_vs_baseline"]["on_time_rate"] == 0 and p["plan_changed_count"] == 1
    assert p["test_vs_current_plan"]["on_time_rate"] == 1
    assert p["release_vs_version_plan"]["sample_count"] == 6
    assert p["release_vs_version_plan"]["on_time_rate"] == 1
    assert b["predictability"]["test_vs_baseline"]["on_time_rate"] is None
    c = b["collaboration"]
    assert c["credits_count"] == 1 and c["credits_weight_total"] == 1.25
    assert c["credits_by_type"][0]["label"] == "代码评审"
    assert c["uat_support_resolved_count"] == 1 and c["uat_support_resolved_hours"] == 2.4
    assert (c["reviewed_completed_count"], c["cross_tested_completed_count"]) == (6, 1)
    all_profiles = client.get(CAL, params=PERIOD).json()["profiles"]
    assert all_profiles[-1]["complexity_delivery"]["completed_count"] == 6
    assert all_profiles[1]["collaboration"]["credits_count"] == 2
    assert (
        client.get(CAL, params={**PERIOD, "include_closed_backlog": True}).json()["profiles"][-1][
            "complexity_delivery"
        ]["completed_count"]
        == 7
    )
    assert build_calibration_overview(db, user_id=idle.id).profiles[0].employee_id == "C"
    md = client.get(f"{CAL}/{owner.id}/markdown", params=params).json()
    assert md["filename"].endswith(f"-v{v.id}.md")
    assert "需求4" in md["markdown"] and "需求0" in md["markdown"]
    assert md == client.get(f"{CAL}/{owner.id}/markdown", params=params).json()


def test_devex_validation(client: TestClient) -> None:
    item = {"dimension": "review_wait", "score": 3}
    payload = {"items": [item]}
    assert (
        client.post(PULSE, json=payload, headers={"Origin": "https://example.org"}).status_code
        == 403
    )
    assert client.get(PULSE, params={"quarter": "2026-Q5"}).status_code == 422
    invalid: list[dict[str, Any]] = [
        {"items": []},
        {"items": [item, item]},
        {**payload, "quarter": "2026-4"},
        {**payload, "user_id": 1},
    ]
    for patch in [
        {"employee_id": "A"},
        {"dimension": "x"},
        {"score": 0},
        {"score": 6},
        {"score": True},
        {"comment": "x" * 501},
    ]:
        invalid.append({"items": [{**item, **patch}]})
    for data in invalid:
        assert client.post(PULSE, json=data, headers=LOCAL).status_code == 422
    today = business_today()
    quarter = f"{today.year}-Q{(today.month - 1) // 3 + 1}"
    assert client.get(PULSE).json()["quarter"] == quarter
    assert client.post(PULSE, json=payload, headers=LOCAL).json()["quarter"] == quarter


def test_devex_privacy(client: TestClient, db_session: Session) -> None:
    assert set(DevExPulseResponse.__table__.columns.keys()) == {
        "id",
        "quarter",
        "dimension",
        "score",
        "comment",
        "submitted_date",
    }
    quarter = "2022-Q3"
    comments = ["优化", "协作", "流程", "等待", "环境"]
    for n, comment in enumerate(comments, 1):
        items = [{"dimension": "review_wait", "score": n, "comment": " " + comment + " "}]
        if n == 1:
            items.append({"dimension": "test_env_stability", "score": 2, "comment": " "})
        response = client.post(PULSE, json={"quarter": quarter, "items": items}, headers=LOCAL)
        assert response.status_code == 201
        assert response.json() == {
            "quarter": quarter,
            "submitted_count": len(items),
            "submitted_date": business_today().isoformat(),
        }
        data = client.get(PULSE, params={"quarter": quarter}).json()
        assert len(data["dimensions"]) == 4 and quarter in data["available_quarters"]
        row = data["dimensions"][2]
        assert row["response_count"] == n and row["meets_threshold"] == (n >= 5)
        if n < 5:
            assert row["avg_score"] is None and row["score_distribution"] is None
            assert row["comments"] == []
    assert row["avg_score"] == 3 and row["score_distribution"] == {str(i): 1 for i in range(1, 6)}
    expected = sorted(
        comments, key=lambda c: hashlib.sha256(f"{quarter}:review_wait:{c}".encode()).hexdigest()
    )
    assert row["comments"] == expected and expected != comments
    assert data["dimensions"][1]["avg_score"] is None
    rows = list(db_session.scalars(select(DevExPulseResponse)))
    assert len(rows) == 6 and all(r.submitted_date == business_today() for r in rows)
    assert next(r.comment for r in rows if r.dimension == "test_env_stability") is None


def test_context_limit_does_not_truncate_totals(db_session: Session) -> None:
    db = db_session
    user = member(db, "D", False)
    for index in reversed(range(12)):
        req = add_req(db, f"R{index:02d}", owner_id=user.id)
        add_event(db, req, "reopen", "uat_test", "development", bj(3, 10))
    result = build_calibration_overview(db, now=bj(3, 12), user_id=user.id)
    quality = result.profiles[0].quality_rework
    assert quality.reopen_events_count == 12
    assert [r.external_id for r in quality.context_items] == [f"R{i:02d}" for i in range(10)]
