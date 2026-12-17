---
trigger: glob
globs: "backend/app/ai/**, scripts/**, deveff.bat"
description: "Isolated ACP JSON-RPC 2.0 protocol rules for local Windows OpenCode integration, period-true reports, and non-admin Windows CMD/Git Bash constraints."
---

# OpenCode ACP & Windows Non-Admin Runtime Rules

1. **No Direct LLM APIs**:
   - Strictly forbid direct LLM SDK dependencies or API keys (`openai`, `anthropic`, `google-genai`, `litellm`, etc.).
   - All AI reasoning runs through **ACP (Agent Client Protocol)** against Windows-local **OpenCode** (`opencode acp`).
2. **Hardened ACP Protocol & Sandbox (`backend/app/ai/acp_client.py`)**:
   - Launch `opencode acp` strictly inside isolated `data/acp_sandbox/` with auto-generated deny-all `opencode.json` (never repo root or `data/`), using a minimal env allowlist and concurrency semaphore.
   - Handshake sequence: `initialize` (assert `protocolVersion == 1`) -> `session/new` (`cwd: data/acp_sandbox`, `mcpServers: []`) -> `session/prompt` (assert `stopReason == "end_turn"`).
   - Drain stderr in a background task and include tail diagnostics on failure; apply a single overall deadline; filter `session/update` chunks by `sessionId`; ignore messages with `method` when matching response IDs; explicitly reject `session/request_permission` (using reject option when offered) and return JSON-RPC `-32601` for unknown agent requests; wrap `TimeoutError`/`NotImplementedError`/`OSError` into `AcpError`; terminate process trees cleanly (`taskkill /PID /T /F` on Windows).
   - Keep `ACP_MODE=mock_acp` working cleanly for macOS/CI.
3. **Period-True Reports**:
   - **Daily / Weekly / Monthly Reports**: Compute true `Asia/Shanghai` `[start, end_excl)` period deltas + generation-time risk snapshots (excluding developer names), render a deterministic Markdown template first (`use_ai_polish=False` -> `template_only`), optionally polish via ACP, and run server-side `validate_report_ethics()` (`status="rejected_ethics"` on personal ranking violations).
4. **Windows Host Without Admin & Without PowerShell**:
   - **NEVER add `.ps1` files or PowerShell commands**; provide Windows CMD (`deveff.bat`, CRLF, no `enabledelayedexpansion`, no `set VAR=VAL &&` chaining, restore codepage) and Git Bash (`scripts/deveff.sh`, LF, exact PID tracking + `taskkill`) equivalents only.
   - Never pass `--reload` to Uvicorn on Windows; provide `serve-prebuilt` (runs prebuilt `frontend/dist` without Node rebuild) and `backup-db`.
   - Resolve commands via `platform_utils.resolve_executable()` and `split_command_args()` (preserving Windows backslashes); enforce UTF-8 everywhere (`PYTHONUTF8=1`, `chcp 65001`, `encoding="utf-8"`).
