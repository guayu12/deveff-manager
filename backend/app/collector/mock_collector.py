from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.collector.base import BaseShenbingCollector, CollectionResult, ScrapedRequirement
from app.collector.identity import resolve_or_create_user
from app.core.constants import DifficultyTier, SyncMode
from app.core.time_utils import business_today, ensure_utc, utcnow
from app.core.version_utils import classify_version_code
from app.models import (
    CollaborationCredit,
    Defect,
    Deployment,
    Requirement,
    UatSupportItem,
    UserIdentity,
    Version,
)

MOCK_DEVELOPERS: list[dict[str, Any]] = [
    {"employee_id": "DEV-001", "name": "示例开发01", "role": "manager", "account": "demo-dev-01"},
    {"employee_id": "DEV-002", "name": "示例开发02", "role": "tech_lead", "account": "demo-dev-02"},
    {"employee_id": "DEV-003", "name": "示例开发03", "role": "tech_lead", "account": "demo-dev-03"},
    {"employee_id": "DEV-004", "name": "示例开发04", "role": "developer", "account": "demo-dev-04"},
    {"employee_id": "DEV-005", "name": "示例开发05", "role": "developer", "account": "demo-dev-05"},
    {"employee_id": "DEV-006", "name": "示例开发06", "role": "developer", "account": "demo-dev-06"},
    {"employee_id": "DEV-007", "name": "示例开发07", "role": "developer", "account": "demo-dev-07"},
    {"employee_id": "DEV-008", "name": "示例开发08", "role": "developer", "account": "demo-dev-08"},
    {"employee_id": "DEV-009", "name": "示例开发09", "role": "developer", "account": "demo-dev-09"},
    {"employee_id": "DEV-010", "name": "示例开发10", "role": "developer", "account": "demo-dev-10"},
    {"employee_id": "DEV-011", "name": "示例开发11", "role": "developer", "account": "demo-dev-11"},
    {"employee_id": "DEV-012", "name": "示例开发12", "role": "developer", "account": "demo-dev-12"},
    {"employee_id": "DEV-013", "name": "示例开发13", "role": "developer", "account": "demo-dev-13"},
    {"employee_id": "DEV-014", "name": "示例开发14", "role": "developer", "account": "demo-dev-14"},
    {"employee_id": "DEV-015", "name": "示例开发15", "role": "developer", "account": "demo-dev-15"},
]


