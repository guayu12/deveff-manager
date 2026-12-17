from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import inspect, select, text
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


def test_alembic_upgrade_check_downgrade_and_sqlite_wal(tmp_path: Path) -> None:
    db_path = tmp_path / "alembic_test.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    cfg = _make_alembic_config(db_url)

    command.upgrade(cfg, "head")
    # P0-06: Alembic schema parity MUST be zero-diff against ORM models
    command.check(cfg)

    engine = build_engine(db_url)
    try:
        with engine.connect() as conn:
            journal_mode = str(conn.execute(text("PRAGMA journal_mode;")).scalar()).lower()
            foreign_keys = int(conn.execute(text("PRAGMA foreign_keys;")).scalar() or 0)
            busy_timeout = int(conn.execute(text("PRAGMA busy_timeout;")).scalar() or 0)

        assert journal_mode == "wal"
        assert foreign_keys == 1
        assert busy_timeout >= 5000

        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        expected = {
            "users_identity_map",
            "versions",
            "requirements",
            "requirement_stage_events",
            "defects",
            "deployments",
            "collaboration_credits",
            "sync_runs",
            "shenbing_raw_snapshots",
            "devex_pulse_responses",
            "uat_support_items",
            "ai_reports",
        }
        assert expected.issubset(tables)

        req_cols = {c["name"] for c in inspector.get_columns("requirements")}
        for col in (
            "code_reviewer_id",
            "row_version",
            "initial_planned_start_date",
            "initial_planned_test_date",
            "initial_planned_release_date",
            "local_schedule_override",
            "is_blocked",
            "blocker_reason",
            "blocker_next_action",
            "blocker_next_check_date",
            "needs_regression",
            "regression_done",
            "actual_release_date",
            "is_archived",
        ):
            assert col in req_cols

        # Privacy guardrail: devex_pulse_responses MUST NEVER contain user identifying columns
        pulse_cols = {c["name"] for c in inspector.get_columns("devex_pulse_responses")}
        forbidden_cols = {"user_id", "employee_id", "name", "email", "shenbing_account"}
        assert pulse_cols.isdisjoint(forbidden_cols)
        assert "submitted_date" in pulse_cols
    finally:
        engine.dispose()

    # Round-trip downgrade & re-upgrade + re-check
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    command.check(cfg)


def test_append_only_stage_events_block_orm_update_and_delete(db_session: Session) -> None:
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
    db_session.add(req)
    db_session.flush()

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
    db_session.add(ev)
    db_session.commit()

    # Attempting to mutate an existing event row MUST raise RuntimeError
    ev.note = "试图篡改历史"
    with pytest.raises(RuntimeError, match="append-only"):
        db_session.flush()
    db_session.rollback()

    # Attempting to delete an existing event row MUST raise RuntimeError
    loaded_ev = db_session.get(RequirementStageEvent, ev.id)
    assert loaded_ev is not None
    db_session.delete(loaded_ev)
    with pytest.raises(RuntimeError, match="append-only"):
        db_session.flush()
    db_session.rollback()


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


