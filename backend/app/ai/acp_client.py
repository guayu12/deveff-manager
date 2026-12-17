from __future__ import annotations

import asyncio
import contextlib
import json
import os
import subprocess
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import Settings, get_settings
from app.core.constants import AcpMode
from app.core.platform_utils import is_windows, resolve_executable
from app.core.redaction import sanitize_log_text

# Limit concurrent OpenCode ACP child processes to prevent resource contention
_ACP_SEMAPHORE = asyncio.Semaphore(1)

MAX_ACP_TEXT_BYTES = 512 * 1024  # 512 KiB max accumulated agent response
MAX_STDERR_BYTES = 8 * 1024  # Retain bounded redacted stderr tail for diagnostics

_SAFE_ACP_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "NODE_EXTRA_CA_CERTS",
)

# Restrictive OpenCode config placed inside isolated data/acp_sandbox/ so OpenCode's
# built-in tools (bash, edit, webfetch, external_directory) are denied by default.
_SANDBOX_OPENCODE_CONFIG: dict[str, Any] = {
    "$schema": "https://opencode.ai/config.json",
    "permission": {
        "edit": "deny",
        "bash": "deny",
        "webfetch": "deny",
        "external_directory": "deny",
    },
}


class AcpError(RuntimeError):
    """Raised when ACP JSON-RPC communication with local OpenCode fails."""


@dataclass(slots=True)
class AcpHealthResult:
    mode: AcpMode
    reachable: bool
    protocol_version: int | None
    agent_name: str
    agent_version: str
    command_resolved: str
    message: str


@dataclass(slots=True)
class AcpPromptResult:
    text: str
    session_id: str
    provider: AcpMode
    stop_reason: str = "end_turn"
    agent_name: str = "opencode"
    agent_version: str = ""


