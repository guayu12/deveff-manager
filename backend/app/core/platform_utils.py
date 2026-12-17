from __future__ import annotations

import asyncio
import os
import platform
import shlex
import shutil
from pathlib import Path, PurePath
from typing import Any


def is_windows() -> bool:
    return os.name == "nt" or platform.system().lower() == "windows"


def split_command_args(raw: str, *, windows: bool | None = None) -> list[str]:
    """Split CLI argument string safely on both POSIX and Windows (preserving backslashes)."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return []
    use_windows = is_windows() if windows is None else windows
    tokens = shlex.split(cleaned, posix=not use_windows)
    if not use_windows:
        return tokens
    # In non-POSIX mode shlex retains outer quotes; strip balanced surrounding quotes
    normalized: list[str] = []
    for tok in tokens:
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
            normalized.append(tok[1:-1])
        else:
            normalized.append(tok)
    return normalized


def resolve_executable(command: str) -> str:
    """Resolve an external binary cross-platform (preferring .exe over .cmd/.bat on Windows)."""
    cleaned = command.strip()
    if not cleaned:
        return cleaned

    if is_windows():
        lowered = cleaned.lower()
        if not any(lowered.endswith(ext) for ext in (".exe", ".cmd", ".bat", ".com")):
            for ext in (".exe", ".cmd", ".bat"):
                candidate = shutil.which(f"{cleaned}{ext}")
                if candidate:
                    return candidate
        direct = shutil.which(cleaned)
        if direct:
            return direct
        return cleaned

    direct = shutil.which(cleaned)
    return direct or cleaned


def sqlite_path_to_url(path: PurePath) -> str:
    """Convert an absolute filesystem path into a SQLAlchemy SQLite URL safe on macOS & Windows."""
    posix = path.as_posix()
    return f"sqlite:///{posix}"


def _detect_running_event_loop() -> str | None:
    try:
        loop = asyncio.get_running_loop()
        return type(loop).__name__
    except RuntimeError:
        return None


def get_runtime_platform_info(
    *,
    node_command: str = "node",
    npx_command: str = "npx",
    opencode_command: str = "opencode",
    offline_js_entry: Path | None = None,
    selectors_path: Path | None = None,
    acp_sandbox_dir: Path | None = None,
) -> dict[str, Any]:
    win = is_windows()
    resolved_node = resolve_executable(node_command)
    resolved_opencode = resolve_executable(opencode_command)
    node_found = Path(resolved_node).exists() or shutil.which(node_command) is not None
    opencode_found = Path(resolved_opencode).exists() or shutil.which(opencode_command) is not None
    loop_name = _detect_running_event_loop()
    acp_subprocess_supported = not (win and loop_name == "SelectorEventLoop")

    return {
        "os": platform.system(),
        "is_windows": win,
        "recommended_shells": ["cmd (deveff.bat)", "git-bash (scripts/deveff.sh)"]
        if win
        else ["zsh/bash (make)", "bash (scripts/deveff.sh)"],
        "powershell_allowed": False,
        "admin_required": False,
        "node_found": node_found,
        "node_resolved": resolved_node if node_found else None,
        "offline_mcp_js_ready": bool(offline_js_entry is not None and offline_js_entry.exists()),
        "selectors_file_exists": bool(selectors_path is not None and selectors_path.exists()),
        "acp_sandbox_ready": bool(acp_sandbox_dir is not None and acp_sandbox_dir.exists()),
        "event_loop": loop_name,
        "acp_subprocess_supported": acp_subprocess_supported,
        "npx_found": shutil.which(npx_command) is not None
        or (win and shutil.which(f"{npx_command}.cmd") is not None),
        "opencode_found": opencode_found,
    }
