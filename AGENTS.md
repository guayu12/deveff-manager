# DevEff Manager — Repository Instructions (Antigravity / Codex / Devin)

DevEff Manager is a **local-first Phase 1 MVP** internal engineering effectiveness & scheduling workbench for a 10–20 developer team (10–40 requirements/month, max 3 concurrent unreleased monthly versions) following a **6-stage workflow** plus dedicated **UAT test support work items**:

`new` -> `tech_review` -> `development` -> `uat_test` -> `uat_acceptance` -> `completed`

A backward stage transition records a reopen. Cross-test, code review, UAT testing and UAT acceptance are available as requirement-level rework tags and defect stages. Development capacity is released at UAT. Gantt bars end at planned test or version freeze. Release plans are always read from the version. Imports keep invalid source dates in the mirror and skip the two local plan dates. Manual edits and explicit date adoption validate date order.

Developed & tested on **macOS**; deployed & run on **Windows 10 x64 intranet hosts WITHOUT administrator privileges and WITHOUT PowerShell** (use **Windows CMD `deveff.bat`** or **Git Bash `scripts/deveff.sh`**). Zero Docker dependency in Phase 1.

---

## 1. Architecture Map

| Path | Responsibility |
| --- | --- |
| `backend/app/main.py` | FastAPI entrypoint, CORS/TrustedHost/CSRF, SQLite WAL startup, stale sync recovery, optional `frontend/dist` hosting |
| `backend/app/core/` | `config.py`, `database.py` (SQLite WAL + online backup), `security.py` (manager token + CSRF), `time_utils.py` (`Asia/Shanghai` workdays), `redaction.py`, `platform_utils.py` |
| `backend/app/models/` | Portable SQLAlchemy 2.0 ORM models (14 tables incl. `uat_support_items`, `ai_reports`; append-only `requirement_stage_events`) |
| `backend/app/services/` | `stage_diff_service`, `workload_service`, `schedule_service`, `quality_service`, `uat_support_service`, `insights_service`, `phase3_service` |
| `backend/app/ai/` | **ACP Client (`acp_client.py`)** -> isolated `data/acp_sandbox/` OpenCode (`opencode acp`), `report_service` for daily, weekly and monthly reports |
| `backend/app/api/` | `/api/v1/` routes: `health`, `sync`, `workbench`, `requirements`, `versions`, `defects`, `uat_support`, `ai`, `insights`, `deployments` |
| `backend/app/collector/` | Playwright MCP collector (`mcp>=2.0.0`, `@playwright/mcp@0.0.87` offline-kit `node` entry, mock collector, identity, CLI) |
| `backend/alembic/` | Single initial migration `20261218_0001` (`render_as_batch=True`, SQLite FK-safe DDL + `PRAGMA foreign_key_check`) |
| `frontend/src/` | React 19 + TS + Vite + Tailwind + TanStack Query (View A workbench + UAT support + AI ACP center + View B) |
| `deveff.bat` / `scripts/deveff.sh` | Windows non-admin CMD (CRLF, no delayed expansion) & Git Bash runners (zero PowerShell!) |
| `data/` & `agent-browser-offline-kit/` | Local runtime data (`deveff.db`, `deveff_mock.db`, `acp_sandbox/`, `backups/`) & offline kit — **strictly gitignored** |

---

## 2. Local Commands (macOS `make` / Windows `deveff.bat` or `bash scripts/deveff.sh`)

- `setup`: install backend (`uv sync --extra dev`) & frontend (`npm install`), create `backend/.env`, run migrations.
- `dev` / `serve-single` / `serve-prebuilt`: dev servers (`:8000` + `:5173`), build+serve single process, or serve prebuilt `frontend/dist` without Node rebuild (no `--reload` on Windows).
- `migrate` / `seed-mock` / `backup-db`: apply Alembic migrations; seed **isolated** `data/deveff_mock.db` (never pollutes `data/deveff.db`); run SQLite online backup to `data/backups/`.
- `browser-login` / `sync-shenbing` / `inspect-snapshot`: verify daily Chrome extension/SSO session, run Playwright MCP sync, capture snapshot.
- `acp-check`: run ACP `initialize` handshake against local OpenCode (`opencode acp` in `data/acp_sandbox/`).
- `lint` / `test`: run `ruff`, `mypy`, `alembic check`, `tsc --noEmit`, `eslint`, `pytest`, and `vitest`.

