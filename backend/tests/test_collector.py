from __future__ import annotations

import json
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from mcp import Client, StdioServerParameters
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collector import cli, mcp_client
from app.collector.base import (
    AuthRequiredError,
    BaseShenbingCollector,
    CollectionResult,
    CollectorToolError,
    ScrapedRequirement,
)
from app.collector.mcp_client import PlaywrightMcpBridge, _parse_json_from_text
from app.collector.playwright_collector import (
    PlaywrightShenbingCollector,
    _with_completed_filters,
    is_origin_allowed,
    is_sso_redirect,
)
from app.collector.sync_runner import execute_sync_run
from app.core.config import Settings
from app.core.redaction import sanitize_log_text, sanitize_payload, sanitize_url
from app.models import Requirement, ShenbingMirrorItem, SyncMergeCandidate, SyncRun


@dataclass
class _TextBlock:
    text: str


@dataclass
class _FakeCallToolResult:
    content: list[_TextBlock] = field(default_factory=list)
    structured_content: dict[str, Any] | None = None
    is_error: bool = False


class _FakeMcpClient:
    """In-memory fake matching mcp>=2.0.0 async context manager & snake_case CallToolResult."""

    def __init__(self, responses: dict[str, Any]) -> None:
        self._responses = responses
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.entered = False
        self.exited = False

    async def __aenter__(self) -> _FakeMcpClient:
        self.entered = True
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        self.exited = True

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> _FakeCallToolResult:
        args = arguments or {}
        self.calls.append((name, args))
        resp = self._responses[name]
        if callable(resp):
            return resp(args)
        return resp


# Real MCP v2 stdio server stub using `from mcp.server.mcpserver import MCPServer`
REAL_MCP_SSO_STUB_SCRIPT = """
import json
from mcp.server.mcpserver import MCPServer

server = MCPServer("playwright-sso-stub")

@server.tool()
def browser_navigate(url: str) -> str:
    return f"### Page\\n- Page URL: https://sso.example.test/sso/login?next=shenbing\\n"

@server.tool()
def browser_wait_for(time: float = 1.0, text: str = "") -> str:
    return "waited"

@server.tool()
def browser_evaluate(function: str, format: str = "json") -> str:
    payload = {
        "url": "https://sso.example.test/sso/login?ticket=SECRET_TICKET_999",
        "title": "统一身份认证",
        "bodyText": "请扫码登录统一身份认证",
    }
    body = json.dumps(payload, ensure_ascii=False)
    return f"### Result\\n{body}\\n\\n### Ran Playwright code\\n```js\\n// stub\\n```"

@server.tool()
def browser_network_requests(static: bool = False, filter: str = "") -> str:
    return ""

@server.tool()
def browser_network_request(index: int, part: str = "response-body") -> str:
    return ""

@server.tool()
def browser_snapshot() -> str:
    return "login form"

if __name__ == "__main__":
    server.run()
"""


def test_mcp_bridge_playwright_only_semicolon_origins_and_offline_kit(tmp_path: Path) -> None:
    # Default mode MUST be extension reusing current daily Chrome Profile
    default_settings = Settings(shenbing_base_url="https://tracker.example.test")
    assert default_settings.mcp_mode == "extension"
    assert default_settings.mcp_browser_provider == "playwright"

    # Build offline kit layout (Way A: real JS entries, NEVER .bin/* symlinks)
    kit = tmp_path / "agent-browser-offline-kit"
    pw_cli = kit / "offline-packages/runtime/node_modules/@playwright/mcp/cli.js"
    pw_cli.parent.mkdir(parents=True, exist_ok=True)
    pw_cli.write_text("// stub", encoding="utf-8")

    # 1. Extension mode + offline kit + semicolon-separated --allowed-origins + hardening flags
    s_ext = Settings(
        mcp_mode="extension",
        mcp_browser_provider="playwright",
        mcp_launch_strategy="offline_kit",
        mcp_offline_kit_dir=str(kit),
        playwright_mcp_extension_token="ext_token_demo",
        mcp_profile_dir_name="Profile 1",
        mcp_allowed_origins="https://tracker.example.test,https://api.tracker.example.test",
        mcp_headless=True,
    )
    p_ext = PlaywrightMcpBridge(s_ext).build_server_parameters()
    assert str(pw_cli.resolve()) in p_ext.args
    assert ".bin" not in " ".join(p_ext.args)
    assert "--extension" in p_ext.args
    assert "--profile-dir-name" in p_ext.args
    assert "Profile 1" in p_ext.args
    assert "--background" in p_ext.args
    assert "--close-tabs-on-disconnect" in p_ext.args
    assert "--close-tabs-on-disconnect" not in PlaywrightMcpBridge(
        s_ext,
    ).build_server_parameters(preserve_existing_tabs=True).args
    assert p_ext.args[p_ext.args.index("--snapshot-mode") + 1] == "none"
    assert "--codegen" in p_ext.args
    assert "--redact-url-params" in p_ext.args
    assert "--executable-path" not in p_ext.args
    origins_idx = p_ext.args.index("--allowed-origins")
    assert p_ext.args[origins_idx + 1] == (
        "https://tracker.example.test;https://api.tracker.example.test"
    )
    assert (p_ext.env or {}).get("PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD") == "1"
    assert (p_ext.env or {}).get("PLAYWRIGHT_MCP_EXTENSION_TOKEN") == "ext_token_demo"
    # Minimal env allowlist MUST NOT leak unrelated secret tokens
    assert "DEVEFF_MANAGER_TOKEN" not in (p_ext.env or {})

    # 2. Non-playwright providers MUST fail fast with NotImplementedError in Phase 1 (A4)
    for unsupported in ("browser-mcp", "opencode-browse", "chrome-devtools"):
        s_bad = Settings(
            mcp_browser_provider=unsupported,  # type: ignore[arg-type]
            mcp_allowed_origins="https://tracker.example.test",
        )
        with pytest.raises(NotImplementedError):
            PlaywrightMcpBridge(s_bad).build_server_parameters()

    # 3. Empty allowed-origins MUST be refused
    s_empty_origins = Settings(
        shenbing_base_url="",
        mcp_allowed_origins="",
    )
    with pytest.raises(ValueError, match="MCP_ALLOWED_ORIGINS"):
        PlaywrightMcpBridge(s_empty_origins).build_server_parameters()

    # 4. Optional fallback modes: cdp_endpoint & persistent_profile
    s_cdp = Settings(
        mcp_mode="cdp_endpoint",
        mcp_launch_strategy="npx",
        mcp_cdp_endpoint="http://127.0.0.1:9222",
        shenbing_base_url="https://tracker.example.test",
    )
    p_cdp = PlaywrightMcpBridge(s_cdp).build_server_parameters()
    assert "--cdp-endpoint" in p_cdp.args
    assert "http://127.0.0.1:9222" in p_cdp.args


