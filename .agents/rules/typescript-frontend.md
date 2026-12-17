---
trigger: glob
globs: "frontend/**"
description: "React 19, TypeScript, Vite, Tailwind CSS, TanStack Query, and accessible workbench UI standards."
---

# TypeScript Frontend Rules

1. **Strict TypeScript**: Keep `strict: true` in `tsconfig.json`. Mirror backend REST DTOs in `src/api/types.ts` and avoid `any`. Parse both string and Pydantic `422` array validation error payloads cleanly (never render `[object Object]`).
2. **Server State with TanStack Query**: Use `@tanstack/react-query` hooks in `src/api/hooks.ts` for all API reads and mutations, invalidating workbench/sync/timeline/UAT queries cleanly after updates. Always surface query error alerts separately from empty-data states.
3. **Accessible Interactive Controls & Drawer State Hygiene**:
   - Use native semantic elements (`<button>`, `<dialog>` with `showModal()`, Escape/backdrop dismiss and `aria-modal`, labeled `<select>` / `<input>`).
   - Reset all local draft state (including defect title/Hotfix/notes) whenever `requirementId` changes in `RequirementDrawer`; send diff-only PATCH payloads with `expected_row_version` and display clear `409 Conflict` guidance.
   - Provide clear keyboard focus rings and high-contrast badges for status alerts (never rely on color alone — pair with text labels/icons).
4. **View A / View B Guardrails**:
   - View A is for daily collaboration & scheduling: show hands-on active WIP, cross-version load (`>= 3`), active collab load (`code_review` / `cross_test` + UAT support hours), stage workday dwell with external blocker pause, requirement-level `重复打回待复盘`, and 2–4 week Gantt schedules with an explicit `待排期` section for undated items.
   - Never display personal cumulative reopen counts, personal self-test failure totals, public individual ranking columns, scoreboards, or bottom-performer highlights on View A.
   - When displaying `AUTH_REQUIRED` from `/api/v1/sync/status`, show an unmistakable top banner instructing the user to refresh daily Chrome SSO or run `deveff.bat browser-login` / `make browser-login`. Never show PowerShell instructions.
   - Show Shenbing mirror changes in the merge queue and require confirmation to write them to the workbench. Use ACP for periodic reports.
5. **Quality Gates**: Every frontend change must pass `npx tsc --noEmit`, `npm run lint`, `npm run test`, and `npm run build`.
