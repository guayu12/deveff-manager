from __future__ import annotations

import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from threading import Barrier
from typing import Any
from uuid import uuid4

import pytest
import yaml
from conftest import ORIGIN, seed_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, func, select
from sqlalchemy.orm import Session

from app.api import push, sync
from app.core.config import Settings
from app.core.security import SESSION_COOKIE
from app.core.time_utils import BUSINESS_TZ
from app.main import create_app
from app.models import Requirement, RequirementStageEvent, ShenbingMirrorItem
from app.models.entities import SyncMergeCandidate, SyncRun

URL = "/api/v1/sync/push"
SCOPE = "sample-whole-project"
HEADERS = {"Origin": push.EXTENSION_ORIGIN}
FIXTURE = Path(__file__).parent / "fixtures/shenbing_push.yaml"
AT = datetime(2026, 12, 23, 13, 33, tzinfo=BUSINESS_TZ)

Json = dict[str, Any]


def sample(number: int, stage: str = "研发中", **changes: Any) -> Json:
    return {
        "number": number,
        "key": 10000 + number,
        "scope": {"key": 9901},
        "caption": f"合成业务标题 #{number}  ",
        "body_text": " 合成业务说明\n",
        "phase": {"label": stage},
        "edition": {"label": "v3.05.0"},
        "handler": {"login": "fallback", "display": "备用主责"},
        "customValues": [
            {"label": "engineers", "value": [{"login": "owner"}]},
            {"label": "estimate", "value": "2.5"},
            {"label": "test_date", "value": "2026-12-21"},
            {"label": "unmapped_private_field", "value": "unused"},
        ],
        "begins": "2026-12-24",
        "touched": "2026-12-22 15:00:00",
        "unmapped_header": {"x_unused": "unused"},
        **changes,
    }


