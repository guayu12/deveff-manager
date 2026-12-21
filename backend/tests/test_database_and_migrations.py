from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import BACKEND_DIR
from app.core.database import backup_sqlite_database, build_engine
from app.models import DevExPulseResponse, Requirement, RequirementStageEvent


def _make_alembic_config(db_url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def test_initial_schema_roundtrip(tmp_path: Path) -> None:
    db_path = tmp_path / "alembic_test.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    cfg = _make_alembic_config(db_url)
    (revision,) = list(ScriptDirectory.from_config(cfg).walk_revisions())
    assert revision.revision == "20261218_0001"
    assert revision.down_revision is None

    expected = {
        "ai_reports",
        "collaboration_credits",
        "defects",
        "deployments",
        "devex_pulse_responses",
        "requirement_stage_events",
        "requirements",
        "shenbing_mirror_items",
        "shenbing_raw_snapshots",
        "sync_merge_candidates",
        "sync_runs",
        "uat_support_items",
        "users_identity_map",
        "versions",
    }
    command.upgrade(cfg, "head")
    _check_initial_schema(cfg, db_url, expected)
    command.downgrade(cfg, "base")
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [
            ("alembic_version",),
        ]
        assert db.execute("SELECT version_num FROM alembic_version").fetchall() == []
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []

    command.upgrade(cfg, "head")
    _check_initial_schema(cfg, db_url, expected)


def _check_initial_schema(cfg: Config, db_url: str, expected_tables: set[str]) -> None:
    command.check(cfg)
    engine = build_engine(db_url)
    try:
        with engine.connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == (
                "20261218_0001"
            )
            assert conn.execute(text("PRAGMA journal_mode")).scalar_one() == "wal"
            assert conn.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
            assert conn.execute(text("PRAGMA busy_timeout")).scalar_one() >= 5000
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
        inspector = inspect(engine)
        assert set(inspector.get_table_names()) == expected_tables | {"alembic_version"}

        req_cols = {column["name"] for column in inspector.get_columns("requirements")}
        assert {"initial_planned_start_date", "initial_planned_test_date", "rework_tags_json"} <= (
            req_cols
        )
        assert req_cols.isdisjoint(
            {
                "needs_regression",
                "regression_done",
                "planned_release_date",
                "initial_planned_release_date",
            }
        )
        mirror_cols = {column["name"] for column in inspector.get_columns("shenbing_mirror_items")}
        assert {"due_date", "planned_start_date", "planned_test_date"} <= mirror_cols
        assert "planned_release_date" not in mirror_cols
        version_cols = {column["name"] for column in inspector.get_columns("versions")}
        assert {
            "planned_release_date",
            "planned_freeze_date",
            "version_kind",
            "product_prefix",
        } <= (version_cols)
        event_cols = {
            column["name"] for column in inspector.get_columns("requirement_stage_events")
        }
        assert {"source_occurred_at", "source_evidence", "source_observation"} <= event_cols
        pulse_cols = {column["name"] for column in inspector.get_columns("devex_pulse_responses")}
        assert "submitted_date" in pulse_cols
        assert pulse_cols.isdisjoint(
            {"user_id", "employee_id", "name", "email", "shenbing_account"}
        )
    finally:
        engine.dispose()


@pytest.fixture
def migrated_session(tmp_path: Path) -> Iterator[Session]:
    url = f"sqlite:///{(tmp_path / 'append_only.db').as_posix()}"
    command.upgrade(_make_alembic_config(url), "head")
    engine = build_engine(url)
    try:
        with Session(engine) as session:
            yield session
    finally:
        engine.dispose()


def test_append_only_stage_events_block_orm_update_and_delete(migrated_session: Session) -> None:
    """RequirementStageEvent is strictly append-only (ORM blocks both UPDATE and DELETE)."""
    now = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
    req = Requirement(
        external_id="SB-APPEND-1",
        title="不可变事件保护测试",
        current_stage="development",
        stage_entered_at=now,
        created_at=now,
        updated_at=now,
    )
    migrated_session.add(req)
    migrated_session.flush()

    ev = RequirementStageEvent(
        requirement_id=req.id,
        from_stage=None,
        to_stage="development",
        event_type="enter",
        source="manual",
        data_confidence="confirmed",
        occurred_at=now,
        observed_at=now,
        note="初始事件",
    )
    migrated_session.add(ev)
    migrated_session.commit()
    req_id = req.id
    ev_id = ev.id

    # Raw SQL bypasses the ORM guards. The FK must still protect the parent.
    with pytest.raises(IntegrityError, match="FOREIGN KEY constraint failed"):
        migrated_session.execute(text("DELETE FROM requirements WHERE id = :id"), {"id": req_id})
    migrated_session.rollback()

    # Attempting to mutate an existing event row MUST raise RuntimeError
    ev.note = "试图篡改历史"
    with pytest.raises(RuntimeError, match="append-only"):
        migrated_session.flush()
    migrated_session.rollback()

    # Attempting to delete an existing event row MUST raise RuntimeError
    loaded_ev = migrated_session.get(RequirementStageEvent, ev_id)
    assert loaded_ev is not None
    migrated_session.delete(loaded_ev)
    with pytest.raises(RuntimeError, match="append-only"):
        migrated_session.flush()
    migrated_session.rollback()

    assert migrated_session.get(RequirementStageEvent, ev_id) is not None


def test_sqlite_online_backup_integrity(tmp_path: Path) -> None:
    """SQLite Online Backup API creates a consistent, readable snapshot while WAL is active."""
    src_path = tmp_path / "live.db"
    dst_path = tmp_path / "backups" / "live_backup.db"
    db_url = f"sqlite:///{src_path.as_posix()}"
    cfg = _make_alembic_config(db_url)
    command.upgrade(cfg, "head")

    engine = build_engine(db_url)
    try:
        with Session(engine) as session:
            session.add(
                DevExPulseResponse(
                    quarter="2026-Q4",
                    dimension="flow_efficiency",
                    score=4,
                    comment="本地备份验证",
                    submitted_date=date(2026, 12, 16),
                )
            )
            session.commit()

        result_path = backup_sqlite_database(src_path, dst_path)
        assert result_path.exists()
        assert result_path.stat().st_size > 0

        conn = sqlite3.connect(str(result_path))
        try:
            integrity = conn.execute("PRAGMA integrity_check;").fetchone()
            assert integrity is not None and integrity[0] == "ok"
            count = conn.execute("SELECT COUNT(*) FROM devex_pulse_responses;").fetchone()
            assert count is not None and count[0] == 1
        finally:
            conn.close()
    finally:
        engine.dispose()
