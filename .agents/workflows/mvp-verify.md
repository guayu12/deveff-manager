---
description: End-to-end verification workflow for DevEff Manager Phase 1 MVP (migrations, metrics/API, Playwright MCP collector, OpenCode ACP, frontend build, and multi-agent compliance).
---

# MVP Verification Workflow

Execute these stages in order, consulting the linked skills when diagnosing failures:

1. **Database & Migration Gate** (see `.agents/skills/sqlite-migration/SKILL.md`):
   - Run `cd backend && uv run alembic upgrade head && uv run alembic check`.
   - Run `make seed-mock` (seeds isolated `data/deveff_mock.db`, leaving `data/deveff.db` untouched) and `make backup-db`.
   - Confirm SQLite runs in WAL mode with foreign keys enabled and `alembic check` returns zero diffs.
2. **Backend Quality, Collector & ACP Tests** (see `.agents/skills/metrics-and-api/SKILL.md`, `.agents/skills/shenbing-mcp-collector/SKILL.md`, `.agents/skills/opencode-acp/SKILL.md`):
   - Run `cd backend && uv run ruff check app tests alembic`.
   - Run `cd backend && uv run mypy app`.
   - Run `cd backend && uv run pytest -v`.
3. **Frontend Quality & Build Gate**:
   - Run `cd frontend && npx tsc --noEmit`.
   - Run `cd frontend && npm run lint`.
   - Run `cd frontend && npm run test`.
   - Run `cd frontend && npm run build`.
4. **Multi-Agent & Security Compliance Gate** (see `.agents/skills/verify-pr/SKILL.md`):
   - Verify `AGENTS.md` has no frontmatter and is `< 12 KiB`.
   - Verify `.agents/rules/` has no nested subdirectories and valid frontmatter.
   - Verify `.gitignore` masks `data/*`, `agent-browser-offline-kit/`, `*.db*`, `*.sqlite*`, `.env*`, and local override files.
   - Confirm zero individual leaderboard/ranking UI or View A personal reopen totals were introduced, zero direct LLM SDKs, and zero `.ps1` scripts.
