from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from conftest import ORIGIN, seed_session
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.core.constants import STAGE_ORDER, map_estimation_to_difficulty
from app.core.security import SESSION_COOKIE
from app.main import create_app
from app.models import (
    Requirement,
    RequirementStageEvent,
    ShenbingMirrorItem,
    SyncMergeCandidate,
    UserIdentity,
    Version,
)
from app.services import mirror_merge_service
from app.services.mirror_merge_service import (
    MergeConflict,
    decision_token,
    reconcile_mirror_with_workbench,
    upsert_mirror_ledger,
)
from app.services.quality_service import compute_stage_durations_hours, evaluate_stall_status
from app.services.stage_diff_service import apply_stage_transition
from app.shenbing import parser
from app.shenbing.records import ScrapedRequirement

STAMP = datetime(2026, 12, 17, 10, tzinfo=UTC)


def _update(
    db: Session, *items: ScrapedRequirement, full: bool = True, synced_at: datetime = STAMP,
) -> None:
    upsert_mirror_ledger(
        db, items, sync_run_id=None, synced_at=synced_at, can_mark_missing=full, project_scope="p1",
    )
    reconcile_mirror_with_workbench(db)
    db.commit()


def _version(row: dict) -> dict:
    return {key: row[key] for key in ("decision_token", "expected_local_row_version")}


def _queue(client: TestClient) -> list[dict]:
    return client.get("/api/v1/merge-queue").json()["items"]


def _resolve(client: TestClient, row: dict, action: str, **extra):
    return client.post(f"/api/v1/merge-queue/{row['id']}/resolve", json={
        **_version(row), "action": action, **extra,
    })


def test_terminal_sources_import_once_and_reject_conflicting_api_ids(
    db_session: Session, client: TestClient,
) -> None:
    mapping = {
        "完成": "completed", "生产部署中": "completed", "生产验收中": "completed",
        "研发中": "development",
    }
    labels = ["完成", "生产部署中", "生产验收中", "", "研发中", "未完成"]
    rows = [
        {"code": f"#{9400 + n}", "title": f"终态样本 {n}", "status": label, "stage_id": 700}
        for n, label in enumerate(labels)
    ]
    items, unmapped, total = parser.extract_items_from_xhr_payload(
        {"rows": rows, "total": len(rows)},
        {"items_path": "rows", "total_path": "total", "stage_id_mapping": {"700": "completed"}},
        mapping, {},
    )
    assert total == 6
    assert {row["raw_stage"] for row in unmapped} == {"研发中", "未完成"}

    _update(db_session, *items)
    queued = _queue(client)
    good = [row for row in queued if not row["needs_manual_stage"]]
    bad = [row for row in queued if row["needs_manual_stage"]]
    assert len(good) == 4
    assert all(row["mirror"]["mapped_stage"] == "completed" for row in good)
    assert all(row["mirror"]["is_completed_or_archived"] for row in good)

    def batch(selected: list[dict]):
        return client.post("/api/v1/merge-queue/batch-resolve", json={
            "action": "import_as_new", "candidate_ids": [row["id"] for row in selected],
            "expected_decisions": {row["id"]: _version(row) for row in selected},
        })

    assert {row["mirror"]["raw_stage"] for row in bad} == {"研发中", "未完成"}
    assert all(row["mirror"]["mapped_stage"] is None for row in bad)
    rejected = batch(queued)
    assert rejected.status_code == 409
    assert {item["external_id"] for item in rejected.json()["detail"]["offending_items"]} == {
        "#9404", "#9405",
    }
    assert not db_session.scalars(select(Requirement)).all()
    assert {row["id"] for row in _queue(client)} == {row["id"] for row in queued}

    assert batch(good).status_code == 200
    expected_pending = {row["mirror"]["external_id"] for row in bad}
    assert {row["mirror"]["external_id"] for row in _queue(client)} == expected_pending
    _update(db_session, *items)
    assert {row["mirror"]["external_id"] for row in _queue(client)} == expected_pending
    assert db_session.scalars(select(Requirement.current_stage)).all() == ["completed"] * len(good)


def test_mirror_conflict_suppression_apply_timestamps_and_scoped_missing(
    db_session: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mirror_merge_service, "utcnow", lambda: STAMP)
    req = Requirement(
        external_id="SB-101", title="本地任务", current_stage="new",
        stage_entered_at=STAMP - timedelta(hours=3),
    )
    db_session.add(req)
    db_session.commit()
    first = ScrapedRequirement(
        external_id="SB-101", title="源需求", summary="版本一", stage="uat_test",
        stage_raw="UAT测试中", project_id="p1",
    )
    other = ScrapedRequirement(
        external_id="SB-201", title="其他项目", stage="development", project_id="p2",
    )
    _update(db_session, first, other)
    assert db_session.get(Requirement, req.id).current_stage == "new"
    queue = client.get("/api/v1/merge-queue").json()
    conflict = next(row for row in queue["items"] if row["candidate_type"] == "field_conflict")
    assert conflict["diff_json"][0]["mirror_value"] == "uat_test"
    endpoint = f"/api/v1/merge-queue/{conflict['id']}/resolve"
    assert client.post(endpoint, json={
        "action": "keep_local", **_version(conflict),
    }).status_code == 200

    _update(db_session, replace(first, summary="更新正文"))
    assert client.get("/api/v1/merge-queue").json()["pending_conflict"] == 0
    assert db_session.scalar(select(ShenbingMirrorItem).where(
        ShenbingMirrorItem.external_id == first.external_id
    )).summary == "更新正文"

    change = replace(first, stage="development", stage_raw="代码评审中", activity_logs=[{
        "to_stage": "development", "occurred_at": "2026-12-17T08:29:20+00:00",
    }])
    _update(db_session, change, full=False)
    row = client.get("/api/v1/merge-queue").json()
    assert row["pending_conflict"] == 1
    confined = next(item for item in row["items"] if item["candidate_type"] == "field_conflict")
    assert client.post(endpoint, json={
        "action": "apply_mirror", **_version(confined),
        "selected_fields": ["current_stage"],
    }).status_code == 200
    db_session.expire_all()
    assert db_session.get(Requirement, req.id).current_stage == "development"
    event = db_session.scalar(select(RequirementStageEvent).where(
        RequirementStageEvent.requirement_id == req.id,
        RequirementStageEvent.event_type == "enter",
    ))
    assert event.occurred_at.replace(tzinfo=UTC).isoformat() == "2026-12-17T08:29:20+00:00"

    decoy = replace(first, external_id="SB-102")
    _update(db_session, decoy, full=False)
    assert client.get("/api/v1/merge-queue").json()["pending_missing"] == 0
    _update(db_session, decoy)
    assert client.get("/api/v1/merge-queue").json()["pending_missing"] == 1
    assert db_session.get(Requirement, req.id) is not None
    assert db_session.scalar(select(ShenbingMirrorItem).where(
        ShenbingMirrorItem.external_id == "SB-201",
    )).sync_state == "active"


def test_create_version_create_local_link_and_preserve_history(
    db_session: Session, client: TestClient,
) -> None:
    version = client.post("/api/v1/versions", json={"code": "v3", "name": "新版"})
    assert version.status_code == 201
    created = client.post("/api/v1/requirements", json={
        "title": "本地验证", "current_stage": "new", "difficulty": "M",
        "version_id": version.json()["id"], "planned_start_date": "2026-12-16",
    })
    assert created.status_code == 201
    local = created.json()
    assert local["local_code"] == local["external_id"] == "LOC-0001"
    rid = local["id"]
    defect = client.post(f"/api/v1/requirements/{rid}/defects", json={
        "title": "用例失败", "severity": "P2", "stage_found": "cross_test",
    })
    assert defect.status_code == 201
    uat = client.post("/api/v1/uat-support", json={
        "title": "联调准备", "category": "env_setup", "requirement_id": rid,
        "version_id": version.json()["id"],
    })
    assert uat.status_code == 201
    original = client.get(f"/api/v1/requirements/{rid}/timeline").json()
    _update(db_session, ScrapedRequirement(
        external_id="#9006", title="神兵标题", stage="uat_test", stage_raw="UAT测试中",
    ))
    mirrors = client.get("/api/v1/mirror-items?linked_status=unlinked&q=9006").json()
    assert len(mirrors) == 1
    linked = client.post(f"/api/v1/requirements/{rid}/link-shenbing", json={
        "mirror_item_id": mirrors[0]["id"],
        "expected_mirror_signature": mirrors[0]["revision"],
        "expected_row_version": local["row_version"],
    })
    assert linked.status_code == 200
    item = linked.json()
    assert item["external_id"] == "#9006" and item["local_code"] == "LOC-0001"
    assert item["difficulty"] == "M" and item["planned_start_date"] == "2026-12-16"
    assert item["current_stage"] == "new" and item["mirror_summary"]["has_pending_conflict"]
    latest = client.get(f"/api/v1/requirements/{rid}/timeline").json()
    for key in ("defects", "events"):
        assert latest[key] and latest[key] == original[key]
    before_uat = original["uat_support_items"][0]
    after_uat = latest["uat_support_items"][0]
    assert after_uat == {**before_uat, "requirement_code": "#9006"}
    second = client.post("/api/v1/requirements", json={"title": "第二项"})
    assert second.json()["local_code"] == "LOC-0002"
    assert client.get("/api/v1/requirements?q=LOC-0001").json()[0]["id"] == rid


