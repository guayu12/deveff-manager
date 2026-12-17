"""Local environment checks for the Windows deployment probe."""
from __future__ import annotations

import ctypes
import getpass
import ipaddress
import json
import os
import platform
import re
import socket
import sqlite3
import subprocess
import sys
from contextlib import closing, suppress
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from app.ai.acp_client import OpenCodeAcpClient
from app.core.config import OFFLINE_MCP_JS_ENTRIES, Settings
from app.core.platform_utils import resolve_executable

CHROME_RELATIVE_PATH = Path("Google/Chrome/Application/chrome.exe")
BRIDGE_MANIFEST = "extensions/playwright-mcp-bridge-unpacked/manifest.json"


def _version(command: list[str]) -> dict[str, object]:
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=8, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": type(exc).__name__, "version": None}

    # Only report the version line, never dump subprocess arguments or stderr.
    if result.returncode == 0:
        version = re.search(r"(?<!\d)\d+\.\d+(?:\.\d+)+(?:[-+][a-zA-Z0-9.-]+)?", result.stdout)
        if version:
            return {"status": "ok", "version": version.group()}
    return {"status": "version_unavailable", "version": None, "exit_code": result.returncode}


def _tool(command: str) -> dict[str, Any]:
    resolved = resolve_executable(command)
    if not Path(resolved).is_file():
        return {"path": None, "status": "missing", "version": None}
    return {"path": str(Path(resolved).absolute()), **_version([resolved, "--version"])}


def _windows_file_version(path: Path) -> str | None:
    if sys.platform != "win32":
        return None
    # chrome.exe --version may open Chrome. Read the executable's version resource instead.
    api = ctypes.WinDLL("version", use_last_error=True)
    api.GetFileVersionInfoSizeW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
    api.GetFileVersionInfoW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
    ]
    api.VerQueryValueW.argtypes = [
        ctypes.c_void_p, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_uint),
    ]
    size = api.GetFileVersionInfoSizeW(str(path), None)
    if size <= 0:
        return None
    buffer = ctypes.create_string_buffer(size)
    value = ctypes.c_void_p()
    length = ctypes.c_uint()
    if (
        api.GetFileVersionInfoW(str(path), 0, size, buffer)
        and api.VerQueryValueW(buffer, "\\", ctypes.byref(value), ctypes.byref(length))
        and length.value >= 16
    ):
        fields = ctypes.cast(value, ctypes.POINTER(ctypes.c_uint32))
        ms, ls = fields[2], fields[3]
        return f"{ms >> 16}.{ms & 0xffff}.{ls >> 16}.{ls & 0xffff}"
    return None


def _chrome() -> list[dict[str, str | None]]:
    if sys.platform != "win32":
        return []
    import winreg

    candidates = [
        Path(os.environ[key]) / CHROME_RELATIVE_PATH
        for key in ("LOCALAPPDATA", "ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")
        if os.environ.get(key)
    ]
    candidates.append(Path(resolve_executable("chrome.exe")))
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        with suppress(OSError), winreg.OpenKey(
            hive, r"Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"
        ) as key:
            candidates.append(Path(winreg.QueryValue(key, None).strip('"')))
    return [
        {"path": str(path.absolute()), "version": _windows_file_version(path)}
        for path in dict.fromkeys(candidates) if path.is_file()
    ]


def _non_loopback_ipv4() -> list[str]:
    addresses: set[str] = set()
    with suppress(OSError):
        addresses.update(socket.gethostbyname_ex(socket.gethostname())[2])
    # A UDP connect selects the local source address without sending a packet.
    with suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("192.0.2.1", 9))
        addresses.add(sock.getsockname()[0])
    return sorted(ip for ip in addresses if not ipaddress.IPv4Address(ip).is_loopback)


def _loopback_port() -> dict[str, object]:
    endpoint = "127.0.0.1:8000"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("127.0.0.1", 8000))
    except OSError as exc:
        return {"endpoint": endpoint, "available": False, "errno": exc.errno}
    return {"endpoint": endpoint, "available": True}


