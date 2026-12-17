from __future__ import annotations

from pathlib import Path, PureWindowsPath

import pytest

from app.core import platform_utils
from app.core.config import REPO_ROOT


def test_sqlite_path_to_url_cross_platform() -> None:
    posix_url = platform_utils.sqlite_path_to_url(Path("/mock-root/project/data/deveff.db"))
    assert posix_url == "sqlite:////mock-root/project/data/deveff.db"

    win_like = PureWindowsPath(r"X:\MockHome\dev\developer-monitor\data\deveff.db")
    assert platform_utils.sqlite_path_to_url(win_like) == (
        "sqlite:///X:/MockHome/dev/developer-monitor/data/deveff.db"
    )


def test_split_command_args_preserves_windows_backslashes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(platform_utils, "is_windows", lambda: True)
    args = platform_utils.split_command_args(
        r'"X:\Mock Apps\Dev Tools\cli.js" --dir X:\MockHome\示例用户\data --extension'
    )
    assert args == [
        r"X:\Mock Apps\Dev Tools\cli.js",
        "--dir",
        r"X:\MockHome\示例用户\data",
        "--extension",
    ]


def test_resolve_executable_windows_cmd_shim(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(platform_utils, "is_windows", lambda: True)

    def fake_which(cmd: str) -> str | None:
        if cmd == "npx.cmd":
            return r"X:\MockHome\dev\tools\node\npx.cmd"
        if cmd == "opencode.exe":
            return r"X:\MockHome\dev\.local\bin\opencode.exe"
        return None

    monkeypatch.setattr(platform_utils.shutil, "which", fake_which)

    assert platform_utils.resolve_executable("npx") == r"X:\MockHome\dev\tools\node\npx.cmd"
    expected_opencode = r"X:\MockHome\dev\.local\bin\opencode.exe"
    assert platform_utils.resolve_executable("opencode") == expected_opencode


def test_runtime_platform_info_flags_no_powershell_no_admin() -> None:
    info = platform_utils.get_runtime_platform_info()
    assert info["powershell_allowed"] is False
    assert info["admin_required"] is False
    assert isinstance(info["recommended_shells"], list)


def test_windows_deveff_bat_and_gitignore_hardening() -> None:
    bat_bytes = (REPO_ROOT / "deveff.bat").read_bytes()
    # Must be pure CRLF for Windows CMD compatibility (zero bare LF)
    assert b"\r\n" in bat_bytes
    assert b"\n" not in bat_bytes.replace(b"\r\n", b"")

    bat_text = bat_bytes.decode("utf-8")
    exec_lines = [
        ln.strip()
        for ln in bat_text.splitlines()
        if ln.strip()
        and not ln.strip().upper().startswith("REM ")
        and not ln.strip().lower().startswith("echo ")
    ]
    exec_body = "\n".join(exec_lines)
    # P0-10/P0-11 regressions: no delayedexpansion, no `set X=Y &&`, no `--reload`, no powershell
    assert "enabledelayedexpansion" not in exec_body.lower()
    assert "set PYTHONUTF8=1 &&" not in exec_body
    assert "--reload" not in exec_body
    assert "powershell" not in exec_body.lower()
    assert ":serve_prebuilt" in bat_text
    assert ":backup_db" in bat_text

    # Gitignore covers all SQLite suffixes, env variants, and offline kit
    gitignore_lines = {
        line.strip()
        for line in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    for required_pattern in (
        "data/*",
        "!data/.gitkeep",
        "agent-browser-offline-kit/",
        "*.db*",
        "*.sqlite*",
        ".env*",
        "!backend/.env.example",
    ):
        assert required_pattern in gitignore_lines


def test_report_docs_keep_period_risk_and_manual_merge_distinct() -> None:
    roadmap = (REPO_ROOT / "docs/roadmap.md").read_text(encoding="utf-8")
    rule = (REPO_ROOT / ".agents/rules/acp-opencode.md").read_text(encoding="utf-8")
    assert "镜像采集后的本地账本更新通过人工 Diff 预览确认" in roadmap
    assert "Diff 预览优先入库" not in roadmap
    assert "generation-time risk snapshots" in rule
    assert "end-of-period snapshots" not in rule
