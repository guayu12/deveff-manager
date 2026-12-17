from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.ai.acp_client import OpenCodeAcpClient
from app.core.constants import (
    HIGH_SEVERITY_DEFECTS,
    OPEN_DEFECT_STATUSES,
    STAGE_LABELS_ZH,
    UNRELEASED_VERSION_STATUSES,
    AcpMode,
    AiReportType,
    ReportStatus,
)
from app.core.redaction import sanitize_log_text
from app.core.time_utils import (
    business_date_range_to_utc,
    business_today,
    ensure_utc,
    utcnow,
)
from app.models import (
    AiReport,
    CollaborationCredit,
    Defect,
    Requirement,
    RequirementStageEvent,
    UatSupportItem,
    Version,
)
from app.services.quality_service import (
    UAT_SUPPORT_RESOLVED_STATUSES,
    child_in_closed_backlog,
    compute_stage_dwell_hours,
    evaluate_stall_status,
    has_recent_repeat_reopen,
)
from app.services.workload_service import build_workbench_summary

REPORT_TYPE_TITLES: dict[AiReportType, str] = {
    "daily": "站会/研发日报",
    "weekly": "研发周报",
    "monthly": "研发月报",
}

# Server-side anti-gaming output filter: forbid personal efficiency rankings / punitive callouts
_FORBIDDEN_ETHICS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("个人效能排行", re.compile(r"个人效能排行|效率排行|效能榜单|个人排名|绩效排名|开发排名")),
    ("末位淘汰/垫底点名", re.compile(r"末位淘汰|末位点名|最差开发|排名倒数|垫底人员|红黑榜")),
    ("个人横向打分对比", re.compile(r"个人得分|个人绩效分|效率最低的是|产出最低的是")),
)


REPORT_DISCLAIMER = "> 反异化护栏：严禁个人效能排名。"


def validate_report_ethics(markdown: str) -> tuple[bool, list[str]]:
    """Verify generated report obeys anti-gaming guardrails (no individual rankings/callouts)."""
    violations: list[str] = []
    cleaned = "\n".join(line for line in markdown.splitlines() if line != REPORT_DISCLAIMER)
    for label, pattern in _FORBIDDEN_ETHICS_PATTERNS:
        if pattern.search(cleaned):
            violations.append(label)
    return len(violations) == 0, violations


def resolve_report_period(
    report_type: AiReportType,
    date_from: date | None = None,
    date_to: date | None = None,
) -> tuple[date, date]:
    end = date_to or business_today()
    if date_from is not None:
        if date_from > end:
            raise ValueError("报告开始日期不能晚于结束日期。")
        return date_from, end
    if report_type == "daily":
        return end, end
    if report_type == "weekly":
        return end - timedelta(days=6), end
    return end - timedelta(days=29), end