def _sqlite_status(path: Path, expected_heads: tuple[str, ...]) -> dict[str, object]:
    exists = path.is_file()
    info: dict[str, object] = {
        "path": str(path),
        "exists": exists,
        "file_writable": exists and os.access(path, os.W_OK),
        "directory_writable": os.access(path.parent, os.W_OK),
        "journal_mode": None,
        "foreign_keys": None,
        "alembic_current": [],
        "alembic_expected": list(expected_heads),
        "at_head": False,
    }
    if not exists:
        return info
    try:
        wal = path.with_name(f"{path.name}-wal")
        shm = path.with_name(f"{path.name}-shm")
        with path.open("rb") as file:
            header = file.read(100)
        if not header.startswith(b"SQLite format 3\0") or len(header) < 100:
            info["error"] = "invalid_sqlite_header"
            return info
        uses_wal = header[18:20] == b"\x02\x02"
        active_wal = uses_wal and wal.is_file() and wal.stat().st_size > 0
        if active_wal and not shm.is_file():
            info["journal_mode"] = "wal"
            info["error"] = "wal_recovery_needed"
            return info
        # A plain read-only open can create empty WAL/SHM files for a quiescent DB.
        # Read its checkpointed image without sidecars and get WAL mode from the header.
        options = "mode=ro" if active_wal else "mode=ro&immutable=1"
        with closing(sqlite3.connect(f"{path.as_uri()}?{options}", uri=True, timeout=2)) as db:
            db.execute("PRAGMA query_only=ON")
            info["journal_mode"] = (
                "wal" if uses_wal else db.execute("PRAGMA journal_mode").fetchone()[0]
            )
            # Foreign key enforcement is connection-local, so test the runtime setting here.
            db.execute("PRAGMA foreign_keys=ON")
            info["foreign_keys"] = bool(db.execute("PRAGMA foreign_keys").fetchone()[0])
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='alembic_version'"
            ).fetchone():
                rows = db.execute("SELECT version_num FROM alembic_version")
                revisions = {row[0] for row in rows}
                info["alembic_current"] = sorted(revisions)
                info["at_head"] = revisions == set(expected_heads)
        if uses_wal and not active_wal and wal.is_file() and wal.stat().st_size > 0:
            info.update(
                error="wal_changed_during_probe", alembic_current=[], at_head=False,
            )
    except (sqlite3.Error, OSError) as exc:
        info["error"] = getattr(exc, "sqlite_errorname", type(exc).__name__)
    return info


async def write_probe_report(
    root: Path, settings: Settings, expected_heads: tuple[str, ...],
) -> None:
    kit = settings.resolved_offline_kit_dir
    mcp_cli = kit / OFFLINE_MCP_JS_ENTRIES["playwright"]
    bridge = kit / BRIDGE_MANIFEST
    tools: dict[str, Any] = {
        "python": {
            "path": sys.executable, "version": platform.python_version(),
            "path_lookup": resolve_executable("python"),
        },
        "uv": _tool("uv"),
        "node": _tool(settings.mcp_node_command),
        "opencode": _tool(settings.acp_opencode_command),
        "chrome": _chrome(),
    }
    node = tools["node"]["path"]
    kit_status = {
        "cli": {"path": str(mcp_cli), "ready": mcp_cli.is_file()},
        "bridge": {"path": str(bridge), "ready": bridge.is_file()},
        "node_cli": _version([node, str(mcp_cli), "--version"]) if node and mcp_cli.is_file() else {
            "status": "skipped", "version": None,
        },
    }
    # Reuse the ACP initialize check while keeping its generated config in a disposable sandbox.
    with TemporaryDirectory(prefix="deveff-acp-probe-") as sandbox:
        probe_settings = settings.model_copy(update={
            "acp_working_dir": sandbox,
            "acp_timeout_seconds": min(settings.acp_timeout_seconds, 10),
        })
        result = asdict(await OpenCodeAcpClient(probe_settings).check_connection())
    acp = {key: result[key] for key in ("mode", "reachable", "protocol_version")}

    warnings = []
    if len(str(root)) > 60:
        warnings.append("部署根目录超过 60 字符，Windows MAX_PATH 风险。请使用更短的解压目录。")
    port = _loopback_port()
    sqlite = _sqlite_status(root / "data/deveff.db", expected_heads)
    report = {
        "platform": platform.platform(),
        "architecture": platform.machine(),
        "username": getpass.getuser(),
        "deployment_root": str(root),
        "deployment_root_length": len(str(root)),
        "warnings": warnings,
        "tools": tools,
        "non_loopback_ipv4": _non_loopback_ipv4(),
        "loopback_port": port,
        "offline_kit": kit_status,
        "sqlite": sqlite,
        "acp": acp,
    }
    data_dir = root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "probe_env_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    headings = {
        "tools": "用户态工具",
        "offline_kit": "Playwright 离线套件",
        "sqlite": "SQLite 与 Alembic",
        "acp": "ACP initialize",
    }
    markdown = ["# DevEff 环境探路", ""]
    for key, value in report.items():
        if key in headings:
            markdown.extend([
                "", f"## {headings[key]}", "", "```json",
                json.dumps(value, ensure_ascii=False, indent=2), "```",
            ])
        else:
            markdown.append(f"- **{key}** {value}")
    (data_dir / "probe_env_report.md").write_text("\n".join(markdown) + "\n", encoding="utf-8")
    print(
        f"[DevEff] {report['platform']} | {root} ({len(str(root))} 字符) | "
        f"8000 可用={port['available']} | "
        f"SQLite 已迁移={sqlite['at_head']} | "
        f"MCP CLI={kit_status['node_cli']['status']} | ACP {acp['mode']}={acp['reachable']}"
    )
    for warning in warnings:
        print(f"[DevEff] {warning}")
    print("[DevEff] 已写入 data/probe_env_report.json 和 data/probe_env_report.md")
