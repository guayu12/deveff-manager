from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal, cast, get_args

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import (
    BAD_CASE_REASON_LABELS_ZH,
    CREDIT_TYPE_LABELS_ZH,
    DEFECT_STAGE_LABELS_ZH,
    HIGH_SEVERITY_DEFECT_AGING_WORKDAYS,
    HIGH_SEVERITY_DEFECTS,
    NON_FLOW_EVENT_TYPES,
    OPEN_DEFECT_STATUSES,
    OPEN_UAT_SUPPORT_STATUSES,
    REWORK_TAG_LABELS_ZH,
    STAGE_INDEX,
    STAGE_LABELS_ZH,
    STAGE_ORDER,
    UAT_SUPPORT_CATEGORY_LABELS_ZH,
    WAITING_EXTERNAL_STAGES,
    DefectSeverity,
    DefectStageFound,
    ReworkTagCode,
    StageName,
)
from app.core.time_utils import (
    BUSINESS_TZ,
    business_date_range_to_utc,
    business_today,
    compute_workdays_elapsed,
    ensure_utc,
    utcnow,
)
from app.models import (
    CollaborationCredit,
    Defect,
    Deployment,
    Requirement,
    RequirementStageEvent,
    UatSupportItem,
    Version,
)
from app.schemas.insights import (
    AgedDefectItem,
    BadCaseDefectSummary,
    BadCaseItem,
    BadCaseReason,
    CreditInsights,
    CreditTypeRow,
    DefectFunnel,
    DefectSeverityRow,
    DefectStageRow,
    DifficultyBucket,
    DifficultyRow,
    DoraVersionRow,
    DurationStats,
    FlowEfficiency,
    InsightsCollaboration,
    InsightsDelivery,
    InsightsFilters,
    InsightsFlow,
    InsightsOverviewResponse,
    InsightsPeriod,
    InsightsQuality,
    Predictability,
    PredictabilityStat,
    ReopenSummary,
    ReopenTransitionRow,
    ReworkTagBucket,
    ReworkTagSummary,
    ReworkTagVersionRow,
    StageCategory,
    StageDwellRow,
    Throughput,
    UatSupportCategoryRow,
    UatSupportInsights,
    UatSupportVersionRow,
)
from app.services.quality_service import UAT_SUPPORT_RESOLVED_STATUSES
from app.services.test_schedule_service import effective_test_date

DIFFICULTY_LABELS_ZH = {"unassessed": "未评估"}
PERIOD_DAYS = {"7d": 7, "30d": 30, "90d": 90}
TAG_CODES = get_args(ReworkTagCode)
DEFECT_STAGES = get_args(DefectStageFound)
SEVERITIES = get_args(DefectSeverity)
DIFFICULTY_TIERS = get_args(DifficultyBucket)
NON_TERMINAL_STAGES = STAGE_ORDER[:-1]
MAX_AGED_DEFECTS = 20
MAX_BAD_CASES = 50
TREND_DAY_BUCKET_MAX_DAYS = 14


@dataclass(frozen=True)
class DwellSample:
    stage: str
    start: datetime
    end: datetime

    @property
    def workdays(self) -> float:
        return compute_workdays_elapsed(self.start, self.end)

    @property
    def hours(self) -> float:
        return (self.end - self.start).total_seconds() / 3600


def resolve_insights_period(
    period: InsightsPeriod, start_date: date | None, end_date: date | None, *, today: date,
) -> tuple[date, date]:
    if period != "custom":
        return today - timedelta(days=PERIOD_DAYS[period] - 1), today
    if start_date is None or end_date is None:
        raise ValueError("自定义周期必须同时提供起止日期。")
    if start_date > end_date:
        raise ValueError("起始日期不能晚于结束日期。")
    return start_date, end_date