def page_list(*rows: Json) -> list[Json]:
    total = len(rows)
    return [
        {"page": i // 2 + 1, "page_size": 2, "total": total, "rows": list(rows[i : i + 2])}
        for i in range(0, max(total, 1), 2)
    ]


def manual() -> Json:
    return {"manual_id": str(uuid4())}


class Scenario:
    def __init__(
        self, app: FastAPI, client: TestClient, engine: Engine, config_file: Path, account_id: int,
    ):
        self.app = app
        self.client = client
        self.engine = engine
        self.config_file = config_file
        self.account_id = account_id
        self.now = AT

    def configure(self, doc: Json) -> None:
        self.config_file.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")

    def context(self, pending_key: str | None = None) -> Json:
        payload = {"scope_id": SCOPE}
        if pending_key:
            payload["pending_key"] = pending_key
        response = self.client.post(URL + "/context", json=payload)
        assert response.status_code == 200, response.text
        return response.json()

    def envelope(self, batch: Json | None = None, *, rev: int | None = None) -> Json:
        selected = batch if batch is not None else manual()
        envelope = {
            "scope_id": SCOPE,
            "base_rev": self.context()["base_rev"] if rev is None else rev,
            "batch": selected,
        }
        if "manual_id" in selected:
            envelope["expected_account_id"] = self.account_id
        return envelope

    def plan(self, envelope: Json, pages: list[Json]) -> Json:
        response = self.client.post(URL + "/activity-plan", json={**envelope, "list_pages": pages})
        assert response.status_code == 200, response.text
        return response.json()

    def submit(self, envelope: Json, pages: list[Json], results: list[Json]):
        return self.client.post(URL, json={**envelope, "list_pages": pages, "activities": results})

    def accept(self, *rows: Json) -> Json:
        envelope, pages = self.envelope(), page_list(*rows)
        result = self.submit(envelope, pages, empty_results(self.plan(envelope, pages)))
        assert result.status_code == 200, result.text
        return result.json()


def browser(app: FastAPI, token: str = "", origin: str = push.EXTENSION_ORIGIN) -> TestClient:
    return TestClient(
        app,
        base_url=ORIGIN,
        headers={"Origin": origin},
        cookies={SESSION_COOKIE: token} if token else None,
    )


@pytest.fixture()
def scene(db_engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Scenario]:
    path = tmp_path / "fictional-selectors.yaml"
    path.write_bytes(FIXTURE.read_bytes())
    settings = Settings(shenbing_selectors_file=path, serve_frontend_dist=False)
    app = create_app(db_engine, settings)
    account_id, token = seed_session(db_engine, username="test-manager")
    with browser(app, token) as client:
        scenario = Scenario(app, client, db_engine, path, account_id)
        monkeypatch.setattr(push, "utcnow", lambda: scenario.now)
        monkeypatch.setattr(sync, "utcnow", lambda: scenario.now)
        yield scenario


def empty_results(plan: Json) -> list[Json]:
    return [{**target, "pages": page_list()} for target in plan["targets"]]


def target_numbers(plan: Json) -> list[str]:
    return [target["external_id"] for target in plan["targets"]]


@pytest.mark.parametrize("failure", [False, True])
def test_r9b_manual_batch_keeps_the_manager_after_plan(
    scene: Scenario, failure: bool,
) -> None:
    envelope, pages = scene.envelope(), page_list(sample(101))
    owner = envelope["expected_account_id"]
    results = empty_results(scene.plan(envelope, pages))
    data = {"error_code": "SHENBING_AUTH_REQUIRED"} if failure else {
        "list_pages": pages, "activities": results,
    }
    other_id, other_token = seed_session(scene.engine, username="other-manager")
    original = {**envelope, **data}
    with browser(scene.app, other_token) as switched:
        mismatch = {"detail": {"code": "PUSH_ACCOUNT_CHANGED"}}
        rejected_plan = switched.post(
            URL + "/activity-plan", json={**envelope, "list_pages": pages},
        )
        assert (rejected_plan.status_code, rejected_plan.json()) == (409, mismatch)
        rejected = switched.post(URL, json=original)
        assert (rejected.status_code, rejected.json()) == (409, mismatch)
        without_owner = dict(original)
        without_owner.pop("expected_account_id")
        missing_owner = switched.post(URL, json=without_owner)
        assert missing_owner.status_code == 422
        with Session(scene.engine) as db:
            assert db.scalar(select(func.count(SyncRun.id))) == 0
            assert db.scalar(select(func.count(ShenbingMirrorItem.id))) == 0
        own_result = scene.client.post(URL, json=original)
        assert own_result.status_code == 200
        assert own_result.json()["status"] == ("failed" if failure else "success")
        if not failure:
            key = "manual/" + envelope["batch"]["manual_id"]
            assert scene.context(key)["pending_receipt"]["run_id"] == own_result.json()["run_id"]
            assert scene.client.post(URL, json=original).json()["replayed"] is True
            wrong_replay = switched.post(URL, json={**original, "expected_account_id": other_id})
            assert (wrong_replay.status_code, wrong_replay.json()) == (409, mismatch)
        new_batch = {
            **original, "batch": manual(), "expected_account_id": other_id,
            "base_rev": scene.context()["base_rev"],
        }
        if not failure:
            new_batch["activities"] = []
        assert switched.post(URL, json=new_batch).status_code == 200
    with Session(scene.engine) as db:
        recorded_accounts = list(db.scalars(select(SyncRun.account_id).order_by(SyncRun.id)))
        assert recorded_accounts == [owner, other_id]


def test_r9b_later_manual_success_does_not_receive_a_rejected_schedule(scene: Scenario) -> None:
    context = scene.context()
    scheduled = scene.envelope({"due_at": context["due_at"]})
    rejected = scene.submit(scheduled, page_list(sample(101)), [])
    assert rejected.status_code == 422
    error = rejected.json()["detail"]
    assert error["code"] == "ACTIVITY_RESULTS_MISMATCH"

    other_id, other_token = seed_session(scene.engine, username="concurrent-manager")
    envelope = {**scene.envelope(), "expected_account_id": other_id}
    pages = page_list(sample(101))
    with browser(scene.app, other_token) as other:
        plan = other.post(URL + "/activity-plan", json={**envelope, "list_pages": pages})
        assert plan.status_code == 200
        applied = other.post(
            URL, json={**envelope, "list_pages": pages, "activities": empty_results(plan.json())},
        )
        assert applied.status_code == 200
    newest = scene.context()
    assert newest["latest_run"]["run_id"] == newest["last_success"]["run_id"] == applied.json()[
        "run_id"
    ]
    assert newest["latest_run"]["run_id"] != error["run_id"]
    assert newest["receipt"] is None
    with browser(scene.app, scene.client.cookies.get(SESSION_COOKIE), ORIGIN) as workbench:
        assert workbench.get("/api/v1/sync/status").json()["due_received"] is False


def test_t2_origin_and_manager_dependencies(scene: Scenario) -> None:
    _, member = seed_session(scene.engine, "member", username="test-member")
    _, manager = seed_session(scene.engine, username="second-manager")
    for suffix in ("/context", "/activity-plan", ""):
        route = URL + suffix
        with browser(scene.app) as guest, browser(scene.app, member) as denied:
            assert guest.post(route, json={}).status_code == 401
            res = denied.post(route, json={}, headers={"X-DevEff-Role": "manager"})
            assert res.status_code == 403
            assert res.headers["access-control-allow-origin"] == push.EXTENSION_ORIGIN
        for origin in (ORIGIN, "chrome-extension://not-the-installed-extension"):
            with browser(scene.app, manager, origin) as invalid:
                res = invalid.post(route, json={})
                assert (res.status_code, res.json()) == (403, {
                    "detail": {"code": "PUSH_ORIGIN_DENIED"},
                })
                assert "access-control-allow-origin" not in res.headers
        with TestClient(scene.app, base_url=ORIGIN, cookies={SESSION_COOKIE: manager}) as no_origin:
            res = no_origin.post(route, json={})
            assert (res.status_code, res.json()) == (403, {
                "detail": {"code": "PUSH_ORIGIN_DENIED"},
            })
        preflight = scene.client.options(
            route,
            headers={
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert preflight.status_code == 204
        assert preflight.headers["access-control-allow-methods"] == "POST"
        assert preflight.headers["access-control-allow-credentials"] == "true"
        assert scene.client.post(route, content="not JSON").status_code == 415
    assert scene.client.post("/api/v1/requirements", json={"title": "合成"}).status_code == 403
    assert scene.client.get("/api/v1/sync/status").status_code == 403
    assert "access-control-allow-origin" not in scene.client.get("/api/v1/health").headers


def test_context_requires_post_json_and_is_read_only(scene: Scenario) -> None:
    route = URL + "/context"
    assert scene.client.get(route, params={"scope_id": SCOPE}).status_code == 405
    assert scene.client.options(route, headers={
        "Access-Control-Request-Method": "GET",
    }).status_code == 403
    assert scene.client.options(route, headers={
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type, authorization",
    }).status_code == 403
    assert scene.client.post(route, params={"scope_id": SCOPE}, json={}).status_code == 422
    assert scene.client.post(route, json={
        "scope_id": SCOPE, "pending_key": "x" * 65,
    }).status_code == 422
    wrong_scope = scene.client.post(route, json={"scope_id": "another-project"})
    assert (wrong_scope.status_code, wrong_scope.json()) == (422, {
        "detail": {"code": "SCOPE_MISMATCH"},
    })
    response = scene.client.post(route, json={"scope_id": SCOPE})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    context = response.json()
    assert context["account_id"] == scene.account_id
    assert context["base_rev"] == 0
    assert context["include_completed"] is True
    assert context["field_keys"]["list"]
    assert all(context[key] is None for key in (
        "receipt", "pending_receipt", "latest_run", "last_success",
    ))
    with Session(scene.engine) as db:
        assert db.scalar(select(func.count(SyncRun.id))) == 0
        assert db.scalar(select(func.count(ShenbingMirrorItem.id))) == 0


def test_slots_reset_at_beijing_midnight_and_manual_is_independent(scene: Scenario) -> None:
    for hour, minute, due, next_due in (
        (8, 59, None, "09:00"),
        (9, 0, "09:00", "13:20"),
        (13, 20, "13:20", "15:30"),
        (15, 30, "15:30", "09:00"),
        (23, 59, "15:30", "09:00"),
    ):
        scene.now = AT.replace(hour=hour, minute=minute)
        context = scene.context()
        assert (context["due_at"][11:16] if context["due_at"] else None) == due
        assert context["next_due_at"][11:16] == next_due
        assert context["next_due_at"][:10] == ("2026-12-24" if hour >= 15 else "2026-12-23")
    scene.now = AT
    scheduled = scene.envelope({"due_at": scene.context()["due_at"]})
    receipt = scene.accept(sample(91))
    context = scene.context()
    assert context["base_rev"] == receipt["run_id"] and context["receipt"] is None
    assert scene.submit(scheduled, page_list(sample(91)), []).json() == {
        "detail": {"code": "STALE_BATCH"},
    }
    current = scene.envelope(scheduled["batch"])
    pages = page_list(sample(91))
    applied = scene.submit(current, pages, empty_results(scene.plan(current, pages)))
    assert applied.status_code == 200
    assert scene.context()["receipt"]["run_id"] == applied.json()["run_id"]
    scene.now = AT + timedelta(days=1)
    scene.now = scene.now.replace(hour=8, minute=50)
    assert scene.context()["due_at"] is None
    assert scene.context()["receipt"] is None
    assert (
        scene.context("scheduled/" + scheduled["batch"]["due_at"])["pending_receipt"]["run_id"]
        == applied.json()["run_id"]
    )


def test_t3_duplicate_receipt_begin_immediate_and_stale_failures(scene: Scenario) -> None:
    pages = page_list(sample(101), sample(102))
    envelope = scene.envelope({"due_at": scene.context()["due_at"]})
    results = empty_results(scene.plan(envelope, pages))
    with Session(scene.engine) as db:
        assert db.scalar(select(func.count(SyncRun.id))) == 0
        assert db.scalar(select(func.count(ShenbingMirrorItem.id))) == 0

    tokens = [seed_session(scene.engine, username=f"manager-{n}")[1] for n in range(2)]
    barrier = Barrier(2)
    statements: list[str] = []

    def capture(_connection, _cursor, statement, _params, _context, _many):
        if statement == "BEGIN IMMEDIATE" or "INSERT INTO sync_runs" in statement:
            statements.append(statement)

    def submit(token: str):
        client = browser(scene.app, token)
        try:
            barrier.wait(timeout=5)
            response = client.post(
                URL, json={**envelope, "list_pages": pages, "activities": results}
            )
            assert response.status_code == 200, response.text
            return response.json()
        finally:
            client.close()

    event.listen(scene.engine, "before_cursor_execute", capture)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            receipts = list(pool.map(submit, tokens))
    finally:
        event.remove(scene.engine, "before_cursor_execute", capture)
    assert len({row["run_id"] for row in receipts}) == 1
    assert {row["replayed"] for row in receipts} == {False, True}
    assert statements[0] == "BEGIN IMMEDIATE"
    assert sum("INSERT INTO sync_runs" in query for query in statements) == 1
    run_id = receipts[0]["run_id"]
    assert scene.context()["receipt"]["run_id"] == run_id
    for outdated in (envelope, scene.envelope(rev=0)):
        result = scene.client.post(URL, json={**outdated, "error_code": "LIST_FETCH_FAILED"})
        assert result.json() == {"ignored": True}
    scene.now = AT.replace(hour=16)
    expired = scene.envelope(envelope["batch"])
    assert scene.submit(expired, [], []).json()["replayed"] is True
    old_slot = scene.envelope({"due_at": AT.replace(hour=9, minute=0).isoformat()})
    assert scene.client.post(URL, json={**old_slot, "error_code": "LIST_FETCH_FAILED"}).json() == {
        "ignored": True,
    }
    assert (
        scene.context("scheduled/" + envelope["batch"]["due_at"])["pending_receipt"]["run_id"]
        == run_id
    )
    with Session(scene.engine) as db:
        assert db.scalar(select(func.count(SyncRun.id))) == 1


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"enabled": False}, "API_FETCH_DISABLED"),
        ({"include_completed": False}, "INCLUDE_COMPLETED_REQUIRED"),
        ({"full_project_scope": False}, "FULL_PROJECT_SCOPE_UNCONFIRMED"),
        ({"params": {"filters": '{"rules":[{"field":"version"}]}'}}, "FULL_PROJECT_SCOPE_FILTERED"),
        (
            {"params": {"filters": {"criteria": {"custom_selection": "V1"}}}},
            "FULL_PROJECT_SCOPE_FILTERED",
        ),
        (
            {"params": {"filters": {"criteria": '{"rules":'}}},
            "FULL_PROJECT_SCOPE_FILTERED",
        ),
        ({"endpoint": " "}, "API_FETCH_ENDPOINT_MISSING"),
        ({"endpoint": "/fictional/requirements?status=active"}, "FULL_PROJECT_SCOPE_FILTERED"),
    ],
)
def test_t4_requires_full_project_config(scene: Scenario, change: Json, code: str) -> None:
    config = yaml.safe_load(FIXTURE.read_bytes())
    config["extraction"]["api_fetch"].update(change)
    scene.configure(config)
    response = scene.client.post(URL + "/context", json={"scope_id": SCOPE})
    assert (response.status_code, response.json()["detail"]["code"]) == (409, code)