def test_batch_import_ignoring_and_unknown_stage_are_atomic(
    db_session: Session, client: TestClient,
) -> None:
    items = [
        ScrapedRequirement(external_id="SB-1", title="可映射", stage="new"),
        ScrapedRequirement(external_id="SB-2", title="未知阶段", stage=None),
    ]
    _update(db_session, *items)
    queue = client.get("/api/v1/merge-queue").json()
    ids = [row["id"] for row in reversed(queue["items"])]
    batch = client.post("/api/v1/merge-queue/batch-resolve", json={
        "action": "import_as_new", "candidate_ids": ids,
        "expected_decisions": {row["id"]: _version(row) for row in queue["items"]},
    })
    assert batch.status_code == 409
    assert db_session.scalar(select(Requirement.id)) is None
    for row in queue["items"]:
        result = client.post(f"/api/v1/merge-queue/{row['id']}/resolve", json={
            "action": "import_as_new" if row["mirror"]["mapped_stage"] else "ignore",
            **_version(row),
        })
        assert result.status_code == 200
    _update(db_session, *items)
    assert client.get("/api/v1/merge-queue").json()["pending_total"] == 0
    assert len(client.get("/api/v1/mirror-items?linked_status=ignored").json()) == 1


def test_link_and_explicit_adoption_record_one_trusted_first_test_per_requirement(
    db_session: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_at = STAMP - timedelta(hours=3)
    confirmed_at = STAMP + timedelta(minutes=10)
    source_at = STAMP - timedelta(minutes=20)
    monkeypatch.setattr(mirror_merge_service, "utcnow", lambda: created_at)
    version = Version(code="1.63.0", name="可信首提合成版本", status="active")
    db_session.add(version)
    db_session.commit()
    codes = ("#1631", "#1632", "#1633", "#1634")
    plan = "2026-12-17"
    sources = [
        ScrapedRequirement(code, f"来源样本 {code}", "development", stage_raw="研发中")
        for code in codes
    ]
    initial = {}
    for code in codes:
        response = client.post("/api/v1/requirements", json={
            "title": f"本地样本 {code}", "current_stage": "development",
            "version_id": version.id, "planned_test_date": plan,
        })
        assert response.status_code == 201, response.text
        initial[code] = response.json()
        assert initial[code]["row_version"] == 1
    _update(db_session, *sources, synced_at=STAMP - timedelta(hours=1))
    handoffs = [
        replace(item, stage="uat_test", stage_raw="UAT测试中", activity_logs=(
            [{"from_stage": "development", "to_stage": "uat_test",
              "occurred_at": source_at.isoformat()}] if item.external_id != "#1634" else None
        ))
        for item in sources
    ]
    _update(db_session, *handoffs)
    monkeypatch.setattr(mirror_merge_service, "utcnow", lambda: confirmed_at)

    def timeline(code: str) -> dict:
        response = client.get(f"/api/v1/requirements/{initial[code]['id']}/timeline")
        assert response.status_code == 200
        return response.json()

    rows = {row["mirror"]["external_id"]: row for row in _queue(client)}
    local = initial["#1631"]
    mirror = rows["#1631"]["mirror"]
    direct = client.post(f"/api/v1/requirements/{local['id']}/link-shenbing", json={
        "mirror_item_id": mirror["id"], "expected_mirror_signature": mirror["revision"],
        "expected_row_version": local["row_version"], "apply_mirror_fields": ["current_stage"],
    })
    assert direct.status_code == 200, direct.text

    for code in ("#1632", "#1633", "#1634"):
        response = _resolve(
            client, rows[code], "link_existing", target_requirement_id=initial[code]["id"],
            expected_target_row_version=initial[code]["row_version"],
            apply_fields=[] if code == "#1633" else ["current_stage"],
        )
        assert response.status_code == 200, response.text
    linked_only = timeline("#1633")
    assert linked_only["requirement"]["current_stage"] == "development"
    assert linked_only["requirement"]["actual_test_at"] is None
    assert linked_only["requirement"]["row_version"] == 2
    assert [(event["event_type"], event["source"]) for event in linked_only["events"]] == [
        ("enter", "manual"),
    ]
    refreshed, = _queue(client)
    assert refreshed["mirror"]["external_id"] == "#1633"
    assert refreshed["expected_local_row_version"] == 2
    applied = _resolve(client, refreshed, "apply_mirror", selected_fields=["current_stage"])
    assert applied.status_code == 200, applied.text
    assert not _queue(client)

    actual_stamp = "2026-12-17T09:40:00Z"
    observed_stamp = "2026-12-17T10:10:00Z"
    results = {}
    for code in codes:
        data = timeline(code)
        req = data["requirement"]
        results[code] = (req["actual_test_at"], req["test_schedule"]["status"])
        assert req["row_version"] == (3 if code == "#1633" else 2)
        assert (req["current_stage"], req["version_id"], req["planned_test_date"]) == (
            "uat_test", version.id, plan,
        )
        initial_event, exit_event, enter_event = data["events"]
        assert initial_event["source"] == "manual" and initial_event["to_stage"] == "development"
        assert initial_event["occurred_at"] == "2026-12-17T07:00:00Z"
        assert [exit_event["event_type"], enter_event["event_type"]] == ["exit", "enter"]
        for event in (exit_event, enter_event):
            assert (event["from_stage"], event["to_stage"], event["source"]) == (
                "development", "uat_test", "shenbing_diff",
            )
            assert event["data_confidence"] == "confirmed"
            assert event["observed_at"] == observed_stamp
            assert event["occurred_at"] == (observed_stamp if code == "#1634" else actual_stamp)
            assert event["source_occurred_at"] == (None if code == "#1634" else actual_stamp)
    report = client.get("/api/v1/insights/overview", params={
        "period": "custom", "start_date": "2026-12-01", "end_date": "2026-12-31",
        "version_id": version.id,
    })
    assert report.status_code == 200
    stat = report.json()["flow"]["predictability"]["test_vs_current_plan"]
    counts = tuple(stat[key] for key in ("population_count", "sample_count", "on_time_count"))
    assert results == {
        "#1631": (actual_stamp, "on_time"), "#1632": (actual_stamp, "on_time"),
        "#1633": (actual_stamp, "on_time"), "#1634": (None, "unrecorded"),
    }, (results, counts)
    assert counts == (3, 3, 3)


def test_unmapped_item_can_link_without_applying_fields(
    db_session: Session, client: TestClient,
) -> None:
    local = client.post("/api/v1/requirements", json={"title": "本地任务"}).json()
    _update(db_session, ScrapedRequirement(
        "#9214", "来源阶段未知", None, stage_raw="未知", version_code="v2",
    ))
    new, = _queue(client)
    assert new["needs_manual_stage"] and "尚未映射" in new["stage_review_reason"]
    assert _resolve(client, new, "import_as_new").status_code == 409
    assert _resolve(client, new, "link_existing", target_requirement_id=local["id"],
                    expected_target_row_version=local["row_version"]).status_code == 200
    conflict, = _queue(client)
    assert {row["field"] for row in conflict["diff_json"]} == {
        "version_code", "needs_manual_stage",
    }
    blocked = _resolve(client, conflict, "apply_mirror", selected_fields=["version_code"])
    assert blocked.status_code == 409
    detail = client.get(f"/api/v1/requirements/{local['id']}").json()
    assert detail["version_id"] is None and detail["mirror_summary"]["has_pending_conflict"]


@pytest.mark.parametrize(("raw_time", "ambiguous"), [
    ("2026-12-10T01:00:00+00:00", False),
    ("2026-12-18T01:00:00+00:00", False),
    ("2026-12-17T10:00:00+00:00", True),
])
def test_old_and_future_dynamic_times_do_not_distort_stage_hours(
    db_session: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch,
    raw_time: str, ambiguous: bool,
) -> None:
    confirmed = STAMP + timedelta(minutes=12)
    monkeypatch.setattr(mirror_merge_service, "utcnow", lambda: confirmed)
    initial = STAMP - timedelta(hours=2)
    req = Requirement(
        external_id="#9004", title="本地需求", current_stage="new", stage_entered_at=initial,
    )
    db_session.add(req)
    db_session.flush()
    db_session.add(RequirementStageEvent(
        requirement_id=req.id, to_stage="new", event_type="enter",
        occurred_at=initial, observed_at=initial,
    ))
    apply_stage_transition(
        db_session, req, "development", source="manual", occurred_at=STAMP, observed_at=STAMP,
    )
    db_session.commit()
    activities = [{"to_stage": "uat_test", "occurred_at": raw_time}]
    if ambiguous:
        activities.append({"to_stage": "uat_test", "occurred_at": "2026-12-16T01:00:00+00:00"})
    _update(db_session, ScrapedRequirement(
        external_id="#9004", title="镜像需求", stage="uat_test", stage_raw="UAT测试中",
        activity_logs=activities,
    ))
    item, = _queue(client)
    assert "按确认时间生效" in item["diff_json"][0]["activity_time_note"]
    applied = _resolve(client, item, "apply_mirror", selected_fields=["current_stage"])
    assert applied.status_code == 200, applied.text
    db_session.expire_all()
    events = list(db_session.scalars(select(RequirementStageEvent).order_by(
        RequirementStageEvent.id
    )))
    assert [event.occurred_at for event in events] == sorted(event.occurred_at for event in events)
    assert events[-1].occurred_at.replace(tzinfo=UTC) == confirmed
    assert events[-1].source_occurred_at.replace(tzinfo=UTC).isoformat() == raw_time
    before = compute_stage_durations_hours(req, events, now=confirmed)
    after = compute_stage_durations_hours(req, events, now=confirmed + timedelta(hours=1))
    assert after["uat_test"] - before["uat_test"] == 1
    assert after["development"] == before["development"] == 0.2
    assert evaluate_stall_status(req, now=confirmed) == (False, None, 0.0)
    assert req.reopen_count == 0
    assert req.actual_test_at is None


@pytest.mark.parametrize("action", ["import_as_new", "link_existing"])
def test_import_and_link_use_stage_timeline_guard(
    db_session: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch, action: str,
) -> None:
    monkeypatch.setattr(mirror_merge_service, "utcnow", lambda: STAMP)
    current = client.post("/api/v1/requirements", json={
        "title": "本地", "current_stage": "new",
    })
    target = current.json()
    raw_time = "2027-01-01T01:00:00+00:00"
    _update(db_session, ScrapedRequirement(
        external_id="#9008", title="源", stage="uat_test", stage_raw="UAT测试中",
        activity_logs=[{"to_stage": "uat_test", "occurred_at": raw_time}],
    ))
    item, = _queue(client)
    if action == "link_existing":
        # Keep the fixture's confirmation time after the local initial event.
        confirmed = datetime.fromisoformat(target["stage_entered_at"]) + timedelta(minutes=1)
        monkeypatch.setattr(mirror_merge_service, "utcnow", lambda: confirmed)
        result = _resolve(
            client, item, action, target_requirement_id=target["id"],
            expected_target_row_version=target["row_version"], apply_fields=["current_stage"],
        )
    else:
        result = _resolve(client, item, action)
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["requirement_id"] == body["local"]["id"]
    assert "raw_json" not in body["mirror"]
    evidence = db_session.scalar(select(RequirementStageEvent).where(
        RequirementStageEvent.requirement_id == body["requirement_id"],
        RequirementStageEvent.to_stage == "uat_test",
        RequirementStageEvent.event_type == "enter",
    ))
    assert evidence.source_occurred_at.replace(tzinfo=UTC).isoformat() == raw_time
    assert evidence.occurred_at < evidence.source_occurred_at


def test_stale_local_decisions_and_duplicate_batch_are_rejected_atomically(
    db_session: Session, client: TestClient,
) -> None:
    reqs = [Requirement(external_id=key, title=key, current_stage="new", row_version=2)
            for key in ("#9004", "#9005")]
    db_session.add_all(reqs)
    db_session.commit()
    _update(db_session, *(ScrapedRequirement(
        external_id=req.external_id, title=req.title, stage="uat_test",
    ) for req in reqs))
    first, stale = _queue(client)
    req_url = f"/api/v1/requirements/{stale['requirement_id']}"
    advanced = client.patch(req_url, json={
        "current_stage": "development", "expected_row_version": 2,
    })
    assert advanced.status_code == 200 and advanced.json()["row_version"] == 3
    single = _resolve(client, stale, "apply_mirror", selected_fields=["current_stage"])
    assert single.status_code == 409 and single.json()["detail"]["candidate_ids"] == [stale["id"]]
    version_map = {row["id"]: _version(row) for row in (first, stale)}
    for ids in ([first["id"], stale["id"]], [first["id"], first["id"]]):
        result = client.post("/api/v1/merge-queue/batch-resolve", json={
            "action": "keep_local", "candidate_ids": ids, "expected_decisions": version_map,
        })
        assert result.status_code == 409
        assert result.json()["detail"]["candidate_ids"] == [ids[1]]
        assert {r["id"] for r in _queue(client)} == set(version_map)
    assert client.get(req_url).json()["current_stage"] == "development"
    assert client.get(req_url).json()["row_version"] == 3
    assert client.post(f"/api/v1/merge-queue/{stale['id']}/resolve", json={
        "action": "keep_local",
    }).status_code == 422


def test_payload_revision_sparse_rows_same_number_and_search(
    db_session: Session, client: TestClient,
) -> None:
    source = ScrapedRequirement(
        external_id="#9005", title="  密码校验  ", summary="pwd=sample & Token field",
        stage="development", project_id="p1", source_internal_id="481515",
        owner_account="dev", owner_name="开发", version_code="V1",
        planned_start_date=date(2026, 12, 12), source_url="https://s.example/issue",
        raw_json={"title": "  密码校验  ", "description": "pwd=sample & Token field"},
    )
    _update(db_session, source)
    item, = _queue(client)
    assert item["mirror"]["external_id"] == "#9005" and "source_internal_id" not in item["mirror"]
    assert item["mirror"]["title"] == source.title and item["mirror"]["summary"] == source.summary
    raw = client.get("/api/v1/merge-queue?include_raw=true").json()["items"][0]["mirror"]
    assert "raw_json" not in item["mirror"] and raw["raw_json"] == source.raw_json
    _update(db_session, ScrapedRequirement(
        external_id=source.external_id, title="源标题更新", stage=source.stage,
    ))
    item_stale = _resolve(client, item, "import_as_new")
    assert item_stale.status_code == 409
    linked = client.post("/api/v1/requirements", json={"title": "待分配任务"}).json()
    assert client.get("/api/v1/requirements?q=LOC-0001&unassigned_only=true").json()[0]["id"] == (
        linked["id"]
    )
    stale = client.post(f"/api/v1/requirements/{linked['id']}/link-shenbing", json={
        "mirror_item_id": item["mirror"]["id"],
        "expected_mirror_signature": item["mirror"]["revision"],
    })
    assert stale.status_code == 409
    db_session.expire_all()
    mirror = db_session.scalar(select(ShenbingMirrorItem))
    assert mirror.source_internal_id == "481515" and mirror.project_id == "p1"
    assert (mirror.owner_account, mirror.owner_name, mirror.version_code, mirror.source_url) == (
        "dev", "开发", "V1", "https://s.example/issue",
    )
    assert mirror.planned_start_date == date(2026, 12, 12)
    for items in ((replace(source, project_id="p2"),), (source, source)):
        with pytest.raises(MergeConflict):
            _update(db_session, *items)
        db_session.rollback()
    assert db_session.scalar(select(ShenbingMirrorItem)).project_id == "p1"


def test_schedule_validation_and_import_do_not_release_shared_version(
    db_session: Session, client: TestClient,
) -> None:
    version = Version(code="V1", name="V1", status="active")
    owner = UserIdentity(name="开发", employee_id="D-1", shenbing_account="dev")
    db_session.add_all([version, owner])
    db_session.flush()
    existing = Requirement(
        external_id="#0001", title="原在研任务", current_stage="development",
        version_id=version.id, owner_id=owner.id,
    )
    db_session.add(existing)
    db_session.commit()
    new_mirror = ScrapedRequirement(
        external_id="#0002", title="新项", stage="development", version_code="V1",
        version_status="released", planned_test_date=date(2026, 12, 18),
    )
    _update(db_session, new_mirror)
    item, = _queue(client)
    imported = _resolve(client, item, "import_as_new")
    assert imported.status_code == 200
    db_session.expire_all()
    assert db_session.get(Version, version.id).status == "active"
    workbench = client.get("/api/v1/workbench/workload").json()
    assert any(row["external_id"] == existing.external_id
               for card in workbench["developers"] for row in card["active_requirements"])
    rid = imported.json()["requirement_id"]
    changed = client.patch(f"/api/v1/requirements/{rid}", json={
        "owner_id": owner.id, "version_id": None, "expected_row_version": 1,
    })
    assert changed.json()["owner_id"] == owner.id and changed.json()["version_id"] is None
    assert client.post("/api/v1/requirements", json={
        "title": "非法计划", "planned_start_date": "2026-12-18",
        "planned_test_date": "2026-12-17",
    }).status_code == 422
    assert client.patch(f"/api/v1/requirements/{rid}", json={
        "planned_start_date": "2026-12-19",
    }).status_code == 422
    assert client.patch(f"/api/v1/requirements/{rid}", json={
        "planned_release_date": "2026-12-17",
    }).status_code == 422
    prior, = _queue(client)
    new_mirror = replace(new_mirror, due_date=date(2026, 12, 17))
    _update(db_session, new_mirror)
    item, = _queue(client)
    assert item["mirror"]["due_date"] == "2026-12-17"
    assert "planned_release_date" not in item["mirror"]
    assert item["diff_json"] == prior["diff_json"]
    _update(db_session, replace(new_mirror, planned_start_date=date(2026, 12, 19)))
    item, = _queue(client)
    invalid = _resolve(client, item, "apply_mirror", selected_fields=["planned_start_date"])
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["offending_items"] == [{
        "candidate_id": item["id"], "external_id": "#0002", "title": "新项",
        "reason": "计划开始 2026-12-19 晚于 计划提测 2026-12-18",
    }]


@pytest.mark.parametrize("bad_indices", [(0,), (0, 2)])
def test_batch_validation_returns_fastapi_field_locations(
    bad_indices: tuple[int, ...], db_session: Session, client: TestClient,
) -> None:
    _update(db_session, *(
        ScrapedRequirement(f"#{9350 + index}", f"批量样本 {index}", "development")
        for index in range(3)
    ))
    rows = _queue(client)
    decisions = {row["id"]: _version(row) for row in rows}
    decisions[rows[0]["id"]]["decision_token"] = "short"
    if len(bad_indices) == 2:
        decisions[rows[2]["id"]]["expected_local_row_version"] = "invalid-version"
    endpoint = "/api/v1/merge-queue/batch-resolve"
    payload = {
        "action": "import_as_new", "candidate_ids": [row["id"] for row in rows],
        "expected_decisions": decisions,
    }
    rejected = client.post(endpoint, json=payload)
    assert rejected.status_code == 422
    locations = {tuple(error["loc"]) for error in rejected.json()["detail"]}
    expected = {("body", "expected_decisions", str(rows[0]["id"]), "decision_token")}
    if len(bad_indices) == 2:
        expected.add((
            "body", "expected_decisions", str(rows[2]["id"]), "expected_local_row_version",
        ))
    assert locations == expected

    invalid_index = client.post(endpoint, json={
        **payload, "candidate_ids": [rows[0]["id"], "invalid-id", rows[2]["id"]],
        "expected_decisions": {row["id"]: _version(row) for row in rows},
    })
    assert invalid_index.status_code == 422
    assert invalid_index.json()["detail"][0]["loc"] == ["body", "candidate_ids", 1]
    assert not db_session.scalars(select(Requirement)).all()
    assert len(_queue(client)) == 3


def test_single_merge_validates_path_and_handles_oversized_id(client: TestClient) -> None:
    payload = {
        "action": "import_as_new", "decision_token": "a" * 64, "expected_local_row_version": None,
    }
    endpoint = "/api/v1/merge-queue/{}/resolve"
    invalid = client.post(endpoint.format("invalid"), json=payload)
    assert invalid.status_code == 422
    assert invalid.json()["detail"][0]["loc"] == ["path", "candidate_id"]
    assert client.post(endpoint.format(2**63), json=payload).status_code == 404


def test_mixed_batch_import_skips_bad_dates_and_reconciles_when_source_is_fixed(
    db_session: Session, client: TestClient,
) -> None:
    start, test, later = (date(2026, 12, day) for day in (15, 17, 21))
    clean = [
        ScrapedRequirement(
            f"#{number}", f"导入样本 {number}", "uat_test", stage_raw="UAT测试中",
            version_code="1.52.0", planned_start_date=start, planned_test_date=test,
        )
        for number in range(9201, 9204)
    ]
    wrong = replace(
        clean[0], external_id="#9204", title="开始和提测乱序", planned_start_date=later,
    )
    historical = replace(
        clean[1], external_id="#9205", title="已上线日期乱序", stage="completed",
        stage_raw="完成", planned_start_date=later, planned_test_date=test,
        is_completed_or_archived=True, source_done_at=STAMP,
    )
    _update(db_session, *clean, wrong, historical)
    items = _queue(client)
    indexed = {row["mirror"]["external_id"]: row for row in items}
    dirty = indexed[wrong.external_id]
    plan_warning = dirty["mirror"]["plan_date_warning"]
    assert plan_warning.count("晚于") == 1
    assert "计划开始 2026-12-21 晚于 计划提测 2026-12-17" in plan_warning
    batch_url = "/api/v1/merge-queue/batch-resolve"
    payload = {
        "action": "import_as_new", "candidate_ids": [row["id"] for row in items],
        "expected_decisions": {row["id"]: _version(row) for row in items},
    }
    stale = client.post(batch_url, json={
        **payload, "expected_decisions": {
            **payload["expected_decisions"], dirty["id"]: {
                **_version(dirty), "decision_token": "0" * 64,
            },
        },
    })
    assert stale.status_code == 409
    assert stale.json()["detail"]["offending_items"][0]["external_id"] == wrong.external_id
    malformed = client.post(batch_url, json={**payload, "action": "not_supported"})
    assert malformed.status_code == 422
    assert malformed.json()["detail"][0]["loc"] == ["body", "action"]
    bad_json = client.post(
        batch_url, content="{", headers={"Content-Type": "application/json"},
    )
    assert bad_json.status_code == 422
    assert bad_json.json()["detail"][0]["type"] == "json_invalid"
    invalid_filter = client.get("/api/v1/merge-queue", params={"status": "invalid"})
    assert invalid_filter.status_code == 422
    assert invalid_filter.json()["detail"][0]["loc"] == ["query", "status"]
    response = client.post(batch_url, json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["resolved_count"] == 5
    assert {row["external_id"]: row["warning"] for row in
            response.json()["plan_dates_skipped_items"]} == {
        item.external_id: indexed[item.external_id]["mirror"]["plan_date_warning"]
        for item in (wrong, historical)
    }
    _update(db_session, *clean, wrong, historical)
    assert _queue(client) == []
    imported = {req.external_id: req for req in db_session.scalars(select(Requirement))}
    assert imported[clean[0].external_id].planned_test_date == test
    historical_req = imported[historical.external_id]
    assert historical_req.actual_release_date == STAMP.date()
    assert historical_req.stage_events[0].source_occurred_at.replace(tzinfo=UTC) == STAMP
    assert historical_req.planned_start_date is None
    req = imported[wrong.external_id]
    assert req.planned_start_date is None and req.planned_test_date is None
    detail = client.get(f"/api/v1/requirements/{req.id}").json()
    assert detail["mirror_summary"]["plan_date_warning"] == plan_warning
    _update(db_session, replace(wrong, planned_start_date=start), full=False)
    fixed, = _queue(client)
    assert fixed["mirror"]["plan_date_warning"] is None
    assert {diff["field"] for diff in fixed["diff_json"]} == {
        "planned_start_date", "planned_test_date",
    }


def test_dirty_dates_single_import_and_explicit_link_validation(
    db_session: Session, client: TestClient,
) -> None:
    source = ScrapedRequirement(
        "#9210", "日期倒置", "development", planned_start_date=date(2026, 12, 21),
        planned_test_date=date(2026, 12, 17),
    )
    _update(db_session, source, replace(source, external_id="#9211"))
    candidate, other = sorted(_queue(client), key=lambda item: item["mirror"]["external_id"])
    imported = _resolve(client, candidate, "import_as_new")
    assert imported.status_code == 200
    assert imported.json()["plan_date_skipped_warning"] == candidate["mirror"]["plan_date_warning"]
    local = client.post("/api/v1/requirements", json={"title": "本地联测项"}).json()
    decision = {"target_requirement_id": local["id"], "expected_target_row_version": 1}
    invalid = _resolve(client, other, "link_existing", **decision,
                       apply_fields=["planned_start_date", "planned_test_date"])
    assert invalid.status_code == 422
    highlight = invalid.json()["detail"]["offending_items"][0]
    assert highlight["external_id"] == "#9211" and "晚于" in highlight["reason"]
    linked = _resolve(client, other, "link_existing", **decision)
    assert linked.status_code == 200
    assert "plan_date_skipped_warning" not in linked.json()


@pytest.mark.parametrize("source_stage", ["uat_test", "development", "completed"])
def test_business_acceptance_only_suppresses_shared_uat_stage(
    db_session: Session, client: TestClient, source_stage: str,
) -> None:
    req = Requirement(external_id="#9212", title="本地业务验收", current_stage="uat_acceptance")
    db_session.add(req)
    db_session.commit()
    _update(db_session, ScrapedRequirement(
        "#9212", "来源卡片", source_stage, is_completed_or_archived=source_stage == "completed",
    ))
    rows = _queue(client)
    if source_stage == "uat_test":
        assert rows == []
    else:
        row, = rows
        assert [diff["mirror_value"] for diff in row["diff_json"]] == [source_stage]


def test_activity_error_leaves_equal_and_compatible_stages_out_of_queue(
    db_session: Session, client: TestClient,
) -> None:
    stages = [(stage, stage) for stage in STAGE_ORDER]
    stages.append(("uat_test", "uat_acceptance"))
    sources = [
        ScrapedRequirement(f"#{9310 + i}", "动态待补", source_stage,
                           is_completed_or_archived=source_stage == "completed",
                           activity_sync_error="ACTIVITY_FETCH_FAILED")
        for i, (source_stage, _) in enumerate(stages)
    ]
    db_session.add_all([
        Requirement(external_id=source.external_id, title=source.title, current_stage=local_stage)
        for source, (_, local_stage) in zip(sources, stages, strict=True)
    ])
    db_session.commit()
    _update(db_session, *sources)
    assert _queue(client) == []
    archived_source = sources[0]
    req = db_session.scalars(select(Requirement).where(
        Requirement.external_id == archived_source.external_id,
    )).one()
    req.is_archived = True
    db_session.commit()
    _update(db_session, archived_source, full=False)
    review, = _queue(client)
    assert review["needs_manual_stage"] and "本地已归档" in review["stage_review_reason"]


@pytest.mark.parametrize("activity_error", [None, "ACTIVITY_FETCH_FAILED"], ids=["empty", "failed"])
def test_r12b_archived_return_blocks_batch_before_any_business_changes(
    db_session: Session, db_engine: Engine, client: TestClient, activity_error: str | None,
) -> None:
    archived = ScrapedRequirement("#9901", "归档恢复样本", "development", project_id="p1")
    normal = replace(archived, external_id="#9902", title="正常前进样本")
    _update(db_session, archived, normal)
    for row in _queue(client):
        assert _resolve(client, row, "import_as_new").status_code == 200
    _update(db_session, normal)
    missing, = _queue(client)
    assert (missing["candidate_type"], missing["mirror"]["external_id"]) == (
        "missing_from_source", "#9901",
    )
    assert _resolve(client, missing, "archive_local").status_code == 200
    assert _queue(client) == []

    _update(
        db_session,
        replace(
            archived, stage="new", activity_logs=[] if activity_error is None else None,
            activity_checked=activity_error is None, activity_sync_error=activity_error,
        ),
        replace(normal, stage="uat_test"),
    )
    rows = _queue(client)
    restored, regular = sorted(rows, key=lambda row: row["mirror"]["external_id"])

    def snapshot(row: dict) -> tuple[tuple[str, bool, int, int], list[dict]]:
        response = client.get(f"/api/v1/requirements/{row['requirement_id']}/timeline")
        assert response.status_code == 200
        with Session(db_engine) as check:
            req = check.get(Requirement, row["requirement_id"])
            assert req is not None
            state = (req.current_stage, req.is_archived, req.row_version, req.reopen_count)
        return state, response.json()["events"]

    archived_before, normal_before = snapshot(restored), snapshot(regular)
    assert archived_before[0] == ("development", True, 2, 0)
    assert normal_before[0] == ("development", False, 1, 0)
    failed = client.post("/api/v1/merge-queue/batch-resolve", json={
        "action": "apply_mirror",
        "candidate_ids": [regular["id"], restored["id"]],
        "expected_decisions": {row["id"]: _version(row) for row in rows},
    })
    assert failed.status_code == 409, failed.text
    detail = failed.json()["detail"]
    assert detail["candidate_ids"] == [restored["id"]]
    item, = detail["offending_items"]
    assert item["external_id"] == "#9901"
    assert restored["needs_manual_stage"]
    assert restored["stage_review_reason"] == "本地已归档，神兵仍处于活动状态。"
    assert [row["field"] for row in restored["diff_json"]] == [
        "current_stage", "needs_manual_stage",
    ]
    assert not regular["needs_manual_stage"] and regular["stage_review_reason"] is None
    assert _queue(client) == rows
    assert snapshot(restored) == archived_before
    assert snapshot(regular) == normal_before

    adopted = _resolve(client, regular, "apply_mirror", selected_fields=["current_stage"])
    assert adopted.status_code == 200, adopted.text
    assert _queue(client) == [restored]
    assert snapshot(restored) == archived_before
    normal_after, events = snapshot(regular)
    assert normal_after == ("uat_test", False, 2, 0)
    assert [event["event_type"] for event in events if event not in normal_before[1]] == [
        "exit", "enter",
    ]


@pytest.mark.parametrize("has_done_date", [False, True])
def test_historical_done_baseline_and_late_append_only_evidence(
    db_session: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch, has_done_date: bool,
) -> None:
    monkeypatch.setattr(mirror_merge_service, "utcnow", lambda: STAMP)
    done = datetime(2024, 2, 3, 1, 7, 5, tzinfo=UTC)
    source = ScrapedRequirement(
        "#9001", "合成历史完成卡", "completed", stage_raw="完成", version_code="1.48.0",
        is_completed_or_archived=True, source_done_at=done if has_done_date else None,
        due_date=date(2026, 12, 31),
    )
    _update(db_session, source)
    response = _resolve(client, _queue(client)[0], "import_as_new")
    assert response.status_code == 200
    rid = response.json()["requirement_id"]
    baseline = db_session.scalar(select(RequirementStageEvent).where(
        RequirementStageEvent.requirement_id == rid,
    ))
    assert baseline.event_type == "baseline_import"
    before = baseline.id, baseline.occurred_at, baseline.source_occurred_at
    assert baseline.occurred_at.replace(tzinfo=UTC) == STAMP
    assert db_session.get(Requirement, rid).actual_release_date == (
        done.date() if has_done_date else None
    )
    latest = replace(source, activity_logs=[{
        "raw_to_stage": "完成", "to_stage": "completed", "occurred_at": done.isoformat(),
    }])
    for _ in range(2):
        _update(db_session, latest)
    events = list(db_session.scalars(select(RequirementStageEvent).where(
        RequirementStageEvent.requirement_id == rid,
    ).order_by(RequirementStageEvent.id)))
    assert [event.event_type for event in events] == ["baseline_import", "evidence_backfill"]
    assert (events[0].id, events[0].occurred_at, events[0].source_occurred_at) == before
    assert events[1].source_occurred_at.replace(tzinfo=UTC) == done
    assert db_session.get(Requirement, rid).actual_release_date == (
        done.date() if has_done_date else None
    )
    assert {event.event_type for event in events} == {"baseline_import", "evidence_backfill"}


def test_atomic_owner_manual_stage_and_checked_mirror_revisions(
    db_session: Session, client: TestClient,
) -> None:
    created = client.post("/api/v1/requirements", json={
        "title": "本地计划", "current_stage": "development", "planned_start_date": "2026-12-18",
    }).json()
    assert created["local_schedule_override"] is True
    item = ScrapedRequirement(
        "#171", "合成来源", "development", stage_raw="研发中", owner_account="a", owner_name="旧名",
        owner_source="custom_developer", developer_count=2,
    )
    _update(db_session, item)
    first_rev = _queue(client)[0]["mirror"]["revision"]
    mirror_id = _queue(client)[0]["mirror"]["id"]
    payload = {"mirror_item_id": mirror_id, "apply_mirror_fields": ["owner"]}
    endpoint = f"/api/v1/requirements/{created['id']}/link-shenbing"
    assert client.post(endpoint, json=payload).status_code == 422
    assert client.post(endpoint, json={
        **payload, "expected_row_version": created["row_version"],
    }).status_code == 422

    switched = replace(
        item, owner_account="b", owner_name=None, owner_source="current_owner_fallback",
        developer_count=0,
    )
    _update(db_session, switched)
    response = client.post(endpoint, json={
        **payload, "expected_row_version": created["row_version"],
        "expected_mirror_signature": first_rev,
    })
    assert response.status_code == 409
    mirror = _queue(client)[0]["mirror"]
    assert (mirror["owner_account"], mirror["owner_name"]) == ("b", None)
    assert mirror["developer_count"] == 0 and mirror["owner_source"] == "current_owner_fallback"
    _update(db_session, replace(switched, owner_account=None, owner_name="另一个人",
                                developer_count=None, owner_source=None))
    mirror = _queue(client)[0]["mirror"]
    assert (mirror["owner_account"], mirror["owner_name"]) == ("b", None)
    assert client.post(endpoint, json={
        **payload, "expected_row_version": created["row_version"] + 1,
        "expected_mirror_signature": mirror["revision"],
    }).status_code == 409
    assert client.post(endpoint, json={"mirror_item_id": mirror_id}).status_code == 200
    _update(db_session, replace(switched, is_completed_or_archived=True))
    assert _queue(client)[0]["needs_manual_stage"] is True
    _update(db_session, replace(switched, stage=None, stage_raw="生产验收中"))
    candidate = _queue(client)[0]
    assert candidate["needs_manual_stage"] and candidate["mirror"]["raw_stage"] == "生产验收中"
    assert not any(row["field"] == "current_stage" for row in candidate["diff_json"])


@pytest.mark.parametrize(("case", "event_type"), [
    ("trusted", "correction"),
    ("unconfirmed", "reopen"),
    ("ambiguous", "reopen"),
    ("future", "reopen"),
    ("explicit", "correction"),
])
def test_backward_merge_uses_only_trustworthy_old_activity_for_automatic_correction(
    db_session: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch,
    case: str, event_type: str,
) -> None:
    local_at = STAMP + timedelta(hours=1)
    confirmed = local_at + timedelta(minutes=5)
    monkeypatch.setattr(mirror_merge_service, "utcnow", lambda: confirmed)
    req = Requirement(
        external_id="#930", title="已推进的任务", current_stage="development",
        stage_entered_at=local_at,
    )
    db_session.add(req)
    db_session.flush()
    db_session.add(RequirementStageEvent(
        requirement_id=req.id, to_stage="development", event_type="enter",
        occurred_at=local_at, observed_at=local_at,
    ))
    db_session.commit()
    old = STAMP + timedelta(minutes=25 if case == "future" else -25)
    activities = [{"to_stage": "new", "occurred_at": old.isoformat()}]
    if case in ("unconfirmed", "explicit"):
        activities.append({"to_stage": "development", "occurred_at": STAMP.isoformat()})
    if case == "ambiguous":
        previous = old - timedelta(hours=1)
        activities.append({"to_stage": "new", "occurred_at": previous.isoformat()})
    _update(db_session, ScrapedRequirement(
        "#930", "来源退回新建", "new", stage_raw="新建", activity_logs=activities,
        activity_sync_error=(
            "ACTIVITY_STAGE_UNCONFIRMED" if case in ("unconfirmed", "explicit") else None
        ),
    ))
    response = _resolve(
        client, _queue(client)[0], "apply_mirror", selected_fields=["current_stage"],
        **({"treat_as_correction": True} if case == "explicit" else {}),
    )
    assert response.status_code == 200
    db_session.expire_all()
    assert req.reopen_count == int(event_type == "reopen") and req.current_stage == "new"
    first, event = db_session.scalars(select(RequirementStageEvent).where(
        RequirementStageEvent.requirement_id == req.id,
    ).order_by(RequirementStageEvent.id))
    assert first.event_type == "enter" and first.occurred_at.replace(tzinfo=UTC) == local_at
    assert event.event_type == event_type
    assert event.occurred_at.replace(tzinfo=UTC) == confirmed
    assert event.source_occurred_at.replace(tzinfo=UTC) == old


def test_merge_queue_summary_limits_payload_and_flags_historical(
    db_session: Session, client: TestClient,
) -> None:
    _update(db_session, *(ScrapedRequirement(
        f"#{index}", f"样本 {index}", "completed" if index > 20 else "development",
        is_completed_or_archived=index > 20,
    ) for index in range(1, 384)))
    response = client.get("/api/v1/merge-queue/summary")
    assert response.status_code == 200
    assert response.json() == {
        "pending_total": 383, "pending_new": 383, "pending_conflict": 0, "pending_missing": 0,
    }
    assert len(response.content) < 150
    assert sum(row["is_historical"] for row in _queue(client)) == 363
    assert client.post("/api/v1/merge-queue/batch-resolve", json={
        "action": "import_as_new", "candidate_ids": list(range(501)), "expected_decisions": {},
    }).status_code == 422




@pytest.mark.parametrize("scenario", ["no-date", "early-date", "new-release", "known-activity"])
def test_linked_baseline_observation_and_new_release(
    db_session: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch, scenario: str,
) -> None:
    monkeypatch.setattr(mirror_merge_service, "utcnow", lambda: STAMP)
    earlier = datetime(2024, 2, 3, 1, tzinfo=UTC)
    local = client.post("/api/v1/requirements", json={
        "title": "待关联研发卡", "current_stage": "development",
    }).json()
    new_release = scenario == "new-release"
    known_activity = scenario == "known-activity"
    stage = "development" if new_release else "completed"
    source = ScrapedRequirement(
        "#9012", "来源工作项", stage, stage_raw="开发" if new_release else "完成",
        is_completed_or_archived=not new_release,
        source_done_at=earlier if scenario == "early-date" else None,
        activity_logs=[{
            "to_stage": "completed", "occurred_at": earlier.isoformat(),
        }] if known_activity else None,
    )
    _update(db_session, source)
    result = _resolve(
        client, _queue(client)[0], "link_existing", target_requirement_id=local["id"],
        expected_target_row_version=local["row_version"],
        **({"apply_fields": ["current_stage"]} if known_activity else {}),
    )
    assert result.status_code == 200, result.text
    if not known_activity:
        source = replace(
            source, stage="completed", stage_raw="完成", is_completed_or_archived=True,
            source_updated_at=STAMP, title="独立于阶段的字段刷新",
        )
        _update(db_session, source)
        row, = _queue(client)
        adopted = _resolve(client, row, "apply_mirror", selected_fields=["current_stage"])
        assert adopted.status_code == 200, adopted.text
    req = db_session.get(Requirement, local["id"])
    assert req.current_stage == "completed"
    assert req.actual_release_date == {
        "no-date": None, "early-date": earlier.date(),
        "new-release": STAMP.date(), "known-activity": earlier.date(),
    }[scenario]
    assert sum(event.event_type == "enter" and event.to_stage == "completed"
               for event in req.stage_events) == int(new_release)
    if known_activity:
        _update(db_session, source)
        release_events = [event for event in req.stage_events if event.to_stage == "completed"]
        assert [(event.event_type, event.source_evidence) for event in release_events] == [
            ("baseline_import", "activity"),
        ]


@pytest.mark.parametrize("existing", [False, True], ids=["new", "existing"])
def test_single_and_batch_accept_business_fields_when_activity_failed(
    db_session: Session, client: TestClient, existing: bool,
) -> None:
    single = ScrapedRequirement(
        "#9014", "单条采用", "uat_test", version_code="2026.12.0",
        activity_sync_error="ACTIVITY_FETCH_FAILED",
    )
    bulk = replace(single, external_id="#9015", title="批量采用", stage="development")
    clean = replace(bulk, external_id="#9016", title="已核动态", activity_sync_error=None)
    if existing:
        db_session.add_all([
            Requirement(external_id=item.external_id, title=item.title, current_stage="uat_test")
            for item in (single, bulk, clean)
        ])
        db_session.commit()
    _update(db_session, single, bulk, clean)
    rows = {row["mirror"]["external_id"]: row for row in _queue(client)}
    assert all(not row["needs_manual_stage"] for row in rows.values())
    one = rows.pop(single.external_id)
    if existing:
        assert [row["field"] for row in one["diff_json"]] == ["version_code"]
        assert {row["field"] for row in rows[bulk.external_id]["diff_json"]} == {
            "version_code", "current_stage",
        }
    action = "apply_mirror" if existing else "import_as_new"
    assert _resolve(client, one, action).status_code == 200
    assert {row["mirror"]["external_id"] for row in _queue(client)} == set(rows)
    result = client.post("/api/v1/merge-queue/batch-resolve", json={
        "action": action,
        "candidate_ids": [row["id"] for row in rows.values()],
        "expected_decisions": {row["id"]: _version(row) for row in rows.values()},
    })
    assert result.status_code == 200, result.text
    assert result.json()["resolved_count"] == 2
    assert _queue(client) == []
    db_session.expire_all()
    assert all(req.actual_test_at is None for req in db_session.scalars(select(Requirement)))
    assert {
        (req.external_id, req.current_stage, req.version.code)
        for req in db_session.scalars(select(Requirement))
    } == {(item.external_id, item.stage, item.version_code) for item in (single, bulk, clean)}


@pytest.mark.parametrize(("estimation", "tier"), [
    (None, None), ("", None), ("  ", None), ("0", None), ("-1", None), ("abc", None),
    (True, None), (False, None), (float("nan"), None), (float("inf"), None),
    ("-Infinity", None), ("1_2", None), ("1.5天左右", None),
    (0.25, "XS"), (0.5, "XS"), ("0.5", "XS"), (0.6, "S"), (1.5, "S"), (2, "S"),
    (2.5, "M"), (5, "M"), (6, "L"), (10, "L"), (10.5, "XL"), (15, "XL"),
    ("1.5天", "S"), (" 2 人日 ", "S"), ("3d", "M"), ("6 D", "L"),
])
def test_map_estimation_to_difficulty(estimation, tier) -> None:
    assert map_estimation_to_difficulty(estimation) == tier


@pytest.mark.parametrize(("estimate", "tier", "weight"), [
    (0, None, None), (1.5, "S", 1.0), (2, "S", 1.0), (11, "XL", 5.0), (None, None, None),
])
def test_collect_and_import_estimation(
    db_session: Session, client: TestClient, estimate, tier, weight,
) -> None:
    items, unmapped, _ = parser.extract_items_from_xhr_payload(
        [{"code": "#8100", "title": "来源估算", "status": "new", "estimation": estimate}],
        {}, {}, {},
    )
    source, = items
    raw = str(estimate) if estimate is not None else None
    assert not unmapped and source.estimation == raw
    _update(db_session, source)
    assert db_session.scalar(select(ShenbingMirrorItem.estimation)) == raw
    candidate, = _queue(client)
    assert candidate["mirror"]["estimation"] == raw
    assert candidate["mirror"]["mapped_difficulty"] == tier
    imported = _resolve(client, candidate, "import_as_new")
    assert imported.status_code == 200, imported.text
    detail = client.get(f"/api/v1/requirements/{imported.json()['requirement_id']}").json()
    assert (detail["difficulty"], detail["difficulty_weight"], detail["xl_split_warning"]) == (
        tier, weight, tier == "XL",
    )
    assert detail["mirror_summary"]["estimation"] == raw
    assert detail["mirror_summary"]["mapped_difficulty"] == tier


def test_adopt_difficulty_and_protect_linked_identifiers(
    db_session: Session, client: TestClient,
) -> None:
    source = ScrapedRequirement("#8101", "需求", "development", estimation="2")
    other = ScrapedRequirement("#8102", "其他需求", "new")
    req = Requirement(external_id=source.external_id, title=source.title,
                      current_stage=source.stage)
    db_session.add(req)
    db_session.commit()
    _update(db_session, source, other)
    url = f"/api/v1/requirements/{req.id}"
    rows = {row["mirror"]["external_id"]: row for row in _queue(client)}
    conflict, new_item = rows[source.external_id], rows[other.external_id]
    difficulty, = conflict["diff_json"]
    assert (difficulty["field"], difficulty["local_value"], difficulty["mirror_value"]) == (
        "difficulty", None, "S",
    )
    assert "神兵估算" in difficulty["raw_mirror_value"]
    invalid = _resolve(client, conflict, "apply_mirror", selected_fields=["external_id"])
    assert invalid.status_code == 422
    assert client.patch(url, json={"external_id": "#9999"}).status_code == 422
    other_mirror_id = new_item["mirror"]["id"]
    assert client.patch(url, json={"shenbing_mirror_id": other_mirror_id}).status_code == 422
    applied = _resolve(client, conflict, "apply_mirror", selected_fields=["difficulty"])
    assert applied.status_code == 200
    assert client.get(url).json()["difficulty"] == "S"

    db_session.expire_all()
    _update(db_session, replace(source, estimation=None), other)
    assert client.get(url).json()["difficulty"] == "S"
    assert all(row["candidate_type"] != "field_conflict" for row in _queue(client))

    changed = replace(source, estimation="3d")
    _update(db_session, changed, other)
    conflict, = [row for row in _queue(client) if row["candidate_type"] == "field_conflict"]
    difficulty, = conflict["diff_json"]
    assert (difficulty["local_value"], difficulty["mirror_value"]) == ("S", "M")
    assert _resolve(client, conflict, "keep_local").status_code == 200
    db_session.expire_all()
    _update(db_session, changed, other)
    assert all(row["candidate_type"] != "field_conflict" for row in _queue(client))
    _update(db_session, replace(changed, estimation="4d"), other)
    conflict, = [row for row in _queue(client) if row["candidate_type"] == "field_conflict"]
    assert _resolve(client, conflict, "apply_mirror").status_code == 200

    mirror_id = conflict["mirror"]["id"]
    link_url = f"{url}/link-shenbing"
    assert client.post(link_url, json={"mirror_item_id": mirror_id}).status_code == 200
    rebind = client.post(link_url, json={"mirror_item_id": other_mirror_id})
    assert rebind.status_code == 409
    detail = client.get(url).json()
    assert (detail["external_id"], detail["shenbing_mirror_id"]) == (source.external_id, mirror_id)
    assert (detail["difficulty"], detail["difficulty_weight"], detail["xl_split_warning"]) == (
        "M", 1.8, False,
    )


def test_batch_adopts_mirror_fields_and_preserves_identifiers(
    db_session: Session, client: TestClient,
) -> None:
    local_start, local_test = date(2026, 12, 5), date(2026, 12, 10)
    source_start, source_test = date(2026, 12, 8), date(2026, 12, 12)
    actual = STAMP - timedelta(minutes=20)
    sources = [
        ScrapedRequirement(
            f"#82{index}", f"需求 {index}", "uat_test", version_code="2026.12.0",
            owner_account=f"developer-{index}", owner_name=f"主开发 {index}",
            estimation=estimation, planned_start_date=source_start, planned_test_date=test_date,
            activity_logs=[{"to_stage": "uat_test", "occurred_at": actual.isoformat()}],
        )
        for index, (estimation, test_date) in enumerate([
            ("11", source_test), ("3", source_test), ("2", local_start),
        ])
    ]
    db_session.add_all([
        Requirement(external_id=item.external_id, title=item.title, current_stage="development",
                    stage_entered_at=actual - timedelta(hours=1),
                    difficulty=tier, difficulty_weight=weight, xl_split_warning=tier == "XL",
                    planned_start_date=local_start, planned_test_date=local_test,
                    local_schedule_override=True)
        for item, tier, weight in zip(sources, ("S", "XL", "XS"), (1.0, 5.0, 0.5), strict=True)
    ])
    db_session.commit()
    _update(db_session, *sources)
    rows = sorted(_queue(client), key=lambda row: row["id"])
    assert all(row["candidate_type"] == "field_conflict" for row in rows)
    assert all(req.actual_test_at is None for req in db_session.scalars(select(Requirement)))
    assert _resolve(client, rows[0], "apply_mirror").status_code == 200
    response = client.post("/api/v1/merge-queue/batch-resolve", json={
        "action": "apply_mirror", "candidate_ids": [row["id"] for row in rows[1:]],
        "expected_decisions": {row["id"]: _version(row) for row in rows[1:]},
    })
    assert response.status_code == 200, response.text
    assert response.json()["resolved_count"] == len(sources) - 1
    skipped, = response.json()["plan_dates_skipped_items"]
    assert skipped["external_id"] == sources[-1].external_id and "晚于" in skipped["warning"]
    assert _queue(client) == []
    expected_tiers = (("XL", 5.0), ("M", 1.8), ("S", 1.0))
    for row, source, (tier, weight) in zip(rows, sources, expected_tiers, strict=True):
        detail = client.get(f"/api/v1/requirements/{row['requirement_id']}").json()
        assert (detail["external_id"], detail["shenbing_mirror_id"]) == (
            source.external_id, row["mirror"]["id"],
        )
        assert (detail["current_stage"], detail["version_code"], detail["owner_name"]) == (
            source.stage, source.version_code, source.owner_name,
        )
        assert detail["actual_test_at"] == actual.isoformat().replace("+00:00", "Z")
        assert (detail["difficulty"], detail["difficulty_weight"], detail["xl_split_warning"]) == (
            tier, weight, tier == "XL",
        )
        expected_dates = (
            (local_start, local_test) if source is sources[-1] else (source_start, source_test)
        )
        assert (detail["planned_start_date"], detail["planned_test_date"]) == tuple(
            day.isoformat() for day in expected_dates
        )


@pytest.mark.parametrize("case", [
    "manual_review", "stale_token", "stale_row_version", "duplicate",
    "new_item", "missing_from_source", "invalid_dates",
])
def test_batch_apply_rejects_invalid_decision_atomically(
    db_session: Session, client: TestClient, case: str,
) -> None:
    valid = ScrapedRequirement(
        "#8301", "先处理的需求", "uat_test", version_code="2026.12.0", estimation="3",
        owner_account="developer-1", owner_name="开发一", project_id="p1",
        activity_logs=[{"to_stage": "uat_test", "occurred_at": STAMP.isoformat()}],
    )
    invalid = ScrapedRequirement("#8302", "阻断整批的需求", "uat_test", project_id="p1")
    if case == "manual_review":
        invalid.is_completed_or_archived = True
    if case == "invalid_dates":
        invalid.planned_start_date = date(2026, 12, 20)
    db_session.add_all([
        Requirement(external_id=item.external_id, title=item.title, current_stage="development",
                    stage_entered_at=STAMP - timedelta(hours=2),
                    planned_test_date=date(2026, 12, 19))
        for item in ([valid] if case == "new_item" else [valid, invalid])
    ])
    db_session.commit()
    _update(db_session, valid, invalid)
    if case == "missing_from_source":
        _update(db_session, valid)
    rows = {row["mirror"]["external_id"]: row for row in _queue(client)}
    first, blocked = rows[valid.external_id], rows[invalid.external_id]
    candidate_ids = [first["id"], blocked["id"]]
    decisions = {row["id"]: _version(row) for row in (first, blocked)}
    if case == "stale_token":
        decisions[blocked["id"]]["decision_token"] = "0" * 64
    if case == "stale_row_version":
        decisions[blocked["id"]]["expected_local_row_version"] += 1
    if case == "duplicate":
        candidate_ids.append(blocked["id"])
    if case == "invalid_dates":
        assert first["id"] < blocked["id"]  # The valid row is already flushed when the date fails.
    response = client.post("/api/v1/merge-queue/batch-resolve", json={
        "action": "apply_mirror", "candidate_ids": candidate_ids, "expected_decisions": decisions,
    })
    assert response.status_code == (422 if case == "invalid_dates" else 409), response.text
    offending, = response.json()["detail"]["offending_items"]
    assert offending["external_id"] == invalid.external_id
    assert {row["id"] for row in _queue(client)} == set(candidate_ids)
    detail = client.get(f"/api/v1/requirements/{first['requirement_id']}").json()
    assert detail["current_stage"] == "development"
    assert detail["actual_test_at"] is None
    assert (detail["difficulty"], detail["version_id"], detail["owner_id"]) == (None, None, None)
    assert detail["row_version"] == first["expected_local_row_version"]
    for model in (Version, UserIdentity, RequirementStageEvent):
        assert db_session.scalar(select(func.count()).select_from(model)) == 0


def test_r12a_startup_reconciles_rc1_dynamic_conflicts_and_kept_decisions(
    db_engine: Engine, db_session: Session,
) -> None:
    # Frozen rc1 signatures for this fixture (no estimation or source owner).
    legacy_clean = "00ccbe52caccb78d80b76760a56758b43f7aa492fcef09669bc78284cbc56819"
    legacy_failed = "ec76bb17349cf996febf9bfda5dd5cabcb2bb6d9882449c82d806a3a4b7f1f15"
    obsolete = "0dbd0d936e4731d8a2636215152c80d301a78662973b8523c2a7c06c57e13e1c"
    legacy_pure = "43dce82db3cfa4c780b42ebdfdcccb1f718ba8332fff9862fcc6fca52a515141"
    rows = [
        ("#8501", "pending", legacy_pure, None, True),
        ("#8502", "pending", legacy_failed, "v2", True),
        ("#8503", "kept_local", legacy_clean, "v2", False),
        ("#8504", "kept_local", legacy_failed, "v2", True),
        ("#8505", "kept_local", obsolete, "v2", True),
    ]
    sources = [
        ScrapedRequirement(
            number, "模拟 rc1 历史需求", "new", stage_raw="新建", version_code=version,
            activity_sync_error="ACTIVITY_FETCH_FAILED" if failed else None,
        )
        for number, _, _, version, failed in rows
    ]
    manager, token = seed_session(db_engine)
    upsert_mirror_ledger(db_session, sources, sync_run_id=None, synced_at=STAMP)
    mirrors = {row.external_id: row for row in db_session.scalars(select(ShenbingMirrorItem))}
    before = {}
    old_review = {
        "field": "needs_manual_stage", "label": "来源阶段待核对",
        "local_value": "new", "mirror_value": "new", "raw_mirror_value": "新建",
        "activity_time_note": "请核对来源原始阶段及完成或归档标记。",
        "local_schedule_override": False,
    }
    for number, status, sig, *_ in rows:
        req = Requirement(
            external_id=number, title="本地历史行", current_stage="new",
            shenbing_mirror=mirrors[number], stage_entered_at=STAMP, row_version=7, reopen_count=1,
        )
        db_session.add(req)
        db_session.flush()
        event = RequirementStageEvent(
            requirement_id=req.id, from_stage="development", to_stage="new", event_type="reopen",
            source="manual", occurred_at=STAMP, observed_at=STAMP,
        )
        db_session.add(event)
        diff = mirror_merge_service.build_diff(db_session, req, mirrors[number])
        if status == "pending" or sig != legacy_clean:
            diff.append(old_review)
        kept = status == "kept_local"
        candidate = SyncMergeCandidate(
            mirror=mirrors[number], requirement=req, candidate_type="field_conflict",
            status=status, mirror_signature=sig, suppressed_signature=sig if kept else None,
            diff_json=diff, resolved_note="历史维持备注" if kept else "",
            resolved_at=STAMP if kept else None, resolved_by_account_id=manager if kept else None,
        )
        db_session.add(candidate)
        db_session.flush()
        before[number] = (req.id, event.id, candidate.id, decision_token(candidate))
    db_session.commit()

    first_queue = None
    for _ in range(2):
        with TestClient(
            create_app(db_engine), base_url=ORIGIN, headers={"Origin": ORIGIN},
            cookies={SESSION_COOKIE: token},
        ) as client:
            queue = client.get("/api/v1/merge-queue").json()
            assert queue["pending_total"] == queue["pending_conflict"] == 2
            pending = {row["mirror"]["external_id"]: row for row in queue["items"]}
            assert set(pending) == {"#8502", "#8505"}
            assert all([diff["field"] for diff in row["diff_json"]] == ["version_code"]
                       for row in pending.values())
            archived = {
                row["mirror"]["external_id"]: row
                for row in client.get("/api/v1/merge-queue?status=all").json()["items"]
            }
            assert archived["#8501"]["status"] == "archived" and not archived["#8501"]["diff_json"]
            for number, (req_id, event_id, candidate_id, _) in before.items():
                timeline = client.get(f"/api/v1/requirements/{req_id}/timeline").json()
                req = timeline["requirement"]
                assert (req["row_version"], req["reopen_count"]) == (7, 1)
                assert req["current_stage"] == "new"
                assert req["version_id"] is None
                assert req["mirror_summary"]["has_pending_conflict"] == (number in pending)
                event, = timeline["events"]
                assert (event["id"], event["event_type"]) == (event_id, "reopen")
                assert (event["from_stage"], event["to_stage"]) == ("development", "new")
                assert datetime.fromisoformat(event["occurred_at"]) == STAMP
                assert archived[number]["id"] == candidate_id
            with Session(db_engine) as check:
                for number in ("#8503", "#8504"):
                    kept = check.get(SyncMergeCandidate, before[number][2])
                    assert kept.status == "kept_local"
                    assert kept.suppressed_signature == kept.mirror_signature
                    assert kept.suppressed_signature not in (legacy_clean, legacy_failed)
                    assert kept.resolved_note == "历史维持备注"
                    assert kept.resolved_by_account_id == manager
                    assert kept.resolved_at.replace(tzinfo=UTC) == STAMP
            if first_queue is None:
                first_queue = queue
                continue
            assert queue == first_queue
            row = pending["#8502"]
            stale = {**row, "decision_token": before["#8502"][3]}
            assert _resolve(client, stale, "apply_mirror").status_code == 409
            assert _resolve(client, row, "keep_local").status_code == 200
            for error in (None, "ACTIVITY_FETCH_FAILED", None):
                _update(db_session, *(
                    replace(item, activity_sync_error=error, activity_checked=not error)
                    for item in sources[1:4]
                ), full=False)
                assert [row["mirror"]["external_id"] for row in _queue(client)] == ["#8505"]
            _update(db_session, replace(sources[2], version_code="v3"), full=False)
            assert {row["mirror"]["external_id"] for row in _queue(client)} == {"#8503", "#8505"}


@pytest.mark.parametrize("batch", [False, True], ids=["single", "batch"])
def test_startup_refreshes_legacy_queue_before_serving_decisions(
    db_engine: Engine, db_session: Session, monkeypatch: pytest.MonkeyPatch, batch: bool,
) -> None:
    app = create_app(db_engine)

    _, token = seed_session(db_engine)
    headers = {"Origin": ORIGIN}
    cookies = {SESSION_COOKIE: token}
    sources = [
        ScrapedRequirement("#8411", "阶段和难度", "uat_test", estimation="3"),
        ScrapedRequirement("#8422", "待导入", "new", estimation="2"),
        ScrapedRequirement("#8433", "仅难度", "development", estimation="11"),
        ScrapedRequirement("#8444", "既有维持本地决定", "uat_test", estimation="2"),
    ]
    for item in (sources[0], sources[2], sources[3]):
        tier = "S" if item.external_id == "#8444" else None
        db_session.add(Requirement(
            external_id=item.external_id, title=item.title, current_stage="development",
            difficulty=tier,
        ))
    db_session.commit()

    def by_number(client: TestClient) -> dict[str, dict]:
        return {row["mirror"]["external_id"]: row for row in _queue(client)}

    # Seed signatures and differences through the pre-estimation decision path.
    with monkeypatch.context() as legacy:
        legacy.setattr(mirror_merge_service, "map_estimation_to_difficulty", lambda _: None)
        _update(db_session, *sources)
        with TestClient(app, base_url=ORIGIN, headers=headers, cookies=cookies) as client:
            old = by_number(client)
            assert {field["field"] for field in old["#8411"]["diff_json"]} == {"current_stage"}
            assert old["#8422"]["candidate_type"] == "new_item"
            assert "#8433" not in old
            assert _resolve(client, old["#8444"], "keep_local").status_code == 200

    with TestClient(app, base_url=ORIGIN, headers=headers, cookies=cookies) as client:
        refreshed = by_number(client)
        assert set(refreshed) == {"#8411", "#8422", "#8433"}
        assert {field["field"] for field in refreshed["#8411"]["diff_json"]} == {
            "current_stage", "difficulty",
        }
        assert refreshed["#8433"]["candidate_type"] == "field_conflict"
        assert [field["field"] for field in refreshed["#8433"]["diff_json"]] == ["difficulty"]
        for number in ("#8411", "#8422"):
            assert refreshed[number]["decision_token"] != old[number]["decision_token"]
        req_url = f"/api/v1/requirements/{refreshed['#8411']['requirement_id']}"
        req = client.get(req_url).json()
        assert (req["current_stage"], req["difficulty"]) == ("development", None)

    with TestClient(app, base_url=ORIGIN, headers=headers, cookies=cookies) as client:
        assert by_number(client) == refreshed

        def apply(row: dict):
            if not batch:
                return _resolve(client, row, "apply_mirror")
            return client.post("/api/v1/merge-queue/batch-resolve", json={
                "action": "apply_mirror", "candidate_ids": [row["id"]],
                "expected_decisions": {row["id"]: _version(row)},
            })

        assert apply(old["#8411"]).status_code == 409
        assert _resolve(client, old["#8422"], "import_as_new").status_code == 409
        assert by_number(client) == refreshed
        applied = apply(refreshed["#8411"])
        assert applied.status_code == 200, applied.text
        req = client.get(req_url).json()
        assert (req["current_stage"], req["difficulty"]) == ("uat_test", "M")

        imported = _resolve(client, refreshed["#8422"], "import_as_new")
        assert imported.status_code == 200, imported.text
        imported_id = imported.json()["requirement_id"]
        assert client.get(f"/api/v1/requirements/{imported_id}").json()["difficulty"] == "S"
        assert set(by_number(client)) == {"#8433"}