def percentile(sorted_values: Sequence[float], q: float) -> float:
    pos = (len(sorted_values) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def duration_stats(values: Sequence[float], digits: int) -> DurationStats | None:
    if not values:
        return None
    ordered = sorted(values)
    return DurationStats(
        mean=round(sum(ordered) / len(ordered), digits),
        p50=round(percentile(ordered, 0.5), digits),
        p85=round(percentile(ordered, 0.85), digits),
        total=round(sum(ordered), digits),
    )


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def replay_dwell_samples(events: Iterable[RequirementStageEvent]) -> list[DwellSample]:
    samples: list[DwellSample] = []
    active: tuple[str, datetime, bool] | None = None

    def close(end: datetime) -> None:
        if active is not None and not active[2]:
            samples.append(DwellSample(active[0], active[1], end))

    for event in sorted(events, key=lambda e: (ensure_utc(e.occurred_at), e.id)):
        if event.event_type in ("evidence_backfill", "active_start"):
            continue
        if event.from_stage == event.to_stage:
            continue
        ts = ensure_utc(event.occurred_at)
        if event.event_type == "exit":
            close(ts)
            active = None
        elif event.event_type in ("enter", "reopen"):
            close(ts)
            active = (event.to_stage, ts, False)
        elif event.event_type in ("correction", "baseline_import"):
            active = (event.to_stage, ts, True)
    return samples


class _Scope:
    def __init__(
        self, db: Session, start: date, end: date, version_id: int | None, include_backlog: bool,
    ) -> None:
        self.utc_start, self.utc_end_excl = business_date_range_to_utc(start, end)
        versions = list(db.scalars(select(Version)))
        self.versions: dict[int, Version] = {v.id: v for v in versions}
        self.version_id = version_id
        self.excluded = {
            v.id for v in versions if v.version_kind == "closed_backlog" and not include_backlog
        }

    def in_scope(self, version_id: int | None) -> bool:
        if self.version_id is not None:
            return version_id == self.version_id
        return version_id not in self.excluded

    def in_period(self, ts: datetime | None) -> bool:
        return ts is not None and self.utc_start <= ensure_utc(ts) < self.utc_end_excl

    def code(self, version_id: int | None) -> str | None:
        return self.versions[version_id].code if version_id in self.versions else None

    def sort_key(self, version_id: int | None) -> tuple[bool, str]:
        return (version_id is None, self.code(version_id) or "")


def _first_event(
    events: Sequence[RequirementStageEvent], to_stages: Iterable[str],
) -> RequirementStageEvent | None:
    wanted = set(to_stages)
    for event in events:
        if event.event_type == "enter" and event.to_stage in wanted:
            return event
    return None


def _predictability(pairs: Sequence[tuple[date, date | None]]) -> PredictabilityStat:
    dated = [(actual, plan) for actual, plan in pairs if plan is not None]
    on_time = sum(1 for actual, plan in dated if plan is not None and actual <= plan)
    return PredictabilityStat(
        population_count=len(pairs),
        sample_count=len(dated),
        missing_date_count=len(pairs) - len(dated),
        on_time_count=on_time,
        late_count=len(dated) - on_time,
        on_time_rate=_rate(on_time, len(dated)),
    )


def build_predictability(
    scope: _Scope,
    requirements: Sequence[Requirement],
    events_by_req: dict[int, list[RequirementStageEvent]],
) -> Predictability:
    test_pairs: list[tuple[Requirement, date]] = []
    release_pairs: list[tuple[date, date | None]] = []

    for req in requirements:
        events = sorted(
            events_by_req.get(req.id, []), key=lambda e: (ensure_utc(e.occurred_at), e.id)
        )
        if req.actual_test_at is not None and scope.in_period(req.actual_test_at):
            test_pairs.append((req, business_today(req.actual_test_at)))
        done_event = _first_event(events, ("completed",))
        if (
            done_event is not None
            and done_event.from_stage is not None
            and scope.in_period(done_event.occurred_at)
        ):
            plan = req.version.planned_release_date if req.version else None
            release_pairs.append((business_today(done_event.occurred_at), plan))

    return Predictability(
        test_vs_baseline=_predictability(
            [
                (actual, effective_test_date(
                    r.initial_planned_start_date, r.initial_planned_test_date,
                ))
                for r, actual in test_pairs
            ]
        ),
        test_vs_current_plan=_predictability(
            [(actual, effective_test_date(r.planned_start_date, r.planned_test_date))
             for r, actual in test_pairs]
        ),
        release_vs_version_plan=_predictability(release_pairs),
        plan_changed_count=sum(
            1 for r, _ in test_pairs
            if r.initial_planned_test_date
            and r.planned_test_date
            and r.initial_planned_test_date != r.planned_test_date
        ),
    )


def _build_flow(
    scope: _Scope,
    requirements: Sequence[Requirement],
    events_by_req: dict[int, list[RequirementStageEvent]],
) -> InsightsFlow:
    by_stage: dict[str, list[DwellSample]] = defaultdict(list)
    entered: set[int] = set()
    completed: set[int] = set()

    for req in requirements:
        events = events_by_req.get(req.id, [])
        for sample in replay_dwell_samples(events):
            if sample.stage != "completed" and scope.in_period(sample.end):
                by_stage[sample.stage].append(sample)
        for event in events:
            if event.event_type != "enter" or not scope.in_period(event.occurred_at):
                continue
            if event.from_stage is None:
                entered.add(req.id)
            if event.to_stage == "completed":
                completed.add(req.id)

    totals = {
        stage: sum(s.workdays for s in by_stage.get(stage, [])) for stage in NON_TERMINAL_STAGES
    }
    grand_total = sum(totals.values())
    bottleneck: StageName | None = None
    for stage in NON_TERMINAL_STAGES:
        if stage in WAITING_EXTERNAL_STAGES and totals[stage] > 0 and (
            bottleneck is None or totals[stage] > totals[bottleneck]
        ):
            bottleneck = stage

    rows: list[StageDwellRow] = []
    for stage in STAGE_ORDER:
        samples = by_stage.get(stage, [])
        category: StageCategory = (
            "terminal" if stage == "completed"
            else "waiting" if stage in WAITING_EXTERNAL_STAGES else "active"
        )
        rows.append(StageDwellRow(
            stage=stage,
            label=STAGE_LABELS_ZH[stage],
            category=category,
            sample_count=len(samples),
            workdays=duration_stats([s.workdays for s in samples], 2),
            hours=duration_stats([s.hours for s in samples], 1),
            share_of_total=(
                round(totals[stage] / grand_total, 4) if samples and grand_total else None
            ),
            is_bottleneck=stage == bottleneck,
        ))

    active_total = totals["development"]
    efficiency = FlowEfficiency(
        active_workdays=round(active_total, 2),
        waiting_workdays=round(grand_total - active_total, 2),
        efficiency=round(active_total / grand_total, 4) if grand_total else None,
        bottleneck_stage=bottleneck,
    )

    by_req = {r.id: r for r in requirements}
    tiers = {tier: [0, 0] for tier in DIFFICULTY_TIERS}
    for slot, ids in ((0, entered), (1, completed)):
        for req_id in ids:
            tiers[cast(DifficultyBucket, by_req[req_id].difficulty or "unassessed")][slot] += 1
    throughput = Throughput(
        entered_count=len(entered),
        completed_count=len(completed),
        difficulty=[
            DifficultyRow(tier=tier, entered_count=c[0], completed_count=c[1])
            for tier, c in tiers.items()
        ],
    )

    predictability = build_predictability(scope, requirements, events_by_req)
    return InsightsFlow(
        stages=rows, efficiency=efficiency, throughput=throughput, predictability=predictability
    )


def _tag_counts() -> dict[ReworkTagCode, int]:
    return {tag: 0 for tag in TAG_CODES}


def _period_tags(scope: _Scope, req: Requirement) -> list[tuple[ReworkTagCode, datetime]]:
    found: list[tuple[ReworkTagCode, datetime]] = []
    for entry in req.rework_tags_json or []:
        recorded = ensure_utc(datetime.fromisoformat(entry["recorded_at"]))
        if scope.in_period(recorded) and entry["tag"] in TAG_CODES:
            found.append((entry["tag"], recorded))
    return found


def _tag_trend(
    start: date, end: date, tag_dates: Sequence[tuple[ReworkTagCode, date]],
) -> tuple[Literal["day", "week"], list[ReworkTagBucket]]:
    days = (end - start).days + 1
    step = 1 if days <= TREND_DAY_BUCKET_MAX_DAYS else 7
    buckets: list[ReworkTagBucket] = []
    cursor = start
    while cursor <= end:
        bucket_end = min(cursor + timedelta(days=step - 1), end)
        counts = _tag_counts()
        for tag, day in tag_dates:
            if cursor <= day <= bucket_end:
                counts[tag] += 1
        buckets.append(ReworkTagBucket(
            bucket_start=cursor, bucket_end=bucket_end,
            counts=counts, total=sum(counts.values()),
        ))
        cursor = bucket_end + timedelta(days=1)
    return ("day" if step == 1 else "week"), buckets


def _defect_label(defect: Defect) -> str:
    stage = DEFECT_STAGE_LABELS_ZH.get(defect.stage_found, defect.stage_found)
    return f"[{defect.severity}·{stage}] {defect.title}"


def _build_defects(
    scope: _Scope, defects: Sequence[Defect], reqs: dict[int, Requirement], now: datetime,
) -> DefectFunnel:
    created: Counter[tuple[str, str]] = Counter()
    closed: Counter[tuple[str, str]] = Counter()
    opened: Counter[tuple[str, str]] = Counter()
    escaped = hotfix = 0
    aged: list[tuple[float, Defect]] = []
    for d in defects:
        key = (d.stage_found, d.severity)
        if scope.in_period(d.created_at):
            created[key] += 1
            escaped += d.stage_found.startswith("prod_")
            hotfix += d.is_hotfix
        if d.status in OPEN_DEFECT_STATUSES:
            opened[key] += 1
            if d.severity in HIGH_SEVERITY_DEFECTS:
                age = compute_workdays_elapsed(d.created_at, now)
                if age > HIGH_SEVERITY_DEFECT_AGING_WORKDAYS:
                    aged.append((age, d))
        elif scope.in_period(d.resolved_at):
            closed[key] += 1
    aged.sort(key=lambda item: (-item[0], item[1].id))

    def by_stage(counter: Counter[tuple[str, str]], stage: str) -> int:
        return sum(c for (s, _), c in counter.items() if s == stage)

    def by_severity(counter: Counter[tuple[str, str]], severity: str) -> int:
        return sum(c for (_, v), c in counter.items() if v == severity)

    created_total = sum(created.values())
    return DefectFunnel(
        created_total=created_total,
        closed_total=sum(closed.values()),
        open_total=sum(opened.values()),
        escaped_count=escaped,
        escape_rate=_rate(escaped, created_total),
        hotfix_count=hotfix,
        aging_threshold_workdays=HIGH_SEVERITY_DEFECT_AGING_WORKDAYS,
        aged_high_priority_open_count=len(aged),
        aged_high_priority_defects=[
            AgedDefectItem(
                defect_id=d.id,
                requirement_external_id=reqs[d.requirement_id].external_id,
                title=d.title,
                severity=cast(DefectSeverity, d.severity),
                stage_found=cast(DefectStageFound, d.stage_found),
                age_workdays=round(age, 2),
            )
            for age, d in aged[:MAX_AGED_DEFECTS]
        ],
        stages=[
            DefectStageRow(
                stage_found=s,
                label=DEFECT_STAGE_LABELS_ZH[s],
                created_count=by_stage(created, s),
                closed_count=by_stage(closed, s),
                open_count=by_stage(opened, s),
                created_by_severity={p: created[(s, p)] for p in SEVERITIES},
            )
            for s in DEFECT_STAGES
        ],
        severities=[
            DefectSeverityRow(
                severity=p,
                created_count=by_severity(created, p),
                closed_count=by_severity(closed, p),
                open_count=by_severity(opened, p),
            )
            for p in SEVERITIES
        ],
    )


def _build_bad_cases(
    scope: _Scope,
    requirements: Sequence[Requirement],
    reopens_by_req: dict[int, int],
    tags_by_req: dict[int, dict[ReworkTagCode, int]],
    defects: Sequence[Defect],
) -> tuple[list[BadCaseItem], int]:
    period_defects: dict[int, list[Defect]] = defaultdict(list)
    for d in defects:
        if scope.in_period(d.created_at):
            period_defects[d.requirement_id].append(d)

    items: list[BadCaseItem] = []
    for req in requirements:
        reopen_count = reopens_by_req.get(req.id, 0)
        tag_counts = tags_by_req.get(req.id) or _tag_counts()
        mine = sorted(
            period_defects.get(req.id, []),
            key=lambda d: (SEVERITIES.index(d.severity) if d.severity in SEVERITIES else 99, d.id),
        )
        prod = [d for d in mine if d.stage_found.startswith("prod_")]
        hot = [d for d in mine if d.is_hotfix]
        checks: tuple[tuple[BadCaseReason, bool], ...] = (
            ("multi_reopen", reopen_count >= 2),
            ("multi_rework_tags", sum(tag_counts.values()) >= 2),
            ("prod_escape", bool(prod)),
            ("hotfix", bool(hot)),
        )
        reasons = [reason for reason, hit in checks if hit]
        if not reasons:
            continue
        items.append(BadCaseItem(
            requirement_id=req.id,
            external_id=req.external_id,
            title=req.title,
            version_code=scope.code(req.version_id),
            current_stage=cast(StageName, req.current_stage),
            reasons=reasons,
            reopen_count=reopen_count,
            rework_tag_counts=tag_counts,
            defects=BadCaseDefectSummary(
                total=len(mine),
                open_count=sum(1 for d in mine if d.status in OPEN_DEFECT_STATUSES),
                prod_escaped_count=len(prod),
                hotfix_count=len(hot),
                by_severity={p: sum(1 for d in mine if d.severity == p) for p in SEVERITIES},
                highlights=[_defect_label(d) for d in mine[:3]],
            ),
        ))
    items.sort(key=lambda i: (-len(i.reasons), i.external_id))
    return items[:MAX_BAD_CASES], len(items)


def _build_quality(
    scope: _Scope,
    requirements: Sequence[Requirement],
    events_by_req: dict[int, list[RequirementStageEvent]],
    defects: Sequence[Defect],
    all_defects: Sequence[Defect],
    all_reqs: dict[int, Requirement],
    start: date,
    end: date,
    now: datetime,
) -> InsightsQuality:
    tags_by_req: dict[int, dict[ReworkTagCode, int]] = {}
    tag_dates: list[tuple[ReworkTagCode, date]] = []
    version_counts: dict[int | None, dict[ReworkTagCode, int]] = {}
    total_counts = _tag_counts()
    for req in requirements:
        for tag, recorded in _period_tags(scope, req):
            tags_by_req.setdefault(req.id, _tag_counts())[tag] += 1
            tag_dates.append((tag, recorded.astimezone(BUSINESS_TZ).date()))
            version_counts.setdefault(req.version_id, _tag_counts())[tag] += 1
            total_counts[tag] += 1
    granularity, trend = _tag_trend(start, end, tag_dates)

    reopens_by_req: dict[int, int] = defaultdict(int)
    transitions: dict[tuple[str, str], int] = defaultdict(int)
    for req_id, events in events_by_req.items():
        for e in events:
            if e.event_type == "reopen" and scope.in_period(e.occurred_at):
                reopens_by_req[req_id] += 1
                transitions[(e.from_stage or "", e.to_stage)] += 1
    ordered = sorted(
        transitions.items(),
        key=lambda kv: (
            -kv[1], STAGE_INDEX.get(kv[0][0], -1), STAGE_INDEX.get(kv[0][1], -1),
        ),
    )

    bad_cases, bad_case_total = _build_bad_cases(
        scope, requirements, reopens_by_req, tags_by_req, all_defects
    )
    return InsightsQuality(
        rework_tags=ReworkTagSummary(
            total=sum(total_counts.values()),
            counts=total_counts,
            bucket_granularity=granularity,
            trend=trend,
            by_version=[
                ReworkTagVersionRow(
                    version_id=vid, version_code=scope.code(vid),
                    counts=counts, total=sum(counts.values()),
                )
                for vid, counts in sorted(
                    version_counts.items(), key=lambda kv: scope.sort_key(kv[0])
                )
            ],
        ),
        reopens=ReopenSummary(
            total=sum(transitions.values()),
            transitions=[
                ReopenTransitionRow(from_stage=f, to_stage=t, count=c) for (f, t), c in ordered
            ],
        ),
        defects=_build_defects(scope, defects, all_reqs, now),
        bad_cases=bad_cases,
        bad_case_total=bad_case_total,
    )


def _build_delivery(scope: _Scope, deployments: Sequence[Deployment]) -> InsightsDelivery:
    prod = [
        d for d in deployments
        if d.environment == "prod"
        and scope.in_scope(d.version_id)
        and scope.in_period(d.deployed_at)
    ]
    per_version: dict[int, list[Deployment]] = defaultdict(list)
    for d in prod:
        per_version[d.version_id].append(d)
    unplanned = sum(1 for d in prod if d.is_unplanned_rework)
    return InsightsDelivery(
        deployments_total=len(prod),
        unplanned_rework=unplanned,
        rework_rate=_rate(unplanned, len(prod)),
        by_version=[
            DoraVersionRow(
                version_id=vid,
                version_code=scope.code(vid) or "",
                deployments_total=len(items),
                unplanned_rework=sum(1 for d in items if d.is_unplanned_rework),
                rework_rate=_rate(sum(1 for d in items if d.is_unplanned_rework), len(items)),
            )
            for vid, items in sorted(per_version.items(), key=lambda kv: scope.sort_key(kv[0]))
        ],
    )


def _uat_metrics(scope: _Scope, items: Sequence[UatSupportItem]) -> dict[str, Any]:
    resolved = [
        i for i in items
        if i.status in UAT_SUPPORT_RESOLVED_STATUSES and scope.in_period(i.resolved_at)
    ]
    open_items = [i for i in items if i.status in OPEN_UAT_SUPPORT_STATUSES]
    return {
        "created_count": sum(1 for i in items if scope.in_period(i.created_at)),
        "resolved_count": len(resolved),
        "resolved_hours": round(sum(i.estimated_hours for i in resolved), 1),
        "open_count": len(open_items),
        "open_estimated_hours": round(sum(i.estimated_hours for i in open_items), 1),
    }


def _build_collaboration(
    scope: _Scope,
    items: Sequence[UatSupportItem],
    credits: Sequence[CollaborationCredit],
    reqs_by_id: dict[int, Requirement],
) -> InsightsCollaboration:
    items = [i for i in items if scope.in_scope(i.version_id)]
    by_version_category: dict[tuple[int | None, str], list[UatSupportItem]] = defaultdict(list)
    for i in items:
        by_version_category[(i.version_id, i.category)].append(i)
    rows = []
    for (vid, category), group in sorted(
        by_version_category.items(),
        key=lambda kv: (
            scope.sort_key(kv[0][0]),
            list(UAT_SUPPORT_CATEGORY_LABELS_ZH).index(kv[0][1])
            if kv[0][1] in UAT_SUPPORT_CATEGORY_LABELS_ZH else 99,
        ),
    ):
        metrics = _uat_metrics(scope, group)
        if any(metrics.values()):
            rows.append(UatSupportVersionRow(
                version_id=vid, version_code=scope.code(vid), category=category, **metrics
            ))

    by_type: dict[str, list[float]] = defaultdict(list)
    for credit in credits:
        req = reqs_by_id.get(credit.requirement_id) if credit.requirement_id else None
        version_id = req.version_id if req else None
        if credit.is_valid and scope.in_scope(version_id) and scope.in_period(credit.recorded_at):
            by_type[credit.credit_type].append(credit.weight)
    return InsightsCollaboration(
        uat_support=UatSupportInsights(
            **_uat_metrics(scope, items),
            by_category=[
                UatSupportCategoryRow(
                    category=cat, label=label,
                    **_uat_metrics(scope, [i for i in items if i.category == cat]),
                )
                for cat, label in UAT_SUPPORT_CATEGORY_LABELS_ZH.items()
            ],
            rows=rows,
        ),
        credits=CreditInsights(
            count=sum(len(w) for w in by_type.values()),
            weight_total=round(sum(sum(w) for w in by_type.values()), 2),
            by_type=[
                CreditTypeRow(credit_type=t, count=len(w), weight_total=round(sum(w), 2))
                for t, w in sorted(by_type.items())
            ],
        ),
    )


def insights_scope(
    db: Session,
    *,
    period: InsightsPeriod = "30d",
    start_date: date | None = None,
    end_date: date | None = None,
    version_id: int | None = None,
    include_closed_backlog: bool = False,
    now: datetime | None = None,
) -> tuple[_Scope, InsightsFilters]:
    generated_at = ensure_utc(now or utcnow())
    start, end = resolve_insights_period(
        period, start_date, end_date, today=business_today(generated_at)
    )
    scope = _Scope(db, start, end, version_id, include_closed_backlog)
    if version_id is not None and version_id not in scope.versions:
        raise LookupError("版本不存在。")

    filters = InsightsFilters(
        period=period,
        start_date=start,
        end_date=end,
        utc_start=scope.utc_start,
        utc_end_excl=scope.utc_end_excl,
        version_id=version_id,
        version_code=scope.code(version_id),
        include_closed_backlog=include_closed_backlog,
        excluded_event_types=list(NON_FLOW_EVENT_TYPES),
        generated_at=generated_at,
    )
    return scope, filters


def build_insights_overview(
    db: Session,
    *,
    period: InsightsPeriod = "30d",
    start_date: date | None = None,
    end_date: date | None = None,
    version_id: int | None = None,
    include_closed_backlog: bool = False,
    now: datetime | None = None,
) -> InsightsOverviewResponse:
    scope, filters = insights_scope(
        db, period=period, start_date=start_date, end_date=end_date, version_id=version_id,
        include_closed_backlog=include_closed_backlog, now=now,
    )
    start, end, generated_at = filters.start_date, filters.end_date, filters.generated_at
    all_requirements = list(db.scalars(select(Requirement)))
    requirements = [r for r in all_requirements if scope.in_scope(r.version_id)]
    scoped_ids = {r.id for r in requirements}
    events_by_req: dict[int, list[RequirementStageEvent]] = defaultdict(list)
    for event in db.scalars(select(RequirementStageEvent)):
        if event.requirement_id in scoped_ids:
            events_by_req[event.requirement_id].append(event)
    all_defects = list(db.scalars(select(Defect)))
    defects = [d for d in all_defects if scope.in_scope(d.version_id)]
    reqs_by_id = {r.id: r for r in all_requirements}

    return InsightsOverviewResponse(
        filters=filters,
        flow=_build_flow(scope, requirements, events_by_req),
        quality=_build_quality(
            scope, requirements, events_by_req, defects, all_defects, reqs_by_id, start, end,
            generated_at,
        ),
        delivery=_build_delivery(scope, list(db.scalars(select(Deployment)))),
        collaboration=_build_collaboration(
            scope,
            list(db.scalars(select(UatSupportItem))),
            list(db.scalars(select(CollaborationCredit))),
            reqs_by_id,
        ),
    )


def _pct(value: float | None, empty: str = "样本不足") -> str:
    return empty if value is None else f"{value * 100:.1f}%"


def _num(value: float | None, empty: str = "样本不足") -> str:
    return empty if value is None else f"{value:g}"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _issue_number(external_id: str) -> str:
    return external_id if external_id.startswith("#") else f"#{external_id}"


def _bad_case_row(item: BadCaseItem) -> str:
    tags = "、".join(
        f"{REWORK_TAG_LABELS_ZH[tag]}×{count}"
        for tag, count in item.rework_tag_counts.items() if count
    )
    d = item.defects
    summary = "—"
    if d.total:
        summary = (
            f"共 {d.total}（未闭环 {d.open_count} / 线上逃逸 {d.prod_escaped_count} "
            f"/ 热修 {d.hotfix_count}）；" + "；".join(d.highlights)
        ).rstrip("；")
    reasons = "、".join(BAD_CASE_REASON_LABELS_ZH[r] for r in item.reasons)
    cells = (
        _issue_number(item.external_id), item.title, item.version_code or "未分配", reasons,
        tags or "—", summary,
    )
    return "| " + " | ".join(_cell(c) for c in cells) + " |"


def render_insights_markdown(overview: InsightsOverviewResponse) -> str:
    f, flow, quality, delivery, collab = (
        overview.filters, overview.flow, overview.quality, overview.delivery,
        overview.collaboration,
    )
    local_generated = f.generated_at.astimezone(BUSINESS_TZ).strftime("%Y-%m-%d %H:%M")
    scope_text = f.version_code or (
        "全部版本（含关闭搁置池）" if f.include_closed_backlog else "全部版本（不含关闭搁置池）"
    )
    bottleneck_stage = flow.efficiency.bottleneck_stage
    bottleneck_label = STAGE_LABELS_ZH[bottleneck_stage] if bottleneck_stage else "暂无数据"
    lines = [
        "# 视图 B 团队复盘摘要",
        "",
        "## 数据口径",
        "",
        f"- 周期：{f.start_date} 至 {f.end_date}（{f.timezone}，{f.period}）",
        f"- UTC 区间：{f.utc_start.isoformat()} ~ {f.utc_end_excl.isoformat()}（右开）",
        f"- 版本范围：{scope_text}",
        f"- 已排除事件类型：{'、'.join(f.excluded_event_types)}",
        f"- 生成时间（北京时间）：{local_generated}",
        "",
        "## 1. 流动与瓶颈",
        "",
        f"- 流效率（研发工作日占比）：{_pct(flow.efficiency.efficiency)}",
        f"- 最大等待瓶颈：{bottleneck_label}",
        f"- 新进入：{flow.throughput.entered_count}；完成：{flow.throughput.completed_count}",
        "- 难度分布（新进入/完成）："
        + "、".join(
            f"{DIFFICULTY_LABELS_ZH.get(r.tier, r.tier)} {r.entered_count}/{r.completed_count}"
            for r in flow.throughput.difficulty
        ),
        "",
        "| 阶段 | 样本数 | 均值（工作日） | P50 | P85 | 均值（小时） | 占比 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for s in flow.stages:
        if s.category == "terminal":
            continue
        wd, hr = s.workdays, s.hours
        lines.append(
            f"| {s.label}{'（瓶颈）' if s.is_bottleneck else ''} | {s.sample_count} "
            f"| {_num(wd.mean if wd else None)} | {_num(wd.p50 if wd else None)} "
            f"| {_num(wd.p85 if wd else None)} | {_num(hr.mean if hr else None)} "
            f"| {_pct(s.share_of_total)} |"
        )
    pred = flow.predictability
    lines += [
        "",
        "提测按已记录的首次实际提测统计，以北京时间归期，缺计划的样本不计入按期率。"
        "交付沿用首次进入完成的事件。", "",
        "| 可预测性 | 总体 | 有计划日期 | 按期率 | 缺失日期 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for label, stat in (
        ("提测 vs 初始基线", pred.test_vs_baseline),
        ("提测 vs 当前计划", pred.test_vs_current_plan),
        ("交付 vs 版本计划", pred.release_vs_version_plan),
    ):
        lines.append(
            f"| {label} | {stat.population_count} | {stat.sample_count} "
            f"| {_pct(stat.on_time_rate)} | {stat.missing_date_count} |"
        )
    lines.append(f"\n计划调整需求数：{pred.plan_changed_count}")

    d = quality.defects
    lines += [
        "",
        "## 2. 返工、缺陷与 BadCase",
        "",
        "- 返工标签合计："
        + f"{quality.rework_tags.total}（"
        + "、".join(f"{REWORK_TAG_LABELS_ZH[t]} {c}" for t, c in quality.rework_tags.counts.items())
        + "）",
        f"- 打回次数：{quality.reopens.total}",
    ]
    for t in quality.reopens.transitions:
        lines.append(
            f"  - {STAGE_LABELS_ZH.get(t.from_stage, t.from_stage or '未知')} → "
            f"{STAGE_LABELS_ZH.get(t.to_stage, t.to_stage)}：{t.count}"
        )
    lines += [
        f"- 缺陷新增 {d.created_total} / 已闭环 {d.closed_total}（周期内）；"
        f"未闭环 {d.open_total}（生成时刻快照）",
        f"- 线上逃逸：{d.escaped_count}（逃逸率 {_pct(d.escape_rate, '暂无数据')}）；"
        f"热修：{d.hotfix_count}",
        f"- 高优老化未闭环（> {d.aging_threshold_workdays:g} 工作日）："
        f"{d.aged_high_priority_open_count}",
        "",
        "| 缺陷阶段 | 新增 | 已闭环 | 未闭环 |",
        "| --- | --- | --- | --- |",
    ]
    lines += [
        f"| {r.label} | {r.created_count} | {r.closed_count} | {r.open_count} |" for r in d.stages
    ]
    lines += [
        "",
        "- 按级别（新增/已闭环/未闭环）："
        + "、".join(
            f"{r.severity} {r.created_count}/{r.closed_count}/{r.open_count}" for r in d.severities
        ),
    ]
    lines += ["", f"BadCase 共 {quality.bad_case_total} 条："]
    if not quality.bad_cases:
        lines.append("暂无数据")
    else:
        lines += [
            "",
            "| 单号 | 标题 | 版本 | 命中原因 | 返工标签 | 缺陷摘要 |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        lines += [_bad_case_row(b) for b in quality.bad_cases]

    lines += [
        "",
        "## 3. DORA 部署返工率",
        "",
        f"- 生产部署 {delivery.deployments_total} 次，"
        f"其中非计划返工 {delivery.unplanned_rework} 次",
        f"- 部署返工率：{_pct(delivery.rework_rate, '待登记生产部署记录')}",
    ]
    lines += [
        f"  - {v.version_code}：{v.unplanned_rework}/{v.deployments_total}（{_pct(v.rework_rate)}）"
        for v in delivery.by_version
    ]

    uat = collab.uat_support
    lines += [
        "",
        "## 4. 非编码协同与 UAT 支持",
        "",
        f"- UAT 支持：新增 {uat.created_count}，已完成 {uat.resolved_count}"
        f"（已完成预估工时 {uat.resolved_hours:g} 小时），待处理 {uat.open_count}"
        f"（预估 {uat.open_estimated_hours:g} 小时）",
    ]
    lines += [
        f"  - {c.label}：新增 {c.created_count} / 已完成 {c.resolved_count} / 待处理 {c.open_count}"
        for c in uat.by_category
    ]
    lines.append(f"- 协同贡献：{collab.credits.count} 条，权重合计 {collab.credits.weight_total:g}")
    if not collab.credits.by_type:
        lines.append("  - 暂无数据")
    lines += [
        f"  - {CREDIT_TYPE_LABELS_ZH.get(c.credit_type, c.credit_type)}："
        f"{c.count} 条 / 权重 {c.weight_total:g}"
        for c in collab.credits.by_type
    ]
    lines += ["", "本摘要仅含团队 / 版本 / 需求事项级聚合，不含任何个人排名。", ""]
    return "\n".join(lines)
