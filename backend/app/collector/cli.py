from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.orm import sessionmaker

from alembic import command
from app.ai.acp_client import OpenCodeAcpClient
from app.collector.base import AuthRequiredError
from app.collector.mcp_client import PlaywrightMcpBridge
from app.collector.playwright_collector import (
    PlaywrightShenbingCollector,
    describe_selectors,
    is_origin_allowed,
    is_sso_redirect,
    load_selector_config,
)
from app.collector.probe_env import write_probe_report
from app.collector.sync_runner import (
    execute_sync_run,
    recover_stale_running_syncs,
    unwrap_auth_required,
)
from app.core.config import BACKEND_DIR, REPO_ROOT, get_settings
from app.core.constants import TriggerableSyncMode
from app.core.database import SessionLocal, backup_sqlite_database, build_engine
from app.core.redaction import sanitize_log_text, sanitize_url
from app.core.time_utils import utcnow


def _ensure_migrated(db_url: str | None = None) -> None:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url or get_settings().resolved_database_url)
    command.upgrade(cfg, "head")


async def _cmd_browser_login(url: str | None) -> int:
    settings = get_settings()
    if settings.mcp_mode == "extension":
        settings = settings.model_copy(
            update={"mcp_timeout_seconds": max(settings.mcp_timeout_seconds, 120)},
        )
    target_url = url or settings.shenbing_list_url
    auth_cfg: dict[str, object] = {}
    bridge = PlaywrightMcpBridge(settings, headless=False)
    print(
        f"[DevEff] 正在校验内网 SSO 登录态（模式：{settings.mcp_mode}，"
        f"Provider：{settings.mcp_browser_provider}）...",
        flush=True,
    )
    if settings.mcp_mode == "extension":
        print(
            "[DevEff] 默认复用当前日常 Chrome Profile：无需关闭日常浏览器或新建独立 Profile。",
            flush=True,
        )
        print(
            "[DevEff] 请确认 Chrome (chrome://extensions) 仅启用 1 个主力扩展 "
            "(agent-browser-offline-kit/extensions/playwright-mcp-bridge-unpacked)，"
            "且已将「网站访问权限」收窄到内网神兵域名。"
            f"请在 {settings.mcp_timeout_seconds} 秒内点击 Chrome 扩展的 Allow。",
            flush=True,
        )
    elif settings.mcp_mode == "persistent_profile":
        print(
            f"[DevEff] 登录态将安全持久化到本地（已 gitignore）：{settings.resolved_user_data_dir}",
            flush=True,
        )
    try:
        if settings.resolved_selectors_path.exists():
            loaded = load_selector_config(settings.resolved_selectors_path)
            if isinstance(loaded.get("auth_detection"), dict):
                auth_cfg = loaded["auth_detection"]
            if url is None and urlsplit(target_url).hostname == "tracker.example.test":
                target_url = (loaded.get("target") or {}).get("list_url") or target_url

        if not is_origin_allowed(target_url, settings.allowed_origins_list):
            raise ValueError("目标地址超出 MCP_ALLOWED_ORIGINS。")
        print(f"[DevEff] 目标地址：{sanitize_url(target_url)}", flush=True)
        selector_info = {"selector": describe_selectors(settings)}
        print(json.dumps(selector_info, ensure_ascii=False), flush=True)

        async with bridge.session() as client:
            await bridge.navigate(client, target_url)
            print(
                "\n>>> 请在 Chrome 窗口中确认已登录公司内网 SSO 并看到神兵需求列表页。",
                flush=True,
            )
            await asyncio.to_thread(input, ">>> 确认就绪后，按 [Enter] 完成检查并退出... ")
            state = await bridge.get_page_state(client)
    except Exception as exc:
        error: BaseException = unwrap_auth_required(exc) or exc
        while isinstance(error, BaseExceptionGroup):
            error = error.exceptions[0]
        auth_required = isinstance(error, AuthRequiredError)
        status = "AUTH_REQUIRED" if auth_required else "MCP_ERROR"
        diagnostic = " ".join(sanitize_log_text(str(error)).split())[:500]
        if not diagnostic and isinstance(error, TimeoutError):
            diagnostic = "等待浏览器扩展或 MCP 响应超时。"
        print(f"[{status}] {type(error).__name__}: {diagnostic}", file=sys.stderr, flush=True)
        return 2 if auth_required else 1

    safe_url = sanitize_url(state.get("url", ""))
    print(f"[DevEff] 当前页面标题：{sanitize_log_text(state.get('title', ''))}", flush=True)
    print(f"[DevEff] 当前页面 URL：{safe_url}", flush=True)

    is_sso, reason = is_sso_redirect(state.get("url", ""), state.get("bodyText", ""), auth_cfg)
    if is_sso or not is_origin_allowed(state.get("url", ""), settings.allowed_origins_list):
        detail = sanitize_log_text(reason or "当前页面超出 MCP_ALLOWED_ORIGINS")
        print(
            f"[AUTH_REQUIRED] {detail}，请完成登录后重试。",
            file=sys.stderr,
            flush=True,
        )
        return 2

    print("[DevEff] 校验完成。接下来可运行 inspect-snapshot 或 sync-shenbing。", flush=True)
    return 0


