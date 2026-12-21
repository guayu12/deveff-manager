# DevEff Manager 本地优先架构与数据存储设计

> 本文档为系统整体架构、14 张 SQLite WAL 数据模型设计与二期平滑迁移至内网 PostgreSQL 的单一事实来源（Single Source of Truth）。

---

## 1. 设计目标与定位

1. **一期产品定位**：面向 10–20 人研发团队（月均 10–40 需求、并行未发布月版本 ≤ 3），一期如实定位为 **「组长单机维护 + 站会投屏 + 本地只读/共享演进」** 的排期与风险工作台（服务默认仅监听 `127.0.0.1`，不冒充多人并发写入平台）。
2. **零 Docker & 跨平台无管理员交付**：macOS 本地开发测试，Windows 10 x64 主机端**无管理员权限、禁用 PowerShell**运行（提供 `deveff.bat` CMD 与 `scripts/deveff.sh` Git Bash 双入口，支持免前端编译的 `serve-prebuilt` 与 SQLite 在线一致性备份 `backup-db`）。
3. **精确 6 阶段流程与 UAT 测试支持工作项**。`new` → `tech_review` → `development` → `uat_test` → `uat_acceptance` → `completed`，生产部署中与生产验收中也归完成。另行追踪 `uat_support_items`。
4. **零直连大模型，通过 ACP 只读沙箱对接本地 OpenCode**：所有 AI 能力均经 ACP (JSON-RPC 2.0 over stdio) 与 Windows 本地 `opencode acp` 通信，运行在独立隔离目录 `data/acp_sandbox/`（内含拒绝 `bash`/`edit`/`webfetch` 的 `opencode.json`）。
5. **视图与可信安全边界**：
   - 启用 `TrustedHostMiddleware` 与本地 `Origin` 校验，阻断 DNS 重绑定与跨站请求；
   - 角色守卫默认不信任客户端自报 `X-DevEff-Role: manager`，需服务端配置或 `DEVEFF_MANAGER_TOKEN` 校验；
   - Mock 演示库（`data/deveff_mock.db`）与真实业务库（`data/deveff.db`）物理隔离，真实模式默认禁用 Mock 写接口（`ALLOW_MOCK_WRITE=false`）。

---

## 2. 系统分层架构

```mermaid
flowchart LR
    subgraph LocalUI["本地 Web 前端 (React 19 + Vite + Tailwind + TanStack Query)"]
        VA["视图 A: 排期与负荷工作台"]
        AIUI["AI 报告中心 (日报、周报、月报)"]
        VB["视图 B: 度量洞察与校准占位"]
    end

    subgraph Backend["本地 Python 后端 (FastAPI + SQLAlchemy 2.0)"]
        API["REST API (/api/v1/*) + TrustedHost + Origin Guard"]
        SEC["可信角色与 Token 守卫"]
        SVC["领域服务层\nstage_diff / workload / schedule / quality / uat_support"]
        COL["MCP 采集调度器 (asyncio.Lock)\nPlaywrightMcpBridge (mcp>=2.0.0)"]
        ACP["OpenCodeAcpClient\n(JSON-RPC 2.0 stdio + 独立沙箱)"]
    end

    subgraph ExternalLocal["本机外部进程 (零外网/零管理员)"]
        PW["node <KIT_ROOT>/.../@playwright/mcp/cli.js\n--extension --codegen none --snapshot-mode none --allowed-origins"]
        OC["opencode acp\ncwd=data/acp_sandbox/ (opencode.json deny)"]
    end

    subgraph Storage["本地持久化 (./data/, 已 gitignore, 须本地磁盘)"]
        DB[("SQLite WAL\ndata/deveff.db")]
        BAK["Online Backup\ndata/backups/"]
        SNAP["脱敏快照\ndata/snapshots/"]
    end

    VA --> API
    AIUI --> API
    VB --> API
    API --> SEC --> SVC
    API --> COL
    API --> ACP
    COL -->|"Stdio MCP v2"| PW
    ACP -->|"Stdio ACP v1"| OC
    COL -->|"神兵镜像与合并队列"| SVC
    SVC --> DB
    DB -.->|"SQLite Online Backup API"| BAK
    COL --> SNAP
```

### 运行形态
- **单进程预构建模式（Windows 离线推荐：`serve-prebuilt`）**：无需现场 `npm run build`，由 FastAPI 直接托管预构建的 `frontend/dist/` 访问 `http://127.0.0.1:8000`（单 worker、无 `--reload`）。
- **单进程构建模式（`serve-single`）**：执行构建后由 FastAPI 托管在 `127.0.0.1:8000`。
- **开发模式（`dev`）**：Vite (`127.0.0.1:5173`) 通过 `/api` proxy 转发至 FastAPI (`127.0.0.1:8000`)；Windows 上关闭 `--reload` 以保证 `ProactorEventLoop`。