@pytest.mark.parametrize("variant", ["fallback-absent", "fallback-empty", "nested"])
def test_r8b_t4_rejects_effective_partial_scope_without_marking_missing(
    scene: Scenario,
    variant: str,
) -> None:
    first = scene.accept(sample(101), sample(102))
    with browser(scene.app, scene.client.cookies.get(SESSION_COOKIE), ORIGIN) as web:
        queue = "/api/v1/merge-queue"
        linked = next(
            item
            for item in web.get(queue).json()["items"]
            if item["mirror"]["external_id"] == "#102"
        )
        imported = web.post(
            f"{queue}/{linked['id']}/resolve",
            json={
                "action": "import_as_new",
                "decision_token": linked["decision_token"],
                "expected_local_row_version": linked["expected_local_row_version"],
            },
        )
        assert imported.status_code == 200
        previous_queue = web.get(queue).json()
        previous_status = web.get("/api/v1/sync/status").json()

        config = yaml.safe_load(FIXTURE.read_bytes())
        source = config["extraction"]["api_fetch"]
        filters = {"rules": [{"field": "version", "value": "V1"}], "with_closed": False}
        if variant == "nested":
            source["params"] = {"filters": json.dumps({"criteria": json.dumps(filters)})}
            source["completed_extra_params"] = {"filters": {"criteria": '{"with_closed":true}'}}
        else:
            source.pop("params")
            if variant == "fallback-empty":
                source["params"] = {}
            source["extra_query_params"] = {"filters": json.dumps(filters)}
        scene.configure(config)

        envelope = scene.envelope(rev=first["run_id"])
        pages = page_list(sample(101))
        results = [{"external_id": "#101", "source_internal_id": "10101", "pages": page_list()}]
        attempted = [
            scene.client.post(URL + "/context", json={"scope_id": SCOPE}),
            scene.client.post(URL + "/activity-plan", json={**envelope, "list_pages": pages}),
            scene.submit(envelope, pages, results),
        ]
        for response in attempted:
            assert response.status_code == 409
            assert response.json() == {"detail": {"code": "FULL_PROJECT_SCOPE_FILTERED"}}

        assert web.get(queue).json() == previous_queue
        assert web.get("/api/v1/sync/status").json() == previous_status
        with Session(scene.engine) as db:
            mirror = db.scalar(
                select(ShenbingMirrorItem).where(
                    ShenbingMirrorItem.external_id == "#102",
                )
            )
            req = db.get(Requirement, imported.json()["requirement_id"])
            assert mirror is not None and mirror.sync_state == "active"
            assert mirror.last_sync_run_id == first["run_id"]
            assert req is not None and req.shenbing_mirror_id == mirror.id
            assert db.scalars(select(SyncRun.id)).all() == [first["run_id"]]
        scene.config_file.write_bytes(FIXTURE.read_bytes())
        restored = scene.context("manual/" + envelope["batch"]["manual_id"])
        assert restored["base_rev"] == first["run_id"]
        assert restored["pending_receipt"] is None


