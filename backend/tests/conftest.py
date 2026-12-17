from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.core.config import BACKEND_DIR, get_settings
from app.core.database import build_engine, get_db
from app.main import create_app


@pytest.fixture(autouse=True)
def _reset_settings_cache(monkeypatch: pytest.MonkeyPatch) -> Generator[None, None, None]:
    """Ensure every test starts with clean, deterministic settings independent of local .env."""
    monkeypatch.setenv("DEVEFF_ENV", "development")
    monkeypatch.setenv("ALLOW_MOCK_WRITE", "false")
    monkeypatch.setenv("DEVEFF_DEFAULT_ROLE", "member")
    monkeypatch.setenv("DEVEFF_MANAGER_TOKEN", "")
    monkeypatch.setenv("DEVEFF_INGEST_TOKEN", "")
    monkeypatch.setenv("DEVEFF_TRUST_ROLE_HEADER", "false")
    monkeypatch.setenv("ACP_MODE", "mock_acp")
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


@pytest.fixture()
def temp_db_url(tmp_path: Path) -> str:
    db_file = tmp_path / "test_deveff.db"
    return f"sqlite:///{db_file.as_posix()}"


@pytest.fixture()
def db_engine(temp_db_url: str) -> Generator[Engine, None, None]:
    """Provision every test DB via Alembic `upgrade head` to guarantee schema parity."""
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
    factory = sessionmaker(
        bind=db_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    session = factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db_engine: Engine) -> Generator[TestClient, None, None]:
    factory = sessionmaker(
        bind=db_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )

    def _override_get_db() -> Generator[Session, None, None]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app = create_app(db_engine=db_engine)
    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
