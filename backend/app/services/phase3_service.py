from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from html import escape
from typing import Literal, cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import (
    CREDIT_TYPE_LABELS_ZH,
    DEVEX_DIMENSION_LABELS_ZH,
    DEVEX_MIN_ANONYMOUS_RESPONSES,
    DIFFICULTY_WEIGHTS,
    REWORK_TAG_LABELS_ZH,
)
from app.core.time_utils import business_today
from app.models import (
    CollaborationCredit,
    Defect,
    DevExPulseResponse,
    Requirement,
    RequirementStageEvent,
    UatSupportItem,
    UserIdentity,
)
from app.schemas.insights import (
    CalibrationCollaboration,
    CalibrationCreditTypeRow,
    CalibrationItemBrief,
    CalibrationOverviewResponse,
    CalibrationQualityContext,
    ComplexityDelivery,
    DeveloperCalibrationProfile,
    DevExDimensionSummary,
    DevExSubmitRequest,
    DevExSubmitResponse,
    DevExSummaryResponse,
    DifficultyCountRow,
    InsightsMarkdownResponse,
    InsightsPeriod,
    QualityRework,
)
from app.services.insights_service import (
    DIFFICULTY_TIERS,
    _cell,
    _pct,
    _period_tags,
    _rate,
    _Scope,
    _tag_counts,
    build_predictability,
    insights_scope,
)
from app.services.quality_service import UAT_SUPPORT_RESOLVED_STATUSES


@dataclass
class _Participation:
    owned: list[Requirement] = field(default_factory=list)
    completed: list[Requirement] = field(default_factory=list)
    credits: list[CollaborationCredit] = field(default_factory=list)
    support: list[UatSupportItem] = field(default_factory=list)
    reviews: int = 0
    cross_tests: int = 0

    def has_activity(self) -> bool:
        return bool(
            self.completed or self.credits or self.support or self.reviews or self.cross_tests
        )


def _complexity(scope: _Scope, work: _Participation) -> ComplexityDelivery:
    counts = Counter(r.difficulty or "unassessed" for r in work.completed)
    assessed = len(work.completed) - counts["unassessed"]
    weight = sum(counts[t] * w for t, w in DIFFICULTY_WEIGHTS.items())
    return ComplexityDelivery(
        completed_count=len(work.completed),
        active_count=sum(r.current_stage != "completed" and not r.is_archived for r in work.owned),
        assessed_completed_count=assessed,
        unassessed_completed_count=counts["unassessed"],
        weighted_delivery=round(weight, 2) if assessed else None,
        difficulty_breakdown=[
            DifficultyCountRow(tier=t, count=counts[t]) for t in DIFFICULTY_TIERS
        ],
        high_complexity_items=[
            CalibrationItemBrief(
                requirement_id=r.id,
                external_id=r.external_id,
                title=r.title,
                version_code=scope.code(r.version_id),
                difficulty=cast(Literal["L", "XL"], r.difficulty),
            )
            for r in work.completed
            if r.difficulty in ("L", "XL")
        ],
    )


def _quality(
    scope: _Scope,
    work: _Participation,
    reopens: Counter[int],
    escapes: Counter[int],
    hotfixes: Counter[int],
) -> QualityRework:
    counts = _tag_counts()
    context: list[CalibrationQualityContext] = []
    passed = {r.id for r in work.completed}
    for r in work.owned:
        tags = _period_tags(scope, r)
        for code, _ in tags:
            counts[code] += 1
        if reopens[r.id] or tags:
            passed.discard(r.id)
        if reopens[r.id] or tags or escapes[r.id] or hotfixes[r.id]:
            context.append(
                CalibrationQualityContext(
                    external_id=r.external_id,
                    title=r.title,
                    version_code=scope.code(r.version_id),
                    reopen_count=reopens[r.id],
                    rework_tags_total=len(tags),
                    prod_escaped_count=escapes[r.id],
                    hotfix_count=hotfixes[r.id],
                )
            )
    return QualityRework(
        completed_count=len(work.completed),
        first_pass_count=len(passed),
        first_pass_rate=_rate(len(passed), len(work.completed)),
        reopen_events_count=sum(x.reopen_count for x in context),
        rework_tag_counts=counts,
        prod_escaped_defects_count=sum(x.prod_escaped_count for x in context),
        hotfix_defects_count=sum(x.hotfix_count for x in context),
        context_items=context[:10],
    )


