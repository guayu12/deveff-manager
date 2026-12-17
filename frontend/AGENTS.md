# Frontend Agent Guidelines (`frontend/`)

Applies to all React, TypeScript, Vite, Tailwind CSS, and Vitest code under `frontend/`.

## Stack & Commands
- React 19 + TypeScript (strict) + Vite + Tailwind CSS + TanStack Query + Vitest + ESLint.
- Dev server proxies `/api` to `http://127.0.0.1:8000`; `npm run build` builds `frontend/dist/` for Windows single-process prebuilt hosting (`deveff.bat serve-prebuilt`, `SERVE_FRONTEND_DIST=true`).
- Verification: `npx tsc --noEmit`, `npm run lint`, `npm run test`, `npm run build`.

## UI Architecture & Ethics (Wave 1 Calibrated)
- **8-Stage Workflow (exact order)**: `clarification` -> `development` -> `self_test` -> `cross_test` -> `code_review` -> `code_review_fix` -> `uat_test` -> `prd_release`.
- **View A (`WorkbenchPage`)**:
  - Top: `SyncStatusBar` (`AUTH_REQUIRED` banner guiding daily Chrome extension / SSO refresh, `empty` / `partial` indicators, Mock seed button gated by `allow_mock_write`) + a cap of 3 unreleased monthly versions (`uat_passed_count`, `p0_p1_open_defects`, 8-stage distribution, UAT support count).
  - Tab 1: Personal workload cards (`WorkloadCard`) showing **hands-on active WIP**, cross-version load (`>= 3`), active collaboration load (`code_review` / `cross_test` + open UAT support hours), stage workday dwell, external blocker badges, and requirement-level `重复打回待复盘`. **NEVER show personal cumulative reopen or self-test failure totals on View A cards.**
  - Tab 2: Person x 2–4 week schedule Gantt (`ScheduleGantt`) anchored on `today_date` (`Asia/Shanghai`), with explicit `待排期` (`unscheduled_items`) section for undated requirements instead of fabricated 7-day bars.
  - Tab 3: UAT Test Support Work Items (`UatSupportPanel`) with quick creation, filtering, accurate overall KPI counts, and status transitions.
  - Right Drawer (`RequirementDrawer`): native `<dialog>` with `showModal()`, resets all form/defect draft state when switching `requirementId`, sends diff-only PATCH with `expected_row_version` (handles `409 Conflict` cleanly), supports nullable difficulty (`未评估`), external blocker fields, regression check, timeline, and defect logging.
- **AI Center (`AiAssistantPage` — OpenCode ACP)**:
  - Shows ACP connection status (`opencode_acp` vs `mock_acp`, zero direct LLM APIs).
  - Daily / Weekly / Monthly report generator with deterministic template toggle (`use_ai_polish`), `template_only` / `rejected_ethics` badge handling, Markdown view, copy, and history.
- **View B (`InsightsPlaceholderPage`)**: Phase 2/3 analytics & manager-only 4D calibration guardrails.
- **Error Formatting & Hard Redlines**: Parse FastAPI string & Pydantic validation array (`422`) error payloads cleanly (never render `[object Object]`); distinguish query errors from empty states; never render public individual rankings, scoreboards, or PowerShell instructions (always show CMD `deveff.bat` / Git Bash `scripts/deveff.sh`).