@pytest.mark.parametrize("use_fallback", [False, True])
def test_r8b_t4_checks_selected_params_after_recursive_completion_patch(
    scene: Scenario,
    use_fallback: bool,
) -> None:
    config = yaml.safe_load(FIXTURE.read_bytes())
    source = config["extraction"]["api_fetch"]
    assert "enabled" not in source
    unfiltered = {
        "batch": "{page}",
        "filters": {"criteria": '{"rules":[],"with_closed":false,"published":true}'},
    }
    source["completed_extra_params"] = {"filters": '{"criteria":{"with_closed":true}}'}
    source["params"] = {} if use_fallback else unfiltered
    source["extra_query_params"] = (
        unfiltered if use_fallback else {"filters": {"rules": [{"field": "version"}]}}
    )
    if use_fallback:
        # The YAML full-scope flag alone cannot override an effective closed-items exclusion.
        patch = source.pop("completed_extra_params")
        scene.configure(config)
        response = scene.client.post(URL + "/context", json={"scope_id": SCOPE})
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "FULL_PROJECT_SCOPE_FILTERED"
        source["completed_extra_params"] = patch
    scene.configure(config)
    receipt = scene.accept(sample(101))
    assert (receipt["status"], receipt["total_fetched"]) == ("success", 1)


def test_t4_projection_follows_yaml_and_preserves_source_fields(scene: Scenario) -> None:
    before = scene.context()
    assert before["include_completed"] is True
    assert "custom_value:estimate" in before["field_keys"]["list"]
    assert before["field_keys"]["custom"]["collection"] == "customValues"
    assert {"object_key", "category", "message"} <= set(before["field_keys"]["activity"])
    assert "endpoint" not in str(before)
    config = yaml.safe_load(FIXTURE.read_bytes())
    config["extraction"]["api_fetch"]["field_mapping"]["estimation"] = "custom_value:points"
    scene.configure(config)
    after = scene.context()
    assert "custom_value:points" in after["field_keys"]["list"]
    assert "custom_value:estimate" not in after["field_keys"]["list"]
    row = sample(101)
    row["customValues"].append({"label": "points", "value": "4"})
    assert scene.accept(row)["status"] == "success"
    with Session(scene.engine) as db:
        mirror = db.scalar(select(ShenbingMirrorItem))
        assert mirror is not None
        assert (mirror.external_id, mirror.source_internal_id) == ("#101", "10101")
        assert (mirror.title, mirror.summary) == (row["caption"], row["body_text"])
        assert (mirror.owner_account, mirror.owner_name) == ("owner", None)
        assert (mirror.owner_source, mirror.developer_count) == ("custom_developer", 1)
        assert mirror.estimation == "4" and mirror.version_code == "v3.05.0"
        assert mirror.raw_json is not None and "unmapped_header" not in mirror.raw_json
        assert {entry["label"] for entry in mirror.raw_json["customValues"]} == {
            "engineers",
            "points",
            "test_date",
        }


