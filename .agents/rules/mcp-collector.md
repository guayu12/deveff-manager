---
trigger: glob
globs: "backend/app/collector/**, backend/config/**"
description: "MCP v2 SDK, Playwright-only Phase 1 offline-kit node entry, Chrome Profile reuse (--extension default), SSO abort, redaction, and selector rules."
---

# MCP Browser Collector Rules

1. **Lock to `mcp>=2.0.0` API**:
   - Import client via `from mcp import Client` and `StdioServerParameters`.
   - Keep `async with Client(params) as client:` scoped inside a single `asyncio` task. Capture `AuthRequiredError` inside the context and re-raise it *after* exiting `async with` so Python `anyio` never masks it inside an `ExceptionGroup`.
   - Read tool responses via snake_case fields (`result.structured_content`, `result.content`, `result.is_error`).
   - Always check `if result.is_error:` explicitly; MCP v2 tool errors do not auto-raise Python exceptions.
   - If creating an internal MCP server later, use `from mcp.server.mcpserver import MCPServer` (never removed `FastMCP`).
2. **Playwright-Only Phase 1 & Offline Kit (`agent-browser-offline-kit/`) Rules**:
   - `agent-browser-offline-kit/` is strictly gitignored — never commit or scan it.
   - Phase 1 formally supports `MCP_BROWSER_PROVIDER=playwright` (`@playwright/mcp@0.0.87`) ONLY; reject unsupported providers with `NotImplementedError`.
   - **NEVER invoke `runtime/node_modules/.bin/*` symlinks** (macOS symlinks fail on non-admin Windows). Always launch real JS entry via `node`:
     `node <KIT_ROOT>/offline-packages/runtime/node_modules/@playwright/mcp/cli.js --extension --codegen none --snapshot-mode none --background --allowed-origins "<semi;colon>" --redact-url-params ...` (with `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1` and a minimal subprocess env allowlist).
   - Match exact `@playwright/mcp@0.0.87` tool contracts: `browser_network_requests` requires `{"static": False}`, `browser_network_request` requires `{"index": int >= 1, "part": "response-body"}`, and `browser_evaluate` uses `{"function": js, "format": "json"}` parsing `### Result` Markdown blocks.
3. **Reuse Current Chrome Profile (Default `MCP_MODE=extension`)**:
   - Default to `MCP_MODE=extension` reusing the user's daily logged-in Chrome profile via unpacked MV3 extension (`playwright-mcp-bridge-unpacked`, fixed ID `mmlmfjhmonkocbjadbfplnigmagldckm`).
   - Pass `PLAYWRIGHT_MCP_EXTENSION_TOKEN` via subprocess env (never log it!) and optional `--profile-dir-name <name>` when the active profile is not `Default`.
   - Do NOT force users to close Chrome or create a separate `--user-data-dir` profile; keep `cdp_endpoint` / `persistent_profile` strictly as optional fallbacks.
   - Remind users to enable only **1** `chrome.debugger` extension per tab and narrow Chrome extension "Site access" to intranet domains.
4. **Security Hardlines, Redaction & Fail-Fast SSO**:
   - Require non-empty semicolon-separated `--allowed-origins` derived from `MCP_ALLOWED_ORIGINS` / `SHENBING_BASE_URL` (refuse launch if empty).
   - **Never** invoke `browser_run_code_unsafe`. **Never** store or log plaintext passwords, tokens, cookies, or auth query params — always sanitize via `app/core/redaction.py` before storing snapshots or returning diagnostics.
   - Run unified SSO URL/title/DOM + origin verification in both `collect` and `inspect_snapshot`; abort immediately with `AUTH_REQUIRED` (`sync_runs.status = "auth_required"`).
5. **Configurable 6-Stage Extraction & Honest Statuses**:
   - Externalize all Shenbing URLs/selectors/stage mappings in `backend/config/shenbing_selectors.yaml`.
   - Apply exact stage rules first (strict exact-match only for terminal `completed`, mapping Shenbing `生产部署中`/`生产验收中`/`完成` to `completed`), then longest-key-first matching onto the exact 6 canonical stages (`new` -> `tech_review` -> `development` -> `uat_test` -> `uat_acceptance` -> `completed`). Return `None` for unknown stages (NEVER fall back to `new`).
   - Return `status="empty"` when 0 structured requirements are extracted, and `status="partial"` when unmapped stages or truncation occur.
   - Protect `data/deveff.db` from accidental demo writes (`ALLOW_MOCK_WRITE=false` by default; `seed-mock` writes to isolated `data/deveff_mock.db`).
6. **Dual Ledger and Coverage**:
   - Keep the visible Shenbing `#number` as the association and lookup key. Use `source_internal_id` for activity requests. Reject cross-project collisions.
   - Preserve business titles, descriptions and stages verbatim. Keep auth headers, browser cookies and passwords out of reads and persistence.
   - Use a new blank tab for same-origin fetch. Verify the tab before navigation and cleanup. Mark missing only after confirmed complete single-project coverage, including completed items and stable totals without a plan filter.