def _collaboration(work: _Participation) -> CalibrationCollaboration:
    weights: dict[str, list[float]] = defaultdict(list)
    for credit in work.credits:
        weights[credit.credit_type].append(credit.weight)
    return CalibrationCollaboration(
        credits_count=len(work.credits),
        credits_weight_total=round(sum(c.weight for c in work.credits), 2),
        credits_by_type=[
            CalibrationCreditTypeRow(
                credit_type=t,
                label=CREDIT_TYPE_LABELS_ZH.get(t, t),
                count=len(values),
                weight_total=round(sum(values), 2),
            )
            for t, values in sorted(weights.items())
        ],
        uat_support_resolved_count=len(work.support),
        uat_support_resolved_hours=round(sum(s.estimated_hours for s in work.support), 1),
        reviewed_completed_count=work.reviews,
        cross_tested_completed_count=work.cross_tests,
    )


def build_calibration_overview(
    db: Session,
    *,
    period: InsightsPeriod = "30d",
    start_date: date | None = None,
    end_date: date | None = None,
    version_id: int | None = None,
    include_closed_backlog: bool = False,
    user_id: int | None = None,
    now: datetime | None = None,
) -> CalibrationOverviewResponse:
    scope, filters = insights_scope(
        db,
        period=period,
        start_date=start_date,
        end_date=end_date,
        version_id=version_id,
        include_closed_backlog=include_closed_backlog,
        now=now,
    )
    users = select(UserIdentity).order_by(UserIdentity.employee_id, UserIdentity.id)
    if user_id is not None:
        users = users.where(UserIdentity.id == user_id)
    members = list(db.scalars(users))
    if user_id is not None and not members:
        raise LookupError("成员不存在。")

    requirements = {
        r.id: r
        for r in db.scalars(select(Requirement).order_by(Requirement.external_id))
        if scope.in_scope(r.version_id)
    }
    events: dict[int, list[RequirementStageEvent]] = defaultdict(list)
    done: set[int] = set()
    reopens: Counter[int] = Counter()
    for event in db.scalars(
        select(RequirementStageEvent).where(
            RequirementStageEvent.event_type.in_(("enter", "reopen"))
        )
    ):
        rid = event.requirement_id
        if rid not in requirements:
            continue
        events[rid].append(event)  # Keep earlier entries for first-ever delivery dates.
        if scope.in_period(event.occurred_at):
            if event.event_type == "reopen":
                reopens[rid] += 1
            elif event.to_stage == "completed":
                done.add(rid)

    # Attribute by current requirement even when a defect retains the previous version.
    escapes: Counter[int] = Counter()
    hotfixes: Counter[int] = Counter()
    for defect in db.scalars(select(Defect)):
        if defect.requirement_id in requirements and scope.in_period(defect.created_at):
            if defect.stage_found.startswith("prod_"):
                escapes[defect.requirement_id] += 1
            if defect.is_hotfix:
                hotfixes[defect.requirement_id] += 1

    work: dict[int, _Participation] = defaultdict(_Participation)
    for req in requirements.values():
        if req.owner_id is not None:
            work[req.owner_id].owned.append(req)
        if req.id in done:
            if req.owner_id is not None:
                work[req.owner_id].completed.append(req)
            if req.code_reviewer_id is not None:
                work[req.code_reviewer_id].reviews += 1
            if req.cross_tester_id is not None:
                work[req.cross_tester_id].cross_tests += 1
    for credit in db.scalars(
        select(CollaborationCredit).where(CollaborationCredit.is_valid.is_(True))
    ):
        included = (
            scope.in_scope(None)
            if credit.requirement_id is None
            else credit.requirement_id in requirements
        )
        if included and scope.in_period(credit.recorded_at):
            work[credit.user_id].credits.append(credit)
    for item in db.scalars(select(UatSupportItem)):
        if (
            item.assignee_id is not None
            and item.status in UAT_SUPPORT_RESOLVED_STATUSES
            and scope.in_scope(item.version_id)
            and scope.in_period(item.resolved_at)
        ):
            work[item.assignee_id].support.append(item)
    profiles = []
    for member in members:
        records = work[member.id]
        if user_id is None and not member.is_active and not records.has_activity():
            continue
        profiles.append(
            DeveloperCalibrationProfile(
                user_id=member.id,
                employee_id=member.employee_id,
                name=member.name,
                role=member.role,
                complexity_delivery=_complexity(scope, records),
                quality_rework=_quality(scope, records, reopens, escapes, hotfixes),
                predictability=build_predictability(scope, records.owned, events),
                collaboration=_collaboration(records),
            )
        )
    return CalibrationOverviewResponse(filters=filters, profiles=profiles)