def test_parse_json_from_playwright_0087_markdown_preserves_arrays() -> None:
    md_array = (
        "### Result\n"
        '[{"external_id": "SB-1", "title": "第一条"}, {"external_id": "SB-2", "title": "第二条"}]\n'
        "\n### Ran Playwright code\n"
        "```js\nawait page.evaluate(() => ({ ignored: true }));\n```"
    )
    parsed = _parse_json_from_text(md_array)
    assert isinstance(parsed, list)
    assert len(parsed) == 2
    assert parsed[0]["external_id"] == "SB-1"


def test_redaction_covers_bearer_cookies_json_tokens_and_url_queries() -> None:
    raw_text = (
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.supersecret.sig\n"
        "Cookie: JSESSIONID=abc123; SSO_TKT=xyz789; theme=dark\n"
        '{"access_token": "tok_live_999", "title": "正常业务标题"}\n'
        "https://tracker.example.test/req?ticket=ST-9999&id=12#frag"
    )
    redacted = sanitize_log_text(raw_text)
    assert "supersecret" not in redacted
    assert "abc123" not in redacted
    assert "xyz789" not in redacted
    assert "tok_live_999" not in redacted
    assert "ST-9999" not in redacted
    assert "正常业务标题" in redacted

    assert (
        sanitize_url("https://user:pass@tracker.example.test/api/req?ticket=secret123#hash")
        == "https://tracker.example.test/api/req"
    )

    payload = sanitize_payload(
        {
            "Authorization": "Bearer secret_hdr",
            "nested": {"cookie": "sid=123",
                       "url": "https://placeholder.example.test/x?token=abc", "ok": "v2.15"},
        }
    )
    assert payload["Authorization"] == "[REDACTED]"
    assert payload["nested"]["cookie"] == "[REDACTED]"
    assert payload["nested"]["url"] == "https://placeholder.example.test/x"
    assert payload["nested"]["ok"] == "v2.15"


async def test_mcp_bridge_forbids_unsafe_tool_and_handles_v2_is_error() -> None:
    fake = _FakeMcpClient(
        {
            "browser_navigate": _FakeCallToolResult(
                content=[_TextBlock("Navigation failed; token=topsecret123")],
                is_error=True,
            )
        }
    )
    bridge = PlaywrightMcpBridge(client_factory=lambda _params: fake)

    async with bridge.session() as client:
        with pytest.raises(ValueError, match="forbidden"):
            await bridge.call_tool(client, "browser_run_code_unsafe", {"code": "alert(1)"})

        with pytest.raises(CollectorToolError) as exc_info:
            await bridge.navigate(client, "https://tracker.example.test")
        assert "topsecret123" not in str(exc_info.value)
        assert "[REDACTED]" in str(exc_info.value)

    assert fake.entered and fake.exited