---

## 3. Critical Technical Constraints

### Browser Collection: Playwright-Only Phase 1, Offline Kit & Daily Chrome Reuse
- **Git Redline**: `agent-browser-offline-kit/` is strictly gitignored — NEVER stage, commit, or lint-scan it.
- **Playwright-Only Phase 1**: Formally support `MCP_BROWSER_PROVIDER=playwright` (`@playwright/mcp@0.0.87`) only; other providers raise explicit `NotImplementedError`.
- **Reuse Daily Chrome Profile (Default `MCP_MODE=extension`)**: Load unpacked MV3 extension (`playwright-mcp-bridge-unpacked/`, ID `mmlmfjhmonkocbjadbfplnigmagldckm`) in daily Chrome; attach via `--extension` (`PLAYWRIGHT_MCP_EXTENSION_TOKEN` + optional `--profile-dir-name`). Enable only **1** `chrome.debugger` extension per tab and narrow Site Access to intranet domains.
- **Offline Kit Launch (NO `.bin/*` symlinks on Windows)**: Always invoke real JS entry via `node`: `node <KIT_ROOT>\offline-packages\runtime\node_modules\@playwright\mcp\cli.js --extension --codegen none --snapshot-mode none --background --allowed-origins "<semi;colon>" --redact-url-params ...` with `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1` and minimal subprocess env allowlist.
- **Playwright MCP 0.0.87 Contract**: `browser_network_requests` requires `{"static": false}`; `browser_network_request` requires `{"index": int>=1, "part": "response-body"}`; `browser_evaluate` uses `format="json"` and parses `### Result` Markdown blocks. Unknown stages return `None` (never fall back to `new`); 0-item fallback returns `status="empty"`.

- **Dual Ledger**: Sync refreshes the mirror. Use the visible Shenbing `#number` for lookup and association, with a cross-project collision guard. Keep the numeric `source_internal_id` for the activity API. Apply local changes only after confirmation with a current decision token, and preserve the source timestamp separately from the monotonic local timeline.

- **Whole-project sync**: Mark a row missing only after successful complete pagination with a stable total, completed items included, and all rows matching the project configured with `full_project_scope: true`.

### Python MCP SDK (`mcp>=2.0.0`) Anti-Footguns
- Use `from mcp import Client, StdioServerParameters` inside a **single asyncio task** (`async with Client(params) as client:`). Raise `AuthRequiredError` *after* exiting the context manager to avoid `ExceptionGroup` masking.
- Read `snake_case` fields (`result.structured_content`, `result.is_error`, `result.content`) and **always check `if result.is_error:` explicitly**. Never import removed `mcp.server.fastmcp.FastMCP`.

### AI via ACP -> Local OpenCode ONLY (Zero Direct LLM Integration)
- **Hard Redline**: NEVER integrate direct LLM SDKs or API keys (`openai`, `anthropic`, `google-genai`, etc.).
- Communicate exclusively over **ACP (JSON-RPC 2.0 newline-delimited stdio)** with Windows-local **OpenCode** (`opencode acp`) launched inside isolated `data/acp_sandbox/` (deny-all `opencode.json`), minimal env allowlist, concurrency lock, stderr drain, `protocolVersion == 1`, `sessionId` filtering, and `stopReason == "end_turn"`. Keep `mock_acp` for macOS/CI.
- **Period-True Reports**: Reports compute `Asia/Shanghai` period deltas and generation-time risk snapshots. The deterministic template preserves business titles and focus notes. Run `validate_report_ethics` on ACP polish output and fall back to the template on `rejected_ethics`.