def build_mock_initial_stage_histories(
    ref_now: datetime,
) -> dict[str, list[tuple[str | None, str, str, datetime, str]]]:
    """Build chronological append-only stage histories inserted ONCE during initial mock seed.

    NEVER deletes or mutates existing `requirement_stage_events` rows!
    """
    now = ensure_utc(ref_now)
    specs: dict[str, list[tuple[str | None, str, str, float, str]]] = {
        "SB-1003": [
            (None, "clarification", "enter", 96, "需求进入澄清"),
            ("clarification", "development", "enter", 72, "评审通过进入开发"),
            ("development", "self_test", "enter", 40, "功能开发完成进入自测"),
            ("self_test", "cross_test", "enter", 28, "提测进入交叉测试"),
            ("cross_test", "development", "reopen", 20, "交叉测试发现大文件切片内存泄漏打回"),
            ("development", "cross_test", "enter", 14, "二次修复提交交叉测试"),
            (
                "cross_test",
                "development",
                "reopen",
                10,
                "边界空账单导出报 NPE，24 小时内二次打回（待复盘）",
            ),
        ],
        "SB-1011": [
            (None, "clarification", "enter", 110, "需求进入澄清"),
            ("clarification", "development", "enter", 88, "评审通过"),
            ("development", "self_test", "enter", 52, "开发自测"),
            ("self_test", "cross_test", "enter", 36, "首次提交交叉测试"),
            ("cross_test", "development", "reopen", 28, "高并发取消锁超时打回"),
            ("development", "cross_test", "enter", 18, "优化乐观锁后再次提测"),
            (
                "cross_test",
                "development",
                "reopen",
                15,
                "退款回调幂等校验遗漏，24 小时内二次打回（待复盘）",
            ),
            ("development", "cross_test", "enter", 12, "补充单元测试后重新进入交叉测试"),
        ],
        "SB-1001": [
            (None, "clarification", "enter", 150, "需求创建"),
            ("clarification", "development", "enter", 120, "开发启动"),
            ("development", "self_test", "enter", 90, "开发自测"),
            ("self_test", "cross_test", "enter", 78, "提测进入交叉测试"),
            ("cross_test", "development", "reopen", 70, "对账金额精度舍入问题打回"),
            ("development", "cross_test", "enter", 62, "修复后重新进入交叉测试"),
        ],
        "SB-1004": [
            (None, "clarification", "enter", 160, "XL 架构需求立项"),
            ("clarification", "development", "enter", 124, "多币种账本编码"),
            ("development", "self_test", "enter", 96, "开发自测完成"),
            ("self_test", "cross_test", "enter", 76, "提测进入交叉测试"),
            ("cross_test", "development", "reopen", 62, "港币汇率四舍六入边界异常打回"),
            ("development", "cross_test", "enter", 50, "修复后回归交叉测试"),
            ("cross_test", "code_review", "enter", 40, "交叉测试通过进入代码评审"),
            ("code_review", "code_review_fix", "enter", 36, "按评审意见优化事务隔离与尾差处理"),
            (
                "code_review_fix",
                "cross_test",
                "regression",
                34,
                "评审修改涉及核心账本，回归交叉测试",
            ),
        ],
        "SB-1009": [
            (None, "clarification", "enter", 80, "风控回放方案评审"),
            ("clarification", "development", "enter", 50, "开始编码"),
            ("development", "cross_test", "enter", 30, "首次提测"),
            ("cross_test", "development", "reopen", 16, "异步回放线程池阻塞主流程打回"),
        ],
    }
    return {
        ext_id: [
            (from_s, to_s, ev_type, now - timedelta(hours=hours_ago), note)
            for from_s, to_s, ev_type, hours_ago, note in steps
        ]
        for ext_id, steps in specs.items()
    }