def test_sso_redirect_detection() -> None:
    auth_cfg = {
        "sso_url_patterns": [r"(?i)/sso(/|\?|$)", r"(?i)/login"],
        "sso_text_markers": ["统一身份认证"],
        "authenticated_text_markers": ["需求列表"],
    }
    hit_url, _ = is_sso_redirect("https://sso.example.test/login?next=shenbing", "", auth_cfg)
    assert hit_url is True

    hit_text, _ = is_sso_redirect(
        "https://tracker.example.test/app", "欢迎使用统一身份认证系统", auth_cfg
    )
    assert hit_text is True

    ok, _ = is_sso_redirect(
        "https://tracker.example.test/requirements", "神兵需求列表 版本 v2.15.0", auth_cfg
    )
    assert ok is False


async def test_playwright_0087_xhr_index_response_body_and_zero_item_empty(
    db_session: Session,
) -> None:
    """Verify exact `@playwright/mcp@0.0.87` network index + part='response-body' + static=False."""
    selector_cfg = {
        "target": {"list_url": "https://tracker.example.test/requirements"},
        "auth_detection": {
            "sso_url_patterns": [r"(?i)/sso/login"],
            "sso_text_markers": ["统一身份认证"],
            "authenticated_text_markers": ["需求列表"],
        },
        "extraction": {
            "strategy_order": ["xhr", "dom_evaluate"],
            "xhr": {
                "url_patterns": [r"/api/v1/requirements"],
                "items_path": "data.items",
                "field_mapping": {
                    "external_id": "code",
                    "title": "title",
                    "summary": "desc",
                    "version_code": "ver.code",
                    "stage_raw": "status",
                    "owner_account": "owner.acc",
                    "owner_name": "owner.name",
                },
            },
        },
        "stage_mapping": {
            "测试中": "development",
            "UAT测试中": "uat_test",
            "代码评审修改中": "development",
        },
        "version_status_mapping": {"开发中": "active"},
    }

    xhr_payload = {
        "data": {
            "items": [
                {
                    "code": "SB-7701",
                    "title": "神兵 XHR 采集验证需求",
                    "desc": "通过 XHR JSON 提取",
                    "ver": {"code": "v2.15.0"},
                    "status": "UAT测试中",
                    "owner": {"acc": "zhangsan", "name": "张三"},
                },
                {
                    "code": "SB-7702",
                    "title": "未映射状态测试需求",
                    "desc": "状态不在映射表",
                    "ver": {"code": "v2.15.0"},
                    "status": "已挂起待讨论",
                    "owner": {"acc": "lisi", "name": "李四"},
                },
            ]
        }
    }

    # Simulate exact `@playwright/mcp@0.0.87` Markdown outputs
    fake_ok = _FakeMcpClient(
        {
            "browser_navigate": _FakeCallToolResult(content=[_TextBlock("### Page\n- OK")]),
            "browser_evaluate": _FakeCallToolResult(
                content=[
                    _TextBlock(
                        "### Result\n"
                        + json.dumps(
                            {
                                "url": "https://tracker.example.test/requirements",
                                "title": "神兵",
                                "bodyText": "需求列表 SB-7701",
                            }
                        )
                        + "\n\n### Ran Playwright code\n```js\n// ok\n```"
                    )
                ]
            ),
            "browser_network_requests": _FakeCallToolResult(
                content=[
                    _TextBlock(
                        "### Result\n"
                        "1. [GET] https://tracker.example.test/static/app.js => [200] OK\n"
                        "12. [GET] https://tracker.example.test/api/v1/requirements"
                        "?page=1 => [200] OK\n"
                    )
                ]
            ),
            "browser_network_request": lambda args: _FakeCallToolResult(
                content=[
                    _TextBlock(
                        "### Result\n" + json.dumps(xhr_payload, ensure_ascii=False)
                    )
                ]
                if args == {"index": 12, "part": "response-body"}
                else _FakeCallToolResult(content=[_TextBlock("wrong args")], is_error=True)
            ),
        }
    )
    settings = Settings(
        shenbing_base_url="https://tracker.example.test",
        mcp_allowed_origins="https://tracker.example.test",
    )
    bridge_ok = PlaywrightMcpBridge(settings=settings, client_factory=lambda _p: fake_ok)
    collector_ok = PlaywrightShenbingCollector(
        settings=settings, bridge=bridge_ok, selector_config=selector_cfg
    )

    run_ok = await execute_sync_run(db_session, mode="playwright_mcp", collector=collector_ok)
    assert run_ok.status == "partial"
    assert run_ok.created_count == 2
    assert run_ok.unmapped_count == 1
    mirror = db_session.scalars(
        select(ShenbingMirrorItem).order_by(ShenbingMirrorItem.external_id)
    ).all()
    assert [(row.external_id, row.mapped_stage) for row in mirror] == [
        ("SB-7701", "uat_test"), ("SB-7702", None),
    ]
    assert db_session.scalar(select(Requirement.id)) is None
    assert len(db_session.scalars(select(SyncMergeCandidate)).all()) == 2
    # Verify exact Playwright MCP 0.0.87 tool contract calls
    assert ("browser_network_requests", {"static": False}) in fake_ok.calls
    assert ("browser_network_request", {"index": 12, "part": "response-body"}) in fake_ok.calls

    # 0-item fallback MUST return status="empty" (NEVER "success"!)
    fake_empty = _FakeMcpClient(
        {
            "browser_navigate": _FakeCallToolResult(content=[_TextBlock("ok")]),
            "browser_evaluate": _FakeCallToolResult(
                content=[
                    _TextBlock(
                        "### Result\n"
                        + json.dumps(
                            {
                                "url": "https://tracker.example.test/requirements",
                                "title": "神兵",
                                "bodyText": "需求列表（改版页面无法匹配选择器）",
                            }
                        )
                    )
                ]
            ),
            "browser_network_requests": _FakeCallToolResult(content=[_TextBlock("### Result\n")]),
            "browser_snapshot": _FakeCallToolResult(
                content=[_TextBlock("page snapshot with Authorization: Bearer secret_abc123")]
            ),
        }
    )
    bridge_empty = PlaywrightMcpBridge(settings=settings, client_factory=lambda _p: fake_empty)
    collector_empty = PlaywrightShenbingCollector(
        settings=settings, bridge=bridge_empty, selector_config=selector_cfg
    )
    run_empty = await execute_sync_run(db_session, mode="playwright_mcp", collector=collector_empty)
    assert run_empty.status == "empty"
    assert run_empty.total_fetched == 0


