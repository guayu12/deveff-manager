from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from threading import Barrier, Event

import pytest
from conftest import ORIGIN, TEST_PASSWORD, seed_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, select
from sqlalchemy.orm import Session

from app.api import accounts
from app.core.config import Settings
from app.core.database import begin_immediate_if_sqlite
from app.core.security import SESSION_COOKIE, hash_password
from app.core.time_utils import ensure_utc, utcnow
from app.main import create_app
from app.models import Account, LoginSession, Requirement, ShenbingMirrorItem

NEW_PASSWORD = "fictional-replacement"


@lru_cache
def fixture_password_hash() -> str:
    return hash_password(TEST_PASSWORD)


def web(app: FastAPI, token: str | None = None, base_url: str = ORIGIN) -> TestClient:
    browser = TestClient(app, base_url=base_url, headers={"Origin": base_url})
    if token is not None:
        browser.cookies.set(SESSION_COOKIE, token)
    return browser


def login(client: TestClient, name: str = "fixture", password: str = TEST_PASSWORD):
    return client.post("/api/v1/auth/login", json={"username": name, "password": password})


def test_role_matrix(application: FastAPI, db_engine: Engine) -> None:
    _, manager_token = seed_session(db_engine, password_hash=fixture_password_hash())
    _, member_token = seed_session(db_engine, "member", username="member-example")
    with web(application, manager_token) as manager:
        with Session(db_engine) as db:
            mirror = ShenbingMirrorItem(external_id="#19", title="合成镜像", mapped_stage="new")
            db.add(mirror)
            db.flush()
            req = Requirement(
                external_id="#19", title="合成需求", current_stage="new",
                shenbing_mirror_id=mirror.id,
            )
            db.add(req)
            db.commit()
            requirement_id = req.id
        req_path = f"/api/v1/requirements/{requirement_id}"
        assert manager.get(req_path).json()["mirror_summary"]["mapped_stage"] == "new"
        private = (
            "/accounts", "/insights/calibration", "/insights/calibration/99/markdown",
            "/mirror-items", "/merge-queue", "/merge-queue/summary",
        )
        readable = (
            "/workbench/summary", "/workbench/workload", "/workbench/schedule",
            "/requirements", f"/requirements/{requirement_id}",
            f"/requirements/{requirement_id}/timeline", "/versions", "/uat-support", "/deployments",
            "/insights/overview", "/insights/overview/markdown", "/insights/devex", "/sync/status",
            "/auth/me",
        )
        writes = (
            ("POST", "/accounts"), ("PATCH", "/accounts/1"), ("POST", "/requirements"),
            ("PATCH", f"/requirements/{requirement_id}"),
            ("POST", f"/requirements/{requirement_id}/link-shenbing"),
            ("POST", f"/requirements/{requirement_id}/defects"),
            ("POST", f"/requirements/{requirement_id}/rework-tags"),
            ("DELETE", f"/requirements/{requirement_id}/rework-tags/1"),
            ("POST", "/versions"), ("PATCH", "/versions/1"), ("PATCH", "/defects/1"),
            ("POST", "/uat-support"), ("PATCH", "/uat-support/1"),
            ("POST", "/deployments"), ("DELETE", "/deployments/1"),
            ("POST", "/merge-queue/1/resolve"), ("POST", "/merge-queue/batch-resolve"),
        )
        with web(application) as anonymous, web(application, member_token) as member:
            assert anonymous.get("/api/v1/health").json() == {"status": "ok"}
            for path in readable + private:
                assert anonymous.get(f"/api/v1{path}").status_code == 401, path
            for path in readable:
                assert member.get(f"/api/v1{path}").status_code == 200, path
            for method, path in writes:
                assert anonymous.request(method, f"/api/v1{path}", json={}).status_code == 401, path
                assert member.request(method, f"/api/v1{path}", json={}).status_code == 403, path
            for path in private:
                assert member.get(
                    f"/api/v1{path}", headers={"X-DevEff-Role": "manager"},
                ).status_code == 403, path
            for path in (req_path, req_path + "/timeline"):
                dto = member.get(path).json()
                dto = dto.get("requirement", dto)
                assert dto["title"] == "合成需求"
                assert all(dto.get(field) is None for field in (
                    "mirror_summary", "shenbing_mirror_id", "row_version",
                    "local_schedule_override",
                ))
            assert member.get("/api/v1/requirements").json()[0]["row_version"] is None
            survey = {"items": [{"dimension": "review_wait", "score": 4}]}
            assert anonymous.post("/api/v1/insights/devex", json=survey).status_code == 401
            assert member.post("/api/v1/insights/devex", json=survey).status_code == 201