async def _cmd_sync(mode: str, *, target_real_db: bool = False) -> int:
    settings = get_settings()
    sync_mode: TriggerableSyncMode = "playwright_mcp" if mode == "playwright_mcp" else "mock"

    if sync_mode == "mock" and not target_real_db:
        # Isolate mock seeding into dedicated demo DB by default (prevents polluting real deveff.db)
        target_url = settings.resolved_mock_database_url
        _ensure_migrated(target_url)
        mock_engine = build_engine(target_url)
        mock_session_cls = sessionmaker(
            bind=mock_engine, autoflush=False, autocommit=False, expire_on_commit=False
        )
        try:
            with mock_session_cls() as db:
                recover_stale_running_syncs(db)
                run = await execute_sync_run(db, mode="mock", allow_mock=True)
                summary = {
                    "target_database": target_url,
                    "sync_run_id": run.id,
                    "mode": run.mode,
                    "status": run.status,
                    "total_fetched": run.total_fetched,
                    "created_count": run.created_count,
                    "updated_count": run.updated_count,
                    "reopen_detected_count": run.reopen_detected_count,
                    "unmapped_count": run.unmapped_count,
                }
                print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
                print(
                    "[DevEff] Mock 数据已安全写入隔离演示库（data/deveff_mock.db），"
                    "未污染真实业务库 data/deveff.db。",
                    flush=True,
                )
                return 0 if run.status == "success" else 1
        finally:
            mock_engine.dispose()

    _ensure_migrated()
    with SessionLocal() as db:
        recover_stale_running_syncs(db)
        run = await execute_sync_run(
            db,
            mode=sync_mode,
            allow_mock=True if (sync_mode == "mock" and target_real_db) else None,
        )
        summary = {
            "sync_run_id": run.id,
            "mode": run.mode,
            "status": run.status,
            "total_fetched": run.total_fetched,
            "created_count": run.created_count,
            "updated_count": run.updated_count,
            "reopen_detected_count": run.reopen_detected_count,
            "unmapped_count": run.unmapped_count,
            "error_code": run.error_code,
            "error_message": run.error_message,
        }
        if sync_mode == "playwright_mcp":
            summary["selector"] = describe_selectors(settings)
        print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
        if run.status == "auth_required":
            print(
                "\n[AUTH_REQUIRED] 内网 SSO 登录态已过期，请重新登录后执行 browser-login 校验。",
                file=sys.stderr,
                flush=True,
            )
            return 2
        if run.status not in ("success", "partial"):
            return 1
        return 0