async def test_real_mcp_v2_stdio_client_sso_abort_without_exception_group(
    tmp_path: Path, db_session: Session
) -> None:
    """P0-02 regression: Real `mcp>=2.0.0` stdio Client MUST surface AuthRequiredError cleanly."""
    stub_file = tmp_path / "mcp_sso_stub.py"
    stub_file.write_text(REAL_MCP_SSO_STUB_SCRIPT, encoding="utf-8")

    selector_cfg = {
        "target": {"list_url": "https://tracker.example.test/requirements"},
        "auth_detection": {
            "sso_url_patterns": [r"(?i)/sso/login"],
            "sso_text_markers": ["统一身份认证"],
            "authenticated_text_markers": ["需求列表"],
        },
        "extraction": {"strategy_order": ["xhr"]},
        "stage_mapping": {},
    }
    settings = Settings(
        shenbing_base_url="https://tracker.example.test",
        mcp_allowed_origins="https://tracker.example.test",
    )

    real_stdio_params = StdioServerParameters(
        command=sys.executable,
        args=[str(stub_file)],
    )
    bridge = PlaywrightMcpBridge(
        settings=settings,
        client_factory=lambda _ignored: Client(real_stdio_params, read_timeout_seconds=15.0),
    )
    collector = PlaywrightShenbingCollector(
        settings=settings, bridge=bridge, selector_config=selector_cfg
    )

    # 1. Direct collect() raises clean AuthRequiredError (NOT BaseExceptionGroup!)
    with pytest.raises(AuthRequiredError) as exc_info:
        await collector.collect()
    assert "SECRET_TICKET_999" not in str(exc_info.value)

    # 2. execute_sync_run records status='auth_required' & error_code='AUTH_REQUIRED'
    run_auth = await execute_sync_run(db_session, mode="playwright_mcp", collector=collector)
    assert run_auth.status == "auth_required"
    assert run_auth.error_code == "AUTH_REQUIRED"
    assert "SECRET_TICKET_999" not in (run_auth.error_message or "")

    persisted_runs = list(db_session.scalars(select(SyncRun)))
    assert len(persisted_runs) == 1