def _text(value: str) -> str:
    return _cell(escape(value).replace("\r", " ")).replace("[", r"\[").replace("]", r"\]")


def render_calibration_markdown(overview: CalibrationOverviewResponse) -> InsightsMarkdownResponse:
    (profile,) = overview.profiles
    f = overview.filters
    suffix = f"-v{f.version_id}" if f.version_id is not None else ""
    version = f.version_code or (
        "全部版本含关闭搁置池" if f.include_closed_backlog else "全部版本排除关闭搁置池"
    )
    d, q = profile.complexity_delivery, profile.quality_rework
    p, c = profile.predictability, profile.collaboration
    empty = "样本不足 / 暂无数据"
    tiers = " · ".join(
        f"{'未评估' if t.tier == 'unassessed' else t.tier} {t.count}"
        for t in d.difficulty_breakdown
    )
    tags = " · ".join(f"{REWORK_TAG_LABELS_ZH[t]} {n}" for t, n in q.rework_tag_counts.items())
    lines = [
        f"# 1-on-1 校准底稿 · {_text(profile.name)}（{_text(profile.employee_id)}）",
        "",
        "仅供管理者开展 1-on-1 上下文校准，严禁排名或末位淘汰。",
        "",
        f"北京时间 {f.start_date} 至 {f.end_date} · {_text(version)} · "
        "当前主责归属，完成按真实进入事件去重。",
        "未评估需求不折算权重。一次通过指周期内无打回且无返工标签。",
        "提测按已记录的首次实际提测统计，以北京时间归期，缺计划的样本不计入按期率。"
        "交付沿用首次进入完成的事件。",
        "",
        "## 复杂度加权交付",
        "",
        "| 完成 | 当前未完成且未归档 | 已评估 | 未评估 | 加权交付 |",
        "|---|---|---|---|---|",
        f"| {d.completed_count} | {d.active_count} | "
        f"{d.assessed_completed_count} | {d.unassessed_completed_count} | "
        f"{d.weighted_delivery if d.weighted_delivery is not None else empty} |",
        "",
        tiers,
        "",
        "### L / XL 需求",
        "",
    ]
    lines.extend(
        [
            f"- {_text(i.external_id)} {_text(i.title)} "
            f"· {_text(i.version_code or '未分配')} · {i.difficulty}"
            for i in d.high_complexity_items
        ]
        or ["暂无数据"]
    )
    lines.extend(
        [
            "",
            "## 工程质量与返工控制",
            "",
            "| 一次通过 / 完成 | 一次通过率 | 打回 | 线上逃逸 | 热修 |",
            "|---|---|---|---|---|",
            f"| {q.first_pass_count} / {q.completed_count} | "
            f"{_pct(q.first_pass_rate, empty)} | {q.reopen_events_count} | "
            f"{q.prod_escaped_defects_count} | {q.hotfix_defects_count} |",
            "",
            tags,
            "",
            "### 复盘事项（至多 10 项）",
            "",
        ]
    )
    lines.extend(
        [
            f"- {_text(i.external_id)} {_text(i.title)} "
            f"· {_text(i.version_code or '未分配')} "
            f"· 打回 {i.reopen_count} / 返工标签 {i.rework_tags_total} "
            f"/ 线上逃逸 {i.prod_escaped_count} / 热修 {i.hotfix_count}"
            for i in q.context_items
        ]
        or ["暂无数据"]
    )
    lines.extend(
        [
            "",
            "## 交付节奏与可预测性",
            "",
            "| 对照 | 总体 | 按时 / 有效样本 | 按时率 | 缺日期 |",
            "|---|---|---|---|---|",
        ]
    )
    for label, stat in [
        ("提测与初始基线", p.test_vs_baseline),
        ("提测与当前计划", p.test_vs_current_plan),
        ("交付与版本计划", p.release_vs_version_plan),
    ]:
        lines.append(
            f"| {label} | {stat.population_count} | {stat.on_time_count} / {stat.sample_count} | "
            f"{_pct(stat.on_time_rate, empty)} | {stat.missing_date_count} |"
        )
    lines.extend(
        [
            "",
            f"提测计划变更 {p.plan_changed_count} 项",
            "",
            "## 非编码团队协同贡献",
            "",
            "| 有效记录 | 权重合计 | UAT 已完成 | 已完成预估工时 | 评审完成需求 | 交测完成需求 |",
            "|---|---|---|---|---|---|",
            f"| {c.credits_count} | {c.credits_weight_total} | "
            f"{c.uat_support_resolved_count} | {c.uat_support_resolved_hours:.1f} h | "
            f"{c.reviewed_completed_count} | {c.cross_tested_completed_count} |",
            "",
        ]
    )
    lines.extend(
        f"- {_text(row.label)} · {row.count} 条 · 权重 {row.weight_total}"
        for row in c.credits_by_type
    )
    lines.extend(
        [
            "",
            "## 1-on-1 讨论提示",
            "",
            "- 哪些依赖或范围变更影响了交付？____",
            "- 下周期需要哪些支持？____",
            "",
        ]
    )
    return InsightsMarkdownResponse(
        filename=f"calibration-1on1-{profile.employee_id}-{f.start_date}_{f.end_date}{suffix}.md",
        markdown="\n".join(lines),
    )