def test_t4_failed_lists_and_activity_ownership_never_enter_ledger(scene: Scenario) -> None:
    complete = page_list(sample(101), sample(102), sample(103))
    repeated = page_list(sample(101), sample(101))
    total_changed = deepcopy(complete)
    total_changed[1]["total"] = 4
    missing_total = deepcopy(complete)
    del missing_total[0]["total"]
    filtered = deepcopy(complete)
    filtered[0]["filter"] = {"version": "v3"}
    no_rows = [{"page": 1, "page_size": 2, "total": 1, "rows": []}]
    cases = (
        (page_list(), "EMPTY_LIST"),
        (complete[1:], "INCOMPLETE_LIST"),
        (total_changed, "INCOMPLETE_LIST"),
        (missing_total, "INCOMPLETE_LIST"),
        (filtered, "INCOMPLETE_LIST"),
        (no_rows, "INCOMPLETE_LIST"),
        (repeated, "DUPLICATE_ITEM"),
        (page_list(sample(101, scope={"key": "9000"})), "PROJECT_MISMATCH"),
    )
    for pages, code in cases:
        envelope = scene.envelope(rev=0)
        plan = scene.client.post(URL + "/activity-plan", json={**envelope, "list_pages": pages})
        assert (plan.status_code, plan.json()["detail"]["code"]) == (422, code)
        res = scene.submit(envelope, pages, [])
        assert (res.status_code, res.json()["detail"]["code"]) == (422, code)
    envelope = scene.envelope(rev=0)
    results = empty_results(scene.plan(envelope, complete))
    forged = {**results[0], "pages": page_list({"object_key": 808, "category": "transition"})}
    response = scene.submit(envelope, complete, [forged, *results[1:]])
    assert response.json()["detail"]["code"] == "ACTIVITY_OWNERSHIP_MISMATCH"
    response = scene.submit(envelope, complete, results[1:])
    assert response.json()["detail"]["code"] == "ACTIVITY_RESULTS_MISMATCH"
    assert scene.context()["base_rev"] == 0
    with Session(scene.engine) as db:
        statuses = list(db.scalars(select(SyncRun.status).order_by(SyncRun.id)))
        assert statuses == ["empty", *(["failed"] * (len(cases) + 1))]
        assert db.scalar(select(func.count(ShenbingMirrorItem.id))) == 0
        assert db.scalar(select(func.count(SyncMergeCandidate.id))) == 0


def test_t4_partial_and_source_time_backwards_do_not_apply_local_changes(scene: Scenario) -> None:
    with browser(scene.app, scene.client.cookies.get(SESSION_COOKIE), ORIGIN) as web:
        success = scene.accept(sample(101), sample(102))
        queue = web.get("/api/v1/merge-queue").json()["items"]
        first = next(row for row in queue if row["mirror"]["external_id"] == "#101")
        link = web.post(
            f"/api/v1/merge-queue/{first['id']}/resolve",
            json={
                "action": "import_as_new",
                "decision_token": first["decision_token"],
                "expected_local_row_version": first["expected_local_row_version"],
            },
        )
        assert link.status_code == 200
        req_path = f"/api/v1/requirements/{link.json()['requirement_id']}"
        original = web.get(req_path).json()
        assert original["current_stage"] == "development"
        assert original["difficulty"] == "M"
        assert original["planned_start_date"] is None and original["planned_test_date"] is None

        earlier = sample(
            101,
            phase={"key": 700, "label": "研发中"},
            touched="2026-12-21 15:00:00",
        )
        earlier["customValues"][1]["value"] = "8"
        partial = scene.accept(earlier)
        assert (partial["status"], partial["unmapped_count"]) == ("partial", 1)
        assert scene.context()["base_rev"] == partial["run_id"]
        with Session(scene.engine) as db:
            mirrors = {row.external_id: row for row in db.scalars(select(ShenbingMirrorItem))}
            assert mirrors["#102"].sync_state == "active"
            assert mirrors["#101"].mapped_stage is None
            assert mirrors["#101"].raw_stage == "研发中"
            assert mirrors["#101"].source_updated_at.date().day == 21
        after = web.get(req_path).json()
        assert after["current_stage"] == original["current_stage"]
        assert after["row_version"] == original["row_version"]
        candidate = next(
            item
            for item in web.get("/api/v1/merge-queue").json()["items"]
            if item["mirror"]["external_id"] == "#101"
        )
        assert candidate["needs_manual_stage"] is True
        rejected = web.post(
            f"/api/v1/merge-queue/{candidate['id']}/resolve",
            json={
                "action": "apply_mirror",
                "decision_token": candidate["decision_token"],
                "expected_local_row_version": candidate["expected_local_row_version"],
                "selected_fields": ["difficulty"],
            },
        )
        assert rejected.status_code == 409

        for _ in range(6):
            response = scene.client.post(
                URL,
                json={
                    **scene.envelope(rev=partial["run_id"]),
                    "error_code": "LIST_FETCH_FAILED",
                },
            )
            assert response.status_code == 200
        view = web.get("/api/v1/sync/status").json()
        assert view["latest_run"]["status"] == "failed"
        assert view["last_success"]["status"] == "success"
        assert view["last_success"]["total_fetched"] == success["total_fetched"] == 2
        assert scene.context()["base_rev"] == partial["run_id"]
        assert scene.accept(sample(101))["status"] == "success"
        with Session(scene.engine) as db:
            missing = db.scalar(
                select(ShenbingMirrorItem).where(
                    ShenbingMirrorItem.external_id == "#102",
                )
            )
            assert missing is not None and missing.sync_state == "missing_from_latest"