---

## 3. SQLite WAL 运行规范与一致性备份

默认数据库路径为 `<repo_root>/data/deveff.db`（必须位于本地磁盘，严禁放到 SMB 网络共享盘或 OneDrive 同步目录）。

- **运行时连接 PRAGMA**（`app/core/database.py`）：
  ```sql
  PRAGMA journal_mode=WAL;
  PRAGMA foreign_keys=ON;
  PRAGMA busy_timeout=5000;
  ```
- **SQLite 写事务防护**：关键并发写操作通过 `BEGIN IMMEDIATE` 获取前置写锁，并配合 `requirements.row_version` 乐观锁避免覆盖与重复事件。
- **Alembic 迁移连接防护**（`backend/alembic/env.py`）：SQLite 迁移连接在事务外关闭 `foreign_keys` 以防止 `batch_alter_table` 重建父表时触发静默级联删除，迁移完成后立即执行 `PRAGMA foreign_key_check;` 校验完整性并恢复外键开关。
- **WAL 一致性备份**：通过 `deveff.bat backup-db` / `make backup-db` 调用 Python `sqlite3.Connection.backup()`（SQLite Online Backup API）生成完整快照并校验 `PRAGMA integrity_check`。

---

## 4. 核心数据表设计（14 张可移植表）

所有表使用 SQLAlchemy 通用列类型（`Integer` / `String` / `Text` / `Float` / `Boolean` / `Date` / `DateTime` / `JSON`）。唯一初始迁移 `20261218_0001` 一次创建 14 张业务表。迁移后使用 `alembic check` 验证模型与数据库一致。早期探路测试库切换到此基线时需重新建库，步骤见 Windows 快速指南。

| 表名 | 职责 | 关键字段与约束 |
| --- | --- | --- |
| `users_identity_map` | 统一人员主表（禁止同名强身份错并） | `employee_id` (unique idx), `name`, `role`, `shenbing_account` (unique idx), `git_emails` (默认空列表，不伪造邮箱), `identity_confidence` (`verified`/`pending_review`), `is_active` |
| `versions` | 版本主表 | `code` (unique idx), `name`, `status` (`planning`/`active`/`frozen`/`released`), `planned_freeze_date`, `planned_release_date`, `actual_release_date` |
| `shenbing_mirror_items` | 神兵镜像账本 | 唯一外部单号、项目、原始和映射状态、主开发来源与人数、计划日期、来源完成和更新时间、动态检查与匹配水位、原始行和动态 JSON |
| `sync_merge_candidates` | 待确认合并队列 | 同一镜像、类型唯一，记录新增、冲突或来源缺失，含结构化差异、源字段指纹和人工抑制指纹 |
| `requirements` | 本地实际账本 | `source_kind`、`shenbing_mirror_id`、`local_code`、`external_id`（唯一索引）、`current_stage`（六阶段）、`owner_id`/`code_reviewer_id`/`cross_tester_id`、`planned_start_date`/`planned_test_date`、对应的不可变 `initial_planned_start_date`/`initial_planned_test_date`、`actual_release_date`、`local_schedule_override`、`difficulty`（可空即未评估）、`is_blocked`/`blocker_*`、`reopen_count`、`rework_tags_json`、`row_version`、`is_archived` |
| `requirement_stage_events` | **严格只追加（Append-Only）**流转事实表 | `requirement_id`（FK `RESTRICT`）、`from_stage`、`to_stage`、`raw_stage`、`event_type`（含 `enter`/`reopen`/`correction`/`exit`）、`source`、`data_confidence`、`actor_id`（FK `RESTRICT`）、`occurred_at`、`observed_at`、`source_occurred_at`、`source_evidence`、`source_observation`、`note`。ORM 层拦截 `before_update`/`before_delete` |
| `uat_support_items` | **UAT 测试支持工作项表** | `version_id`, `requirement_id` (校验与版本一致), `title`, `category`, `status`, `priority`, `assignee_id`, `requester_name`, `estimated_hours`, `planned_date`, `resolved_at` |
| `ai_reports` | **周期模板与 ACP 总结报告表** | `report_type`, `title`, `period_start`, `period_end`, `version_id`, `provider`, `acp_session_id`, `status` (`completed`/`template_only`/`rejected_ethics`/`cancelled`/`failed`), `context_snapshot_json`, `content_markdown`, `error_message` |
| `defects` | 返工与上线质量缺陷表 | `requirement_id` (FK `RESTRICT`), `version_id`, `stage_found`, `severity` (`P0`–`P3`), `title`, `reporter_id`, `assignee_id`, `status`, `is_hotfix`, `created_at`, `resolved_at` |
| `deployments` | 版本发布流水表（Phase 2 DORA） | `version_id` (FK `RESTRICT`), `environment` (`staging`/`prod`), `is_unplanned_rework`, `deployed_at`, `note` |
| `collaboration_credits` | 可追溯非编码协同贡献表 | `user_id` (FK `RESTRICT`), `requirement_id`, `credit_type`, `source_type` (`uat_support`/`stage_event`/`defect`), `source_ref_id`, `weight`, `is_valid`, `recorded_at` |
| `sync_runs` | 采集审计记录表 | `mode`, `status` (`running`/`success`/`partial`/`empty`/`auth_required`/`failed`), `batch_id`, `payload_hash`, `total_fetched`, `created_count`, `updated_count`, `reopen_detected_count`, `unmapped_count`, `error_code`, `error_message` |
| `shenbing_raw_snapshots` | 脱敏原始采集快照表 | `sync_run_id` (FK `CASCADE`), `capture_method`, `source_url` (已剥离查询参数), `payload_json` (已递归脱敏), `raw_text` (已脱敏), `captured_at` |
| `devex_pulse_responses` | 季度匿名研发体验问卷（预留） | `quarter`, `dimension`, `score`, `comment`, `submitted_date` (按天粗粒度，严禁出现个人标识或精确秒级时间戳) |

