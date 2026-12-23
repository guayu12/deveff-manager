from __future__ import annotations

import secrets
from collections.abc import Generator
from datetime import timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.core.config import BACKEND_DIR, Settings, get_settings
from app.core.database import build_engine
from app.core.security import SESSION_COOKIE, SESSION_TTL, session_digest
from app.core.time_utils import utcnow
from app.main import create_app
from app.models import Account, LoginSession
from app.models.accounts import AccountRole

ORIGIN = "http://127.0.0.1:8000"
TEST_PASSWORD = "fictional-password"


@pytest.fixture(autouse=True)
def _reset_settings_cache(monkeypatch: pytest.MonkeyPatch) -> Generator[None, None, None]:
    monkeypatch.delenv("DEVEFF_ENV_FILE", raising=False)
    monkeypatch.setenv("DEVEFF_ORIGIN", ORIGIN)
    monkeypatch.setenv("DEVEFF_ENV", "production")
    monkeypatch.setenv("SERVE_FRONTEND_DIST", "false")
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


@pytest.fixture()
def temp_db_url(tmp_path: Path) -> str:
    return f"sqlite:///{(tmp_path / 'test_deveff.db').as_posix()}"


@pytest.fixture()
def db_engine(temp_db_url: str) -> Generator[Engine, None, None]:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", temp_db_url)
    command.upgrade(cfg, "head")
    eng = build_engine(temp_db_url)
    try:
        yield eng
    finally:
        eng.dispose()


@pytest.fixture()
def db_session(db_engine: Engine) -> Generator[Session, None, None]:
    factory = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    with factory() as session:
        yield session


@pytest.fixture()
def application(db_engine: Engine) -> FastAPI:
    return create_app(db_engine, Settings(serve_frontend_dist=False))


def seed_session(
    engine: Engine, role: AccountRole = "manager", *, username: str = "fixture",
    password_hash: str = "unused", ttl: timedelta = SESSION_TTL,
) -> tuple[int, str]:
    token = secrets.token_urlsafe(32)
    with Session(engine) as db:
        account = Account(username=username, role=role, password_hash=password_hash)
        db.add(account)
        db.flush()
        account_id = account.id
        db.add(LoginSession(
            token_digest=session_digest(token), account_id=account_id, expires_at=utcnow() + ttl,
        ))
        db.commit()
    return account_id, token


@pytest.fixture()
def client(application: FastAPI, db_engine: Engine) -> Generator[TestClient, None, None]:
    _, token = seed_session(db_engine)
    with TestClient(application, base_url=ORIGIN, headers={"Origin": ORIGIN}) as test_client:
        test_client.cookies.set(SESSION_COOKIE, token)
        yield test_client