def test_t4_cross_project_number_collision_keeps_previous_mirror(scene: Scenario) -> None:
    with Session(scene.engine) as db:
        db.add(ShenbingMirrorItem(external_id="#101", project_id="different", title="其他项目样本"))
        db.commit()
    envelope = scene.envelope(rev=0)
    result = scene.submit(envelope, page_list(sample(101)), [])
    assert result.status_code == 422
    assert result.json()["detail"]["code"] == "PROJECT_COLLISION"
    assert scene.context()["base_rev"] == 0
    with Session(scene.engine) as db:
        old = db.scalar(select(ShenbingMirrorItem))
        assert old is not None and old.project_id == "different"


@pytest.mark.parametrize("duration", [None, r"hold\[(\d+)\]", r"hold\[\d+\]"])
def test_r8b_t5_duration_capture_group_contract(scene: Scenario, duration: str | None) -> None:
    config = yaml.safe_load(FIXTURE.read_bytes())
    if duration is not None:
        config["extraction"]["activity_fetch"]["duration_regex"] = duration
    scene.configure(config)
    envelope, pages = scene.envelope(rev=0), page_list(sample(101))
    activities = [
        {
            "external_id": "#101",
            "source_internal_id": "10101",
            "pages": page_list(
                {
                    "object_key": 10101,
                    "category": "transition",
                    "logged_at": "2026-12-22 14:00:00",
                    "message": "route[新建]=>[研发中] hold[3]",
                }
            ),
        }
    ]
    if duration == r"hold\[\d+\]":
        calls = [
            scene.client.post(URL + "/context", json={"scope_id": SCOPE}),
            scene.client.post(URL + "/activity-plan", json={**envelope, "list_pages": pages}),
            scene.submit(envelope, pages, activities),
        ]
        for response in calls:
            assert response.status_code == 409
            assert response.json() == {"detail": {"code": "SELECTOR_CONFIG_INVALID"}}
        with Session(scene.engine) as db:
            assert db.scalar(select(func.count(SyncRun.id))) == 0
        return

    assert target_numbers(scene.plan(envelope, pages)) == ["#101"]
    response = scene.submit(envelope, pages, activities)
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert response.json()["activity_failed_count"] == 0
    with Session(scene.engine) as db:
        mirror = db.scalar(select(ShenbingMirrorItem))
        assert mirror is not None and mirror.raw_activity_json
        assert mirror.raw_activity_json[0]["duration"] == ("3" if duration else None)


def test_r8b_009_error_and_activity_result_contract(scene: Scenario) -> None:
    def attempts() -> list[tuple[int, str]]:
        with Session(scene.engine) as db:
            return [
                (run.id, run.status) for run in db.scalars(select(SyncRun).order_by(SyncRun.id))
            ]

    empty = scene.envelope(rev=0)
    plan = scene.client.post(URL + "/activity-plan", json={**empty, "list_pages": page_list()})
    assert plan.status_code == 422
    assert plan.json() == {"detail": {"code": "EMPTY_LIST"}}
    assert attempts() == []
    report = scene.client.post(URL, json={**empty, "error_code": plan.json()["detail"]["code"]})
    assert report.status_code == 200
    assert attempts() == [(report.json()["run_id"], "empty")]

    envelope, pages = scene.envelope(rev=0), page_list(sample(101), sample(102))
    targets = scene.plan(envelope, pages)["targets"]
    final = scene.submit(envelope, pages, [])
    assert final.status_code == 422
    detail = final.json()["detail"]
    assert detail["code"] == "ACTIVITY_RESULTS_MISMATCH"
    expected = [(report.json()["run_id"], "empty"), (detail["run_id"], "failed")]
    assert attempts() == expected

    for invalid in ({}, {"activities": [{**targets[0], "error_code": "ACTIVITY_FETCH_FAILED"}]}):
        reply = scene.client.post(URL, json={**envelope, "list_pages": pages, **invalid})
        assert reply.status_code == 422
        assert isinstance(reply.json()["detail"], list)
        assert attempts() == expected
    assert scene.context()["base_rev"] == 0

    results = [
        {**targets[0], "pages": [], "error_code": "ACTIVITY_FETCH_FAILED"},
        {**targets[1], "pages": page_list()},
    ]
    ingested = scene.submit(envelope, pages, results)
    assert ingested.status_code == 200
    receipt = ingested.json()
    assert (receipt["status"], receipt["activity_failed_count"]) == ("success", 1)
    assert attempts() == [*expected, (receipt["run_id"], "success")]
    assert target_numbers(scene.plan(scene.envelope(), pages)) == ["#101"]


