from __future__ import annotations

import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.ai import report_service
from app.ai.acp_client import AcpError, AcpPromptResult, OpenCodeAcpClient
from app.ai.report_service import validate_report_ethics
from app.core.config import Settings, get_settings
from app.models import AiReport, Requirement, RequirementStageEvent, UserIdentity, Version

# Real stdio ACP stub verifying:
# 1. Sandbox opencode.json exists in cwd
# 2. Agent-initiated permission request with reject option selects reject option
# 3. Unknown agent-initiated request with colliding id=3 gets JSON-RPC -32601
# 4. Mismatched sessionId update chunks are ignored
# 5. Valid sessionId chunks are concatenated cleanly
FAKE_ACP_AGENT_SCRIPT = """
import json, os, sys
from pathlib import Path

mode = sys.argv[1] if len(sys.argv) > 1 else "normal"

# Emit large stderr noise to verify background stderr drain never deadlocks pipe
if mode == "stderr_heavy":
    sys.stderr.write("STDERR_TOKEN_LEAK token=secret_xyz999\\n" + ("stderr line\\n" * 4000))
    sys.stderr.flush()

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    method = msg.get("method")
    msg_id = msg.get("id")
    if method == "initialize":
        proto = 99 if mode == "bad_protocol" else 1
        resp = {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": proto,
                "agentInfo": {"name": "opencode-test-stub", "version": "1.2.9"},
                "capabilities": {},
            },
        }
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
    elif method == "session/new":
        # Verify sandbox config exists in working directory
        cwd = msg.get("params", {}).get("cwd", "")
        assert Path(cwd, "opencode.json").exists(), f"sandbox opencode.json missing in {cwd}"
        resp = {"jsonrpc": "2.0", "id": msg_id, "result": {"sessionId": "sess_acp_001"}}
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
    elif method == "session/prompt":
        if mode == "stderr_heavy":
            sys.exit(2)
        if mode in {"missing_stop_reason", "only_orphan_chunks"}:
            orphan = {
                "jsonrpc": "2.0", "method": "session/update",
                "params": {"update": {"sessionUpdate": "agent_message_chunk", "delta": "orphan"}},
            }
            result = {} if mode == "missing_stop_reason" else {"stopReason": "end_turn"}
            for packet in (orphan, {"jsonrpc": "2.0", "id": msg_id, "result": result}):
                sys.stdout.write(json.dumps(packet) + "\\n")
            sys.stdout.flush()
            continue

        # 1. Permission request WITH options -> client MUST select explicit reject option
        perm = {
            "jsonrpc": "2.0",
            "id": 999,
            "method": "session/request_permission",
            "params": {
                "sessionId": "sess_acp_001",
                "options": [
                    {"optionId": "allow_once", "kind": "allow_once"},
                    {"optionId": "reject_always", "kind": "reject_always"},
                ],
            },
        }
        sys.stdout.write(json.dumps(perm) + "\\n")
        sys.stdout.flush()
        perm_reply = json.loads(sys.stdin.readline())
        assert perm_reply["result"]["outcome"] == {
            "outcome": "selected",
            "optionId": "reject_always",
        }

        # 2. Unknown agent-initiated request using SAME id as prompt (id == msg_id)!
        # Client MUST NOT mistake this incoming request for the prompt response!
        unknown_req = {
            "jsonrpc": "2.0",
            "id": msg_id,
            "method": "fs/read_text_file",
            "params": {"path": "/etc/passwd"},
        }
        sys.stdout.write(json.dumps(unknown_req) + "\\n")
        sys.stdout.flush()
        unk_reply = json.loads(sys.stdin.readline())
        assert unk_reply["id"] == msg_id
        assert unk_reply["error"]["code"] == -32601

        # 3. Foreign sessionId chunk MUST be ignored
        foreign = {
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": "other_session_999",
                "update": {"sessionUpdate": "agent_message_chunk", "delta": "LEAKED_OTHER_SESSION"},
            },
        }
        # 4. Valid chunks for sess_acp_001
        u1 = {
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": "sess_acp_001",
                "update": {"sessionUpdate": "agent_message_chunk", "delta": "Hello from "},
            },
        }
        u2 = {
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": "sess_acp_001",
                "update": {
                    "type": "agent_message_chunk",
                    "content": {"type": "text", "text": "OpenCode ACP!"},
                },
            },
        }
        stop_reason = "cancelled" if mode == "cancelled_stop" else "end_turn"
        if mode == "ethics_violation":
            u1["params"]["update"]["delta"] = "## 研发周报\\n个人效能排行：张三第一，李四末位淘汰。"
            u2["params"]["update"]["content"]["text"] = ""
        done = {"jsonrpc": "2.0", "id": msg_id, "result": {"stopReason": stop_reason}}
        for obj in (foreign, u1, u2, done):
            sys.stdout.write(json.dumps(obj) + "\\n")
        sys.stdout.flush()
"""