def test_account_lifecycle(application: FastAPI, db_engine: Engine) -> None:
    seed_session(db_engine, password_hash=fixture_password_hash())
    with web(application) as admin, web(application) as member, web(application) as other:
        bad = login(admin, password="wrong")
        assert bad.status_code == 401
        reply = login(admin)
        assert set(reply.json()) == {"id", "username", "role"}
        cookie = reply.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Max-Age=604800" in cookie
        assert "Secure" not in cookie
        raw_cookie = admin.cookies.get(SESSION_COOKIE)
        with Session(db_engine) as db:
            sessions = db.scalars(select(LoginSession)).all()
            assert raw_cookie not in {item.token_digest for item in sessions}
            assert all(timedelta(days=6, hours=23) < ensure_utc(item.expires_at) - utcnow()
                       <= timedelta(days=7) for item in sessions)
        for path in ("/api/v1/auth/me", "/api/v1/accounts"):
            content = admin.get(path).text
            assert not any(value in content for value in (
                TEST_PASSWORD, fixture_password_hash(), raw_cookie,
            ))
        admin_path = f"/api/v1/accounts/{reply.json()['id']}"
        assert admin.patch(admin_path, json={"role": "member"}).status_code == 409
        assert admin.patch(admin_path, json={"is_active": False}).status_code == 409
        payload = {"username": "demo-member", "password": TEST_PASSWORD}
        created = admin.post("/api/v1/accounts", json=payload)
        assert created.status_code == 201 and created.json()["role"] == "member"
        assert "password" not in created.text
        assert admin.post("/api/v1/accounts", json=payload).status_code == 409
        path = f"/api/v1/accounts/{created.json()['id']}"
        for browser in (member, other):
            assert login(browser, payload["username"]).status_code == 200
        assert member.post("/api/v1/auth/logout").status_code == 204
        assert member.get("/api/v1/auth/me").status_code == 401
        assert other.get("/api/v1/auth/me").status_code == 200
        assert login(member, payload["username"]).status_code == 200
        change = "/api/v1/auth/change-password"
        body = {"current_password": TEST_PASSWORD, "new_password": NEW_PASSWORD}
        assert member.post(change, json={**body, "id": reply.json()["id"]}).status_code == 422
        assert member.post(change, json={**body, "current_password": "wrong"}).status_code == 403
        assert member.get("/api/v1/auth/me").status_code == 200
        assert member.post(change, json=body).status_code == 204
        assert other.get("/api/v1/auth/me").status_code == 401
        assert login(member, payload["username"]).status_code == 401
        assert login(member, payload["username"], NEW_PASSWORD).status_code == 200
        assert admin.patch(path, json={"password": TEST_PASSWORD}).status_code == 200
        assert member.get("/api/v1/auth/me").status_code == 401
        assert login(member, payload["username"], NEW_PASSWORD).status_code == 401
        assert login(member, payload["username"]).status_code == 200
        assert admin.patch(path, json={"is_active": False}).status_code == 200
        assert member.get("/api/v1/auth/me").status_code == 401
        assert login(member, payload["username"]).status_code == 401
        assert admin.patch(path, json={"is_active": True, "role": "manager"}).status_code == 200
        assert login(member, payload["username"]).json()["role"] == "manager"
        assert member.get("/api/v1/accounts").status_code == 200
        assert admin.patch(path, json={"role": "member"}).status_code == 200
        assert member.get("/api/v1/auth/me").status_code == 401
        assert login(member, payload["username"]).json()["role"] == "member"
        assert member.get("/api/v1/accounts").status_code == 403
        with Session(db_engine) as db:
            assert db.get(Account, created.json()["id"]).password_hash != fixture_password_hash()


def test_origin_host_error_privacy_and_static(
    db_engine: Engine, tmp_path: Path,
) -> None:
    state = tmp_path / "frontend"
    state.mkdir()
    (state / "index.html").write_text("<h1>Workstation</h1>", encoding="utf-8")
    (state / "docs").mkdir()
    (state / "docs/index.html").write_text("unreachable", encoding="utf-8")
    secure_origin = "https://deveff.example.test:18000"
    settings = Settings(
        deveff_origin=secure_origin, frontend_dist_dir=state, serve_frontend_dist=True,
    )
    app = create_app(db_engine, settings)
    seed_session(db_engine, password_hash=fixture_password_hash())
    with web(app, base_url=secure_origin) as client:
        assert client.get("/").status_code == 200
        invalid_host = client.get("/api/v1/health", headers={"Host": "other.example.test"})
        assert invalid_host.status_code == 400
        for path in ("/docs", "/redoc", "/openapi.json", "/api/v1/insights/calibration-guard",
                     "/api/v1/sync/trigger", "/api/v1/ai/acp/status"):
            assert client.get(path).status_code == 404
        response = login(client)
        assert "; Secure" in response.headers["set-cookie"]
        for origin in (
            "null", "http://deveff.example.test:18000", "https://deveff.example.test",
            secure_origin + "/", "chrome-extension://meimmnfcghmcbfgkjfapaakaaeekkcjg",
        ):
            denied = client.post("/api/v1/requirements", json={"title": "合成"}, headers={
                "Origin": origin,
            })
            assert denied.status_code == 403
            assert "access-control-allow-origin" not in denied.headers
            assert client.get("/api/v1/accounts", headers={"Origin": origin}).status_code == 403
        del client.headers["Origin"]
        assert client.post("/api/v1/auth/logout").status_code == 403
        client.headers["Origin"] = secure_origin
        confidential = "fixture-private-input"
        for url, payload in [
            ("/auth/change-password", {"current_password": {"value": confidential}}),
            ("/auth/login", {"password": confidential}),
            ("/accounts", {"username": "x", "password": {"value": confidential}}),
            ("/insights/devex", {"items": [{"comment": confidential, "score": 0}]}),
        ]:
            invalid = client.post(f"/api/v1{url}", json=payload)
            assert invalid.status_code == 422 and confidential not in invalid.text
            assert "input" not in invalid.json()
        assert "no-store" in client.get("/api/v1/auth/me").headers["cache-control"]