def test_dual_ledger_migration_roundtrip_preserves_populated_wave_one_db(tmp_path: Path) -> None:
    path = tmp_path / "populated.db"
    url = f"sqlite:///{path}"
    cfg = _make_alembic_config(url)
    command.upgrade(cfg, "head")
    engine = build_engine(url)
    with Session(engine) as db:
        requirement = Requirement(
            external_id="SB-HISTORY", title="历史数据", current_stage="self_test",
        )
        db.add(requirement)
        db.flush()
        req_id = requirement.id
        db.add(RequirementStageEvent(
            requirement_id=req_id, to_stage="self_test", source="manual", event_type="enter",
        ))
        db.commit()
    engine.dispose()

    command.downgrade(cfg, "20261216_0001")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT title FROM requirements WHERE id=?", (req_id,)).fetchone() == (
            "历史数据",
        )
        assert db.execute("SELECT requirement_id FROM requirement_stage_events").fetchall() == [
            (req_id,),
        ]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        columns = {row[1] for row in db.execute("PRAGMA table_info(requirements)")}
        assert "shenbing_mirror_id" not in columns
    command.upgrade(cfg, "head")
    command.check(cfg)
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT external_id, source_kind, current_stage FROM requirements"
        ).fetchall() == [("SB-HISTORY", "linked_shenbing", "self_test")]
        assert db.execute("SELECT requirement_id FROM requirement_stage_events").fetchall() == [
            (req_id,),
        ]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_dual_ledger_prevents_destructive_downgrade_without_explicit_opt_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "protect.db"
    cfg = _make_alembic_config(f"sqlite:///{path}")
    command.upgrade(cfg, "head")
    with sqlite3.connect(path) as db:
        db.execute("""
            INSERT INTO requirements (
                id, external_id, local_code, source_kind, title, summary, current_stage,
                stage_entered_at, created_at, updated_at, local_schedule_override,
                xl_split_warning, is_blocked, needs_regression, regression_done,
                reopen_count, row_version, is_archived
            ) VALUES (
                5, 'LOC-0001', 'LOC-0001', 'local_only', 'local', '', 'development',
                CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
                0, 0, 0, 0, 0, 0, 1, 0
            )
        """)
    monkeypatch.delenv("DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE", raising=False)
    with pytest.raises(RuntimeError, match="DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE"):
        command.downgrade(cfg, "20261217_0002")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "20261217_0003",
        )
    monkeypatch.setenv("DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE", "1")
    command.downgrade(cfg, "20261217_0002")
    monkeypatch.delenv("DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE")
    with pytest.raises(RuntimeError, match="DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE"):
        command.downgrade(cfg, "20261216_0001")
    monkeypatch.setenv("DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE", "1")
    command.downgrade(cfg, "20261216_0001")
    command.upgrade(cfg, "head")
    command.check(cfg)
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_version_kind_migration_backfill_and_protected_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "versions.db"
    cfg = _make_alembic_config(f"sqlite:///{path}")
    command.upgrade(cfg, "20261217_0003")
    versions = [
        ("OTHER-SYS1.49.0", "monthly", "OTHER-SYS"),
        ("1.48.2", "temp_emergency", None),
        ("DEMO-SYS1.99.0", "maintenance", "DEMO-SYS"),
        ("1.88.0", "closed_backlog", None),
        ("2026Q4", "other", None),
    ]
    with sqlite3.connect(path) as db:
        db.executemany("""
            INSERT INTO versions (code, name, status, created_at, updated_at)
            VALUES (?, ?, 'active', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """, [(code, code) for code, _, _ in versions])
        db.execute("""
            INSERT INTO shenbing_mirror_items (
                external_id, title, summary, raw_stage, is_completed_or_archived,
                sync_state, is_ignored, first_seen_at, last_synced_at, updated_at
            ) VALUES (
                '#1', '已有镜像', '', '完成', 1, 'active', 0,
                CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
            )
        """)
    command.upgrade(cfg, "head")
    command.check(cfg)
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT code, version_kind, product_prefix FROM versions ORDER BY id"
        ).fetchall() == versions
        db.execute("UPDATE versions SET version_kind='other' WHERE id=1")
    monkeypatch.delenv("DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE", raising=False)
    with pytest.raises(RuntimeError, match="DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE"):
        command.downgrade(cfg, "20261217_0003")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "20261217_0004",
        )
        db.execute("UPDATE versions SET version_kind='monthly' WHERE id=1")
        db.execute("""
            UPDATE shenbing_mirror_items
            SET activity_synced_at = CURRENT_TIMESTAMP, activity_synced_stage = '完成'
        """)
    with pytest.raises(RuntimeError, match="DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE"):
        command.downgrade(cfg, "20261217_0003")
    monkeypatch.setenv("DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE", "1")
    command.downgrade(cfg, "20261217_0003")
    command.upgrade(cfg, "head")
    command.check(cfg)
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute(
            "SELECT code, version_kind, product_prefix FROM versions ORDER BY id"
        ).fetchall() == versions
        assert db.execute(
            "SELECT external_id, activity_synced_at FROM shenbing_mirror_items"
        ).fetchall() == [("#1", None)]


