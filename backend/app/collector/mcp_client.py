from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from app.collector.base import CollectorToolError
from app.core.config import Settings, get_settings
from app.core.platform_utils import is_windows, resolve_executable
from app.core.redaction import sanitize_log_text

logger = logging.getLogger(__name__)

# Security hardline: NEVER invoke arbitrary unsafe browser code execution tool
FORBIDDEN_MCP_TOOLS: frozenset[str] = frozenset({"browser_run_code_unsafe"})

# Minimal safe env allowlist passed to MCP browser subprocess (never leak full os.environ)
_SAFE_SUBPROCESS_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "PROGRAMW6432",
    "HOMEDRIVE",
    "HOMEPATH",
    "PATHEXT",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "NODE_EXTRA_CA_CERTS",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
)

_TAB_LINE_RE = re.compile(r"(?m)^- (\d+):( \(current\))? \[.*?\]\(([^\r\n]+)\)$")


_RESULT_SECTION_RE = re.compile(
    r"(?ms)^###\s+Result\s*\r?\n(.*?)(?=^###\s+|\Z)"
)

REQUIRED_PLAYWRIGHT_TOOLS: frozenset[str] = frozenset(
    {
        "browser_navigate",
        "browser_wait_for",
        "browser_network_requests",
        "browser_network_request",
        "browser_evaluate",
        "browser_snapshot",
    }
)


@dataclass(slots=True)
class CollectionTab:
    requested_url: str

    def matches_navigation(self, url: str) -> bool:
        def location(value: str) -> tuple[str, str | None, int | None, str, str, str]:
            parsed = urlsplit(value)
            port = parsed.port or {"https": 443, "http": 80}.get(parsed.scheme)
            return (
                parsed.scheme, parsed.hostname, port,
                parsed.path or "/", parsed.query, parsed.fragment,
            )

        try:
            return location(self.requested_url) == location(url)
        except ValueError:
            return False


@dataclass(slots=True)
class ToolOutput:
    text: str
    structured_content: dict[str, Any] | None
    raw_result: Any


def _extract_result_text(result: Any) -> str:
    content = getattr(result, "content", None) or []
    parts: list[str] = []
    for block in content:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            parts.append(text)
        elif isinstance(block, dict) and isinstance(block.get("text"), str):
            parts.append(block["text"])
    return "\n".join(parts).strip()


def extract_result_section(text: str) -> str:
    """Extract the `### Result` body from `@playwright/mcp@0.0.87` Markdown tool responses."""
    if not text:
        return ""
    match = _RESULT_SECTION_RE.search(text)
    if match:
        return match.group(1).strip()
    return text.strip()


def _unwrap_result_wrapper(parsed: Any) -> Any:
    """Unwrap common `{ 'result': ... }` wrappers returned by structured tool outputs."""
    if isinstance(parsed, dict) and set(parsed.keys()) == {"result"}:
        return parsed["result"]
    return parsed


def _parse_json_from_text(text: str) -> Any:
    """Parse JSON from raw text or `@playwright/mcp` `### Result` Markdown blocks.

    Checks fenced code blocks and whichever delimiter (`[` vs `{`) appears earliest first,
    preventing single-element JSON arrays `[{"a": 1}]` from being truncated to inner objects.
    """
    section = extract_result_section(text)
    if not section:
        return None

    for candidate in (section, text.strip()):
        if not candidate:
            continue
        try:
            return _unwrap_result_wrapper(json.loads(candidate))
        except json.JSONDecodeError:
            pass

        fenced = re.findall(r"```(?:json)?\s*([\s\S]*?)```", candidate)
        for snippet in fenced:
            try:
                return _unwrap_result_wrapper(json.loads(snippet.strip()))
            except json.JSONDecodeError:
                continue

        # Try earliest JSON container first (array vs object) using JSONDecoder.raw_decode
        decoder = json.JSONDecoder()
        starts: list[int] = []
        for ch in ("[", "{"):
            idx = candidate.find(ch)
            if idx != -1:
                starts.append(idx)
        for idx in sorted(starts):
            try:
                obj, _end = decoder.raw_decode(candidate, idx)
                return _unwrap_result_wrapper(obj)
            except json.JSONDecodeError:
                continue

    return None