async def test_real_stdio_acp_sandbox_protocol_guards_and_stderr_drain(tmp_path: Path) -> None:
    stub_file = tmp_path / "fake_opencode_acp.py"
    stub_file.write_text(FAKE_ACP_AGENT_SCRIPT, encoding="utf-8")
    sandbox_dir = tmp_path / "acp_sandbox"

    # 1. Normal handshake + permission reject + colliding ID -32601 + sessionId filtering
    settings = Settings(
        acp_mode="opencode_acp",
        acp_opencode_command=sys.executable,
        acp_opencode_args=f"{stub_file} normal",
        acp_working_dir=str(sandbox_dir),
        acp_timeout_seconds=15,
    )
    client = OpenCodeAcpClient(settings)
    health = await client.check_connection()
    assert health.reachable is True
    assert health.protocol_version == 1
    assert (sandbox_dir / "opencode.json").exists()
    cfg = json.loads((sandbox_dir / "opencode.json").read_text(encoding="utf-8"))
    assert cfg["permission"]["bash"] == "deny"
    assert cfg["permission"]["edit"] == "deny"

    res = await client.prompt("Test ACP prompt")
    assert res.provider == "opencode_acp"
    assert res.session_id == "sess_acp_001"
    assert res.stop_reason == "end_turn"
    assert res.text == "Hello from OpenCode ACP!"
    assert "LEAKED_OTHER_SESSION" not in res.text

    # 2. Unsupported protocolVersion != 1 MUST be rejected
    bad_proto_client = OpenCodeAcpClient(
        Settings(
            acp_mode="opencode_acp",
            acp_opencode_command=sys.executable,
            acp_opencode_args=f"{stub_file} bad_protocol",
            acp_working_dir=str(sandbox_dir),
            acp_timeout_seconds=15,
        )
    )
    bad_health = await bad_proto_client.check_connection()
    assert bad_health.reachable is False
    assert "protocolVersion" in bad_health.message

    # 3. Large stderr drained without deadlock & redacted stderr tail surfaced in AcpError
    stderr_client = OpenCodeAcpClient(
        Settings(
            acp_mode="opencode_acp",
            acp_opencode_command=sys.executable,
            acp_opencode_args=f"{stub_file} stderr_heavy",
            acp_working_dir=str(sandbox_dir),
            acp_timeout_seconds=15,
        )
    )
    with pytest.raises(AcpError) as err:
        await stderr_client.prompt("trigger crash")
    assert "secret_xyz999" not in str(err.value)
    assert "stderr" in str(err.value).lower()

    # 4. Non-end_turn stopReason (e.g. cancelled) surfaced accurately
    cancel_client = OpenCodeAcpClient(
        Settings(
            acp_mode="opencode_acp",
            acp_opencode_command=sys.executable,
            acp_opencode_args=f"{stub_file} cancelled_stop",
            acp_working_dir=str(sandbox_dir),
            acp_timeout_seconds=15,
        )
    )
    cancel_res = await cancel_client.prompt("cancelled run")
    assert cancel_res.stop_reason == "cancelled"


async def test_acp_wraps_selector_event_loop_not_implemented_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _raise_not_impl(*_args: object, **_kwargs: object) -> object:
        raise NotImplementedError("SelectorEventLoop does not support subprocesses on Windows")

    monkeypatch.setattr("asyncio.create_subprocess_exec", _raise_not_impl)
    client = OpenCodeAcpClient(
        Settings(
            acp_mode="opencode_acp",
            acp_opencode_command=sys.executable,
            acp_opencode_args="-V",
            acp_working_dir=str(tmp_path / "sbx"),
        )
    )
    with pytest.raises(AcpError, match="不支持异步子进程"):
        await client.prompt("hello")


