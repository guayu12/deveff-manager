from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collector.base import ScrapedRequirement
from app.models import Requirement, RequirementStageEvent, ShenbingMirrorItem, UserIdentity, Version
from app.services import mirror_merge_service
from app.services.mirror_merge_service import (
    MergeConflict,
    reconcile_mirror_with_workbench,
    upsert_mirror_ledger,
)
from app.services.quality_service import compute_stage_durations_hours, evaluate_stall_status
from app.services.stage_diff_service import apply_stage_transition

STAMP = datetime(2026, 12, 17, 10, tzinfo=UTC)


def _update(db: Session, *items: ScrapedRequirement, full: bool = True) -> None:
    upsert_mirror_ledger(
        db, items, sync_run_id=None, synced_at=STAMP, can_mark_missing=full, project_scope="p1",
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


def test_mirror_conflict_suppression_apply_timestamps_and_scoped_missing(
    db_session: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mirror_merge_service, "utcnow", lambda: STAMP)
    req = Requirement(
        external_id="SB-101", title="本地任务", current_stage="self_test",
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
    assert db_session.get(Requirement, req.id).current_stage == "self_test"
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

    change = replace(first, stage="code_review", stage_raw="代码评审中", activity_logs=[{
        "to_stage": "code_review", "occurred_at": "2026-12-17T08:29:20+00:00",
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
    assert db_session.get(Requirement, req.id).current_stage == "code_review"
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
        "title": "本地验证", "current_stage": "self_test", "difficulty": "M",
        "version_id": version.json()["id"], "planned_start_date": "2026-12-16",
    })
    assert created.status_code == 201
    local = created.json()
    assert local["local_code"] == local["external_id"] == "LOC-0001"
    rid = local["id"]
    defect = client.post(f"/api/v1/requirements/{rid}/defects", json={
        "title": "用例失败", "severity": "P2", "stage_found": "self_test",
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
        "expected_mirror_revision": mirrors[0]["revision"],
        "expected_row_version": local["row_version"],
    })
    assert linked.status_code == 200
    item = linked.json()
    assert item["external_id"] == "#9006" and item["local_code"] == "LOC-0001"
    assert item["difficulty"] == "M" and item["planned_start_date"] == "2026-12-16"
    assert item["current_stage"] == "self_test" and item["mirror_summary"]["has_pending_conflict"]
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
        ScrapedRequirement(external_id="SB-1", title="可映射", stage="clarification"),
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
        external_id="#9004", title="本地需求", current_stage="self_test", stage_entered_at=initial,
    )
    db_session.add(req)
    db_session.flush()
    db_session.add(RequirementStageEvent(
        requirement_id=req.id, to_stage="self_test", event_type="enter",
        occurred_at=initial, observed_at=initial,
    ))
    apply_stage_transition(
        db_session, req, "code_review", source="manual", occurred_at=STAMP, observed_at=STAMP,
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
    assert after["code_review"] == before["code_review"] == 0.2
    assert evaluate_stall_status(req, now=confirmed) == (False, None, 0.0)
    assert req.reopen_count == 0


@pytest.mark.parametrize("action", ["import_as_new", "link_existing"])
def test_import_and_link_use_stage_timeline_guard(
    db_session: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch, action: str,
) -> None:
    monkeypatch.setattr(mirror_merge_service, "utcnow", lambda: STAMP)
    current = client.post("/api/v1/requirements", json={
        "title": "本地", "current_stage": "self_test",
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
    reqs = [Requirement(external_id=key, title=key, current_stage="self_test", row_version=2)
            for key in ("#9004", "#9005")]
    db_session.add_all(reqs)
    db_session.commit()
    _update(db_session, *(ScrapedRequirement(
        external_id=req.external_id, title=req.title, stage="uat_test",
    ) for req in reqs))
    first, stale = _queue(client)
    req_url = f"/api/v1/requirements/{stale['requirement_id']}"
    advanced = client.patch(req_url, json={
        "current_stage": "code_review", "expected_row_version": 2,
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
    assert client.get(req_url).json()["current_stage"] == "code_review"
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
        "expected_mirror_revision": item["mirror"]["revision"],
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
        "title": "非法计划", "planned_test_date": "2026-12-18",
        "planned_release_date": "2026-12-17",
    }).status_code == 422
    assert client.patch(f"/api/v1/requirements/{rid}", json={
        "planned_release_date": "2026-12-17",
    }).status_code == 422
    _update(db_session, replace(new_mirror, planned_release_date=date(2026, 12, 17)))
    item, = _queue(client)
    invalid = _resolve(client, item, "apply_mirror", selected_fields=["planned_release_date"])
    assert invalid.status_code == 422


@pytest.mark.parametrize("has_done_date", [False, True])
def test_historical_done_baseline_and_late_append_only_evidence(
    db_session: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch, has_done_date: bool,
) -> None:
    from app.ai.report_service import build_report_context

    monkeypatch.setattr(mirror_merge_service, "utcnow", lambda: STAMP)
    done = datetime(2024, 2, 3, 1, 7, 5, tzinfo=UTC)
    source = ScrapedRequirement(
        "#9001", "合成历史完成卡", "prd_release", stage_raw="完成", version_code="1.48.0",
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
        "raw_to_stage": "完成", "to_stage": "prd_release", "occurred_at": done.isoformat(),
    }])
    for _ in range(2):
        _update(db_session, latest)
    events = list(db_session.scalars(select(RequirementStageEvent).where(
        RequirementStageEvent.requirement_id == rid,
    ).order_by(RequirementStageEvent.id)))
    assert [event.event_type for event in events] == ["baseline_import", "evidence_backfill"]
    assert (events[0].id, events[0].occurred_at, events[0].source_occurred_at) == before
    assert events[1].source_occurred_at.replace(tzinfo=UTC) == done
    assert db_session.get(Requirement, rid).actual_release_date == done.date()
    delta = build_report_context(
        db_session, report_type="daily", period_start=STAMP.date(), period_end=STAMP.date(),
    )["period_delta"]
    assert delta["new_requirements_entered"] == delta["reached_prd_release_count"] == 0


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
        "expected_mirror_revision": first_rev,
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


def test_old_source_transition_records_correction_without_reopen(
    db_session: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mirror_merge_service, "utcnow", lambda: STAMP)
    req = Requirement(
        external_id="#930", title="已推进的任务", current_stage="code_review",
        stage_entered_at=STAMP - timedelta(hours=2),
    )
    db_session.add(req)
    db_session.commit()
    _update(db_session, ScrapedRequirement(
        "#930", "来源仍在研发", "development", stage_raw="研发中", activity_logs=[{
            "to_stage": "development", "occurred_at": "2026-12-10T00:00:00+00:00",
        }],
    ))
    response = _resolve(
        client, _queue(client)[0], "apply_mirror", selected_fields=["current_stage"],
    )
    assert response.status_code == 200
    db_session.expire_all()
    assert req.reopen_count == 0 and req.current_stage == "development"
    event = db_session.scalar(select(RequirementStageEvent).where(
        RequirementStageEvent.requirement_id == req.id,
    ))
    assert event.event_type == "correction"
    assert event.occurred_at.replace(tzinfo=UTC) == STAMP
    assert event.source_occurred_at.date() == date(2026, 12, 10)


def test_merge_queue_summary_limits_payload_and_flags_historical(
    db_session: Session, client: TestClient,
) -> None:
    _update(db_session, *(ScrapedRequirement(
        f"#{index}", f"样本 {index}", "prd_release" if index > 20 else "development",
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


def test_report_counts_at_most_one_genuine_release_per_requirement_and_period(
    db_session: Session,
) -> None:
    from app.ai.report_service import build_report_context

    req = Requirement(
        external_id="#9300", title="合成反复发布", current_stage="development",
        stage_entered_at=STAMP - timedelta(hours=2),
    )
    db_session.add(req)
    db_session.flush()
    for index, stage in enumerate(("prd_release", "development", "prd_release")):
        stamp = STAMP + timedelta(minutes=index)
        apply_stage_transition(db_session, req, stage, source="manual", observed_at=stamp)
        db_session.flush()
    delta = build_report_context(
        db_session, report_type="daily", period_start=STAMP.date(), period_end=STAMP.date(),
    )["period_delta"]
    assert delta["reached_prd_release_count"] == 1 and delta["reopen_events_count"] == 1


@pytest.mark.parametrize("scenario", ["no-date", "early-date", "new-release", "known-activity"])
def test_linked_baseline_observation_and_new_release(
    db_session: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch, scenario: str,
) -> None:
    from app.ai.report_service import build_report_context

    monkeypatch.setattr(mirror_merge_service, "utcnow", lambda: STAMP)
    earlier = datetime(2024, 2, 3, 1, tzinfo=UTC)
    local = client.post("/api/v1/requirements", json={
        "title": "待关联研发卡", "current_stage": "development",
    }).json()
    new_release = scenario == "new-release"
    known_activity = scenario == "known-activity"
    stage = "development" if new_release else "prd_release"
    source = ScrapedRequirement(
        "#9012", "来源工作项", stage, stage_raw="开发" if new_release else "完成",
        is_completed_or_archived=not new_release,
        source_done_at=earlier if scenario == "early-date" else None,
        activity_logs=[{
            "to_stage": "prd_release", "occurred_at": earlier.isoformat(),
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
            source, stage="prd_release", stage_raw="完成", is_completed_or_archived=True,
            source_updated_at=STAMP, title="独立于阶段的字段刷新",
        )
        _update(db_session, source)
        row, = _queue(client)
        adopted = _resolve(client, row, "apply_mirror", selected_fields=["current_stage"])
        assert adopted.status_code == 200, adopted.text
    req = db_session.get(Requirement, local["id"])
    assert req.current_stage == "prd_release"
    assert req.actual_release_date == {
        "no-date": None, "early-date": earlier.date(),
        "new-release": STAMP.date(), "known-activity": earlier.date(),
    }[scenario]
    delta = build_report_context(
        db_session, report_type="daily", period_start=STAMP.date(), period_end=STAMP.date(),
    )["period_delta"]
    assert delta["reached_prd_release_count"] == int(new_release)
    if known_activity:
        _update(db_session, source)
        release_events = [event for event in req.stage_events if event.to_stage == "prd_release"]
        assert [(event.event_type, event.source_evidence) for event in release_events] == [
            ("baseline_import", "activity"),
        ]


@pytest.mark.parametrize("candidate_type", ["new_item", "field_conflict"])
def test_batch_refuses_activity_review_and_identifies_candidate(
    db_session: Session, client: TestClient, candidate_type: str,
) -> None:
    invalid = ScrapedRequirement(
        "#9014", "动态待核", "uat_test", activity_sync_error="来源动态解析失败",
    )
    valid = ScrapedRequirement("#9015", "有效来源", "uat_test")
    if candidate_type == "field_conflict":
        db_session.add_all([
            Requirement(external_id=item.external_id, title=item.title, current_stage="development")
            for item in (invalid, valid)
        ])
        db_session.commit()
    _update(db_session, valid, invalid)
    rows = _queue(client)
    flagged, = [row for row in rows if row["needs_manual_stage"]]
    assert flagged["mirror"]["external_id"] == invalid.external_id
    assert {row["candidate_type"] for row in rows} == {candidate_type}
    result = client.post("/api/v1/merge-queue/batch-resolve", json={
        "action": "import_as_new" if candidate_type == "new_item" else "keep_local",
        "candidate_ids": [row["id"] for row in rows],
        "expected_decisions": {row["id"]: _version(row) for row in rows},
    })
    assert result.status_code == 409
    assert result.json()["detail"]["candidate_ids"] == [flagged["id"]]
    assert {row["id"] for row in _queue(client)} == {row["id"] for row in rows}