def _build_mock_specs(ref_now: datetime) -> tuple[list[dict[str, Any]], list[ScrapedRequirement]]:
    today = business_today(ref_now)
    week_monday = today - timedelta(days=today.weekday())

    versions: list[dict[str, Any]] = [
        {
            "code": "v2.14.0",
            "name": "v2.14 支付对账与结算封板",
            "status": "frozen",
            "freeze": week_monday + timedelta(days=2),
            "release": week_monday + timedelta(days=5),
        },
        {
            "code": "v2.15.0",
            "name": "v2.15 智能风控与订单中心升级",
            "status": "active",
            "freeze": week_monday + timedelta(days=11),
            "release": week_monday + timedelta(days=15),
        },
        {
            "code": "v2.16.0",
            "name": "v2.16 商户开放平台与报表引擎",
            "status": "planning",
            "freeze": week_monday + timedelta(days=20),
            "release": week_monday + timedelta(days=25),
        },
    ]
    versions.extend(
        {"code": code, "name": name, "status": "active", "freeze": None, "release": None}
        for code, name in (
            ("v2.14.2", "支付对账临时修复"),
            ("v2.99.0", "日常配置维护"),
            ("v2.88.0", "关闭搁置池"),
        )
    )
    ver_map: dict[str, dict[str, Any]] = {str(v["code"]): v for v in versions}
    dev_by_acc = {d["account"]: d for d in MOCK_DEVELOPERS}

    # Examples across 15 developers and three unreleased monthly versions.
    # - Covers all 8 stages, unassessed difficulty (None), external blocker, and unscheduled items
    raw_rows: list[tuple[Any, ...]] = [
        # --- v2.14.0 (frozen, 8 reqs) ---
        (
            "SB-1001", "银联通道日终对账异步补单机制", "v2.14.0", "cross_test", "demo-dev-04",
            "demo-dev-05", "L", 0, 3, 5, 96,
            "补齐银联通道 T+1 异步对账差异单自动补偿，支持幂等重跑与财务人工核销入口。",
            False, None,
        ),
        (
            "SB-1002", "清结算批次失败告警与自动熔断", "v2.14.0", "uat_test", "demo-dev-02",
            "demo-dev-03", "M", 0, 2, 5, 18,
            "当连续 3 个结算分片失败时自动触发熔断并推送企业微信值班群。",
            False, None,
        ),
        (
            "SB-1003", "分账流水导出支持百万级异步切片", "v2.14.0", "development", "demo-dev-05",
            "demo-dev-04", "M", 0, 3, 5, 10,
            "将财务分账导出改为流式 CSV 切片并上传对象存储，消除大导出 OOM。",
            False, None,
        ),
        (
            "SB-1004", "多币种汇率实时结算核心账本重构", "v2.14.0", "cross_test", "demo-dev-06",
            "demo-dev-07", "XL", 0, 3, 5, 34,
            "统一美元/港币/欧元清分账本精度与汇率快照口径，涉及核心账务表结构与历史迁移。",
            False, None,
        ),
        (
            "SB-1005", "商户手续费阶梯费率缓存一致性修复", "v2.14.0", "self_test", "demo-dev-07",
            "demo-dev-06", "S", 1, 3, 5, 14,
            "修复费率变更后多节点本地缓存短暂不一致问题，改用版本号广播失效。",
            False, None,
        ),
        (
            "SB-1006", "退款原路退回异常单据人工重试台", "v2.14.0", "prd_release", "demo-dev-04",
            "demo-dev-02", "S", 0, 2, 4, 22,
            "运营后台增加退款通道超时异常单批量重试与审计日志。",
            False, None,
        ),
        (
            "SB-1007", "清算报表字段口径对齐与税率展示", "v2.14.0", "cross_test", "demo-dev-05",
            "demo-dev-07", "XS", 0, 2, 5, 84,
            "按最新财务模板调整清算月报中含税/不含税列展示与汇总逻辑。",
            False, None,
        ),
        (
            "SB-1008", "通道回调验签证书平滑双版本轮换", "v2.14.0", "self_test", "demo-dev-02",
            "demo-dev-04", "M", 1, 3, 5, 28,
            "支持新旧两套国密证书并行验签，保障证书到期切换期间零交易中断。",
            False, None,
        ),
        # --- v2.15.0 (active, 10 reqs) ---
        (
            "SB-1009", "风控规则引擎支持灰度流量回放比对", "v2.15.0", "development", "demo-dev-04",
            "demo-dev-08", "L", 3, 10, 14, 16,
            "在不拦截真实交易前提下并行回放新规则集，统计命中率与误杀差异。",
            False, None,
        ),
        (
            "SB-1010", "高风险商户黑名单秒级生效广播", "v2.15.0", "code_review", "demo-dev-03",
            "demo-dev-09", "M", 2, 9, 13, 20,
            "通过 Redis Pub/Sub 将风控人工拉黑事件在 1 秒内同步至全部网关实例。",
            False, None,
        ),
        (
            "SB-1011", "订单状态机逆向取消并发锁优化", "v2.15.0", "cross_test", "demo-dev-08",
            "demo-dev-10", "M", 1, 8, 12, 12,
            "解决用户支付回调与超时关单并发竞态导致的订单状态错乱问题。",
            False, None,
        ),
        (
            "SB-1012", "风控特征中心实时聚合指标扩展", "v2.15.0", "clarification", "demo-dev-09",
            "demo-dev-03", "L", 3, 11, 15, 168,
            "新增近 5 分钟同设备多商户交易频次与异地 IP 漂移特征，待数仓确认口径。",
            True, "等待数仓团队确认 5 分钟滑动窗口特征口径",
        ),
        (
            "SB-1013", "订单详情页物流轨迹聚合查询提速", "v2.15.0", "self_test", "demo-dev-10",
            "demo-dev-11", "S", 2, 7, 11, 9,
            "将串行物流接口调用改为并发聚合+短期缓存，P99 响应从 1.2s 降至 260ms。",
            False, None,
        ),
        (
            "SB-1014", "大促峰值订单库分库分表路由迁移引擎", "v2.15.0", "code_review_fix",
            "demo-dev-11", "demo-dev-12", "XL", 2, 12, 16, 40,
            "构建订单主表双写校验与按商户尾号切流组件，需覆盖历史数据回填与回滚预案。",
            False, None,
        ),
        (
            "SB-1015", "售后工单自动派单 SLA 超时升级", "v2.15.0", "code_review", "demo-dev-12",
            "demo-dev-13", "S", 4, 10, 14, 19,
            "工单超过 2 小时未响应自动升级至组长队列并记录 SLA 考核标记。",
            False, None,
        ),
        (
            "SB-1016", "风控审批工作台批量通过与二次确认", "v2.15.0", "uat_test", "demo-dev-13",
            "demo-dev-14", "XS", 1, 6, 10, 15,
            "支持合规同学勾选批量放行低风险预警单，同时强制填写操作原因。",
            False, None,
        ),
        (
            "SB-1017", "订单发票红冲状态回写与 PDF 重生成", "v2.15.0",
            "code_review_fix", "demo-dev-06",
            "demo-dev-15", "M", 4, 11, 15, 24,
            "对接税务平台红冲回调并自动更新发票下载链接，支持异常人工重拉。",
            False, None,
        ),
        (
            "SB-1018", "网关限流阈值按租户等级动态下发", "v2.15.0", "self_test", "demo-dev-02",
            "demo-dev-03", "M", 4, 10, 14, 31,
            "支持按 VIP/标准租户分级下发令牌桶配额，保障核心商户大促吞吐。",
            False, None,
        ),
        # --- v2.16.0 (planning, 7 reqs; includes unassessed & unscheduled examples) ---
        (
            "SB-1019", "开放平台 OAuth2 客户端密钥自助轮换", "v2.16.0", "clarification",
            "demo-dev-14", "demo-dev-13", None, None, None, None, 14,
            "允许外部开发者在控制台生成双密钥平滑过渡期，降低密钥泄漏处置成本。",
            False, None,
        ),
        (
            "SB-1020", "Webhook 事件签名升级与失败退避重试", "v2.16.0", "clarification",
            "demo-dev-15", "demo-dev-12", "M", 9, 17, 22, 192,
            "升级 HMAC-SHA256 防重放时间戳校验，并实现指数退避重试与死信排查页。",
            False, None,
        ),
        (
            "SB-1021", "开放 API 沙箱联调 Mock 控制台", "v2.16.0", "development", "demo-dev-01",
            "demo-dev-02", "S", 8, 16, 21, 11,
            "为 ISV 提供免审核沙箱测试凭据与模拟支付回调触发器。",
            False, None,
        ),
        (
            "SB-1022", "自定义经营报表拖拽指标配置器", "v2.16.0", "development", "demo-dev-04",
            "demo-dev-10", "L", 11, 19, 25, 26,
            "支持运营按维度自由组合 GMV、转化率、退款率指标并保存个人视图。",
            False, None,
        ),
        (
            "SB-1023", "商户对账单定时邮件推送与加密压缩", "v2.16.0", "development", "demo-dev-06",
            "demo-dev-11", "S", 12, 19, 24, 17,
            "每日 08:00 向签约商户发送 ZIP 加密账单，密码由商户后台独立配置。",
            False, None,
        ),
        (
            "SB-1024", "开放平台调用量计量账单明细接口", "v2.16.0", "development", "demo-dev-08",
            "demo-dev-09", "S", 10, 18, 23, 22,
            "按天汇总各应用 API 调用次数与超额计费明细，供计费中心拉取。",
            False, None,
        ),
        (
            "SB-1025", "报表 SQL 查询超时保护与慢查询提示", "v2.16.0", "clarification",
            "demo-dev-07", "demo-dev-14", None, None, None, None, 8,
            "为经营报表增加 15 秒查询熔断与日期跨度提示，避免拖慢只读从库。",
            False, None,
        ),
    ]

    raw_rows.extend([
        (
            "SB-1026", "补齐渠道限额校验", "v2.14.2", "development", "demo-dev-01",
            "demo-dev-15", "S", 2, 3, 5, 4, "处理渠道额度边界。", False, None,
        ),
        (
            "SB-1027", "更新对账配置项", "v2.99.0", "development", "demo-dev-01",
            "demo-dev-15", "XS", 3, 4, 5, 4, "验证日常配置调整。", False, None,
        ),
        (
            "SB-1028", "合并历史报表导出入口", "v2.88.0", "development", "demo-dev-01",
            "demo-dev-15", None, None, None, None, 120, "搁置历史入口合并。", False, None,
        ),
    ])

    scraped: list[ScrapedRequirement] = []
    for (
        ext_id,
        title,
        v_code,
        stage,
        owner_acc,
        tester_acc,
        diff,
        start_off,
        test_off,
        rel_off,
        dwell_hours,
        summary,
        is_blocked,
        blocker_reason,
    ) in raw_rows:
        ver = ver_map[v_code]
        owner = dev_by_acc[owner_acc]
        tester = dev_by_acc[tester_acc]
        reviewer = (
            dev_by_acc["demo-dev-02"]
            if owner_acc != "demo-dev-02"
            else dev_by_acc["demo-dev-03"]
        )
        difficulty_val: DifficultyTier | None = diff
        scraped.append(
            ScrapedRequirement(
                external_id=ext_id,
                title=title,
                summary=summary,
                stage=stage,
                stage_raw=stage,
                version_code=v_code,
                version_name=ver["name"],
                version_status=ver["status"],
                version_planned_freeze_date=ver["freeze"],
                version_planned_release_date=ver["release"],
                owner_account=owner["account"],
                owner_name=owner["name"],
                owner_employee_id=owner["employee_id"],
                code_reviewer_account=reviewer["account"],
                code_reviewer_name=reviewer["name"],
                code_reviewer_employee_id=reviewer["employee_id"],
                cross_tester_account=tester["account"],
                cross_tester_name=tester["name"],
                cross_tester_employee_id=tester["employee_id"],
                planned_start_date=(
                    week_monday + timedelta(days=start_off) if start_off is not None else None
                ),
                planned_test_date=(
                    week_monday + timedelta(days=test_off) if test_off is not None else None
                ),
                planned_release_date=(
                    week_monday + timedelta(days=rel_off) if rel_off is not None else None
                ),
                actual_release_date=today if stage == "prd_release" else None,
                difficulty=difficulty_val,
                is_blocked=is_blocked,
                blocker_reason=blocker_reason,
                blocker_next_action="跟进数仓口径评审会议" if is_blocked else None,
                blocker_next_check_date=(today + timedelta(days=2)) if is_blocked else None,
                source_url=f"https://tracker.example.test/requirements/{ext_id}",
                stage_entered_at=ref_now - timedelta(hours=dwell_hours),
            )
        )

    return versions, scraped