async def test_report_reopen_metrics_are_scoped_aggregates_in_context_template_and_acp(
    db_session: Session, monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 18, 8, tzinfo=UTC)
    monkeypatch.setattr(report_service, "utcnow", lambda: now)
    owner = UserIdentity(
        employee_id="REPORT-DEV", name="合成研发人员", shenbing_account="report-dev",
    )
    db_session.add(owner)
    versions = [Version(code=f"1.{month}.0", name=f"版本 {month}") for month in (41, 42, 43)]
    db_session.add_all(versions)
    db_session.flush()
    requests = []
    for index, (version, offsets) in enumerate(zip(
        versions, ((4, 3), (361, 360), (32, 4)), strict=True,
    )):
        req = Requirement(
            external_id=f"REPORT-{index}", title=f"仅打回样本 {index}",
            current_stage="development", stage_entered_at=now,
            version_id=version.id, owner_id=owner.id, reopen_count=2,
        )
        db_session.add(req)
        db_session.flush()
        requests.append(req)
        for source, target, offset in zip(
            ("uat_acceptance", "uat_test"), ("uat_test", "development"), offsets, strict=True,
        ):
            db_session.add(RequirementStageEvent(
                requirement_id=req.id, from_stage=source, to_stage=target, event_type="reopen",
                occurred_at=now - timedelta(hours=offset), observed_at=now,
                source="manual", note="返工逐笔合成证据",
            ))
    db_session.commit()
    prompts = []

    async def capture(_client: OpenCodeAcpClient, prompt: str) -> AcpPromptResult:
        prompts.append(prompt)
        return AcpPromptResult(text="团队周期总结。", session_id="synthetic", provider="mock_acp")

    monkeypatch.setattr(OpenCodeAcpClient, "prompt", capture)
    for version_id, total, active in (
        (None, 6, 1), (versions[0].id, 2, 1), (versions[1].id, 2, 0), (versions[2].id, 2, 0),
    ):
        report = await report_service.generate_ai_report(
            db_session, report_type="monthly", version_id=version_id,
            date_from=date(2026, 12, 1), date_to=now.date(),
        )
        assert report.status == "completed"
        ctx = report.context_snapshot_json
        assert ctx["period_delta"]["reopen_events_count"] == total
        assert ctx["period_delta"]["reopen_by_source_stage"] == {
            "uat_acceptance": total // 2, "uat_test": total // 2,
        }
        assert ctx["period_snapshot"]["repeat_reopen_count"] == active
        markdown = report_service.render_deterministic_report_markdown(ctx)
        assert f"周期内打回 **{total}** 次" in markdown
        assert f"重复打回待复盘 **{active}** 项" in markdown
        assert "本周期打回来源" in markdown and markdown in prompts[-1]
        serialized = json.dumps(ctx, ensure_ascii=False)
        assert all(key not in serialized for key in (
            '"reopen_events"', '"reopen_count"', '"reopen_total"', '"repeat_reopen_alerts"',
            '"repeat_reopen_review"',
        ))
        for evidence in (serialized, markdown, prompts[-1]):
            assert all(label not in evidence for label in (
                "累计打回", "返工逐笔合成证据", owner.name, *(req.external_id for req in requests),
            ))


def test_focus_notes_allow_normal_manager_retest_notes(
    client: TestClient, db_session: Session,
) -> None:
    notes = "#9900 因跨团队接口变更从 UAT 退回重测，本周已协调完"
    response = client.post("/api/v1/ai/reports/generate", json={
        "focus_notes": notes, "use_ai_polish": False,
    })
    assert response.status_code == 201
    report = db_session.get(AiReport, response.json()["id"])
    assert report is not None
    assert report.context_snapshot_json["focus_notes"] == notes
    assert notes in report.content_markdown