def ensure_acp_sandbox(sandbox_dir: Path) -> Path:
    """Create isolated ACP working directory with deny-all OpenCode tool permissions."""
    sandbox_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = sandbox_dir / "opencode.json"
    if not cfg_path.exists():
        cfg_path.write_text(
            json.dumps(_SANDBOX_OPENCODE_CONFIG, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return sandbox_dir


def _build_minimal_acp_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for key in _SAFE_ACP_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    env["PYTHONUTF8"] = "1"
    return env


def extract_update_chunk_text(params: dict[str, Any]) -> str:
    """Extract visible agent text chunk across ACP v1 notification payload variants."""
    update = params.get("update")
    if not isinstance(update, dict):
        return ""

    kind = str(update.get("sessionUpdate") or update.get("type") or "")
    if kind not in ("agent_message_chunk", "message_chunk", "text_chunk"):
        return ""

    content = update.get("content")
    if isinstance(content, dict) and isinstance(content.get("text"), str):
        return content["text"]
    if isinstance(content, str):
        return content
    if isinstance(update.get("delta"), str):
        return str(update["delta"])
    if isinstance(update.get("text"), str):
        return str(update["text"])
    return ""


def _select_reject_permission_result(params: Any) -> dict[str, Any]:
    """Select an explicit deny/reject option when offered by ACP permission request."""
    if isinstance(params, dict) and isinstance(params.get("options"), list):
        for opt in params["options"]:
            if not isinstance(opt, dict):
                continue
            kind = str(opt.get("kind") or "").lower()
            opt_id = opt.get("optionId") or opt.get("id")
            if opt_id and ("reject" in kind or "deny" in kind):
                return {"outcome": {"outcome": "selected", "optionId": str(opt_id)}}
    return {"outcome": {"outcome": "cancelled"}}


def _mock_report_response(prompt_text: str) -> str:
    """Deterministic offline ACP simulator that polishes the pre-computed period template."""
    tpl_marker = "<<<DETERMINISTIC_TEMPLATE>>>"
    tpl_end = "<<<END_DETERMINISTIC_TEMPLATE>>>"
    if tpl_marker in prompt_text and tpl_end in prompt_text:
        template_body = prompt_text.split(tpl_marker, 1)[1].split(tpl_end, 1)[0].strip()
        return (
            template_body
            + "\n\n---\n"
            + "> 润色说明：以上内容由 `mock_acp` 基于后端确定性周期事实润色生成"
            + "。"
        )
    return (
        "# DevEff 周期汇总报告\n\n"
        "    > 生成通道：OpenCode ACP (`mock_acp` 本地模拟模式 · 严格遵守反异化护栏)\n"
    )


async def _drain_stderr(stream: asyncio.StreamReader | None, tail: deque[bytes]) -> None:
    """Continuously drain child stderr into a bounded buffer to prevent pipe deadlocks."""
    if stream is None:
        return
    kept_bytes = 0
    try:
        while True:
            chunk = await stream.read(4096)
            if not chunk:
                break
            tail.append(chunk)
            kept_bytes += len(chunk)
            while kept_bytes > MAX_STDERR_BYTES and tail:
                removed = tail.popleft()
                kept_bytes -= len(removed)
    except Exception:
        return


def _format_stderr_tail(tail: deque[bytes]) -> str:
    if not tail:
        return ""
    raw = b"".join(tail).decode("utf-8", errors="replace").strip()
    if not raw:
        return ""
    safe = sanitize_log_text(raw)
    if len(safe) > 800:
        safe = safe[-800:]
    return f" | stderr: {safe}"


class OpenCodeAcpClient:
    """ACP (Agent Client Protocol, JSON-RPC 2.0 over stdio) client for local Windows OpenCode.

    NEVER integrates direct LLM SDKs or API keys. All AI tasks delegate over ACP to `opencode acp`
    inside an isolated read-only sandbox (`data/acp_sandbox/`), with `mock_acp` for macOS/CI.
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        mode_override: AcpMode | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.mode: AcpMode = mode_override or self.settings.acp_mode

    def build_command(self) -> tuple[str, list[str]]:
        resolved = resolve_executable(self.settings.acp_opencode_command)
        return resolved, list(self.settings.acp_opencode_args_list)

    async def check_connection(self) -> AcpHealthResult:
        cmd, args = self.build_command()
        if self.mode == "mock_acp":
            return AcpHealthResult(
                mode="mock_acp",
                reachable=True,
                protocol_version=1,
                agent_name="opencode-acp-mock",
                agent_version="mock-1.0",
                command_resolved=f"{cmd} {' '.join(args)}".strip(),
                message=(
                    "当前处于 macOS/离线 mock_acp 模拟模式；在 Windows 主机将 backend/.env "
                    "改为 ACP_MODE=opencode_acp 即可直连本地 OpenCode。"
                ),
            )

        proc: asyncio.subprocess.Process | None = None
        stderr_tail: deque[bytes] = deque()
        stderr_task: asyncio.Task[None] | None = None
        try:
            async with _ACP_SEMAPHORE:
                proc = await self._spawn_process(cmd, args)
                assert proc.stdin is not None and proc.stdout is not None
                stderr_task = asyncio.create_task(_drain_stderr(proc.stderr, stderr_tail))
                loop = asyncio.get_running_loop()
                deadline = loop.time() + float(self.settings.acp_timeout_seconds)
                init_res = await self._initialize_handshake(
                    proc.stdin, proc.stdout, deadline=deadline, stderr_tail=stderr_tail
                )
                agent_info = init_res.get("agentInfo") or {}
                return AcpHealthResult(
                    mode="opencode_acp",
                    reachable=True,
                    protocol_version=int(init_res.get("protocolVersion", 1)),
                    agent_name=str(agent_info.get("name", "opencode")),
                    agent_version=str(agent_info.get("version", "")),
                    command_resolved=f"{cmd} {' '.join(args)}".strip(),
                    message="已成功通过 ACP (JSON-RPC 2.0) 与本地 OpenCode 完成 initialize 握手。",
                )
        except FileNotFoundError:
            return AcpHealthResult(
                mode="opencode_acp",
                reachable=False,
                protocol_version=None,
                agent_name="opencode",
                agent_version="",
                command_resolved=cmd,
                message=(
                    f"未找到可执行文件 `{cmd}`。请确认 Windows 本地用户态已安装 OpenCode "
                    "并在 backend/.env 配置 ACP_OPENCODE_COMMAND（无需管理员权限）。"
                ),
            )
        except Exception as exc:
            detail = sanitize_log_text(str(exc) or type(exc).__name__)
            return AcpHealthResult(
                mode="opencode_acp",
                reachable=False,
                protocol_version=None,
                agent_name="opencode",
                agent_version="",
                command_resolved=cmd,
                message=f"ACP 握手失败：{detail}{_format_stderr_tail(stderr_tail)}",
            )
        finally:
            await self._terminate_process(proc, stderr_task)

    async def prompt(self, prompt_text: str) -> AcpPromptResult:
        if self.mode == "mock_acp":
            return AcpPromptResult(
                text=_mock_report_response(prompt_text),
                session_id="mock_acp_session",
                provider="mock_acp",
                stop_reason="end_turn",
                agent_name="opencode-acp-mock",
                agent_version="mock-1.0",
            )

        cmd, args = self.build_command()
        proc: asyncio.subprocess.Process | None = None
        stderr_tail: deque[bytes] = deque()
        stderr_task: asyncio.Task[None] | None = None
        try:
            async with _ACP_SEMAPHORE:
                proc = await self._spawn_process(cmd, args)
                assert proc.stdin is not None and proc.stdout is not None
                stderr_task = asyncio.create_task(_drain_stderr(proc.stderr, stderr_tail))
                loop = asyncio.get_running_loop()
                deadline = loop.time() + float(self.settings.acp_timeout_seconds)

                init_res = await self._initialize_handshake(
                    proc.stdin, proc.stdout, deadline=deadline, stderr_tail=stderr_tail
                )
                agent_info = init_res.get("agentInfo") or {}
                sandbox_dir = ensure_acp_sandbox(self.settings.resolved_acp_working_dir)

                # Step 2: session/new
                await self._send_jsonrpc(
                    proc.stdin,
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "session/new",
                        "params": {
                            "cwd": str(sandbox_dir),
                            "mcpServers": [],
                        },
                    },
                    deadline=deadline,
                )
                sess_res = await self._read_until_response(
                    proc.stdout,
                    proc.stdin,
                    expected_id=2,
                    deadline=deadline,
                    stderr_tail=stderr_tail,
                )
                session_id = str(sess_res.get("sessionId") or "")
                if not session_id:
                    raise AcpError("OpenCode ACP `session/new` did not return a sessionId")

                # Step 3: session/prompt + collect session/update chunks for THIS session only
                chunks: list[str] = []
                await self._send_jsonrpc(
                    proc.stdin,
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "session/prompt",
                        "params": {
                            "sessionId": session_id,
                            "prompt": [{"type": "text", "text": prompt_text}],
                        },
                    },
                    deadline=deadline,
                )
                prompt_res = await self._read_until_response(
                    proc.stdout,
                    proc.stdin,
                    expected_id=3,
                    deadline=deadline,
                    chunks=chunks,
                    expected_session_id=session_id,
                    stderr_tail=stderr_tail,
                )
                full_text = "".join(chunks).strip()
                if not full_text and isinstance(prompt_res.get("output"), str):
                    full_text = prompt_res["output"].strip()

                return AcpPromptResult(
                    text=full_text,
                    session_id=session_id,
                    provider="opencode_acp",
                    stop_reason=(
                        "empty_output"
                        if prompt_res.get("stopReason") == "end_turn" and not full_text
                        else str(prompt_res.get("stopReason") or "missing_stop_reason")
                    ),
                    agent_name=str(agent_info.get("name", "opencode")),
                    agent_version=str(agent_info.get("version", "")),
                )
        except AcpError:
            raise
        except FileNotFoundError as exc:
            raise AcpError(
                f"找不到本地 OpenCode 命令 `{cmd}`，请在 Windows backend/.env 配置 "
                "ACP_OPENCODE_COMMAND 或先切换 ACP_MODE=mock_acp 进行离线测试。"
            ) from exc
        except NotImplementedError as exc:
            raise AcpError(
                "当前 asyncio 事件循环不支持异步子进程（Windows 请关闭 uvicorn --reload，"
                "使用 `deveff.bat serve-prebuilt` / `serve-single` / `backend` 启动）。"
            ) from exc
        except TimeoutError as exc:
            raise AcpError(
                f"OpenCode ACP 响应超时（>{self.settings.acp_timeout_seconds}s）"
                f"{_format_stderr_tail(stderr_tail)}"
            ) from exc
        except OSError as exc:
            raise AcpError(
                f"启动或通信 OpenCode ACP 失败：{sanitize_log_text(str(exc))}"
                f"{_format_stderr_tail(stderr_tail)}"
            ) from exc
        finally:
            await self._terminate_process(proc, stderr_task)

    async def _spawn_process(
        self, command: str, args: list[str]
    ) -> asyncio.subprocess.Process:
        sandbox_dir = ensure_acp_sandbox(self.settings.resolved_acp_working_dir)
        env = _build_minimal_acp_env()
        return await asyncio.create_subprocess_exec(
            command,
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(sandbox_dir),
            env=env,
            limit=10 * 1024 * 1024,  # 10 MiB line buffer for large ACP JSON payloads
        )

    async def _initialize_handshake(
        self,
        stdin: asyncio.StreamWriter,
        stdout: asyncio.StreamReader,
        *,
        deadline: float,
        stderr_tail: deque[bytes],
    ) -> dict[str, Any]:
        # Least-privilege client capabilities (paired with deny-all sandbox opencode.json)
        await self._send_jsonrpc(
            stdin,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": 1,
                    "clientCapabilities": {
                        "fs": {"readTextFile": False, "writeTextFile": False},
                        "terminal": False,
                    },
                    "clientInfo": {
                        "name": "deveff-manager",
                        "title": "DevEff Manager",
                        "version": "0.2.0",
                    },
                },
            },
            deadline=deadline,
        )
        init_res = await self._read_until_response(
            stdout,
            stdin,
            expected_id=1,
            deadline=deadline,
            stderr_tail=stderr_tail,
        )
        proto_ver = init_res.get("protocolVersion")
        if proto_ver != 1:
            raise AcpError(
                f"Incompatible ACP protocolVersion from agent: expected 1, got {proto_ver!r}"
            )
        return init_res

    async def _send_jsonrpc(
        self,
        stdin: asyncio.StreamWriter,
        payload: dict[str, Any],
        *,
        deadline: float,
    ) -> None:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise AcpError("Timed out before sending ACP JSON-RPC request")
        encoded = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        stdin.write(encoded)
        try:
            await asyncio.wait_for(stdin.drain(), timeout=remaining)
        except TimeoutError as exc:
            raise AcpError("Timed out draining ACP stdin pipe") from exc

    async def _read_until_response(
        self,
        stdout: asyncio.StreamReader,
        stdin: asyncio.StreamWriter,
        *,
        expected_id: int,
        deadline: float,
        chunks: list[str] | None = None,
        expected_session_id: str | None = None,
        stderr_tail: deque[bytes] | None = None,
    ) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        accumulated_bytes = 0

        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise AcpError(
                    f"Timed out waiting for ACP response id={expected_id}"
                    f"{_format_stderr_tail(stderr_tail or deque())}"
                )

            try:
                raw_line = await asyncio.wait_for(stdout.readline(), timeout=remaining)
            except TimeoutError as exc:
                raise AcpError(
                    f"Timed out waiting for ACP response id={expected_id}"
                    f"{_format_stderr_tail(stderr_tail or deque())}"
                ) from exc
            except ValueError as exc:
                raise AcpError(
                    f"ACP agent emitted an oversized stdout line (>10 MiB): {exc}"
                ) from exc

            if not raw_line:
                raise AcpError(
                    f"ACP agent closed stdout unexpectedly before response id={expected_id}"
                    f"{_format_stderr_tail(stderr_tail or deque())}"
                )

            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue

            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                # Ignore non-JSON diagnostic lines emitted on stdout
                continue

            if not isinstance(msg, dict):
                continue

            method = msg.get("method")
            if method is not None:
                if method == "session/update" and chunks is not None:
                    params = msg.get("params")
                    if isinstance(params, dict):
                        msg_session_id = params.get("sessionId")
                        if expected_session_id is None or msg_session_id != expected_session_id:
                            # Ignore notifications belonging to any other session
                            continue
                        piece = extract_update_chunk_text(params)
                        if piece:
                            accumulated_bytes += len(piece.encode("utf-8"))
                            if accumulated_bytes > MAX_ACP_TEXT_BYTES:
                                raise AcpError(
                                    "ACP response exceeded max allowed size "
                                    f"({MAX_ACP_TEXT_BYTES} bytes)"
                                )
                            chunks.append(piece)
                    continue

                if method == "session/request_permission" and "id" in msg:
                    await self._send_jsonrpc(
                        stdin,
                        {
                            "jsonrpc": "2.0",
                            "id": msg["id"],
                            "result": _select_reject_permission_result(msg.get("params")),
                        },
                        deadline=deadline,
                    )
                    continue

                # Unknown agent-initiated JSON-RPC requests get standard MethodNotFound error
                if "id" in msg:
                    await self._send_jsonrpc(
                        stdin,
                        {
                            "jsonrpc": "2.0",
                            "id": msg["id"],
                            "error": {
                                "code": -32601,
                                "message": (
                                    f"Method not supported by read-only DevEff client: {method}"
                                ),
                            },
                        },
                        deadline=deadline,
                    )
                continue

            # JSON-RPC Response (must NOT contain `method`)
            if msg.get("jsonrpc") not in (None, "2.0"):
                continue
            if msg.get("id") == expected_id:
                if "error" in msg and msg["error"] is not None:
                    err = msg["error"]
                    err_msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                    raise AcpError(sanitize_log_text(f"ACP error: {err_msg}"))
                result = msg.get("result")
                return result if isinstance(result, dict) else {}

    async def _terminate_process(
        self,
        proc: asyncio.subprocess.Process | None,
        stderr_task: asyncio.Task[None] | None = None,
    ) -> None:
        if proc is not None:
            if proc.stdin is not None and not proc.stdin.is_closing():
                with contextlib.suppress(Exception):
                    proc.stdin.close()
            if proc.returncode is None:
                if is_windows() and proc.pid:
                    # Kill entire Windows process tree (including .cmd -> node/opencode children)
                    with contextlib.suppress(Exception):
                        await asyncio.to_thread(
                            subprocess.run,
                            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                            capture_output=True,
                            timeout=3.0,
                            check=False,
                        )
                else:
                    with contextlib.suppress(ProcessLookupError):
                        proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=3.0)
                except TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                    with contextlib.suppress(TimeoutError, Exception):
                        await asyncio.wait_for(proc.wait(), timeout=2.0)

        if stderr_task is not None and not stderr_task.done():
            stderr_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await stderr_task