### Cross-Platform (macOS -> Windows Non-Admin, NO PowerShell) & SQLite
- Build Windows delta bundles from the source path allowlist. Verify entrypoints, prohibited paths, the initial migration file and embedded manifest digests. Exclude environment overrides, private selectors and databases.
- **NO `.ps1` / PowerShell commands** anywhere; support **CMD (`deveff.bat`, CRLF)** and **Git Bash (`scripts/deveff.sh`, LF)**.
- Resolve binaries via `app/core/platform_utils.resolve_executable()`, normalize SQLite URLs via `path.as_posix()`, enforce UTF-8 (`encoding="utf-8"`, `PYTHONUTF8=1`).
- Default DB `./data/deveff.db`: enforce `WAL`, `foreign_keys=ON`, `busy_timeout=5000`; ban PG-only column types; keep `render_as_batch=True` (zero `alembic check` diffs); keep `requirement_stage_events` append-only (`ondelete="RESTRICT"` + ORM guard); keep `data/deveff_mock.db` isolated (`ALLOW_MOCK_WRITE=false` by default).

---

## 4. Security & Anti-Gaming Ethical Redlines

1. **Zero Plaintext Credentials & Secret Redaction**: Require non-empty `--allowed-origins`, forbid `browser_run_code_unsafe`, abort on SSO redirect with `AUTH_REQUIRED`. Never read or persist browser Cookie, Authorization headers, or passwords. Preserve business text verbatim and redact credentials in diagnostics.
2. **Local-Only Auth & CSRF**: Bind `127.0.0.1` by default; manager role requires server config or `DEVEFF_MANAGER_TOKEN` (never trust forged `X-DevEff-Role`); write endpoints enforce local Origin CSRF check.
3. **Git Hygiene**: `data/*` (except `data/.gitkeep`), `agent-browser-offline-kit/`, `*.db*`, `*.sqlite*`, `.env*` (except `backend/.env.example`), `backend/config/shenbing_selectors.yaml`, `AGENTS.local.md`, `AGENTS.override.md`, and `.devin/config.local.json` stay gitignored.
4. **No Individual Leaderboards & View A Boundary**: Strictly forbid public individual efficiency rankings in APIs, UI, exports, or AI reports. View A personal cards show **hands-on WIP, cross-version load & collab load ONLY** — hide personal cumulative reopen/self-test totals; keep risk labels neutral (`重复打回待复盘`, stage-specific workday stall with external blocker pause).
5. **Strict Anonymity**: `devex_pulse_responses` must never store user/employee IDs (date granularity `submitted_date` only).

---

## 5. Docs & Skills Index

| Single Source of Truth (`docs/`) | Focus |
| --- | --- |
| [docs/architecture.md](docs/architecture.md) | Local-first architecture, 14-table SQLite WAL schema, online backup, PG path, Windows runtime |
| [docs/mcp-shenbing-collection.md](docs/mcp-shenbing-collection.md) | Playwright MCP 0.0.87 offline-kit `node` entry, Chrome extension reuse, YAML selectors |
| [docs/acp-opencode-and-windows.md](docs/acp-opencode-and-windows.md) | ACP JSON-RPC 2.0 sandbox, period-true reports, Windows CMD/Git Bash runbook |
| [docs/metrics-and-gsm.md](docs/metrics-and-gsm.md) | 6-stage GSM metrics, stage workday stall + blocker pause, hands-on WIP + collab load, UAT support |
| [docs/difficulty-and-evaluation.md](docs/difficulty-and-evaluation.md) | Nullable 5-tier anchors (`XS`–`XL`), 4D manager-only calibration, non-coding credits, anti-gaming guardrails |
| [docs/roadmap.md](docs/roadmap.md) | Wave 1 (hardened MVP) -> Week 0 Windows probe -> Wave 2 / Phase 1.5 -> Phase 2 -> Phase 3 |

| Agent Skill (`.agents/skills/`) | When to Use |
| --- | --- |
| `shenbing-mcp-collector` | Playwright MCP 0.0.87 offline `node` launch, Chrome `--extension` reuse, XHR/DOM selectors, snapshots |
| `opencode-acp` | Isolated ACP JSON-RPC 2.0 bridge, period-true reports, Windows CMD/Git Bash |
| `sqlite-migration` | Portable SQLAlchemy 2.0 models, Alembic batch migrations (`alembic check` clean), SQLite online backup |
| `metrics-and-api` | 6-stage transitions, workday stall + blocker pause, hands-on WIP, UAT support, optimistic-lock REST DTOs |
| `verify-pr` | Full lint, typecheck, `alembic check`, pytest, vitest, frontend build, and security/ethics/hygiene audit |
