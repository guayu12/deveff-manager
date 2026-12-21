---
name: shenbing-mcp-collector
description: >-
  Configure, debug, and extend the Playwright-only Phase 1 offline-kit @playwright/mcp@0.0.87 Shenbing collector
  using Python mcp>=2.0.0, daily Chrome Profile reuse (--extension), direct node JS entrypoints,
  XHR/DOM selector YAML rules, redaction, and raw snapshot inspection.
---

# Shenbing MCP Collector Workflow (Playwright-Only Phase 1 & Chrome Profile Reuse)

Follow this procedure when onboarding real Shenbing pages or troubleshooting MCP browser collection on Windows 10 x64 (non-admin, no PowerShell) or macOS.

## 1. Security, Contract & Offline-Kit Pre-Checks
- Confirm `agent-browser-offline-kit/` is ignored by `.gitignore` and never committed.
- Confirm Phase 1 enforces `MCP_BROWSER_PROVIDER=playwright` (`@playwright/mcp@0.0.87`); unsupported providers raise `NotImplementedError`.
- Confirm `backend/app/collector/mcp_client.py` uses `from mcp import Client, StdioServerParameters` inside a single `asyncio` task, checks `if result.is_error:` explicitly, and raises `AuthRequiredError` *after* exiting `async with Client(...)` (avoiding `ExceptionGroup`).
- Confirm Windows launch NEVER calls `runtime/node_modules/.bin/*` symlinks; it runs:
  `node <KIT_ROOT>/offline-packages/runtime/node_modules/@playwright/mcp/cli.js --extension --codegen none --snapshot-mode none --background --allowed-origins "<semi;colon>" --redact-url-params ...` with `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1` and a minimal env allowlist.
- Confirm exact `@playwright/mcp@0.0.87` tool args: `browser_network_requests` sends `{"static": False}`, `browser_network_request` sends `{"index": int >= 1, "part": "response-body"}`, and `browser_evaluate` sends `{"function": js, "format": "json"}` parsing `### Result` Markdown blocks.
- Confirm non-empty `--allowed-origins`, no `browser_run_code_unsafe`, unified SSO/origin abort (`AUTH_REQUIRED`) in both `collect` and `inspect_snapshot`, and `app/core/redaction.py` sanitization before storing snapshots or logs.

## 2. Attach to Daily Logged-In Chrome Profile (Recommended Default)
Do **not** force closing daily Chrome or creating a separate `--user-data-dir` profile:
1. Open `chrome://extensions` in your daily intranet Chrome, enable **Developer mode**, and load **only 1** unpacked extension:
   - `agent-browser-offline-kit/extensions/playwright-mcp-bridge-unpacked/` (fixed ID `mmlmfjhmonkocbjadbfplnigmagldckm`)
2. In Chrome Extension Details -> **Site access**, restrict the extension to your intranet Shenbing domain(s).
3. Configure `backend/.env`:
   ```env
   MCP_BROWSER_PROVIDER=playwright
   MCP_MODE=extension
   MCP_LAUNCH_STRATEGY=auto
   MCP_OFFLINE_KIT_DIR=agent-browser-offline-kit
   MCP_ALLOWED_ORIGINS=https://tracker.example.test
   PLAYWRIGHT_MCP_EXTENSION_TOKEN=<optional_token_from_extension_popup>
   # Only if your active Chrome profile is not Default (check chrome://version -> Profile Path):
   # MCP_PROFILE_DIR_NAME=Profile 1
   ```
4. Optional fallback only when pure CDP attachment is needed: `MCP_MODE=cdp_endpoint` (`http://127.0.0.1:9222`) or `MCP_MODE=persistent_profile`.

## 3. Capture Snapshot & Configure 6-Stage Mapping
1. Run `deveff.bat inspect-snapshot "<SHENBING_LIST_URL>"` (Windows CMD) or `bash scripts/deveff.sh inspect-snapshot "<SHENBING_LIST_URL>"` (Git Bash).
2. Copy `backend/config/shenbing_selectors.example.yaml` to `backend/config/shenbing_selectors.yaml` (gitignored) and map `extraction.api_fetch`, `xhr` and `dom_evaluate` and `stage_mapping` onto the exact 6 Shenbing-aligned stages:
   `new` -> `tech_review` -> `development` -> `uat_test` -> `uat_acceptance` -> `completed` (mapping Shenbing `生产部署中`/`生产验收中`/`完成` strictly by exact match to `completed`).
3. Note: unknown statuses return `None` (never fall back to `new`), `0` extracted items returns `status="empty"`, and demo seeding (`seed-mock`) writes strictly to isolated `data/deveff_mock.db`.

4. Preserve business fields verbatim. Use the visible `#number` to associate the ledgers, and keep `source_internal_id` for activity lookups.
5. Map `UAT验收中` to `uat_acceptance`. Treat source `UAT测试中` (`uat_test`) as compatible with local `uat_acceptance` while still reporting real source changes (`development` rework or `completed`). Show the configured completed-item range in sync status.
6. Separate pagination completion from whole-project coverage. Require a single project, completed-item coverage, stable totals and no local plan filter before marking omissions.

## 4. Validate
```bash
cd backend && uv run pytest tests/test_collector.py tests/test_stage_diff.py -v
```