def test_t5_dynamic_budget_empty_retry_and_source_change(scene: Scenario) -> None:
    rows = [sample(n) for n in range(101, 105)]
    pages = page_list(*rows)
    one = scene.envelope()
    one_plan = scene.plan(one, pages)
    assert target_numbers(one_plan) == ["#101", "#102"]
    first_results = empty_results(one_plan)
    first_results[0].update({"pages": [], "error_code": "ACTIVITY_FETCH_FAILED"})
    first = scene.submit(one, pages, first_results).json()
    assert (first["status"], first["activity_failed_count"]) == ("success", 1)

    scene.now += timedelta(minutes=5)
    two = scene.envelope()
    two_plan = scene.plan(two, pages)
    assert target_numbers(two_plan) == ["#103", "#104"]
    assert scene.submit(two, pages, empty_results(two_plan)).status_code == 200

    scene.now += timedelta(minutes=5)
    three = scene.envelope()
    three_plan = scene.plan(three, pages)
    assert target_numbers(three_plan) == ["#101"]
    # A capped or truncated nonempty result is not the same as a verified empty result.
    truncated = [
        {
            **three_plan["targets"][0],
            "pages": [{"page": 1, "page_size": 2, "total": 1, "rows": []}],
        }
    ]
    incomplete = scene.submit(three, pages, truncated).json()
    assert (incomplete["status"], incomplete["activity_failed_count"]) == ("success", 1)
    four = scene.envelope()
    four_plan = scene.plan(four, pages)
    assert target_numbers(four_plan) == ["#101"]
    assert scene.submit(four, pages, empty_results(four_plan)).status_code == 200
    assert not scene.plan(scene.envelope(), pages)["targets"]

    rows[1]["touched"] = "2026-12-20 10:00:00"
    assert target_numbers(scene.plan(scene.envelope(), page_list(*rows))) == ["#102"]


def test_r12a_five_pushes_keep_dynamic_errors_out_of_merge_queue(scene: Scenario) -> None:
    pages = page_list(sample(1156, "新建", customValues=[], begins=None))
    code = "ACTIVITY_FETCH_FAILED"
    incomplete = [{"page": 1, "page_size": 2, "total": 1, "rows": []}]
    unconfirmed = page_list({
        "object_key": 11156,
        "category": "transition",
        "logged_at": "2026-12-22 14:00:00",
        "message": "route[新建]=>[研发中]",
    })
    rounds = [
        ([], code, code),
        ([], code, code),
        (incomplete, None, "INCOMPLETE_ACTIVITY"),
        (unconfirmed, None, "ACTIVITY_STAGE_UNCONFIRMED"),
        (page_list(), None, None),
    ]
    token = scene.client.cookies.get(SESSION_COOKIE)
    queue_url = "/api/v1/merge-queue"
    with browser(scene.app, token, ORIGIN) as web:
        for index, (activity_pages, reported, expected) in enumerate(rounds):
            scene.now += timedelta(minutes=5)
            envelope = scene.envelope()
            target, = scene.plan(envelope, pages)["targets"]
            assert target["external_id"] == "#1156"
            result = {**target, "pages": activity_pages}
            if reported:
                result["error_code"] = reported
            response = scene.submit(envelope, pages, [result])
            assert response.status_code == 200, response.text
            receipt = response.json()
            assert (receipt["status"], receipt["unmapped_count"]) == ("success", 0)
            assert receipt["activity_failed_count"] == int(expected is not None)
            if index == 0:
                item, = web.get(queue_url).json()["items"]
                imported = web.post(f"{queue_url}/{item['id']}/resolve", json={
                    "action": "import_as_new", "decision_token": item["decision_token"],
                    "expected_local_row_version": None,
                })
                assert imported.status_code == 200, imported.text
            assert web.get(queue_url).json()["items"] == []
            assert web.get(queue_url + "/summary").json()["pending_total"] == 0
            status = web.get("/api/v1/sync/status").json()["latest_run"]
            assert status["activity_failed_count"] == int(expected is not None)
            with Session(scene.engine) as db:
                req = db.scalars(select(Requirement)).one()
                mirror = db.scalars(select(ShenbingMirrorItem)).one()
                assert req.current_stage == mirror.mapped_stage == "new"
                assert req.row_version == 1
                assert db.scalar(select(func.count(RequirementStageEvent.id))) == 1
                if expected:
                    assert mirror.activity_sync_error.split()[-1] == expected
                    assert mirror.activity_checked_at is None
                else:
                    assert mirror.activity_sync_error is None
                    assert mirror.activity_checked_at is not None
                    assert mirror.activity_synced_at is None
        assert not scene.plan(scene.envelope(), pages)["targets"]


