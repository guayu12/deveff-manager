from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collector.base import ScrapedRequirement
from app.collector.identity import resolve_or_create_user
from app.collector.playwright_collector import normalize_stage
from app.models import CollaborationCredit, Requirement, RequirementStageEvent, UserIdentity
from app.services.quality_service import has_ever_repeat_reopen, has_recent_repeat_reopen
from app.services.stage_diff_service import (
    apply_stage_transition,
    classify_stage_transition,
    sync_scraped_requirements,
)


def test_explicit_eight_stage_transition_classification() -> None:
    # Forward transitions — including skipping stages across sync gaps
    assert classify_stage_transition("clarification", "development") == "forward"
    assert classify_stage_transition("cross_test", "code_review") == "forward"
    assert classify_stage_transition("code_review", "code_review_fix") == "forward"
    # Critical Wave 1 regression: cross_test -> code_review_fix is FORWARD, never reopen!
    assert classify_stage_transition("cross_test", "code_review_fix") == "forward"
    assert classify_stage_transition("uat_test", "prd_release") == "forward"

    # Same stage is noop
    assert classify_stage_transition("development", "development") == "noop"

    # Regression verification: code_review_fix -> cross_test with needs_regression=True
    assert (
        classify_stage_transition("code_review_fix", "cross_test", needs_regression=True)
        == "regression"
    )
    assert (
        classify_stage_transition("code_review_fix", "cross_test", needs_regression=False)
        == "reopen"
    )

    # Genuine backward reopens
    assert classify_stage_transition("cross_test", "development") == "reopen"
    assert classify_stage_transition("code_review", "development") == "reopen"
    assert classify_stage_transition("uat_test", "development") == "reopen"
    assert classify_stage_transition("uat_test", "code_review_fix") == "reopen"
    assert classify_stage_transition("prd_release", "uat_test") == "reopen"


def test_longest_key_first_normalize_stage_never_falls_back_to_clarification() -> None:
    mapping = {
        "测试中": "cross_test",
        "UAT测试中": "uat_test",
        "代码评审": "code_review",
        "代码评审修改中": "code_review_fix",
        "开发中": "development",
    }
    assert normalize_stage("UAT测试中", mapping) == "uat_test"
    assert normalize_stage("代码评审修改中", mapping) == "code_review_fix"
    assert normalize_stage("代码评审", mapping) == "code_review"
    assert normalize_stage("uat_test", mapping) == "uat_test"
    # Unknown status MUST return None (never silently coerce to clarification!)
    assert normalize_stage("已取消", mapping) is None
    assert normalize_stage("挂起待评估", mapping) is None
    assert normalize_stage("", mapping) is None


