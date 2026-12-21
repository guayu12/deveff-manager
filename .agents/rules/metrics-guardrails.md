---
trigger: model_decision
description: "Enforce anti-gaming ethics, privacy, non-coding credit visibility, and View A vs View B access boundaries whenever designing or modifying metrics, alerts, dashboards, exports, or evaluation models."
---

# Metrics & Anti-Gaming Ethical Guardrails

Apply these rules strictly whenever creating or modifying metrics formulas, APIs, UI visualizations, reports, or database tables:

1. **No Public Individual Leaderboards**:
   - Never design, compute, or display public individual efficiency rankings, "top/bottom developer" charts, or automated stack-ranking scores.
   - Metrics are for uncovering process bottlenecks, balancing workload, and supporting contextual coaching — never punitive surveillance.
2. **Strict View A vs View B Separation**:
   - **View A (Daily Workbench — Team Transparent)**: Operational flow & load coordination ONLY — 6-stage progress aligned with Shenbing (`new -> tech_review -> development -> uat_test -> uat_acceptance -> completed`), `<= 3` concurrent unreleased monthly versions, hands-on active WIP (`development` ONLY), independent cross-version warning (`>= 3`), active collaboration load (`code_review`/`cross_test` assignments + open UAT support hours), stage-specific Mon–Fri workday stall alerts (paused when `is_blocked=True`), 2–4 week schedule Gantt with explicit `unscheduled_items`, and requirement-level rework tags/defect details (`cross_test`, `code_review`, `uat_test`, `uat_acceptance`). Release development capacity at `uat_test`/`uat_acceptance`/`completed`, end Gantt bars at `planned_test_date` or version `planned_freeze_date`, and derive planned release dates solely from the owning version.
   - **View A Personal Card Redline**: NEVER aggregate or display personal cumulative reopen counts or personal self-test failure totals on View A developer cards; keep quality/reopen labels neutral (`重复打回待复盘`, never accusatory `"自测失效"`).
   - **View B (Insights & Calibration)**: Aggregate team/version bottleneck & DORA rework (`R = U / D`) analytics; **individual 4-dimension calibration profiles must be strictly restricted to server-verified `manager` role (`DEVEFF_MANAGER_TOKEN`)** and paired with qualitative review context.
3. **Credit Non-Coding Collaboration Explicitly**:
   - Track and surface `collaboration_credits` (code review & cross-test defect detection, resolved UAT test support work items, early risk identification) alongside coding delivery. Resolved UAT items and reported defects in `cross_test`/`code_review` auto-record verified credits.
4. **AI Summary Anti-Gaming Rule (OpenCode ACP)**:
   - Daily/Weekly/Monthly AI summary context payloads must never include developer names/personal rankings; prompts must strictly forbid individual efficiency rankings or punitive callouts; server-side `validate_report_ethics()` must reject violating outputs (`status="rejected_ethics"`).
5. **Difficulty Calibration Anti-Inflation**:
   - 5-tier anchors (`XS=0.5`, `S=1.0`, `M=1.8`, `L=3.0`, `XL=5.0`) default to `None` (`未评估`) — never fabricate `"S"` for unassessed requirements. Flag `XL` for splitting into `S/M` sub-requirements and support post-delivery calibration.
6. **Strict DevEx Anonymity**:
   - `devex_pulse_responses` must never store `user_id`, `employee_id`, name, email, IP/session fingerprints, or exact sub-day timestamps (`submitted_date` day granularity only).
7. **Balanced Guardrail Pairing**:
   - Always pair speed/throughput signals (cycle time, stage workday dwell) with quality & flow signals (requirement-level repeat reopen review, 4-tag rework distribution, P0/P1 open defects, completion progress, UAT support load, prod 7d/14d/30d defects, hotfix rework rate `R = U / D`).