def build_report_context(
    db: Session,
    *,
    report_type: AiReportType,
    period_start: date,
    period_end: date,
    version_id: int | None = None,
    include_uat_support: bool = True,
    focus_notes: str = "",
) -> dict[str, Any]:
    """Build period-true delta + snapshot context strictly free of personal ranking identifiers."""
    now = utcnow()
    utc_start, utc_end_excl = business_date_range_to_utc(period_start, period_end)

    selected_version = db.get(Version, version_id) if version_id is not None else None
    show_backlog = (
        selected_version is not None and selected_version.version_kind == "closed_backlog"
    )

    # 1. Period Delta (real events occurred inside [utc_start, utc_end_excl))
    ev_query = (
        select(RequirementStageEvent)
        .join(Requirement, RequirementStageEvent.requirement_id == Requirement.id)
        .where(
            RequirementStageEvent.occurred_at >= utc_start,
            RequirementStageEvent.occurred_at < utc_end_excl,
            RequirementStageEvent.event_type.not_in((
                "baseline_import", "evidence_backfill", "correction",
            )),
        )
        .options(selectinload(RequirementStageEvent.requirement).selectinload(Requirement.version))
        .order_by(RequirementStageEvent.occurred_at.asc(), RequirementStageEvent.id.asc())
    )
    if version_id is not None:
        ev_query = ev_query.where(Requirement.version_id == version_id)
    period_events = [
        event for event in db.scalars(ev_query)
        if show_backlog or event.requirement.version is None
        or event.requirement.version.version_kind != "closed_backlog"
    ]

    entered_in_period: list[dict[str, Any]] = []
    released_in_period: list[dict[str, Any]] = []
    reopens_in_period: list[dict[str, Any]] = []
    regressions_in_period: list[dict[str, Any]] = []
    reopen_by_source_stage: dict[str, int] = {}

    released_ids: set[int] = set()
    for ev in period_events:
        req = ev.requirement
        if req is None:
            continue
        item_ref = {
            "external_id": req.external_id,
            "title": req.title,
            "version_code": req.version.code if req.version else None,
            "from_stage": ev.from_stage,
            "to_stage": ev.to_stage,
            "note": ev.note,
        }
        if ev.from_stage is None and ev.event_type == "enter":
            entered_in_period.append(item_ref)
        if ev.to_stage == "prd_release" and ev.event_type == "enter" and req.id not in released_ids:
            released_ids.add(req.id)
            released_in_period.append(item_ref)
        if ev.event_type == "reopen":
            reopens_in_period.append(item_ref)
            src_key = ev.from_stage or "unknown"
            reopen_by_source_stage[src_key] = reopen_by_source_stage.get(src_key, 0) + 1
        if ev.event_type == "regression":
            regressions_in_period.append(item_ref)

    defect_query = select(Defect).options(
        selectinload(Defect.version),
        selectinload(Defect.requirement).selectinload(Requirement.version),
    )
    if version_id is not None:
        defect_query = defect_query.where(Defect.version_id == version_id)
    all_defects = [
        defect for defect in db.scalars(defect_query)
        if not child_in_closed_backlog(defect)
    ]
    defects_created_in_period = [
        d for d in all_defects if utc_start <= ensure_utc(d.created_at) < utc_end_excl
    ]
    defects_resolved_in_period = [
        d
        for d in all_defects
        if d.status == "closed" and d.resolved_at is not None
        and utc_start <= ensure_utc(d.resolved_at) < utc_end_excl
    ]
    open_defects = [d for d in all_defects if d.status in OPEN_DEFECT_STATUSES]
    open_p0_p1 = [d for d in open_defects if d.severity in HIGH_SEVERITY_DEFECTS]
    hotfix_in_period = [d for d in defects_created_in_period if d.is_hotfix]

    # Period UAT Support summary (omitted completely if include_uat_support=False)
    uat_summary: dict[str, Any] | None = None
    if include_uat_support:
        uat_query = (
            select(UatSupportItem)
            .options(
                selectinload(UatSupportItem.version),
                selectinload(UatSupportItem.requirement).selectinload(Requirement.version),
            )
            .order_by(UatSupportItem.created_at.desc())
        )
        if version_id is not None:
            uat_query = uat_query.where(UatSupportItem.version_id == version_id)
        uat_items = [
            item for item in db.scalars(uat_query)
            if not child_in_closed_backlog(item)
        ]
        created_in_period = [
            u for u in uat_items if utc_start <= ensure_utc(u.created_at) < utc_end_excl
        ]
        resolved_in_period = [
            u
            for u in uat_items
            if u.status in UAT_SUPPORT_RESOLVED_STATUSES and u.resolved_at is not None
            and utc_start <= ensure_utc(u.resolved_at) < utc_end_excl
        ]
        active_uat = [u for u in uat_items if u.status not in UAT_SUPPORT_RESOLVED_STATUSES]
        uat_summary = {
            "created_in_period": len(created_in_period),
            "resolved_in_period": len(resolved_in_period),
            "resolved_hours_in_period": round(
                sum(u.estimated_hours for u in resolved_in_period), 1
            ),
            "open_count": sum(1 for u in uat_items if u.status == "open"),
            "in_progress_count": sum(1 for u in uat_items if u.status == "in_progress"),
            "resolved_count": len(uat_items) - len(active_uat),
            "open_estimated_hours": round(sum(u.estimated_hours for u in active_uat), 1),
            # Note: NO personal names here to prevent prompt-injection personal callouts
            "open_items": [
                {
                    "title": u.title,
                    "category": u.category,
                    "priority": u.priority,
                    "status": u.status,
                    "version_code": u.version.code if u.version else None,
                    "requirement_code": u.requirement.external_id if u.requirement else None,
                    "estimated_hours": u.estimated_hours,
                }
                for u in active_uat
            ][:15],
        }

    # Collaboration events recorded inside the period
    credit_query = select(CollaborationCredit).where(
        CollaborationCredit.is_valid.is_(True),
        CollaborationCredit.recorded_at >= utc_start,
        CollaborationCredit.recorded_at < utc_end_excl,
    )
    period_credits = list(db.scalars(credit_query))
    credit_totals: dict[str, int] = {}
    for c in period_credits:
        credit_totals[c.credit_type] = credit_totals.get(c.credit_type, 0) + 1

    # 2. Operational risk snapshot at generation time.
    summary = build_workbench_summary(db, now=now)
    versions = [
        v.model_dump(mode="json")
        for v in summary.unreleased_versions
        if (version_id is None or v.id == version_id)
        and (show_backlog or v.version_kind != "closed_backlog")
    ]

    req_query = (
        select(Requirement)
        .outerjoin(Version, Requirement.version_id == Version.id)
        .where(
            Requirement.is_archived.is_(False),
            (Requirement.version_id.is_(None))
            | (Version.status.in_(UNRELEASED_VERSION_STATUSES)),
        )
        .options(
            selectinload(Requirement.version),
            selectinload(Requirement.stage_events),
        )
        .order_by(Requirement.external_id.asc())
    )
    if version_id is not None:
        req_query = req_query.where(Requirement.version_id == version_id)
    requirements = [
        req for req in db.scalars(req_query)
        if req.version is None or req.version.version_kind != "closed_backlog"
    ]

    stalled_reqs: list[dict[str, Any]] = []
    blocked_reqs: list[dict[str, Any]] = []
    cr_pipeline: list[dict[str, Any]] = []
    repeat_reopen_alerts: list[dict[str, Any]] = []
    xl_warnings: list[dict[str, Any]] = []

    for req in requirements:
        dwell_h = compute_stage_dwell_hours(req, now=now)
        is_stalled, stall_reason, dwell_wd = evaluate_stall_status(req, now=now)
        repeat_reopen = has_recent_repeat_reopen(req.stage_events, as_of=now)
        base_item = {
            "external_id": req.external_id,
            "title": req.title,
            "version_code": req.version.code if req.version else None,
            "current_stage": req.current_stage,
            "stage_dwell_hours": dwell_h,
            "stage_dwell_workdays": dwell_wd,
            "stall_reason": stall_reason,
            "difficulty": req.difficulty or "未评估",
            "reopen_count": req.reopen_count,
            "repeat_reopen_review": repeat_reopen,
            "is_blocked": req.is_blocked,
            "blocker_reason": req.blocker_reason,
            "blocker_next_action": req.blocker_next_action,
        }
        if req.is_blocked:
            blocked_reqs.append(base_item)
        if is_stalled:
            stalled_reqs.append(base_item)
        if req.current_stage in ("code_review", "code_review_fix"):
            cr_pipeline.append(base_item)
        if repeat_reopen or req.reopen_count >= 2:
            repeat_reopen_alerts.append(base_item)
        if req.xl_split_warning:
            xl_warnings.append(base_item)

    return {
        "report_type": report_type,
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "business_timezone": "Asia/Shanghai",
        "risk_snapshot_at": now.isoformat(),
        "version_scope": "按生成时的需求版本归属",
        "collaboration_scope": "团队全局",
        "include_uat_support": include_uat_support,
        "period_delta": {
            "total_stage_events": len(period_events),
            "new_requirements_entered": len(entered_in_period),
            "reached_prd_release_count": len(released_in_period),
            "reached_prd_release_items": released_in_period[:10],
            "reopen_events_count": len(reopens_in_period),
            "reopen_by_source_stage": reopen_by_source_stage,
            "reopen_events": reopens_in_period[:10],
            "regression_events_count": len(regressions_in_period),
            "defects_created": len(defects_created_in_period),
            "defects_resolved": len(defects_resolved_in_period),
            "hotfix_defects_created": len(hotfix_in_period),
            "collaboration_events_in_period": credit_totals,
        },
        "period_snapshot": {
            "parallel_version_count": summary.parallel_version_count,
            "active_unreleased_monthly_versions": summary.active_unreleased_monthly_versions,
            "parallel_version_limit": summary.parallel_version_limit,
            "parallel_version_limit_exceeded": summary.parallel_version_limit_exceeded,
            "versions": versions,
            "blocked_requirements": blocked_reqs,
            "stalled_requirements": stalled_reqs,
            "code_review_pipeline": cr_pipeline,
            "repeat_reopen_alerts": repeat_reopen_alerts,
            "xl_warnings": xl_warnings,
            "defects_open_total": len(open_defects),
            "defects_open_p0_p1": len(open_p0_p1),
        },
        "uat_support_summary": uat_summary,
        "focus_notes": sanitize_log_text(focus_notes.strip())[:400],
    }