def test_append_only_stage_diff_reopen_decay_and_auto_credits(db_session: Session) -> None:
    t0 = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)

    # 1. Initial sync creates requirement (nullable difficulty = None!) + 1 enter event
    res1 = sync_scraped_requirements(
        db_session,
        [
            ScrapedRequirement(
                external_id="SB-9001",
                title="订单并发幂等改造",
                stage="development",
                version_code="v2.15.0",
                owner_account="dev_a",
                owner_name="测试开发A",
                cross_tester_account="qa_b",
                cross_tester_name="交测同学B",
                code_reviewer_account="cr_c",
                code_reviewer_name="评审同学C",
                stage_entered_at=t0,
                planned_start_date=date(2026, 12, 10),
                planned_test_date=date(2026, 12, 14),
                planned_release_date=date(2026, 12, 18),
            )
        ],
        synced_at=t0,
    )
    db_session.commit()
    assert res1.created_count == 1
    assert res1.reopen_detected_count == 0

    req = db_session.scalar(select(Requirement).where(Requirement.external_id == "SB-9001"))
    assert req is not None
    assert req.difficulty is None
    assert req.difficulty_weight is None
    assert req.initial_planned_test_date == date(2026, 12, 14)

    # 2. Re-sync with unchanged stage MUST NOT reset stage_entered_at
    t1 = t0 + timedelta(hours=30)
    sync_scraped_requirements(
        db_session,
        [
            ScrapedRequirement(
                external_id="SB-9001",
                title="订单并发幂等改造",
                stage="development",
                version_code="v2.15.0",
                owner_account="dev_a",
                owner_name="测试开发A",
            )
        ],
        synced_at=t1,
    )
    db_session.commit()
    db_session.refresh(req)
    assert req.stage_entered_at.replace(tzinfo=UTC) == t0

    # 3. Move to cross_test, reopen twice within 18 hours -> triggers repeat_reopen_review
    t2 = t0 + timedelta(hours=36)
    sync_scraped_requirements(
        db_session,
        [ScrapedRequirement(external_id="SB-9001", title="订单并发幂等改造", stage="cross_test")],
        synced_at=t2,
    )
    t3 = t2 + timedelta(hours=4)
    diff_reopen_1 = sync_scraped_requirements(
        db_session,
        [ScrapedRequirement(external_id="SB-9001", title="订单并发幂等改造", stage="development")],
        synced_at=t3,
    )
    assert diff_reopen_1.reopen_detected_count == 1

    t4 = t3 + timedelta(hours=5)
    sync_scraped_requirements(
        db_session,
        [ScrapedRequirement(external_id="SB-9001", title="订单并发幂等改造", stage="cross_test")],
        synced_at=t4,
    )
    t5 = t4 + timedelta(hours=6)
    diff_reopen_2 = sync_scraped_requirements(
        db_session,
        [ScrapedRequirement(external_id="SB-9001", title="订单并发幂等改造", stage="development")],
        synced_at=t5,
    )
    db_session.commit()

    assert diff_reopen_2.reopen_detected_count == 1
    db_session.refresh(req)
    assert req.reopen_count == 2

    events = list(
        db_session.scalars(
            select(RequirementStageEvent)
            .where(RequirementStageEvent.requirement_id == req.id)
            .order_by(RequirementStageEvent.occurred_at.asc(), RequirementStageEvent.id.asc())
        )
    )
    assert len(events) == 7
    assert has_ever_repeat_reopen(events) is True
    # Within 72h of t5: active; after 73h: decayed
    assert has_recent_repeat_reopen(events, as_of=t5 + timedelta(hours=12)) is True
    assert has_recent_repeat_reopen(events, as_of=t5 + timedelta(hours=73)) is False

    # 4. Forward exits from cross_test -> code_review -> uat_test auto-record collaboration credits
    t6 = t5 + timedelta(hours=2)
    apply_stage_transition(db_session, req, "cross_test", source="manual", occurred_at=t6)
    apply_stage_transition(
        db_session, req, "code_review", source="manual", occurred_at=t6 + timedelta(hours=2)
    )
    apply_stage_transition(
        db_session, req, "uat_test", source="manual", occurred_at=t6 + timedelta(hours=4)
    )
    db_session.commit()

    credits = list(
        db_session.scalars(
            select(CollaborationCredit).where(CollaborationCredit.requirement_id == req.id)
        )
    )
    credit_types = {c.credit_type for c in credits}
    assert "cross_test" in credit_types
    assert "code_review" in credit_types


def test_local_schedule_override_protects_dates_and_preserves_baseline(
    db_session: Session,
) -> None:
    t0 = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    sync_scraped_requirements(
        db_session,
        [
            ScrapedRequirement(
                external_id="SB-9002",
                title="排期覆盖保护测试",
                stage="development",
                planned_start_date=date(2026, 12, 10),
                planned_test_date=date(2026, 12, 15),
                planned_release_date=date(2026, 12, 20),
            )
        ],
        synced_at=t0,
    )
    db_session.commit()
    req = db_session.scalar(select(Requirement).where(Requirement.external_id == "SB-9002"))
    assert req is not None

    # Local manager adjusts planned_test_date and marks local_schedule_override=True
    req.planned_test_date = date(2026, 12, 17)
    req.local_schedule_override = True
    db_session.commit()

    # Subsequent Shenbing sync carrying stale planned_test_date MUST NOT clobber local decision
    sync_scraped_requirements(
        db_session,
        [
            ScrapedRequirement(
                external_id="SB-9002",
                title="排期覆盖保护测试",
                stage="development",
                planned_start_date=date(2026, 12, 10),
                planned_test_date=date(2026, 12, 14),
                planned_release_date=date(2026, 12, 19),
            )
        ],
        synced_at=t0 + timedelta(hours=6),
    )
    db_session.commit()
    db_session.refresh(req)
    assert req.planned_test_date == date(2026, 12, 17)
    assert req.initial_planned_test_date == date(2026, 12, 15)


def test_homonym_developers_with_distinct_accounts_are_not_merged(db_session: Session) -> None:
    """Two devs sharing a Chinese name with distinct accounts stay separate."""
    u1 = resolve_or_create_user(db_session, shenbing_account="wangwei_pay", name="王伟")
    u2 = resolve_or_create_user(db_session, shenbing_account="wangwei_risk", name="王伟")
    db_session.commit()

    assert u1 is not None and u2 is not None
    assert u1.id != u2.id
    assert u1.shenbing_account == "wangwei_pay"
    assert u2.shenbing_account == "wangwei_risk"
    # Never fabricate fake @corp.example.com emails
    assert u1.git_emails == []
    assert u2.git_emails == []

    # Name-only lookup with multiple homonyms creates pending_review instead of guessing
    u3 = resolve_or_create_user(db_session, name="王伟")
    db_session.commit()
    assert u3 is not None
    assert u3.id not in (u1.id, u2.id)
    assert u3.identity_confidence == "pending_review"
    all_wang = list(db_session.scalars(select(UserIdentity).where(UserIdentity.name == "王伟")))
    assert len(all_wang) == 3