### 双账本的同步与人工合并

Playwright MCP 采集先更新神兵镜像。两套账本按可见 `#单号` 关联，非空跨项目撞号会中止该批更新。`source_internal_id` 只服务于动态查询。业务标题、摘要和状态原样保留，未采集的项目、负责人、版本、链接和计划日期保留已有值。

- `GET /api/v1/merge-queue/summary` 提供轻量计数。`GET /api/v1/merge-queue` 返回新增、冲突与来源缺失。用户可逐项处理或批量导入新增、维持本地。维持本地记录源字段 SHA-256，源字段变化后重新提醒。决策使用独立令牌，绑定候选轮次、镜像修订和本地行版本。批处理任一过期即整批回滚。
- `POST /api/v1/requirements` 创建本地编号 `LOC-xxxx` 和初始阶段事件。事后通过 `POST /api/v1/requirements/{id}/link-shenbing` 关联未绑定的镜像。关系仍以本地 PK 关联阶段事件、缺陷和 UAT 工作项，原本地编号保留在 `local_code`。
- `source_occurred_at` 保存源动态证据。仅在动态与本次流转匹配且位于本地末次流转至采集或确认的有效时间内时沿用该值，否则按确认时刻生效。仅在稳定、包含完成项、无局部 plan 过滤的单项目全量查询中标记未返回项。

历史完成项首次合入记作基线。迟到动态以追加证据事件补齐可信完成时间。报告统计周期发生增量，并使用生成时刻的风险快照。

导入遇到倒序计划日期时，保留镜像原值，跳过本地两个计划日期并返回卡号和原因。源日期修复后恢复差异对比。本地手工排期和显式采纳日期仍严格校验。研发甘特图以计划提测或版本封板日为截止，进入 UAT 测试后释放研发容量。需求对外展示的计划上线日由所属版本提供。镜像保留计划开始、计划提测与源字段 `due_date`。

### 关于采集快照 Diff 与数据可信度
神兵页面通常仅展示需求当前状态，采样式状态 Diff 只能记录「观测到的状态变化」（`observed_at`），无法精确还原两次同步之间的瞬时多次流转。系统在 `requirement_stage_events` 中同时保留 `occurred_at`、`observed_at` 与 `data_confidence`，并在第 0 周实机探测优先核查神兵详情页是否提供真实操作历史。

---

## 5. 二期平滑迁移至内网共享与 PostgreSQL 路径

注意：**团队共享访问（真实鉴权 + 内网服务端部署）与数据库升级（PostgreSQL）是两个独立决策**。当团队进入多角色共享部署时：
1. 接入企业内网可信身份认证并关闭单机免登模式；
2. 如需迁移 PostgreSQL：在 `backend/pyproject.toml` 加入 `psycopg[binary]`，切换 `DATABASE_URL=postgresql+psycopg://...`，在新库运行 `alembic upgrade head`（`render_as_batch=True` 在 PG 下自动走原生 DDL），再按外键拓扑顺序导入并校验日期/时区与自增序列（须在真实 PostgreSQL 实例完成端到端迁移验收）。