@pytest.mark.parametrize("mode", ["extension", "persistent_profile", "cdp_endpoint"])
def test_windows_chrome_launch_options(
    mode: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setattr(mcp_client, "is_windows", lambda: True)
    windows_env = {
        "ProgramFiles": r"X:\Mock Apps",
        "ProgramFiles(x86)": r"X:\Mock Apps (x86)",
        "ProgramW6432": r"X:\Mock Apps",
        "HomeDrive": "X:",
        "HomePath": r"\MockHome\example",
        "PathExt": ".EXE;.CMD",
    }
    for key, value in windows_env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("UNRELATED_AUTH_TOKEN", "must-not-be-forwarded")
    executable = r"X:\Mock Apps\Custom Chrome\chrome.exe"
    monkeypatch.setenv("MCP_EXECUTABLE_PATH", executable)
    monkeypatch.setenv("MCP_MODE", mode)
    settings = Settings(mcp_launch_strategy="npx", mcp_user_data_dir=str(tmp_path))
    params = PlaywrightMcpBridge(settings).build_server_parameters()
    env = params.env or {}
    assert {key.upper(): env[key.upper()] for key in windows_env} == {
        key.upper(): value for key, value in windows_env.items()
    }
    assert "UNRELATED_AUTH_TOKEN" not in env
    if mode == "cdp_endpoint":
        assert "--executable-path" not in params.args
    else:
        assert params.args[params.args.index("--executable-path") + 1] == executable


@pytest.mark.parametrize(
    ("error", "exit_code", "status"),
    [
        (AuthRequiredError("SSO ticket=demo-secret"), 2, "AUTH_REQUIRED"),
        (
            CollectorToolError("browser_navigate", "Chrome missing: ws://127.0.0.1:9111/demo-secret"),
            1,
            "MCP_ERROR",
        ),
        (TimeoutError("WebSocket error: ws://127.0.0.1:5678/relay/demo-secret"), 1, "MCP_ERROR"),
    ],
)
async def test_browser_login_summarizes_nested_mcp_errors(
    error: Exception,
    exit_code: int,
    status: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    @asynccontextmanager
    async def failed_session(
        bridge: PlaywrightMcpBridge, *, suppress_server_stderr: bool,
    ) -> AsyncIterator[None]:
        assert bridge.settings.mcp_timeout_seconds == 120
        assert suppress_server_stderr
        try:
            yield
        except Exception as exc:
            raise ExceptionGroup("TaskGroup", [ExceptionGroup("MCP Client", [exc])]) from None

    async def failed_navigate(_bridge: PlaywrightMcpBridge, _client: Any, _url: str) -> None:
        raise error

    monkeypatch.setattr(cli, "get_settings", lambda: Settings(
        shenbing_list_url="https://tracker.example.test/requirements",
        mcp_allowed_origins="https://tracker.example.test",
        mcp_mode="extension", mcp_timeout_seconds=60,
    ))
    monkeypatch.setattr(PlaywrightMcpBridge, "session", failed_session)
    monkeypatch.setattr(PlaywrightMcpBridge, "navigate", failed_navigate)
    assert await cli._cmd_browser_login(None) == exit_code
    stderr = capsys.readouterr().err
    assert f"[{status}]" in stderr
    assert type(error).__name__ in stderr
    assert "demo-secret" not in stderr
    assert "ws://" not in stderr
    assert "ExceptionGroup" not in stderr


@pytest.mark.parametrize("auth", [None, "http", "html", "cleanup", "excluded", "tab-replaced"])
async def test_inpage_fetch_pagination_activity_and_auth(auth: str | None) -> None:
    settings = Settings(
        shenbing_list_url="https://tracker.example.test/requirements",
        mcp_allowed_origins="https://tracker.example.test",
    )
    requests: list[dict[str, Any]] = []

    def evaluate(args: dict[str, Any]) -> _FakeCallToolResult:
        assert args["format"] == "json"
        js = args["function"]
        if "const cfg =" not in js:
            return _FakeCallToolResult(structured_content={
                "url": entry, "bodyText": "需求列表",
            })
        assert 'credentials: "include"' in js and "url.origin !== window.location.origin" in js
        spec = json.loads(js.split("const cfg = ", 1)[1].split(";\n", 1)[0])
        requests.append(spec)
        if auth in ("http", "cleanup"):
            return _FakeCallToolResult(structured_content={"status": 401})
        if auth == "html":
            # Execute the emitted JS against a synthetic browser response.
            from shutil import which
            from subprocess import run

            node = which("node")
            assert node is not None
            setup = '''
global.window = {location: new URL("https://tracker.example.test/")};
global.fetch = async () => new Response("<html>login</html>", {
  headers: {"Content-Type": "text/html"}
});
'''
            output = run(
                [node, "-e", setup + f"({js})().then(value => console.log(JSON.stringify(value)))"],
                check=True, capture_output=True, text=True,
            )
            return _FakeCallToolResult(structured_content=json.loads(output.stdout))
        if spec["endpoint"].startswith("/api/activity"):
            return _FakeCallToolResult(structured_content={"payload": [{
                "occurredAt": "2026-12-14 17:29:20", "fromStage": "研发中",
                "toStage": "UAT测试中", "duration": "0.8h",
            }]})
        assert spec["params"]["includeDone"] == ("no" if auth == "excluded" else "yes")
        assert spec["params"]["limit"] == 20
        page = spec["params"]["batch"]
        assert spec["method"] == "POST" and spec["contentType"] == "form"
        start = 0 if page == 1 else 20
        return _FakeCallToolResult(structured_content={"payload": {"total": 25, "rows": [
            {"code": f"SB-{n}", "title": f"样本 {n}",
             "status": "UAT测试中", "token": "shared-secret"}
            for n in range(start, min(start + 20, 25))
        ]}})

    tab_open = False
    entry = "https://tracker.example.test/workbench"

    def tabs(args: dict[str, Any]) -> _FakeCallToolResult:
        nonlocal tab_open
        action = args["action"]
        first = "- 0: [Existing](about:blank)"
        if action == "new":
            assert args == {"action": "new"}
            tab_open = True
            return _FakeCallToolResult(content=[_TextBlock(
                first + "\n- 1: (current) [New](about:blank)"
            )])
        if action == "list" and tab_open:
            if auth == "cleanup":
                raise RuntimeError("synthetic cleanup transport error")
            return _FakeCallToolResult(content=[_TextBlock(
                first + f"\n- 1: (current) [Fetch]({settings.shenbing_list_url}"
                + ("?user=2)" if auth == "tab-replaced" else ")")
            )])
        return _FakeCallToolResult(content=[_TextBlock(first)])

    fake = _FakeMcpClient({
        "browser_tabs": tabs,
        "browser_navigate": _FakeCallToolResult(content=[_TextBlock(entry)]),
        "browser_evaluate": evaluate,
    })
    collector = PlaywrightShenbingCollector(
        settings, bridge=PlaywrightMcpBridge(settings, client_factory=lambda _params: fake),
        include_completed=False if auth == "excluded" else None,
        selector_config={
            "target": {"entry_url": "https://tracker.example.test/workbench"},
            "extraction": {
                "strategy_order": ["api_fetch"],
                "api_fetch": {
                    "endpoint": "/api/demo/items", "method": "POST",
                    "page_size": 20, "page_param": "batch", "page_size_param": "limit",
                    "include_completed": True,
                    "include_completed_params": {"includeDone": "yes"},
                    "incomplete_extra_params": {"includeDone": "no"},
                },
                "activity_fetch": {
                    "endpoint": "/api/activity/{external_id}", "max_items": 1, "delay_seconds": 0,
                },
            },
            "stage_mapping": {"UAT测试中": "uat_test"},
        },
    )
    if auth in {"http", "html", "cleanup"}:
        with pytest.raises(AuthRequiredError):
            await collector.collect()
        assert fake.exited and len(requests) == 1
        assert ("browser_tabs", {"action": "close", "index": 1}) not in fake.calls
        return
    result = await collector.collect()
    assert result.status == "success" and result.pagination_complete and len(result.items) == 25
    assert ("browser_tabs", {"action": "close", "index": 1}) not in fake.calls
    assert [r["params"]["batch"] for r in requests[:2]] == [1, 2]
    assert result.items[0].activity_logs is not None
    assert result.items[0].activity_logs[0]["occurred_at"] == "2026-12-14T09:29:20+00:00"
    assert result.items[0].raw_json == {
        "code": "SB-0", "title": "样本 0", "status": "UAT测试中", "token": "[REDACTED]",
    }


@pytest.mark.asyncio
async def test_include_completed_requires_configured_api_filters() -> None:
    settings = Settings(
        shenbing_list_url="https://tracker.example.test/requirements",
        mcp_allowed_origins="https://tracker.example.test",
    )
    collector = PlaywrightShenbingCollector(
        settings, include_completed=True,
        selector_config={"extraction": {"strategy_order": ["xhr"]}},
    )
    with pytest.raises(ValueError, match="同步已完成项需要启用 api_fetch"):
        await collector.collect()


def test_business_identifiers_preserved_with_nested_credentials() -> None:
    payload = {
        "code": "SB-1024", "version": {"code": "v2.15"},
        "ticket": "#9006", "session": "Workshop 4", "auth": "business flag",
        "Authorization": "Bearer demo-token", "Cookie": "sessionid=test",
        "token": "secret",
    }
    safe = sanitize_payload(payload)
    assert safe == {**payload, **dict.fromkeys(("Authorization", "Cookie", "token"), "[REDACTED]")}
    assert 'ticket=#9006' in sanitize_log_text('code=SB-1024 ticket=#9006')


async def test_collection_tab_keeps_user_tabs_when_selection_changes() -> None:
    url = "https://tracker.example.test/requirements"

    new_open = False

    def tabs(args: dict[str, Any]) -> _FakeCallToolResult:
        nonlocal new_open
        before = "- 0: (current) [Other](about:blank)"
        new_result = "- 0: [Other](about:blank)\n- 1: (current) [Collect](about:blank)"
        listed = f"{before}\n- 1: [Collect]({url})"
        if args["action"] == "new":
            new_open = True
            return _FakeCallToolResult(content=[_TextBlock(new_result)])
        return _FakeCallToolResult(content=[_TextBlock(listed if new_open else before)])

    fake = _FakeMcpClient({
        "browser_tabs": tabs, "browser_navigate": _FakeCallToolResult(),
    })
    bridge = PlaywrightMcpBridge(Settings())
    async with bridge.collection_tab(fake, url) as created:
        assert created is not None and created.matches_navigation(url)
    assert [args["action"] for name, args in fake.calls if name == "browser_tabs"] == [
        "list", "new",
    ]


@pytest.mark.parametrize("condition", [
    "full", "plan", "owner", "state", "partial", "no-project", "drift", "mixed",
    "no-outer", "archived-only", "defect-only", "no-declaration",
])
async def test_sync_marks_missing_only_for_complete_whole_project(
    condition: str, db_session: Session,
) -> None:
    source_url = "https://tracker.example.test/requirements"
    settings = Settings(
        shenbing_list_url=source_url, mcp_allowed_origins="https://tracker.example.test",
    )
    conditions = (
        [{"name": condition, "ops": "IN", "value": [17]}]
        if condition in {"plan", "owner", "state"} else []
    )
    params = {"query": {
        "conditions": conditions, "with_closed": True,
        "with_shared": condition != "no-outer", "with_published": True,
        "archived": condition == "archived-only",
    }, "record_kind": "Bug" if condition == "defect-only" else "Story"}
    fake = _FakeMcpClient({})

    def evaluate(args: dict[str, Any]) -> _FakeCallToolResult:
        code = args["function"]
        spec = json.loads(code.split("const cfg = ", 1)[1].split(";\n", 1)[0])
        page = spec["params"]["batch"]
        rows = [{
            "id": 9000 + page, "code": f"#202{page}", "title": f"业务 {page}",
            "status": "未知" if condition == "partial" else "开发中",
            "project_id": None if condition == "no-project" else
                "P2" if condition == "mixed" and page == 2 else "P1",
        }]
        return _FakeCallToolResult(structured_content={
            "payload": {"rows": rows, "total": 3 if condition == "drift" and page == 2 else 2},
        })

    fake._responses["browser_evaluate"] = evaluate
    collector = PlaywrightShenbingCollector(
        settings, bridge=PlaywrightMcpBridge(settings), selector_config={},
    )
    result = await collector._collect_api(
        fake, source_url, {
            "endpoint": "/api/rows", "page_size": 1, "extra_query_params": params,
            "project_id": "P1", "full_project_scope": True, "page_param": "batch",
            "full_sync_scope": {
                "query_field": "query", "endpoint_query": {},
                "required_query": {
                    "conditions": [], "with_closed": True,
                    "with_shared": True, "with_published": True,
                },
                "optional_query": {"archived": False},
                "required_params": {"record_kind": "Story"},
            } if condition != "no-declaration" else None,
        },
        {}, {"开发中": "development"}, {}, include_completed=True,
    )
    assert result is not None and result.can_mark_missing == (condition == "full")
    assert result.pagination_complete == (condition != "drift")

    class FixtureCollector(BaseShenbingCollector):
        mode = "playwright_mcp"

        def __init__(self, batch: CollectionResult):
            self.batch = batch

        async def collect(self) -> CollectionResult:
            return self.batch

    db_session.add(Requirement(
        external_id="#1000", title="1.49.0 已关联需求", current_stage="development",
    ))
    db_session.commit()
    await execute_sync_run(db_session, mode="playwright_mcp", collector=FixtureCollector(
        CollectionResult(items=[ScrapedRequirement(
            external_id="#1000", title="1.49.0 已关联需求", stage="development", project_id="P1",
        )], capture_method="api_fetch"),
    ))
    await execute_sync_run(db_session, mode="playwright_mcp", collector=FixtureCollector(result))
    mirror = db_session.scalar(select(ShenbingMirrorItem).where(
        ShenbingMirrorItem.external_id == "#1000",
    ))
    assert mirror.sync_state == ("missing_from_latest" if condition == "full" else "active")
    missing = db_session.scalar(select(SyncMergeCandidate).where(
        SyncMergeCandidate.candidate_type == "missing_from_source",
    ))
    assert (missing is not None) == (condition == "full")


def test_stage_template_and_credential_log_are_context_specific() -> None:
    from app.collector.playwright_collector import load_selector_config, normalize_stage
    from app.core.config import BACKEND_DIR

    mapping = load_selector_config(BACKEND_DIR / "config/shenbing_selectors.example.yaml")[
        "stage_mapping"
    ]
    assert normalize_stage("待上线", mapping) is None
    assert normalize_stage("生产验收中", mapping) == "completed"
    assert normalize_stage("未完成", mapping) is None
    assert normalize_stage("UAT测试中", mapping) == "uat_test"
    assert sanitize_log_text("PLAYWRIGHT_MCP_EXTENSION_TOKEN=fixture-only") == (
        "PLAYWRIGHT_MCP_EXTENSION_TOKEN=[REDACTED]"
    )


@pytest.mark.parametrize("url", ["", "about:blank", "ftp://corp.test", "https://other.test/"])
def test_invalid_origins_cannot_continue_collection(url: str) -> None:
    assert not is_origin_allowed(url, ["https://corp.test:443"])
    assert is_origin_allowed("https://corp.test/story/1", ["https://corp.test:443"])


def test_nested_filters_keep_the_existing_plan_when_enabling_completed() -> None:
    query = {"query": {"plan": "1.48.0"}}
    result = _with_completed_filters(query, {"query": {"with_closed": True}})
    assert result == {"query": {"plan": "1.48.0", "with_closed": True}}
    with pytest.raises(ValueError, match="不能替换"):
        _with_completed_filters(query, {"query": ""})


async def test_browser_login_real_stdio_accepts_wrapped_page_and_hides_relay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str],
) -> None:
    stub = tmp_path / "login_stdio.py"
    served_url = "https://tracker.example.test/"
    stub.write_text(r"""
import sys
from mcp.server.mcpserver import MCPServer

print('ws://127.0.0.1:42322/fixture/local-relay', file=sys.stderr, flush=True)
server = MCPServer("local-login")

@server.tool()
def browser_navigate(url: str) -> str:
    return "navigation ok"

@server.tool()
def browser_evaluate(function: str, format: str = "json") -> str:
    return '### Result\n{"url":"https://tracker.example.test/","title":"Local","bodyText":"Fixture"}'

server.run()
""", encoding="utf-8")
    settings = Settings(
        mcp_mode="extension", mcp_timeout_seconds=180, mcp_allowed_origins=served_url,
    )

    def stub_params(bridge: PlaywrightMcpBridge, **_kwargs: Any) -> StdioServerParameters:
        assert bridge.settings.mcp_timeout_seconds == 180
        return StdioServerParameters(command=sys.executable, args=[str(stub)])

    monkeypatch.setattr(PlaywrightMcpBridge, "build_server_parameters", stub_params)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr("builtins.input", lambda _prompt: "")
    assert await cli._cmd_browser_login(served_url) == 0
    output = capfd.readouterr()
    assert "校验完成" in output.out
    assert "local-relay" not in output.out + output.err


