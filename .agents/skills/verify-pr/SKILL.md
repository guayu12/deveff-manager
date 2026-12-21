---
name: verify-pr
description: >-
  Run the complete pre-merge verification suite across backend, frontend, Alembic parity, multi-agent configs,
  and repository hygiene checks before finalizing any PR or milestone.
---

# Unified Verification & PR Readiness Workflow

Run all checks below from the repository root before marking work ready.

## 1. Database Parity, Backend Lint, Types & Tests
```bash
cd backend && uv run alembic upgrade head && uv run alembic check
cd backend && uv run ruff check app tests alembic
cd backend && uv run mypy app
cd backend && uv run pytest -v
```
Verify key suites pass:
- SQLite WAL pragmas, Alembic `upgrade head` + zero-diff `alembic check`, Append-Only ORM guard, and SQLite online backup test
- Stage diff 6-stage transition classification (`forward`/`reopen`/`correction`), 4-tag rework & defect collaboration credits, `local_schedule_override`, and homonym identity protection
- Calibrated hands-on WIP (`development`), cross-version & collab load, workday stall + blocker pause, nullable difficulty (`None`), neutral `repeat_reopen_review`, version-derived `planned_release_date`, undated `unscheduled_items`, test/freeze Gantt cutoffs, UAT capacity release, UAT credit lifecycle, and `expected_row_version` `409`
- Real `mcp>=2.0.0` stdio stub tests (`AUTH_REQUIRED` without `ExceptionGroup`, `@playwright/mcp@0.0.87` contract, redaction, `empty` on 0 items)
- Isolated `data/acp_sandbox/` OpenCode ACP protocol tests, period-true reports (`template_only` / `rejected_ethics`), and server-verified manager token + CSRF checks

- Dual-ledger timestamp monotonicity, stale decision and batch rollback tests, scoped missing detection, dirty-date import and reconciliation, and single initial migration (`20261218_0001`) round-trip checks

## 2. Frontend Types, Lint, Tests & Production Build
```bash
cd frontend && npx tsc --noEmit
cd frontend && npm run lint
cd frontend && npm run test
cd frontend && npm run build
```

## 3. Multi-Agent, Cross-Platform & Repository Hygiene Audit
1. **Root `AGENTS.md` size**: must be pure Markdown (no YAML frontmatter) and strictly `< 12288` bytes (`wc -c AGENTS.md`).
2. **Flat `.agents/rules/`**: verify zero subdirectories under `.agents/rules/` and valid `snake_case` YAML frontmatter (`trigger` in `glob`, `model_decision`, `manual`).
3. **Skills validity**: verify every `.agents/skills/<name>/SKILL.md` has lowercase hyphenated `name` and non-empty `description`.
4. **No Direct LLM SDKs & No PowerShell**: verify zero direct LLM packages (`openai`, `anthropic`, `google-genai`) in `backend/pyproject.toml` and zero `.ps1` scripts (excluding `agent-browser-offline-kit/`, `.venv/`, `node_modules/`).
5. **Sensitive Data Protection**: verify `.gitignore` ignores `data/*` (with `!data/.gitkeep`), `agent-browser-offline-kit/`, `*.db*`, `*.sqlite*`, `.env*` (with `!backend/.env.example`), `AGENTS.local.md`, `AGENTS.override.md`, and `.devin/config.local.json`.
6. **Ethical Guardrail Check**: confirm no public individual efficiency leaderboard or View A personal cumulative reopen/self-test totals exist in backend routes, frontend components, or OpenCode AI summary prompts.