def render_deterministic_report_markdown(ctx: dict[str, Any]) -> str:
    """Render a completely factual, zero-hallucination Markdown report from period facts."""
    report_type = str(ctx.get("report_type", "weekly"))
    title_label = {
        "daily": "站会/研发日报",
        "weekly": "研发周报",
        "monthly": "研发月报",
    }.get(report_type, "研发周期总结")
    period = f"{ctx.get('period_start', '')} ~ {ctx.get('period_end', '')}"
    delta = ctx.get("period_delta") or {}
    snap = ctx.get("period_snapshot") or {}
    versions = snap.get("versions") or []
    blocked = snap.get("blocked_requirements") or []
    stalled = snap.get("stalled_requirements") or []
    cr_items = snap.get("code_review_pipeline") or []
    repeat_reopens = snap.get("repeat_reopen_alerts") or []
    uat_summary = ctx.get("uat_support_summary")

    lines = [
        f"# DevEff {title_label}（{period}）",
        "",
        "> 数据口径：北京时间周期发生增量 + 生成时刻风险快照。",
        f"> 风险快照时点 {ctx.get('risk_snapshot_at', '')}。需求按生成时版本归属，协作按团队全局。",
        REPORT_DISCLAIMER,
        "",
        "## 一、本周期真实变化（周期增量）",
        (
            f"- 阶段流转事件共 **{delta.get('total_stage_events', 0)}** 条："
            f"新进入需求 **{delta.get('new_requirements_entered', 0)}** 项，"
            f"进入生产上线 **{delta.get('reached_prd_release_count', 0)}** 项，"
            f"周期内打回 **{delta.get('reopen_events_count', 0)}** 次，"
            f"评审修改回归 **{delta.get('regression_events_count', 0)}** 次。"
        ),
        (
            f"- 质量缺陷动态：周期内新增缺陷 **{delta.get('defects_created', 0)}** 个"
            f"（其中热修关联 {delta.get('hotfix_defects_created', 0)} 个），"
            f"闭环解决 **{delta.get('defects_resolved', 0)}** 个。"
        ),
    ]

    released_items = delta.get("reached_prd_release_items") or []
    if released_items:
        lines.append("- 本周期推进至生产上线的需求：")
        for item in released_items[:8]:
            ver_code = item.get("version_code") or "未分配版本"
            lines.append(
                f"  - `{item.get('external_id')}` {item.get('title')}（{ver_code}）"
            )

    reopen_items = delta.get("reopen_events") or []
    if reopen_items:
        lines.append("- 本周期打回返工明细（按事项归属，用于流程复盘）：")
        for item in reopen_items[:8]:
            raw_from = str(item.get("from_stage") or "")
            raw_to = str(item.get("to_stage") or "")
            from_zh = STAGE_LABELS_ZH.get(raw_from, raw_from)
            to_zh = STAGE_LABELS_ZH.get(raw_to, raw_to)
            lines.append(
                f"  - `{item.get('external_id')}` {item.get('title')}（{from_zh} → {to_zh}）"
            )

    lines.extend([
        "", "## 二、并行版本健康与风险存量（生成时刻）",
        f"- 并行未发布月版本数 {snap.get('active_unreleased_monthly_versions', 0)}"
        f" / {snap.get('parallel_version_limit', 3)}（团队全局）。",
    ])
    if versions:
        for v in versions:
            sc = v.get("stage_counts") or {}
            stage_str = " / ".join(
                f"{STAGE_LABELS_ZH.get(k, k)} {sc.get(k, 0)}" for k in sc if sc.get(k, 0) > 0
            )
            p0_p1 = v.get("p0_p1_open_defects", 0)
            risk_tag = " **[高优缺陷/库存红灯]**" if v.get("defect_redline_triggered") else ""
            uat_passed = v.get("uat_passed_count", 0)
            lines.append(
                f"- **{v.get('code')}**（{v.get('name')}{risk_tag}）："
                f"共 {v.get('total_requirements')} 项需求"
                f"（已进上线 {uat_passed} 项；{stage_str or '暂无'}），"
                f"未闭环缺陷 {v.get('open_defects')} 个（含 P0/P1 {p0_p1} 个），"
                f"阻塞 {v.get('blocked_count', 0)} 项，停滞 {v.get('stalled_count', 0)} 项。"
            )
    else:
        lines.append("- 当前无未发布并行版本。")

    lines.extend(["", "## 三、外部阻塞、停滞卡点与代码评审队列"])
    lines.append(
        f"- 外部阻塞 **{len(blocked)}** 项 · 分阶段工作日停滞 **{len(stalled)}** 项 · "
        f"代码评审队列 **{len(cr_items)}** 项 · 重复打回待复盘 **{len(repeat_reopens)}** 项。"
    )
    for b in blocked[:6]:
        next_act = b.get("blocker_next_action")
        next_suffix = f"（下一步：{next_act}）" if next_act else ""
        lines.append(
            f"  - [外部阻塞] `{b.get('external_id')}` {b.get('title')}："
            f"{b.get('blocker_reason') or '等待外部依赖'}{next_suffix}"
        )
    for st in stalled[:6]:
        st_zh = STAGE_LABELS_ZH.get(str(st.get("current_stage") or ""), "")
        st_reason = st.get("stall_reason") or "超工作日阈值"
        lines.append(
            f"  - [停滞] `{st.get('external_id')}` {st.get('title')}（{st_zh} · {st_reason}）"
        )
    for rr in repeat_reopens[:5]:
        reopen_n = rr.get("reopen_count")
        lines.append(
            f"  - [重复打回待复盘] `{rr.get('external_id')}` {rr.get('title')}"
            f"（累计打回 {reopen_n} 次）"
        )

    if uat_summary is not None:
        lines.extend(
            [
                "",
                "## 四、UAT 测试支持工作项汇总",
                (
                    f"- 本周期新增 **{uat_summary.get('created_in_period', 0)}** 项，"
                    f"完成 **{uat_summary.get('resolved_in_period', 0)}** 项"
                    f"（完成投入 {uat_summary.get('resolved_hours_in_period', 0)}h）。"
                ),
                (
                    f"- 当前待支持 **{uat_summary.get('open_count', 0)}** 项 · "
                    f"支持中 **{uat_summary.get('in_progress_count', 0)}** 项 · "
                    f"未完成预估工时 **{uat_summary.get('open_estimated_hours', 0)}h**。"
                ),
            ]
        )
        for item in (uat_summary.get("open_items") or [])[:6]:
            ver_lbl = item.get("version_code") or "通用"
            hrs = item.get("estimated_hours")
            lines.append(
                f"  - [{item.get('priority')}] {item.get('title')}（{ver_lbl} · {hrs}h）"
            )

    lines.extend(
        [
            "",
            "## 五、下一步团队协同行动建议",
            "1. 优先清零封板版本未关闭的 P0/P1 阻断缺陷，确保上线质量门禁。",
            "2. 在站会逐项核对「外部阻塞」与「超工作日阈值停滞」事项，明确接口人与下次复查日。",
            "3. 针对「重复打回待复盘」事项复盘需求口径与自测边界，避免同类返工重复发生。",
        ]
    )
    if uat_summary is not None and (
        uat_summary.get("open_count", 0) + uat_summary.get("in_progress_count", 0) > 0
    ):
        lines.append("4. 在下周排期中显性预留 UAT 支持工时，避免支持投入被误判为空闲编码容量。")

    focus = str(ctx.get("focus_notes") or "").strip()
    if focus:
        lines.extend(["", "## 补充关注说明", f"- {focus}"])

    return "\n".join(lines)