def _build_minimal_mcp_env(settings: Settings) -> dict[str, str]:
    env: dict[str, str] = {}
    source = (
        {key.upper(): value for key, value in os.environ.items()} if is_windows() else os.environ
    )
    for key in _SAFE_SUBPROCESS_ENV_KEYS:
        val = source.get(key)
        if val is not None:
            env[key] = val
    env["PYTHONUTF8"] = "1"
    env["PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD"] = "1"
    env["OPENCODE_BROWSER_AUTO_UPDATE"] = "off"
    if settings.playwright_mcp_extension_token.strip():
        env["PLAYWRIGHT_MCP_EXTENSION_TOKEN"] = settings.playwright_mcp_extension_token.strip()
    return env


class PlaywrightMcpBridge:
    """MCP v2 (`mcp>=2.0.0`) stdio client wrapper for Microsoft `@playwright/mcp@0.0.87`.

    Phase 1 MVP formally supports `playwright` provider only; non-playwright providers raise
    an explicit `NotImplementedError` rather than silently mis-calling Playwright tool names.
    Lifecycle MUST stay inside a single asyncio task via `async with bridge.session() as client:`.
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        headless: bool | None = None,
        client_factory: Callable[[StdioServerParameters], Any] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.headless = self.settings.mcp_headless if headless is None else headless
        self._client_factory = client_factory

    def build_server_parameters(
        self, *, preserve_existing_tabs: bool = False,
    ) -> StdioServerParameters:
        """Build cross-platform stdio launch parameters for offline-kit node entry or npx.

        Verified against `@playwright/mcp@0.0.87 --help`:
        - Launches real JS entrypoint via `node` (NEVER `.bin/*` symlinks on Windows).
        - Passes `--allowed-origins` joined with semicolons (`;`) and refuses empty allowlist.
        - Passes `--codegen none` and `--redact-url-params` to keep outputs clean & safe.
        - Default `MCP_MODE=extension` reuses the user's daily logged-in Chrome Profile with
          `--background` & `--close-tabs-on-disconnect` during unattended sync runs.
        """
        provider = self.settings.mcp_browser_provider
        if provider != "playwright":
            raise NotImplementedError(
                f"Browser MCP provider '{provider}' is not enabled in Phase 1 MVP. "
                "Only MCP_BROWSER_PROVIDER=playwright is formally verified and supported; "
                "check MCP_BROWSER_PROVIDER in the local configuration."
            )

        allowed_origins = self.settings.allowed_origins_list
        if not allowed_origins:
            raise ValueError(
                "MCP_ALLOWED_ORIGINS (or valid SHENBING_BASE_URL) is required; "
                "refusing to launch Playwright MCP without an explicit origin allowlist."
            )

        env = _build_minimal_mcp_env(self.settings)

        offline_entry = self.settings.resolve_offline_mcp_js_entry()
        use_offline = self.settings.mcp_launch_strategy == "offline_kit" or (
            self.settings.mcp_launch_strategy == "auto" and offline_entry is not None
        )

        if use_offline:
            if offline_entry is None:
                raise FileNotFoundError(
                    f"Offline Playwright MCP JS entry not found under "
                    f"{self.settings.resolved_offline_kit_dir}. Ensure agent-browser-offline-kit/ "
                    "is placed at the repository root or set MCP_LAUNCH_STRATEGY=npx."
                )
            resolved_cmd = resolve_executable(self.settings.mcp_node_command)
            args: list[str] = [str(offline_entry)]
        else:
            resolved_cmd = resolve_executable(self.settings.mcp_playwright_command)
            args = list(self.settings.playwright_base_args)

        if self.settings.mcp_mode == "extension":
            if preserve_existing_tabs:
                args = [arg for arg in args if arg.split("=", 1)[0] != "--close-tabs-on-disconnect"]
            args.append("--extension")
            if self.settings.mcp_profile_dir_name.strip():
                args.extend(["--profile-dir-name", self.settings.mcp_profile_dir_name.strip()])
            if self.headless:
                args.append("--background")
                if self.settings.mcp_close_tabs_on_disconnect and not preserve_existing_tabs:
                    args.append("--close-tabs-on-disconnect")
        elif self.settings.mcp_mode == "cdp_endpoint":
            args.extend(["--cdp-endpoint", self.settings.mcp_cdp_endpoint])
        elif self.settings.mcp_mode == "persistent_profile":
            args.extend(["--user-data-dir", str(self.settings.resolved_user_data_dir)])
            if self.headless:
                args.append("--headless")

        executable_path = self.settings.mcp_executable_path.strip()
        if executable_path and self.settings.mcp_mode != "cdp_endpoint":
            args.extend(["--executable-path", executable_path])

        # Playwright MCP v0.0.87 requires semicolon-separated origins for --allowed-origins
        args.extend(["--allowed-origins", ";".join(allowed_origins)])
        args.extend(["--codegen", "none", "--snapshot-mode", "none"])
        if self.settings.mcp_redact_url_params.strip():
            args.extend(["--redact-url-params", self.settings.mcp_redact_url_params.strip()])

        return StdioServerParameters(
            command=resolved_cmd,
            args=args,
            env=env,
        )

    @asynccontextmanager
    async def session(
        self, *, preserve_existing_tabs: bool = False, suppress_server_stderr: bool = False,
    ) -> AsyncIterator[Any]:
        """Open and close the MCP v2 Client inside one single asyncio task."""
        params = self.build_server_parameters(preserve_existing_tabs=preserve_existing_tabs)
        timeout = float(self.settings.mcp_timeout_seconds)
        if self._client_factory is not None:
            async with self._client_factory(params) as client:
                yield client
        elif suppress_server_stderr:
            # The extension server can print a private relay address directly to stderr.
            with open(os.devnull, "w", encoding="utf-8") as stderr_sink:
                async with Client(
                    stdio_client(params, errlog=stderr_sink), read_timeout_seconds=timeout,
                ) as client:
                    yield client
        else:
            async with Client(params, read_timeout_seconds=timeout) as client:
                yield client

    @asynccontextmanager
    async def collection_tab(
        self, client: Any, entry_url: str | None,
    ) -> AsyncIterator[CollectionTab | None]:
        if entry_url is None:
            yield None
            return
        before = await self.call_tool(client, "browser_tabs", {"action": "list"})
        other_tabs = {
            int(index): url
            for index, _, url in _TAB_LINE_RE.findall(extract_result_section(before.text))
        }
        opened = await self.call_tool(client, "browser_tabs", {"action": "new"})
        tabs = _TAB_LINE_RE.findall(extract_result_section(opened.text))
        new_tabs = [(int(i), current, url) for i, current, url in tabs if int(i) not in other_tabs]
        unchanged = {int(i): url for i, _, url in tabs if int(i) in other_tabs} == other_tabs
        if (not unchanged or len(new_tabs) != 1
            or not new_tabs[0][1] or new_tabs[0][2] != "about:blank"):
            raise CollectorToolError("browser_tabs", "无法确认空白采集标签归属。")
        tab = CollectionTab(entry_url)
        try:
            await self.navigate(client, entry_url)
            yield tab
        finally:
            # MCP 0.0.87 reports mutable tab indices and cannot atomically close by
            # stable target identity. Even a matching URL can be a replacement tab.
            logger.warning("桥接工具无法证明导航后的标签归属，已保留采集标签。")

    async def verify_required_tools(self, client: Any) -> set[str]:
        """Check server tool list when available to fail fast on provider/version mismatch."""
        list_tools_fn = getattr(client, "list_tools", None)
        if not callable(list_tools_fn):
            return set(REQUIRED_PLAYWRIGHT_TOOLS)
        listing = await list_tools_fn()
        tools = getattr(listing, "tools", None) or []
        names = {str(getattr(t, "name", "")) for t in tools}
        missing = REQUIRED_PLAYWRIGHT_TOOLS - names
        if missing:
            raise CollectorToolError(
                "list_tools",
                f"Playwright MCP server is missing required tools: {sorted(missing)}",
            )
        return names

    async def call_tool(
        self,
        client: Any,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> ToolOutput:
        """Invoke an MCP tool with strict safety & v2 `is_error` checks."""
        if tool_name in FORBIDDEN_MCP_TOOLS:
            raise ValueError(f"Tool '{tool_name}' is strictly forbidden by security policy.")

        result = await client.call_tool(tool_name, arguments or {})
        text = _extract_result_text(result)
        structured = getattr(result, "structured_content", None)

        # Critical mcp>=2.0.0 requirement: tool errors do NOT auto-raise exceptions
        is_error_val = getattr(result, "is_error", None)
        if is_error_val is True:
            safe_msg = sanitize_log_text(text or str(structured or "Unknown MCP tool error"))
            raise CollectorToolError(tool_name, safe_msg)

        return ToolOutput(text=text, structured_content=structured, raw_result=result)

    async def navigate(self, client: Any, url: str) -> ToolOutput:
        return await self.call_tool(client, "browser_navigate", {"url": url})

    async def wait_for(
        self,
        client: Any,
        *,
        text: str | None = None,
        time_seconds: float | None = None,
    ) -> ToolOutput:
        args: dict[str, Any] = {}
        if text:
            args["text"] = text
        if time_seconds is not None:
            # Playwright MCP v0.0.87 caps `time` at 30 seconds
            args["time"] = min(30.0, max(0.5, float(time_seconds)))
        return await self.call_tool(client, "browser_wait_for", args)

    async def list_network_requests(
        self,
        client: Any,
        *,
        filter_pattern: str | None = None,
        include_static: bool = False,
    ) -> ToolOutput:
        args: dict[str, Any] = {"static": include_static}
        if filter_pattern:
            args["filter"] = filter_pattern
        return await self.call_tool(client, "browser_network_requests", args)

    async def get_network_request(
        self,
        client: Any,
        index: int,
        *,
        part: str = "response-body",
    ) -> ToolOutput:
        """Fetch response body of a 1-based network request index (never request headers)."""
        if index < 1:
            raise ValueError(f"Playwright MCP network request index must be >= 1, got {index}")
        return await self.call_tool(
            client,
            "browser_network_request",
            {"index": int(index), "part": part},
        )

    async def evaluate_readonly(self, client: Any, function_js: str) -> Any:
        out = await self.call_tool(
            client,
            "browser_evaluate",
            {"function": function_js, "format": "json"},
        )
        if out.structured_content is not None:
            result = _unwrap_result_wrapper(out.structured_content)
            if not isinstance(result, str):
                return result
            parsed = _parse_json_from_text(result)
            return parsed if parsed is not None else result
        return _parse_json_from_text(out.text)

    async def snapshot(self, client: Any) -> ToolOutput:
        return await self.call_tool(client, "browser_snapshot", {})

    async def get_page_state(self, client: Any) -> dict[str, str]:
        """Inspect current URL, title, and visible text sample for SSO redirect detection."""
        js = (
            "() => ({"
            "  url: window.location.href || '',"
            "  title: document.title || '',"
            "  bodyText: (document.body && document.body.innerText ? document.body.innerText : '')"
            "    .slice(0, 3000)"
            "})"
        )
        parsed = await self.evaluate_readonly(client, js)
        if isinstance(parsed, dict):
            return {
                "url": str(parsed.get("url", "")),
                "title": str(parsed.get("title", "")),
                "bodyText": str(parsed.get("bodyText", "")),
            }
        return {"url": "", "title": "", "bodyText": str(parsed or "")}
