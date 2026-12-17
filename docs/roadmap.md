# DevEff Manager 演进路线图（Phase 1 → Phase 1.5 → Phase 2 → Phase 3）

> 坚持「先止血打牢数据可信度与本地日常闭环，再补齐高频治理与共享透明，最后深化工程指标与管理者校准」的渐进式演进路线。

---

## Phase 1（Wave 1 已完成止血 + 第 0 周实机探测）

**核心目标**：零 Docker 本地单机运行（组长维护 + 站会投屏），确保数据安全、协议真实可用、告警低噪、Windows 非管理员可跑通。

- **Wave 1（已完成）**：
  - 12 张可移植表 + 单一干净迁移 `20261216_0001`（`alembic check` 零差异）+ Append-Only 硬保护 + SQLite Online Backup API（`backup-db`）；
  - Mock 演示库（`data/deveff_mock.db`）与真实业务库物理隔离，真实模式默认关闭 Mock 写入；
  - 对齐离线套件 `@playwright/mcp@0.0.87` 真实工具契约（`### Result` 解析、`index` + `part="response-body"`、分号 `--allowed-origins`、`--codegen none`、`--redact-url-params`、`--background`）、修复 `mcp==2.3.0` `ExceptionGroup` SSO 分类、统一全链路脱敏；
  - OpenCode ACP 独立只读沙箱（`data/acp_sandbox/opencode.json`）、stderr 消费与总截止时间、Windows 进程树清理、按北京时间生成周期报告、可选润色与服务端反异化审核；
  - 镜像采集后的本地账本更新通过人工 Diff 预览确认；
  - 校准 8 阶段转移矩阵（含 `code_review_fix` 回归标记）、分阶段工作日停滞 + 外部阻塞暂停、动手 WIP 与协同负荷分离、视图 A 个人卡去除个人负向计数、难度默认「未评估」、甘特图「待排期」区；
  - 修复 `deveff.bat` / `scripts/deveff.sh`（关闭 Windows `--reload`、去掉 `set X=Y &&` 缺陷与延迟展开、新增 `serve-prebuilt` 与 `backup-db`）。
- **第 0 周 Windows 实机半天探测（进入 Wave 2 前置门禁）**：
  1. 验证目标机 Chrome 能否加载未打包扩展并附着调试器；
  2. 验证神兵有无导出功能、详情页有无真实流转历史日志；
  3. 确认内网制品源/离线打包策略及本机端口可见策略。

---

## Phase 1.5（Wave 2：日常治理提效与团队只读透明）

**进入条件**：完成第 0 周 Windows 实机三项探测。
- 手工新增/编辑需求与版本维护、Excel/CSV/粘贴导入（复用统一 Diff 预览与幂等链路）；
- 批量打标（难度/评审人/交测人/排期）与人员主表合并维护；
- 团队只读站会看板导出（单文件 HTML/Markdown），落地单机条件下的团队透明；
- 未来两周粗粒度人员可用容量与请假管理；
- 完整 Windows 离线交付包整理与备份恢复演练。

---

## Phase 2：团队共享部署、Git 联动与流程卡点深化

**进入条件**：Phase 1.5 连续稳定运行 4 周，组长日均维护时间 ≤ 10 分钟。
- **内网共享部署 + 真实身份鉴权**（提前至 Phase 2 首项，履行团队透明承诺）；
- **Git Commit / MR 关联**：利用 `.githooks/commit-msg` 的 `[SB-xxxx]` 单号，分析评审等待时长与代码翻新率；
- **八阶段流效率（Flow Efficiency）分析**：视图 B 呈现等待与加工耗时热力图；
- **DORA 部署返工率（$R = U / D$）与 BadCase 复盘库**：在具备完整生产部署流水与发布事实时正式开启展示；
- **按需切换内网 PostgreSQL**（执行真实 PG 迁移与时区/序列验收）。

---

## Phase 3：管理者四维校准底稿与匿名 DevEx

**进入条件**：数据可信度、真实鉴权与团队治理共识均已成熟。
- 严格受 `manager` 角色保护的**个人四维校准底稿**（显性折算代码评审、交叉测试、缺陷检出、UAT 支持与风险澄清，严禁公开个人排名）；
- 季度匿名 DevEx 脉搏调查（遵循小样本聚合展示保护）。