async def _cmd_inspect_snapshot(url: str | None) -> int:
    collector = PlaywrightShenbingCollector()
    try:
        meta = await collector.inspect_snapshot(url=url)
    except AuthRequiredError as exc:
        print(f"[AUTH_REQUIRED] {sanitize_log_text(str(exc))}", file=sys.stderr, flush=True)
        return 2
    print(json.dumps(meta, ensure_ascii=False, indent=2), flush=True)
    print(
        "\n[DevEff] 脱敏快照已导出至 data/snapshots/，"
        "请结合 XHR 清单更新 backend/config/shenbing_selectors.yaml。",
        flush=True,
    )
    return 0


async def _cmd_acp_check() -> int:
    client = OpenCodeAcpClient()
    res = await client.check_connection()
    print(
        json.dumps(
            {
                "mode": res.mode,
                "reachable": res.reachable,
                "protocol_version": res.protocol_version,
                "agent_name": res.agent_name,
                "agent_version": res.agent_version,
                "command_resolved": res.command_resolved,
                "message": res.message,
            },
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )
    return 0 if res.reachable else 1


def _cmd_backup_db(dest: str | None) -> int:
    settings = get_settings()
    src = settings.resolved_database_path
    if src is None:
        print(
            "[DevEff] 当前 DATABASE_URL 不是本地 SQLite 文件，无法执行 SQLite 在线备份。",
            file=sys.stderr,
        )
        return 1
    stamp = utcnow().strftime("%Y%m%d_%H%M%S")
    target = (
        Path(dest).resolve()
        if dest
        else (REPO_ROOT / "data" / "backups" / f"deveff_{stamp}.db").resolve()
    )
    out = backup_sqlite_database(src, target)
    print(
        json.dumps(
            {
                "status": "ok",
                "source": str(src),
                "backup_file": str(out),
                "size_bytes": out.stat().st_size,
            },
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="deveff-collector",
        description="DevEff Manager Shenbing MCP Browser Collector & Maintenance CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_login = sub.add_parser("browser-login", help="Verify daily Chrome extension / SSO session")
    p_login.add_argument("--url", default=None, help="Override Shenbing URL to open")

    p_mock = sub.add_parser(
        "sync-mock", help="Seed realistic mock Shenbing data into isolated demo DB by default"
    )
    p_mock.add_argument(
        "--target-real-db",
        action="store_true",
        help="Explicitly seed into DATABASE_URL instead of isolated data/deveff_mock.db",
    )

    sub.add_parser("sync-shenbing", help="Run real Shenbing sync via @playwright/mcp")

    p_inspect = sub.add_parser(
        "inspect-snapshot", help="Capture sanitized Shenbing XHR list and accessibility snapshot"
    )
    p_inspect.add_argument("--url", default=None, help="Target Shenbing page URL")
    sub.add_parser("acp-check", help="Check ACP JSON-RPC handshake with local OpenCode")

    sub.add_parser("probe-env", help="Write read-only deployment diagnostics")

    p_backup = sub.add_parser(
        "backup-db", help="Create a WAL-consistent SQLite backup via SQLite Online Backup API"
    )
    p_backup.add_argument("--output", default=None, help="Optional destination backup file path")

    args = parser.parse_args(argv)
    if args.command == "browser-login":
        return asyncio.run(_cmd_browser_login(args.url))
    if args.command == "sync-mock":
        return asyncio.run(_cmd_sync("mock", target_real_db=bool(args.target_real_db)))
    if args.command == "sync-shenbing":
        return asyncio.run(_cmd_sync("playwright_mcp"))
    if args.command == "inspect-snapshot":
        return asyncio.run(_cmd_inspect_snapshot(args.url))
    if args.command == "acp-check":
        return asyncio.run(_cmd_acp_check())
    if args.command == "probe-env":
        scripts = ScriptDirectory(str(BACKEND_DIR / "alembic"))
        asyncio.run(write_probe_report(REPO_ROOT, get_settings(), tuple(scripts.get_heads())))
        return 0
    if args.command == "backup-db":
        return _cmd_backup_db(args.output)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
