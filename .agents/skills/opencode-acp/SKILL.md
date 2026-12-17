---
name: opencode-acp
description: >-
  Configure, debug, and extend the isolated ACP (Agent Client Protocol) integration with local Windows OpenCode
  for period-true Daily/Weekly/Monthly AI summary reports,
  plus non-admin Windows CMD/Git Bash startup without PowerShell.
---

# OpenCode ACP Integration & Windows Runtime Workflow

Follow this procedure when configuring or modifying `backend/app/ai/`, ACP connectivity, or Windows startup scripts.

## 1. Architectural Guardrails
- Confirm ZERO direct LLM SDKs or API keys exist in `backend/pyproject.toml` or `backend/.env.example`.
- Confirm all AI calls flow through `backend/app/ai/acp_client.py` (`OpenCodeAcpClient`) using ACP JSON-RPC 2.0 over stdio (`initialize` asserting `protocolVersion == 1` -> `session/new` in `data/acp_sandbox/` -> `session/prompt` asserting `stopReason == "end_turn"`).
- Confirm OpenCode runs inside isolated `data/acp_sandbox/` (auto-generated deny-all `opencode.json`) with a minimal subprocess env allowlist, concurrency lock, background stderr drain, `sessionId` chunk filtering, explicit `session/request_permission` rejection, and clean process-tree teardown.
- Confirm zero PowerShell (`.ps1`) scripts or admin-only steps exist; use `deveff.bat` (CMD, CRLF, no `--reload`) or `scripts/deveff.sh` (Git Bash, LF) on Windows.

## 2. Configure Local OpenCode on Windows (Zero Admin Rights)
1. Ensure `opencode` is installed in user scope (no admin required) and available on user `PATH` (or set explicit path in `backend/.env`: `ACP_OPENCODE_COMMAND=<OPENCODE_EXECUTABLE>`).
2. Set in `backend/.env`:
   ```env
   ACP_MODE=opencode_acp
   ACP_OPENCODE_COMMAND=opencode
   ACP_OPENCODE_ARGS=acp
   ```
3. Run handshake check:
   - Windows CMD: `deveff.bat acp-check`
   - Windows Git Bash: `bash scripts/deveff.sh acp-check`
   - macOS dev (mock mode): `make acp-check`

## 3. Period-True Daily / Weekly / Monthly Reports
- Call `POST /api/v1/ai/reports/generate` with `report_type` in `{"daily", "weekly", "monthly"}` and `use_ai_polish` (`true` or `false`).
- Backend first computes real `Asia/Shanghai` `[date_from, date_to]` period deltas (`period_delta`) and generation-time risk snapshots (`period_snapshot`) with zero developer names, renders a deterministic Markdown template (`status="template_only"` when `use_ai_polish=false`), optionally polishes via ACP, and runs server-side `validate_report_ethics()` (`status="rejected_ethics"` on personal ranking violations).

## 4. Verification
```bash
cd backend && uv run pytest tests/test_acp_and_ai.py tests/test_platform_utils.py -v
```
