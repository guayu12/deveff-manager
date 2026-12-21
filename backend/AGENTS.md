# Backend, Collector & ACP AI Guidelines (`backend/`)

Applies to all Python backend, Alembic migration, MCP browser collector, and OpenCode ACP client code under `backend/`.

## Stack & Cross-Platform Runtime
- Developed & tested on macOS; deployed on **Windows hosts without admin rights and without PowerShell** (CMD / Git Bash only; never pass `--reload` to Uvicorn on Windows).
- Python 3.11+ managed by `uv`. Always use `app/core/platform_utils.resolve_executable()` and `split_command_args()` (preserving Windows backslashes) when launching external binaries (`node`, `opencode`).
- Always pass `encoding="utf-8"` for file I/O and subprocess pipes; normalize SQLite file URLs via `path.as_posix()`; parse/serialize UTC datetimes via `UtcDateTime`.
- Verification: `uv run alembic check`, `uv run ruff check app tests alembic`, `uv run mypy app`, `uv run pytest -v`.

## Workflow & Domain Rules (6 Stages + UAT Support + Wave 1 Calibration)
- Canonical 6 stages (exact order): `new` -> `tech_review` -> `development` -> `uat_test` -> `uat_acceptance` -> `completed`.
- **Transitions**: Forward moves enter the next stage. Backward moves record a reopen. Historical corrections preserve their evidence semantics. Cross-test and code review are collaboration assignments during development and record defect-detection credit when a reporter is supplied.
- **Difficulty**: Nullable `XS=0.5`, `S=1.0`, `M=1.8`, `L=3.0`, `XL=5.0` (`None` = 未评估, NEVER default to `"S"`; `XL` triggers `xl_split_warning=True`).
- **Calibrated Alerts (`Asia/Shanghai` Mon–Fri workdays)**:
  - Hands-on WIP counts development only. More than 2 items triggers overload.
  - Team parallel cap counts unreleased monthly versions only. Exclude closed backlog from active risk and workload.
  - Independent `cross_version_warning` when spanning `>= 3` unreleased versions.
  - Exclude UAT, UAT acceptance and production from developer capacity and cross-version counts. Gantt bars end on planned test date or version freeze.
  - Active collaboration load counts items currently in `code_review` / `cross_test` plus open UAT support hours.
  - Stage-specific workday stall thresholds (`development` adapts by difficulty); external blockers (`is_blocked=True`) pause stall alerts until `blocker_next_check_date`.
  - Neutral repeat-reopen flag `repeat_reopen_review` (72h rolling window, 2+ reopens within a 24h window; requirement-level ONLY — never aggregated onto View A personal cards).
  - Version risk surfaces `p0_p1_open_defects`, `uat_passed_count`, and open defects/dev `> 3.0`.
- **Schedule & Field Ownership**: Undated requirements go to `unscheduled_items` (never fake 7-day bars). Preserve `initial_planned_*_date` baselines and respect `local_schedule_override=True` during syncs. Require `expected_row_version` optimistic locking on `PATCH /requirements/{id}` and pass `.execution_options(populate_existing=True)` when re-querying after `db.commit()`.
- **Mirror Import**: Import items with invalid source date order by skipping the two local plan dates and returning the card number and reason. Suppress date differences while the source dates are invalid. Preserve strict validation for manual edits and explicit date adoption. Source UAT aligns with local UAT acceptance until the source state changes.

- Store rework tag records on the requirement with optimistic locking. Only the latest record per tag can be undone. Read planned release from the associated version and use its freeze date as the Gantt fallback.

## OpenCode ACP AI Rules (`backend/app/ai/`)
- **NEVER call LLM APIs directly** (no `openai`, `anthropic`, `google-genai` SDKs or API keys).
- Communicate exclusively via **ACP JSON-RPC 2.0 over stdio** with local OpenCode (`opencode acp`) launched inside isolated `data/acp_sandbox/` (auto-generated deny-all `opencode.json`), minimal env allowlist, concurrency semaphore, stderr drain, `protocolVersion == 1`, `sessionId` matching, and `stopReason == "end_turn"`.
- Keep `ACP_MODE=mock_acp` working for local reports.
- Collect Shenbing into the mirror ledger with Playwright and require human confirmation to merge into the workbench.
- Reports compute `Asia/Shanghai` period deltas and generation-time risk snapshots. The deterministic template preserves business titles and focus notes (`use_ai_polish=False` -> `template_only`). Run `validate_report_ethics()` on ACP polish output (`rejected_ethics`).

## MCP Collector (`mcp>=2.0.0`, Playwright-Only Phase 1) & SQLite Rules
- Phase 1 formally supports `MCP_BROWSER_PROVIDER=playwright` (`@playwright/mcp@0.0.87`) only; other providers raise `NotImplementedError`.
- Default `MCP_MODE=extension` reusing daily Chrome Profile via unpacked MV3 extension (`PLAYWRIGHT_MCP_EXTENSION_TOKEN`, optional `--profile-dir-name`). Launch real JS entry via `node`, NEVER `.bin/*` symlinks; pass `--allowed-origins` (`;` separated, non-empty required), `--codegen none`, `--redact-url-params`, `--background`, `--close-tabs-on-disconnect`, `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1`.
- Use `{"static": False}` on `browser_network_requests`, `{"index": idx, "part": "response-body"}` on `browser_network_request`, and `{"function": js, "format": "json"}` on `browser_evaluate`.
- Single asyncio task `async with Client(StdioServerParameters(...)) as client:`, explicit `if result.is_error:`, raise `AuthRequiredError` after exiting context manager, redact sensitive tokens/cookies/query params before storage, unknown stage -> `None`, 0-item result -> `empty`.
- SQLite pragmas (`WAL`, `foreign_keys=ON`, `busy_timeout=5000`), portable SQLAlchemy column types, single Alembic baseline `20261218_0001` (`render_as_batch=True`, zero `alembic check` diffs, FK-safe DDL + `PRAGMA foreign_key_check`), append-only `requirement_stage_events` (`ondelete="RESTRICT"` + ORM guard), online `backup_sqlite_database()`, isolated `data/deveff_mock.db` (`ALLOW_MOCK_WRITE=false` by default).
