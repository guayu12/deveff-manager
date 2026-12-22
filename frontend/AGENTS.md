# Frontend Agent Guidelines (`frontend/`)

Applies to all React, TypeScript, Vite, Tailwind CSS, and Vitest code under `frontend/`.

## Stack & Commands
- React 19 + TypeScript (strict) + Vite + Tailwind CSS + TanStack Query + Vitest + ESLint.
- Dev server proxies `/api` to `http://127.0.0.1:8000`; `npm run build` builds `frontend/dist/` for Windows single-process prebuilt hosting (`deveff.bat serve-prebuilt`, `SERVE_FRONTEND_DIST=true`).
- Verification: `npx tsc --noEmit`, `npm run lint`, `npm run test`, `npm run build`.

## UI Architecture & Ethics (Wave 1 Calibrated)
- **6-Stage Workflow (exact order)**: `new` -> `tech_review` -> `development` -> `uat_test` -> `uat_acceptance` -> `completed`. Show UAT testing and UAT acceptance as separate stages and defect categories.
- **View A (`WorkbenchPage`)**:
  - Top: `SyncStatusBar` shows the selector's completed-item setting, `AUTH_REQUIRED`, `empty` / `partial`, and the Mock seed button under `allow_mock_write`. Version cards show the 6-stage distribution and a cap of 3 unreleased monthly versions. Edit the version freeze and release dates in the version card.
  - Tab 1: Personal workload cards (`WorkloadCard`) showing **hands-on active WIP**, cross-version load (`>= 3`), active collaboration load (`code_review` / `cross_test` + open UAT support hours), stage workday dwell, external blocker badges, and requirement-level `重复打回待复盘`. **NEVER show personal cumulative reopen or self-test failure totals on View A cards.**
  - Tab 2: Person x 2–4 week schedule Gantt anchored on `today_date` (`Asia/Shanghai`). End bars at planned test or version freeze. Show released UAT and acceptance capacity separately and use `待排期` (`unscheduled_items`) for undated work.
  - Merge queue: Show the two source plan dates, explain skipped dates after import, and format conflicts with the visible source card number and title.
  - Tab 3: UAT Test Support Work Items (`UatSupportPanel`) with quick creation, filtering, accurate overall KPI counts, and status transitions.
  - Right Drawer (`RequirementDrawer`): native `<dialog>` with `showModal()`, resets all form/defect draft state when switching `requirementId`, sends diff-only PATCH with `expected_row_version` (handles `409 Conflict` cleanly), uses a read-only version release date, supports four rework tags with latest-entry undo and nullable difficulty (`未评估`), external blocker fields, timeline, and defect logging.
- **AI Center (`AiAssistantPage` — OpenCode ACP)**:
  - Shows ACP connection status (`opencode_acp` vs `mock_acp`, zero direct LLM APIs).
  - Daily / Weekly / Monthly report generator with deterministic template toggle (`use_ai_polish`), `template_only` / `rejected_ethics` badge handling, Markdown view, copy, and history.
- **View B (`InsightsPage`)**: team-level insights (flow, quality, DORA deployments, UAT support) from `/insights/overview` with period/version filters, Markdown copy/export and deployment registration; `null` metrics show `样本不足`/`暂无数据`, never `0%`; team reports have no personal columns.
  - Phase 3 calibration follows the period/version filters. Only a server-verified manager may see a single member's four dimensions or export their 1-on-1 dossier. Keep employee ID order, omit composite scores and comparisons, and hold the optional manager token in React state only. Never put it in URLs, query keys, logs or persistent storage. Clear private results on lock.
  - Quarterly anonymous DevEx uses a separate quarter selector. Submit to the current Beijing quarter. Hide means, distributions and suggestions until each dimension has at least five responses. Preserve the server's hash-based comment order.
- **Error Formatting & Hard Redlines**: Parse FastAPI string & Pydantic validation array (`422`) error payloads cleanly (never render `[object Object]`); distinguish query errors from empty states; never render public individual rankings, scoreboards, or PowerShell instructions (always show CMD `deveff.bat` / Git Bash `scripts/deveff.sh`).