class MockShenbingCollector(BaseShenbingCollector):
    """Demo collector with monthly, emergency, maintenance and backlog work."""

    mode: SyncMode = "mock"

    def __init__(self, ref_now: datetime | None = None) -> None:
        self._ref_now = ensure_utc(ref_now or utcnow())

    async def collect(self) -> CollectionResult:
        versions, items = _build_mock_specs(self._ref_now)
        payload = {
            "source": "mock_shenbing_collector",
            "generated_at": self._ref_now.isoformat(),
            "versions": [
                {"code": v["code"], "name": v["name"], "status": v["status"]} for v in versions
            ],
            "count": len(items),
            "items": [
                {
                    "external_id": it.external_id,
                    "title": it.title,
                    "version_code": it.version_code,
                    "stage": it.stage,
                    "owner": it.owner_name,
                    "difficulty": it.difficulty,
                }
                for it in items
            ],
        }
        return CollectionResult(
            items=items,
            capture_method="mock",
            source_url="mock://shenbing/requirements",
            status="success",
            raw_payload_json=payload,
        )


def enrich_mock_history_and_quality(db: Session, ref_now: datetime | None = None) -> None:
    """Idempotently seed mock roles, defects, deployments, credits & UAT support items.

    Strictly preserves append-only `requirement_stage_events` (NEVER updates or deletes events).
    """
    now = ensure_utc(ref_now or utcnow())
    today = business_today(now)

    # Ensure all 15 developers have accurate roles (no fake corporate emails)
    for dev in MOCK_DEVELOPERS:
        user = resolve_or_create_user(
            db,
            shenbing_account=dev["account"],
            name=dev["name"],
            employee_id=dev["employee_id"],
            role=dev["role"],
        )
        if user is not None:
            user.role = dev["role"]

    # Ensure a recently released historical version with deployments for Phase 2 DORA demo
    v213 = db.scalar(select(Version).where(Version.code == "v2.13.0"))
    if v213 is None:
        kind, prefix = classify_version_code("v2.13.0")
        v213 = Version(
            code="v2.13.0",
            version_kind=kind,
            product_prefix=prefix,
            name="v2.13 渠道路由与清分基线",
            status="released",
            planned_freeze_date=today - timedelta(days=14),
            planned_release_date=today - timedelta(days=10),
            actual_release_date=today - timedelta(days=10),
            created_at=now - timedelta(days=25),
            updated_at=now - timedelta(days=10),
        )
        db.add(v213)
        db.flush()

    existing_dep_count = db.scalar(select(func.count(Deployment.id))) or 0
    if existing_dep_count == 0:
        v214 = db.scalar(select(Version).where(Version.code == "v2.14.0"))
        deployments = [
            Deployment(
                version_id=v213.id,
                environment="prod",
                is_unplanned_rework=False,
                deployed_at=now - timedelta(days=10),
                note="v2.13.0 常规窗口生产发布",
            ),
            Deployment(
                version_id=v213.id,
                environment="prod",
                is_unplanned_rework=True,
                deployed_at=now - timedelta(days=8),
                note="紧急热修：通道超时重试参数配置异常",
            ),
            Deployment(
                version_id=v213.id,
                environment="prod",
                is_unplanned_rework=False,
                deployed_at=now - timedelta(days=5),
                note="v2.13.1 计划内配置灰度发布",
            ),
        ]
        if v214 is not None:
            deployments.extend(
                [
                    Deployment(
                        version_id=v214.id,
                        environment="staging",
                        is_unplanned_rework=False,
                        deployed_at=now - timedelta(days=2),
                        note="v2.14.0 封板预发部署",
                    ),
                    Deployment(
                        version_id=v214.id,
                        environment="prod",
                        is_unplanned_rework=False,
                        deployed_at=now - timedelta(days=1),
                        note="v2.14.0 首批灰名单商户上线",
                    ),
                ]
            )
        db.add_all(deployments)

    # Seed defects ONLY if defects table is empty
    existing_defect_count = db.scalar(select(func.count(Defect.id))) or 0
    if existing_defect_count == 0:
        reqs_by_code = {r.external_id: r for r in db.scalars(select(Requirement))}
        defect_specs: list[tuple[str, str, str, str, str, bool]] = [
            ("SB-1001", "cross_test", "P1", "银联隔夜跨日批次对账重复补单", "open", False),
            ("SB-1001", "cross_test", "P2", "差异明细导出金额缺少千分位", "open", False),
            ("SB-1001", "cross_test", "P2", "人工核销备注超 200 字截断未提示", "open", False),
            ("SB-1002", "uat", "P1", "熔断恢复后未自动重置连续失败计数", "open", False),
            ("SB-1002", "uat", "P2", "告警卡片跳转链接缺少环境前缀", "open", False),
            ("SB-1003", "cross_test", "P1", "百万行导出超过 30 秒触发网关 504", "open", False),
            ("SB-1003", "cross_test", "P1", "空账单切片合并时报 NPE", "open", False),
            ("SB-1003", "self_test", "P2", "CSV 含逗号商户名未转义双引号", "open", False),
            ("SB-1004", "cross_test", "P0", "港币兑人民币尾差导致试算不平", "open", False),
            ("SB-1004", "cross_test", "P1", "汇率快照缓存失效期间降级失效", "open", False),
            ("SB-1004", "cross_test", "P2", "历史账本回刷未跳过归档分区", "in_progress", False),
            ("SB-1005", "self_test", "P2", "阶梯费率临界值闭区间偏差", "open", False),
            ("SB-1006", "prod_7d", "P1", "灰度退款重试偶发重复扣手续费", "open", True),
            ("SB-1007", "cross_test", "P2", "清算月报含税列汇总尾差 0.01", "open", False),
            ("SB-1008", "self_test", "P1", "国密 SM2 旧证书卸载窗口验签失败", "open", False),
            ("SB-1008", "cross_test", "P2", "证书轮换健康检查指标未上报监控", "in_progress", False),
            ("SB-1009", "cross_test", "P1", "灰度回放异常未隔离导致主链路延迟", "open", False),
            ("SB-1011", "cross_test", "P1", "并发关单与支付回调乐观锁死循环", "open", False),
            ("SB-1011", "cross_test", "P2", "幂等表索引缺失导致全表扫描", "resolved", False),
            ("SB-1014", "self_test", "P2", "双写比对任务增量游标断点续传异常", "open", False),
            ("SB-1016", "uat", "P3", "批量审批确认弹窗未回显勾选条数", "closed", False),
        ]

        for idx, (ext_id, stage_found, sev, title, d_status, is_hotfix) in enumerate(defect_specs):
            req = reqs_by_code.get(ext_id)
            if req is None:
                continue
            created = now - timedelta(hours=max(2, 42 - idx * 2))
            db.add(
                Defect(
                    requirement_id=req.id,
                    version_id=req.version_id,
                    stage_found=stage_found,
                    severity=sev,
                    title=title,
                    description=f"Mock 仿真质量记录（来源阶段：{stage_found}）",
                    reporter_id=req.cross_tester_id,
                    assignee_id=req.owner_id,
                    status=d_status,
                    is_hotfix=is_hotfix,
                    created_at=created,
                    resolved_at=(created + timedelta(hours=6))
                    if d_status in ("resolved", "closed")
                    else None,
                )
            )

    # Seed non-coding collaboration credits if empty
    existing_credits = db.scalar(select(func.count(CollaborationCredit.id))) or 0
    if existing_credits == 0:
        users_by_acc = {u.shenbing_account: u for u in db.scalars(select(UserIdentity))}
        reqs_by_code = {r.external_id: r for r in db.scalars(select(Requirement))}
        credit_specs = [
            ("demo-dev-05", "SB-1001", "defect_detection", 1.5, "交叉测试拦截对账重复补单 P1 缺陷"),
            ("demo-dev-07", "SB-1004", "defect_detection", 2.0, "多币种交叉测试发现试算尾差 P0"),
            ("demo-dev-03", "SB-1012", "clarification_risk", 1.5, "澄清阶段提前识别特征口径风险"),
            ("demo-dev-02", "SB-1014", "code_review", 1.5, "分库分表方案深度评审规避死锁"),
            ("demo-dev-10", "SB-1011", "cross_test", 1.5, "订单状态机高并发交叉压测回归"),
        ]
        for acc, ext_id, c_type, weight, desc in credit_specs:
            user = users_by_acc.get(acc)
            req = reqs_by_code.get(ext_id)
            if user is not None:
                db.add(
                    CollaborationCredit(
                        user_id=user.id,
                        requirement_id=req.id if req else None,
                        credit_type=c_type,
                        source_type="mock_seed",
                        weight=weight,
                        is_valid=True,
                        description=desc,
                        recorded_at=now - timedelta(hours=12),
                    )
                )

    # Seed UAT test support work items if empty
    existing_uat = db.scalar(select(func.count(UatSupportItem.id))) or 0
    if existing_uat == 0:
        users_by_acc = {u.shenbing_account: u for u in db.scalars(select(UserIdentity))}
        vers_by_code = {v.code: v for v in db.scalars(select(Version))}
        reqs_by_code = {r.external_id: r for r in db.scalars(select(Requirement))}
        uat_specs: list[
            tuple[str, str | None, str, str, str, str, str, str, float, int]
        ] = [
            (
                "v2.14.0", "SB-1001", "银联 UAT 联调仿真对账文件造数与环境校验",
                "env_setup", "in_progress", "P1", "demo-dev-04", "财务验收-王敏", 3.5, 1,
            ),
            (
                "v2.14.0", "SB-1002", "清结算熔断告警业务验收答疑与阈值核对",
                "qa_consult", "open", "P1", "demo-dev-02", "风控运营-刘洋", 2.0, 2,
            ),
            (
                "v2.14.0", "SB-1004", "UAT 多币种历史账本差异排查与脚本复核",
                "issue_triage", "in_progress", "P0", "demo-dev-06", "清算业务-张岚", 4.0, 1,
            ),
            (
                "v2.14.0", None, "v2.14 封板上线变更单与灰度回滚演练支持",
                "release_prep", "open", "P1", "demo-dev-07", "发布值班-赵明", 2.5, 3,
            ),
            (
                "v2.15.0", "SB-1016", "风控审批批量放行 UAT 验收账号权限准备",
                "env_setup", "resolved", "P2", "demo-dev-13", "合规验收-孙宁", 1.5, 0,
            ),
            (
                "v2.15.0", "SB-1011", "订单逆向取消压测场景 UAT 日志定位支持",
                "issue_triage", "open", "P2", "demo-dev-08", "交易产品-李婷", 2.0, 4,
            ),
        ]
        for (
            v_code,
            uat_ext_id,
            title,
            cat,
            st,
            prio,
            acc,
            requester,
            hours,
            day_off,
        ) in uat_specs:
            ver = vers_by_code.get(v_code)
            req = reqs_by_code.get(uat_ext_id) if uat_ext_id else None
            assignee = users_by_acc.get(acc)
            item = UatSupportItem(
                version_id=ver.id if ver else None,
                requirement_id=req.id if req else None,
                title=title,
                category=cat,
                status=st,
                priority=prio,
                assignee_id=assignee.id if assignee else None,
                requester_name=requester,
                estimated_hours=hours,
                planned_date=today + timedelta(days=day_off),
                description=f"UAT 验收支持事项（提单方：{requester}）",
                created_at=now - timedelta(hours=10),
                updated_at=now - timedelta(hours=2),
                resolved_at=(now - timedelta(hours=2)) if st == "resolved" else None,
            )
            db.add(item)
            db.flush()
            if st == "resolved" and assignee is not None:
                db.add(
                    CollaborationCredit(
                        user_id=assignee.id,
                        requirement_id=item.requirement_id,
                        credit_type="uat_support",
                        source_type="uat_support",
                        source_ref_id=item.id,
                        weight=round(max(0.5, item.estimated_hours / 2.0), 2),
                        is_valid=True,
                        description=f"UAT 测试支持已完成：{item.title}",
                        recorded_at=now - timedelta(hours=2),
                    )
                )

    db.flush()
