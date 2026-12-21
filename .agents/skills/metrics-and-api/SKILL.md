---
name: metrics-and-api
description: >-
  Implement or modify 6-stage Shenbing-aligned workflow calculations, UAT test support work items, Wave 1 calibrated workday
  alert thresholds, scheduling matrices, 4-tag rework & defect tracking, and FastAPI REST endpoints with strict
  Pydantic v2 contracts and anti-gaming guardrails.
---

# Metrics & REST API Development Workflow

Follow this procedure when adding or updating domain logic in `backend/app/services/`, `backend/app/schemas/`, or `backend/app/api/`.

## 1. Verify Domain Formulas Against `docs/`
Before writing code, cross-check `docs/metrics-and-gsm.md` and `docs/difficulty-and-evaluation.md`:
- **6 Canonical Stages (exact Shenbing-aligned order)**: `new` -> `tech_review` -> `development` -> `uat_test` -> `uat_acceptance` -> `completed` (Shenbing `生产部署中`/`生产验收中`/`完成` all map to `completed`).
- **Explicit Transition Classification & 4-Tag Rework**: `classify_stage_transition()` differentiates `forward`, `reopen` (any backward transition), and `correction`. Requirement-level rework tags & defect discovery stages cover `cross_test`, `code_review`, `uat_test`, and `uat_acceptance` (plus post-release `prod_7d`/`prod_14d`/`prod_30d` defects). Reported defects in `cross_test` / `code_review` record collaboration credit.
- **UAT Test Support Work Items**: Tracked in `uat_support_items` (`env_setup`, `qa_consult`, `issue_triage`, `release_prep`). Validate requirement/version match, compute KPI counts before status filtering, and award/reconcile `CollaborationCredit` ONLY when `status == "resolved"` (invalidate on reopen).
- **Nullable Difficulty Tiers**: `None` (`未评估`, default — NEVER coerce to `"S"`), `XS=0.5`, `S=1.0`, `M=1.8`, `L=3.0`, `XL=5.0` (`xl_split_warning=True` when `XL`).
- **Parallel Version Cap**: Flag a warning if unreleased (`planning`/`active`/`frozen`) monthly versions exceed `3`.
- **Calibrated Overload & Collaboration Load**:
  - Hands-on active WIP counts ONLY `development` (`> 2` triggers `is_overloaded`).
  - Independent `cross_version_warning` when spanning `>= 3` unreleased versions in pre-UAT stages.
  - Active collaboration load counts pre-UAT requirements assigned for `code_review` / `cross_test` plus open UAT support hours.
- **Stage-Specific Workday Stall & Blocker Pause (`Asia/Shanghai` Mon–Fri)**:
  - Compute `stage_dwell_workdays` excluding Sat/Sun; compare against stage-specific thresholds (`development` adapts by difficulty tier).
  - Pause stall alerts when `is_blocked=True` until `blocker_next_check_date` passes.
- **Neutral Repeat-Reopen Flag**: `repeat_reopen_review=True` when `>= 2` `reopen` events occur within a 24-hour burst in the rolling 72-hour window (requirement-level ONLY; never shown as a personal total on View A cards).
- **Version-Driven Release Date & Schedule**: Surface `p0_p1_open_defects`, `uat_passed_count` (`completed`), and open defects/dev `> 3.0`; derive every requirement's `planned_release_date` solely from its owning `Version.planned_release_date`; place undated requirements into `unscheduled_items` (never fabricate 7-day bars); protect `initial_planned_*_date` and `local_schedule_override`; require `expected_row_version` optimistic locking (`409 Conflict`). Use `planned_test_date` or version `planned_freeze_date` for Gantt bars, release dev capacity at `uat_test`/`uat_acceptance`/`completed`, and keep UAT support in its own workload. Import dirty `start > test` dates into the mirror and skip local plan dates with visible card-level warnings; validate manual edits strictly.

## 2. Check Anti-Gaming & Role Boundaries
- Never add an API endpoint or query parameter that sorts or ranks developers by personal efficiency score.
- Never aggregate personal cumulative reopen or self-test failure totals onto View A `DeveloperWorkloadCard`.
- Enforce `member` vs `manager` checks via server-configured `DEVEFF_MANAGER_TOKEN` in `app/core/security.py` (never trust client-forged `X-DevEff-Role`).

## 3. Keep Backend & Frontend Contracts Synchronized
1. Define/update Pydantic v2 schemas in `backend/app/schemas/` using `UtcDateTime`.
2. Update corresponding TypeScript interfaces in `frontend/src/api/types.ts` and hooks in `frontend/src/api/hooks.ts`.
3. Add or update backend API tests in `backend/tests/` covering edge cases (workday stall & weekend exclusion, blocker pause, hands-on WIP vs collab load, `expected_row_version` 409, `populate_existing`, undated `unscheduled_items`, UAT credit lifecycle).

## 4. Validate
```bash
cd backend && uv run pytest -v
cd frontend && npx tsc --noEmit && npm run test
```