def test_ai_report_only_routes_and_period_true_reports(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # Enable mock write temporarily to seed test DB
    monkeypatch.setenv("ALLOW_MOCK_WRITE", "true")
    get_settings.cache_clear()
    seed = client.post("/api/v1/sync/trigger", json={"mode": "mock"})
    assert seed.status_code == 200

    # 1. ACP Status confirms zero direct LLM APIs & no PowerShell requirement
    acp_status = client.get("/api/v1/ai/acp/status")
    assert acp_status.status_code == 200
    st = acp_status.json()
    assert st["direct_llm_enabled"] is False
    assert st["reachable"] is True
    assert st["platform"]["powershell_allowed"] is False
    assert st["platform"]["admin_required"] is False

    assert client.post("/api/v1/ai/shenbing-rescue", json={}).status_code == 404
    assert client.post("/api/v1/ai/shenbing-ingest", json={}).status_code == 404
    assert client.get("/api/v1/ai/snapshots").status_code == 404

    # Period-true report: historical empty range has ZERO period_delta events
    hist_rep = client.post(
        "/api/v1/ai/reports/generate",
        json={
            "report_type": "weekly",
            "date_from": "2001-01-01",
            "date_to": "2001-01-07",
            "use_ai_polish": False,
        },
    )
    assert hist_rep.status_code == 201
    hr = hist_rep.json()
    assert hr["status"] == "template_only"
    saved_hr = db_session.get(AiReport, hr["id"])
    assert saved_hr is not None and saved_hr.context_snapshot_json is not None
    assert saved_hr.context_snapshot_json["period_delta"]["total_stage_events"] == 0

    # 6. Current weekly report via mock_acp polish completes cleanly without rankings
    weekly = client.post(
        "/api/v1/ai/reports/generate",
        json={
            "report_type": "weekly",
            "include_uat_support": True,
            "focus_notes": "重点跟踪 v2.14 封板缺陷清零与 UAT 支持负荷",
            "use_ai_polish": True,
            "mode_override": "mock_acp",
        },
    )
    assert weekly.status_code == 201
    wk = weekly.json()
    assert wk["status"] == "completed"
    assert "研发周报" in wk["content_markdown"]
    assert "阶段流转事件共" in wk["content_markdown"]
    assert "重点跟踪 v2.14 封板" in wk["content_markdown"]

    # 7. Ethics guard rejects outputs containing individual efficiency rankings
    ok_flag, violations = validate_report_ethics("## 周报\n个人效能排行：张三第一，李四末位淘汰")
    assert ok_flag is False
    assert len(violations) >= 2

    # Also test server-side rejection end-to-end when OpenCode returns ranking content
    stub_file = tmp_path / "ethics_stub.py"
    stub_file.write_text(FAKE_ACP_AGENT_SCRIPT, encoding="utf-8")
    monkeypatch.setenv("ACP_MODE", "opencode_acp")
    monkeypatch.setenv("ACP_OPENCODE_COMMAND", sys.executable)
    monkeypatch.setenv("ACP_OPENCODE_ARGS", f"{stub_file} ethics_violation")
    monkeypatch.setenv("ACP_WORKING_DIR", str(tmp_path / "ethics_sbx"))
    get_settings.cache_clear()

    rejected = client.post(
        "/api/v1/ai/reports/generate",
        json={"report_type": "weekly", "use_ai_polish": True},
    )
    assert rejected.status_code == 201
    rej_data = rejected.json()
    assert rej_data["status"] == "rejected_ethics"
    assert "拦截" in (rej_data["error_message"] or "")
    assert "末位淘汰" not in rej_data["content_markdown"]

    # 8. Cancelled stopReason from ACP is marked "cancelled" (NEVER "completed") + safe fallback
    monkeypatch.setenv("ACP_OPENCODE_ARGS", f"{stub_file} cancelled_stop")
    get_settings.cache_clear()
    cancelled = client.post(
        "/api/v1/ai/reports/generate",
        json={"report_type": "daily", "use_ai_polish": True},
    )
    assert cancelled.status_code == 201
    assert cancelled.json()["status"] == "cancelled"
    assert "站会/研发日报" in cancelled.json()["content_markdown"]


@pytest.mark.parametrize("mode", ["missing_stop_reason", "only_orphan_chunks"])
async def test_acp_requires_matching_session_and_explicit_terminal_response(
    tmp_path: Path, mode: str,
) -> None:
    stub = tmp_path / "acp_protocol_stub.py"
    stub.write_text(FAKE_ACP_AGENT_SCRIPT, encoding="utf-8")
    settings = Settings(
        acp_mode="opencode_acp", acp_opencode_command=sys.executable,
        acp_opencode_args=f"{stub} {mode}", acp_working_dir=str(tmp_path / "sandbox"),
    )
    response = await OpenCodeAcpClient(settings).prompt("Offline protocol test")
    assert not response.text
    assert response.stop_reason == (
        "missing_stop_reason" if mode == "missing_stop_reason" else "empty_output"
    )


def test_deterministic_report_preserves_business_title(client: TestClient) -> None:
    title = "保险代理员个人排名查询"
    created = client.post("/api/v1/requirements", json={
        "title": title, "current_stage": "development",
    }).json()
    assert client.patch(f"/api/v1/requirements/{created['id']}", json={
        "current_stage": "completed",
    }).status_code == 200
    response = client.post("/api/v1/ai/reports/generate", json={
        "report_type": "daily", "use_ai_polish": False,
    })
    assert response.status_code == 201
    report = response.json()
    assert report["status"] == "template_only"
    assert report["error_message"] is None
    assert title in report["content_markdown"]
    assert "生成时刻风险快照" in report["content_markdown"]
    assert "并行未发布月版本数" in report["content_markdown"]
