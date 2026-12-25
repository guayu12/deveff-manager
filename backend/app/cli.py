"""Linux service lifecycle and SQLite administration."""
from __future__ import annotations

import argparse
import fcntl
import os
import secrets
import shutil
import signal
import subprocess
import sys
import time
from contextlib import ExitStack, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO
from urllib.parse import urlsplit

import uvicorn
from alembic.config import Config
from sqlalchemy import inspect, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import BACKEND_DIR, Settings, get_settings
from app.core.database import backup_sqlite_database, begin_immediate_if_sqlite, build_engine
from app.core.security import hash_password
from app.models import Account


def database_path(settings: Settings) -> Path:
    url = make_url(settings.resolved_database_url)
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        raise RuntimeError("The Linux service needs a file-backed SQLite database")
    return Path(url.database)


def upgrade_schema(settings: Settings) -> None:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", settings.resolved_database_url.replace("%", "%%"))
    command.upgrade(cfg, "head")


def initialize(settings: Settings, terminal: TextIO | None) -> bool:
    path = database_path(settings)
    if path.exists():
        engine = build_engine(settings.resolved_database_url)
        try:
            tables = set(inspect(engine).get_table_names())
            if tables and not {"accounts", "sessions"} <= tables:
                raise RuntimeError("Use a fresh SQLite path for the Linux schema")
            if "accounts" in tables:
                with Session(engine) as db:
                    if db.scalar(select(Account.id).limit(1)) is not None:
                        return False
        finally:
            engine.dispose()
    if terminal is None or not terminal.isatty():
        raise RuntimeError("Initial setup requires a terminal to show the password once")

    path.parent.mkdir(parents=True, exist_ok=True)
    upgrade_schema(settings)

    password = secrets.token_urlsafe(20)
    password_hash = hash_password(password)
    engine = build_engine(settings.resolved_database_url)
    try:
        with Session(engine) as db, begin_immediate_if_sqlite(db):
            if db.scalar(select(Account.id).limit(1)) is not None:
                return False
            db.add(Account(username="admin", password_hash=password_hash, role="manager"))
            db.commit()
        print(f"初始管理员 admin 的口令：{password}", file=terminal, flush=True)
        return True
    finally:
        engine.dispose()


def serve() -> None:
    settings = get_settings()
    url = urlsplit(settings.deveff_origin)
    key = settings.deveff_tls_key
    cert = settings.deveff_tls_cert
    if (url.scheme == "https" and not (key and cert)) or (url.scheme == "http" and (key or cert)):
        raise RuntimeError("TLS certificate and key must match the configured origin scheme")
    uvicorn.run(
        "app.main:app", host=settings.deveff_bind_host,
        port=url.port or (443 if cert else 80), workers=1,
        access_log=False, proxy_headers=False, ssl_keyfile=key, ssl_certfile=cert,
    )


def try_claim(instance: TextIO) -> bool:
    try:
        fcntl.flock(instance, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def lifecycle(action: str, state_dir: Path, settings: Settings) -> int:
    run_dir = state_dir / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    with (
        (run_dir / "control.lock").open("a", encoding="utf-8") as control,
        (run_dir / "service.pid").open("a+", encoding="utf-8") as instance,
    ):
        fcntl.flock(control, fcntl.LOCK_EX)
        idle = try_claim(instance)
        pid = None
        if not idle:
            instance.seek(0)
            pid = int(instance.read().strip())
            if pid <= 1:
                raise RuntimeError("Invalid service PID")
        if action == "status":
            print(f"运行中 · PID {pid}" if pid is not None else "已停止")
            return 0 if pid is not None else 1
        if action == "migrate":
            if pid is not None:
                raise RuntimeError("请先停止本实例再升级数据库。")
            if not database_path(settings).is_file():
                raise RuntimeError("未找到已有数据库。新库请使用 init。")
            upgrade_schema(settings)
            print("数据库已升级至当前版本")
            return 0
        if action == "stop":
            if pid is not None:
                with suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGTERM)
                for _ in range(100):
                    if try_claim(instance):
                        break
                    time.sleep(0.1)
                else:
                    raise RuntimeError("Process still running after SIGTERM")
            instance.seek(0)
            instance.truncate()
            print("已停止")
            return 0
        if pid is not None:
            print(f"运行中 · PID {pid}")
            return 0
        logs = state_dir / "logs"
        logs.mkdir(exist_ok=True)
        nohup = shutil.which("nohup")
        if nohup is None:
            raise RuntimeError("nohup is required")
        if not database_path(settings).is_file():
            raise RuntimeError("Run deveff.sh init before starting the application")
        # The child retains the open file description and the lock for its lifetime.
        # An idle lock always means stale PID text, which must never be signalled.
        with (logs / "service.log").open("ab") as log_file:
            process = subprocess.Popen(
                [nohup, sys.executable, "-m", "app.cli", "serve"],
                cwd=BACKEND_DIR, stdin=subprocess.DEVNULL, stdout=log_file,
                stderr=subprocess.STDOUT, start_new_session=True,
                pass_fds=(instance.fileno(),),
            )
        instance.seek(0)
        instance.truncate()
        instance.write(f"{process.pid}\n")
        instance.flush()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            print(f"已启动 · PID {process.pid}")
            return 0
        instance.seek(0)
        instance.truncate()
        raise RuntimeError("Service exited during startup; see logs/service.log")


def main() -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=[
        "init", "migrate", "start", "stop", "status", "backup-db", "serve",
    ])
    parser.add_argument("argument", nargs="?")
    args = parser.parse_args()
    settings = get_settings()
    state_dir = settings.deveff_state_dir.resolve()
    try:
        if args.action == "serve":
            serve()
        elif args.action == "init":
            with ExitStack() as stack:
                terminal: TextIO | None
                try:
                    terminal = stack.enter_context(Path("/dev/tty").open("w", encoding="utf-8"))
                except OSError:
                    terminal = sys.stdout if sys.stdout.isatty() else None
                if not initialize(settings, terminal):
                    print("账号库已初始化")
        elif args.action == "backup-db":
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
            destination = Path(args.argument) if args.argument else (
                state_dir / "backups" / f"deveff-{stamp}.sqlite3"
            )
            print(backup_sqlite_database(database_path(settings), destination))
        else:
            return lifecycle(args.action, state_dir, settings)
    except (OSError, RuntimeError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