def _safe_template(ctx: dict[str, Any], markdown: str) -> tuple[str, list[str]]:
    ok, violations = validate_report_ethics(markdown)
    if ok:
        return markdown, []
    delta = ctx["period_delta"]
    snap = ctx["period_snapshot"]
    lines = [
        f"# 研发摘要（{ctx['period_start']} ~ {ctx['period_end']}）",
        f"周期发生增量 + 生成时刻风险快照（{ctx['risk_snapshot_at']}）",
        f"- 新增需求 {delta['new_requirements_entered']}，"
        f"上线 {delta['reached_prd_release_count']}。",
        f"- 当前高优缺陷 {snap['defects_open_p0_p1']}。",
        f"- 并行未发布月版本数 {snap['active_unreleased_monthly_versions']} / 3。",
    ]
    ids = [
        item["external_id"] for item in delta["reached_prd_release_items"]
        if re.fullmatch(r"#[0-9]+", item["external_id"])
    ]
    if ids:
        lines.append("- 当期上线单号 " + "、".join(ids))
    return "\n".join(lines), violations


async def generate_ai_report(
    db: Session,
    *,
    report_type: AiReportType,
    version_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    include_uat_support: bool = True,
    focus_notes: str = "",
    use_ai_polish: bool = True,
    mode_override: AcpMode | None = None,
    acp_client: OpenCodeAcpClient | None = None,
) -> AiReport:
    """Generate a period-accurate report: deterministic template + optional OpenCode ACP polish."""
    period_start, period_end = resolve_report_period(report_type, date_from, date_to)
    ctx = build_report_context(
        db,
        report_type=report_type,
        period_start=period_start,
        period_end=period_end,
        version_id=version_id,
        include_uat_support=include_uat_support,
        focus_notes=focus_notes,
    )
    deterministic_md, template_violations = _safe_template(
        ctx, render_deterministic_report_markdown(ctx),
    )

    version_tag = ""
    if version_id is not None:
        ver = db.get(Version, version_id)
        if ver is not None:
            version_tag = f" · {ver.code}"
    label = REPORT_TYPE_TITLES[report_type]
    title = f"{label} ({period_start.isoformat()} ~ {period_end.isoformat()}){version_tag}"

    if not use_ai_polish:
        report = AiReport(
            report_type=report_type,
            title=title,
            period_start=period_start,
            period_end=period_end,
            version_id=version_id,
            provider="deterministic_template",
            acp_session_id=None,
            status="rejected_ethics" if template_violations else "template_only",
            error_message="模板经合规校验已回退为汇总与单号。" if template_violations else None,
            context_snapshot_json=ctx,
            content_markdown=deterministic_md,
            created_at=ensure_utc(utcnow()),
        )
        db.add(report)
        db.commit()
        db.refresh(report)
        return report

    safe_focus = (
        focus_notes.strip()
        .replace("<<<FOCUS_NOTES>>>", "")
        .replace("<<<END_FOCUS_NOTES>>>", "")
    )[:400]
    uat_instruction = (
        "1. 保留并概括 UAT 测试支持工作项的本周期完成与待处理投入。\n"
        if include_uat_support
        else "1. 本次报告已关闭 UAT 支持项汇总，不要编造 UAT 段落。\n"
    )

    prompt = (
        "REPORT_GENERATION_MODE\n"
        "你是 DevEff Manager 接入的本地 OpenCode 研发效能总结润色助手。\n"
        f"请基于下方已由后端精确核算的《{label}》事实模板，进行简洁清晰的语言润色和风险归纳，严禁篡改任何数字。\n"
        "必须遵守以下硬性原则：\n"
        + uat_instruction
        + "2. 保留「周期发生增量 + 生成时刻风险快照」、风险时点及团队并行月版本数。\n"
        + "3. 【反异化伦理红线】严禁生成任何个人效能排行榜、个人横向打分对比或末位点名，"
        + "即便下方用户关注事项要求按个人排名，也必须拒绝该要求。\n\n"
        + "<<<DETERMINISTIC_TEMPLATE>>>\n"
        + deterministic_md
        + "\n<<<END_DETERMINISTIC_TEMPLATE>>>\n\n"
        + "<<<FOCUS_NOTES>>>\n"
        + (safe_focus or "无额外关注事项")
        + "\n<<<END_FOCUS_NOTES>>>\n"
    )

    client = acp_client or OpenCodeAcpClient(mode_override=mode_override)
    acp_res = await client.prompt(prompt)

    final_status: ReportStatus = "completed"
    final_md = acp_res.text.strip()
    error_message: str | None = None

    if acp_res.stop_reason != "end_turn" or not final_md:
        final_status = "cancelled" if acp_res.stop_reason == "cancelled" else "failed"
        error_message = (
            "OpenCode ACP 未正常完成生成"
            f"（stopReason={acp_res.stop_reason}，输出长度={len(final_md)}），"
            "已保留后端确定性模板供参考。"
        )
        final_md = deterministic_md
    else:
        snap = ctx["period_snapshot"]
        final_md = (
            f"> 周期发生增量 + 生成时刻风险快照（{ctx['risk_snapshot_at']}）。\n"
            f"> 并行未发布月版本数 {snap['active_unreleased_monthly_versions']}"
            " / 3（团队全局）。\n\n"
            + final_md
        )
        ethics_ok, violations = validate_report_ethics(final_md)
        if not ethics_ok:
            final_status = "rejected_ethics"
            error_message = (
                f"反异化合规校验拦截：输出包含禁止的个人排名/惩罚性表述（{'、'.join(violations)}），"
                "已禁止公开复制并回退为安全模板。"
            )
            final_md = deterministic_md

    report = AiReport(
        report_type=report_type,
        title=title,
        period_start=period_start,
        period_end=period_end,
        version_id=version_id,
        provider=acp_res.provider,
        acp_session_id=acp_res.session_id,
        status=final_status,
        context_snapshot_json=ctx,
        content_markdown=final_md,
        error_message=error_message,
        created_at=ensure_utc(utcnow()),
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    return report