def test_password_only_patch_preserves_another_managers_changes(
    application: FastAPI, db_engine: Engine,
) -> None:
    _, first_token = seed_session(db_engine, username="first-manager")
    _, second_token = seed_session(db_engine, username="second-manager")
    target_id, target_token = seed_session(
        db_engine, username="edited-account", password_hash=fixture_password_hash(),
    )
    path = f"/api/v1/accounts/{target_id}"
    with (
        web(application, first_token) as first,
        web(application, second_token) as second,
        web(application, target_token) as target,
    ):
        old = next(row for row in first.get("/api/v1/accounts").json() if row["id"] == target_id)
        assert (old["role"], old["is_active"]) == ("manager", True)
        assert second.patch(path, json={"role": "member", "is_active": False}).status_code == 200
        reset = first.patch(path, json={"password": NEW_PASSWORD})
        assert reset.status_code == 200
        assert (reset.json()["role"], reset.json()["is_active"]) == ("member", False)
        assert target.get("/api/v1/auth/me").status_code == 401
        assert login(target, "edited-account", NEW_PASSWORD).status_code == 401

        explicit = second.patch(path, json={"is_active": True})
        assert explicit.status_code == 200 and explicit.json()["role"] == "member"
        assert login(target, "edited-account", NEW_PASSWORD).json()["role"] == "member"
        assert target.get("/api/v1/accounts").status_code == 403


def test_expiry_and_last_manager_concurrency(application: FastAPI, db_engine: Engine) -> None:
    _, expired = seed_session(db_engine, "member", username="expired", ttl=timedelta(seconds=-1))
    accounts_by_token = [seed_session(db_engine, username=name) for name in ("one", "two")]
    barrier = Barrier(2)

    def demote(account_and_token: tuple[int, str]) -> int:
        account_id, token = account_and_token
        barrier.wait(timeout=5)
        with web(application, token) as client:
            response = client.patch(f"/api/v1/accounts/{account_id}", json={"role": "member"})
            return response.status_code

    with web(application, expired) as client:
        assert client.get("/api/v1/auth/me").status_code == 401
    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(demote, accounts_by_token)) == [200, 409]
    with Session(db_engine) as db:
        assert len(db.scalars(select(Account).where(Account.role == "manager")).all()) == 1
        db.execute(select(Account.id))
        with pytest.raises(RuntimeError, match="active transaction"), begin_immediate_if_sqlite(db):
            pytest.fail("An existing transaction must be rejected")


def test_password_work_runs_outside_lock_and_revoked_manager_cannot_write(
    application: FastAPI, db_engine: Engine, monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor_id, actor_token = seed_session(db_engine, username="actor")
    _, second_token = seed_session(db_engine, username="second")
    started, resume = Event(), Event()
    statements: list[str] = []

    def record(_conn, _cursor, statement, _params, _ctx, _many):
        statements.append(statement)

    def slow_hash(password: str) -> str:
        started.set()
        assert resume.wait(8)
        return hash_password(password)

    monkeypatch.setattr(accounts, "hash_password", slow_hash)
    with web(application, actor_token) as actor, web(application, second_token) as second:
        event.listen(db_engine, "before_cursor_execute", record)
        try:
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(actor.post, "/api/v1/accounts", json={
                    "username": "must-not-create", "password": TEST_PASSWORD,
                })
                try:
                    assert started.wait(5)
                    assert second.patch(
                        f"/api/v1/accounts/{actor_id}", json={"role": "member"},
                    ).status_code == 200
                finally:
                    resume.set()
                assert future.result(timeout=8).status_code == 401
            created = second.post("/api/v1/requirements", json={"title": "事务复核"})
            assert created.status_code == 201
        finally:
            event.remove(db_engine, "before_cursor_execute", record)
    assert "BEGIN IMMEDIATE" in statements
    insert = next(i for i, statement in enumerate(statements)
                  if statement.startswith("INSERT INTO requirements"))
    begin = max(
        i for i, statement in enumerate(statements[:insert]) if statement == "BEGIN IMMEDIATE"
    )
    assert any("JOIN sessions" in statement for statement in statements[begin + 1:insert])