@pytest.mark.parametrize("has_done_date", [False, True])
def test_t5_historical_backfill_keeps_business_decisions(scene: Scenario, has_done_date: bool):
    done = "2024-02-03 09:07:05" if has_done_date else None
    completed = sample(101, "完成", finished=done)
    initial = scene.accept(completed)
    manager_token = scene.client.cookies.get(SESSION_COOKIE)
    assert initial["status"] == "success"
    with browser(scene.app, manager_token, ORIGIN) as web:
        queue_url = "/api/v1/merge-queue"
        (pending,) = web.get(queue_url).json()["items"]
        resolved = web.post(
            f"{queue_url}/{pending['id']}/resolve",
            json={
                "action": "import_as_new",
                "decision_token": pending["decision_token"],
                "expected_local_row_version": pending["expected_local_row_version"],
            },
        )
        assert resolved.status_code == 200
        assert resolved.json()["resolved_by_account_id"] is not None
        requirement_id = resolved.json()["requirement_id"]
        req_url = f"/api/v1/requirements/{requirement_id}"
        baseline = web.get(req_url).json()
        assert baseline["actual_release_date"] == ("2024-02-03" if has_done_date else None)

        # Refresh the source timestamp and version. The candidate exists before the historical
        # transition arrives, so the backfill itself can be compared against the same observation.
        new = sample(
            101,
            "完成",
            finished=done,
            edition={"label": "v3.06.0"},
            touched="2026-12-23 09:00:00",
        )
        pages = page_list(new)
        delayed = scene.envelope()
        failed = empty_results(scene.plan(delayed, pages))
        failed[0].update({"pages": [], "error_code": "ACTIVITY_FETCH_FAILED"})
        assert scene.submit(delayed, pages, failed).status_code == 200
        (candidate,) = web.get(queue_url).json()["items"]
        assert candidate["candidate_type"] == "field_conflict"
        assert candidate["resolved_by_account_id"] is None
        decision = candidate["decision_token"]
        retry = scene.envelope()
        result = {
            **scene.plan(retry, pages)["targets"][0],
            "pages": page_list(
                {
                    "object_key": 10101,
                    "category": "transition",
                    "logged_at": "2024-02-03 09:07:05",
                    "message": "route[UAT测试中]=>[完成]",
                }
            ),
        }
        scene.now += timedelta(minutes=5)
        accepted = scene.submit(retry, pages, [result])
        assert accepted.status_code == 200, accepted.text
        assert scene.submit(retry, pages, [result]).json()["replayed"] is True
        assert scene.accept(new)["status"] == "success"
        after = web.get(req_url).json()
        assert after["actual_release_date"] == baseline["actual_release_date"]
        assert after["row_version"] == baseline["row_version"]
        (updated,) = web.get(queue_url).json()["items"]
        assert updated["decision_token"] == decision
        assert updated["mirror"]["revision"] == candidate["mirror"]["revision"]
        assert updated["diff_json"] == candidate["diff_json"]
    reopened = create_app(scene.engine, scene.app.state.settings)
    with browser(reopened, manager_token, ORIGIN) as web:
        assert web.get(queue_url).json()["items"][0]["decision_token"] == decision
        with Session(scene.engine) as db:
            events = list(
                db.scalars(
                    select(RequirementStageEvent)
                    .where(
                        RequirementStageEvent.requirement_id == requirement_id,
                    )
                    .order_by(RequirementStageEvent.id)
                )
            )
            assert [row.event_type for row in events] == ["baseline_import", "evidence_backfill"]
            assert events[0].source_observation == events[1].source_observation

        kept = web.post(
            f"{queue_url}/{updated['id']}/resolve",
            json={
                "action": "keep_local",
                "decision_token": decision,
                "expected_local_row_version": updated["expected_local_row_version"],
            },
        )
        assert kept.status_code == 200
        assert kept.json()["resolved_by_account_id"] == scene.context()["account_id"]
        assert kept.json()["resolved_at"] is not None
        scene.accept({**new, "edition": {"label": "v3.07.0"}})
        (reopened_candidate,) = web.get(queue_url).json()["items"]
        assert reopened_candidate["id"] == updated["id"]
        assert reopened_candidate["resolved_by_account_id"] is None
        assert reopened_candidate["resolved_at"] is None


def test_t6_fresh_push_invalidates_stale_bulk_decision_atomically(scene: Scenario) -> None:
    scene.accept(sample(101), sample(102))
    with browser(scene.app, scene.client.cookies.get(SESSION_COOKIE), ORIGIN) as web:
        queue_url = "/api/v1/merge-queue"
        old = web.get(queue_url).json()["items"]
        source = FastAPI()
        source_rows = [sample(101, "UAT测试中"), sample(102), sample(103)]

        @source.get("/fictional/requirements")
        def list_source(page: int, limit: int) -> Json:
            offset = (page - 1) * limit
            return {"rows": source_rows[offset : offset + limit], "total": len(source_rows)}

        with TestClient(source, base_url="http://fictional-source.test") as fake:
            pages = [
                {
                    "page": number,
                    "page_size": 2,
                    **fake.get(
                        "/fictional/requirements",
                        params={"page": number, "limit": 2},
                    ).json(),
                }
                for number in (1, 2)
            ]
        envelope = scene.envelope()
        plan = scene.plan(envelope, pages)
        assert scene.submit(envelope, pages, empty_results(plan)).status_code == 200
        invalid = web.post(
            queue_url + "/batch-resolve",
            json={
                "action": "import_as_new",
                "candidate_ids": [item["id"] for item in old],
                "expected_decisions": {
                    item["id"]: {
                        "decision_token": item["decision_token"],
                        "expected_local_row_version": item["expected_local_row_version"],
                    }
                    for item in old
                },
            },
        )
        assert invalid.status_code == 409
        assert len(web.get(queue_url).json()["items"]) == 3
        with Session(scene.engine) as db:
            assert db.scalar(select(func.count(Requirement.id))) == 0