def _quarter(day: date) -> str:
    return f"{day.year:04d}-Q{(day.month - 1) // 3 + 1}"


def submit_devex(db: Session, payload: DevExSubmitRequest) -> DevExSubmitResponse:
    today = business_today()
    quarter = payload.quarter or _quarter(today)
    for item in payload.items:
        db.add(
            DevExPulseResponse(
                quarter=quarter,
                dimension=item.dimension,
                score=item.score,
                comment=(item.comment or "").strip() or None,
                submitted_date=today,
            )
        )
    db.commit()
    return DevExSubmitResponse(
        quarter=quarter, submitted_count=len(payload.items), submitted_date=today
    )


def devex_summary(db: Session, quarter: str | None = None) -> DevExSummaryResponse:
    current = _quarter(business_today())
    quarter = quarter or current
    available = set(db.scalars(select(DevExPulseResponse.quarter).distinct()))
    available.add(current)
    groups: dict[str, list[DevExPulseResponse]] = defaultdict(list)
    for row in db.scalars(select(DevExPulseResponse).where(DevExPulseResponse.quarter == quarter)):
        groups[row.dimension].append(row)
    dimensions = []
    for dimension, label in DEVEX_DIMENSION_LABELS_ZH.items():
        rows = groups[dimension]
        n = len(rows)
        summary = DevExDimensionSummary(
            dimension=dimension,
            label=label,
            response_count=n,
            meets_threshold=n >= DEVEX_MIN_ANONYMOUS_RESPONSES,
            avg_score=None,
            score_distribution=None,
            comments=[],
        )
        if summary.meets_threshold:
            counts = Counter(r.score for r in rows)
            summary.avg_score = round(sum(r.score for r in rows) / n, 2)
            summary.score_distribution = {score: counts[score] for score in range(1, 6)}
            prefix = f"{quarter}:{dimension}:"

            def comment_key(comment: str, salt: str = prefix) -> str:
                return hashlib.sha256((salt + comment).encode()).hexdigest()

            summary.comments = sorted(
                (r.comment.strip() for r in rows if r.comment and r.comment.strip()),
                key=comment_key,
            )
        dimensions.append(summary)
    return DevExSummaryResponse(
        quarter=quarter,
        available_quarters=sorted(available, reverse=True),
        min_anonymous_responses=DEVEX_MIN_ANONYMOUS_RESPONSES,
        dimensions=dimensions,
    )