@pytest.mark.parametrize("setting", ["", "backend/config/shenbing_selectors.example.yaml"])
def test_local_selectors_auto_detect_project_and_respects_explicit_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setting: str,
) -> None:
    from app.collector.playwright_collector import describe_selectors
    from app.core import config

    backend = tmp_path / "backend"
    config_dir = backend / "config"
    config_dir.mkdir(parents=True)
    local = config_dir / "shenbing_selectors.yaml"
    local.write_text(
        "extraction:\n  strategy_order: [api_fetch]\n  api_fetch:\n"
        "    endpoint: /api/demo/items\n    project_id: '9901'\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(config, "BACKEND_DIR", backend)
    settings = Settings(shenbing_selectors_file=setting)
    assert settings.resolved_selectors_path == local
    assert describe_selectors(settings) == {
        "file": local.name, "strategy": "api_fetch", "project_id": "9901",
        "include_completed": None,
    }
    explicit = config_dir / "other.yaml"
    other_settings = Settings(shenbing_selectors_file=str(explicit))
    assert other_settings.resolved_selectors_path == explicit


@pytest.mark.parametrize(("scenario", "status"), [("400", "failed"), ("500", "failed"),
                                                 ("network", "failed"), ("empty", "empty")])
async def test_list_first_failure_is_distinct_from_empty(
    scenario: str, status: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.collector import playwright_collector

    async def fake_fetch(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        if scenario == "network":
            raise OSError("socket timed out")
        if scenario != "empty":
            raise CollectorToolError("api_fetch", f"HTTP {scenario}")
        return {"total": 0, "rows": []}

    monkeypatch.setattr(playwright_collector, "fetch_json", fake_fetch)
    collector = PlaywrightShenbingCollector()
    result = await collector._collect_api(
        None, "https://tracker.example.test/", {"endpoint": "/test"},
        {}, {}, {}, include_completed=False,
    )
    assert result is not None and result.status == status and not result.items
    if scenario != "empty":
        assert "第 1 页" in result.note and (
            scenario in result.note if scenario.isdigit() else "socket" in result.note
        )


@pytest.mark.parametrize(("path", "error"), [
    ("", AuthRequiredError), ("/items?q=2", CollectorToolError), ("/sso/login", AuthRequiredError),
])
async def test_collection_pre_mark_replacement_and_redirect_are_kept(
    path: str, error: type[Exception], caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.collector import mcp_client

    monkeypatch.setattr(mcp_client.logger, "disabled", False)
    url = "https://tracker.example.test/items?q=1"
    settings = Settings(shenbing_list_url=url, mcp_allowed_origins="https://tracker.example.test")
    def tabs(args: dict[str, Any]) -> _FakeCallToolResult:
        before = "- 0: [Existing](about:blank)"
        if args["action"] == "new":
            return _FakeCallToolResult(content=[_TextBlock(
                before + "\n- 1: (current) [New](about:blank)"
            )])
        assert args["action"] == "list"
        return _FakeCallToolResult(content=[_TextBlock(before)])

    fake = _FakeMcpClient({
        "browser_tabs": tabs,
        "browser_navigate": _FakeCallToolResult(),
        "browser_evaluate": _FakeCallToolResult(structured_content={
            "url": f"https://tracker.example.test{path}" if path else "",
            "bodyText": "Sign in" if path == "/sso/login" else "",
        }),
    })
    collector = PlaywrightShenbingCollector(
        settings, bridge=PlaywrightMcpBridge(settings, client_factory=lambda _params: fake),
        selector_config={
            "auth_detection": {"sso_url_patterns": ["/sso/login"]},
            "extraction": {"strategy_order": ["api_fetch"], "api_fetch": {"endpoint": "/test"}},
        },
    )
    with pytest.raises(error):
        await collector.collect()
    assert fake.exited
    assert sum(tool == "browser_evaluate" for tool, _ in fake.calls) == 1
    assert "已保留采集标签" in caplog.text
    assert not any(args.get("action") == "close" for _, args in fake.calls)