def test_0005_keeps_0004_historical_rules_and_protects_source_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "baseline.db"
    cfg = _make_alembic_config(f"sqlite:///{path}")
    command.upgrade(cfg, "20261217_0003")
    with sqlite3.connect(path) as db:
        db.execute("""
            INSERT INTO versions (code, name, status, created_at, updated_at)
            VALUES ('1.2.3.0', '旧版本', 'active', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """)
        db.execute("""
            INSERT INTO shenbing_mirror_items (
                external_id, title, summary, raw_stage, is_completed_or_archived,
                sync_state, is_ignored, first_seen_at, last_synced_at, updated_at
            ) VALUES (
                '#1', '已有镜像', '', '完成', 1, 'active', 0,
                CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
            )
        """)
        db.execute(
            'UPDATE shenbing_mirror_items SET raw_json=?',
            ('{"completed_at":"2024-02-03 09:07:05", "modified_at":"2024-02-03 10:30:00"}',),
        )
    command.upgrade(cfg, "20261217_0004")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT version_kind, product_prefix FROM versions").fetchone() == (
            "monthly", "1.",
        )
    command.upgrade(cfg, "head")
    command.check(cfg)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT version_kind, product_prefix FROM versions").fetchone() == (
            "other", None,
        )
        assert db.execute("SELECT source_done_at FROM shenbing_mirror_items").fetchone() == (
            "2024-02-03 01:07:05.000000",
        )
    monkeypatch.delenv("DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE", raising=False)
    with pytest.raises(RuntimeError, match="DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE"):
        command.downgrade(cfg, "20261217_0004")
    monkeypatch.setenv("DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE", "1")
    command.downgrade(cfg, "20261217_0004")
    command.upgrade(cfg, "head")
    command.check(cfg)
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        row = db.execute("SELECT external_id, source_done_at FROM shenbing_mirror_items").fetchone()
        assert row == ("#1", "2024-02-03 01:07:05.000000")


def test_migration_recovers_pending_legacy_baseline_without_rewriting_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.models import ShenbingMirrorItem, SyncMergeCandidate
    from app.services.mirror_merge_service import reconcile_mirror_with_workbench, resolve_candidate

    path = tmp_path / "legacy_link.db"
    url = f"sqlite:///{path}"
    cfg = _make_alembic_config(url)
    command.upgrade(cfg, "20261217_0005")
    with sqlite3.connect(path) as db:
        db.execute("""
            INSERT INTO shenbing_mirror_items (
                id, external_id, title, summary, raw_stage, mapped_stage,
                is_completed_or_archived, sync_state, is_ignored,
                first_seen_at, last_synced_at, updated_at
            ) VALUES (
                1, '#9013', '来源', '', '完成', 'prd_release', 1, 'active', 0,
                CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            INSERT INTO requirements (
                id, external_id, shenbing_mirror_id, title, summary,
                current_stage, stage_entered_at,
                local_schedule_override, xl_split_warning, is_blocked, needs_regression,
                regression_done, reopen_count, row_version, is_archived, created_at, updated_at
            ) VALUES (
                1, '#9013', 1, '本地', '', 'development', CURRENT_TIMESTAMP,
                0, 0, 0, 0, 0, 0, 1, 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            INSERT INTO requirement_stage_events (
                id, requirement_id, from_stage, to_stage, raw_stage, event_type,
                source, data_confidence, occurred_at, observed_at, note
            ) VALUES (
                7, 1, 'development', 'development', '完成', 'baseline_import',
                'mcp_diff', 'confirmed', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, '旧版记录'
            )
        """)
        before = db.execute("SELECT * FROM requirement_stage_events WHERE id=7").fetchone()
    command.upgrade(cfg, "head")
    command.check(cfg)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT * FROM requirement_stage_events WHERE id=7").fetchone() == (
            *before, None, None,
        )
    engine = build_engine(url)
    with Session(engine) as session:
        assert session.get(ShenbingMirrorItem, 1).stage_observation == "legacy-7"
        reconcile_mirror_with_workbench(session)
        row = session.scalar(select(SyncMergeCandidate))
        assert row is not None and row.candidate_type == "field_conflict"
        resolve_candidate(session, row, "apply_mirror", fields=["current_stage"])
        session.commit()
        req = session.get(Requirement, 1)
        assert req.current_stage == "prd_release" and req.actual_release_date is None
        assert [ev.event_type for ev in req.stage_events] == ["baseline_import", "baseline_import"]
    engine.dispose()
    monkeypatch.delenv("DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE", raising=False)
    with pytest.raises(RuntimeError, match="DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE"):
        command.downgrade(cfg, "20261217_0005")
    monkeypatch.setenv("DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE", "1")
    command.downgrade(cfg, "20261217_0005")
    command.upgrade(cfg, "head")
    command.check(cfg)
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
