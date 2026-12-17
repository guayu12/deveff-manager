# ACP 对接本地 OpenCode 与 Windows 无管理员运行指南

> 本文档定义 DevEff Manager 通过 **ACP (Agent Client Protocol)** 在只读沙箱对接 Windows 本地 **OpenCode** 的安全架构、周期报告生成与润色，以及 **macOS 开发测试 → Windows 10 x64 无管理员权限（禁用 PowerShell）** 运行手册。

---

## 1. 核心原则：零直连大模型 + 独立只读沙箱

- **严禁直连外部大模型 API**：本仓库不引入任何大模型 SDK，也不存储 LLM API Key。
- **双层最小权限隔离**：
  1. **ACP 协议层**：`initialize` 声明 `clientCapabilities: { fs: { readTextFile: false, writeTextFile: false }, terminal: false }`，校验 `protocolVersion == 1`，对未预期的 `session/request_permission` 优先选择显式拒绝选项（无选项时返回 `cancelled`），对其他反向 RPC 请求返回 `-32601 Method not found`。
  2. **OpenCode 进程层（关键防注入加固）**：`ACP_WORKING_DIR` 默认指向独立隔离目录 **`data/acp_sandbox/`**（绝不使用仓库根目录，避免暴露 `backend/.env`、`data/deveff.db` 或载入仓库 `AGENTS.md`），启动前自动写入拒绝内置工具的 `opencode.json`（`edit/bash/webfetch/external_directory: deny`），且子进程仅继承最小环境白名单。
- **生命周期健壮性**：
  - 并发信号量限制为 1，防止并发调用互抢资源；
  - 独立后台任务持续消费 `stderr`（保留末 8 KiB 脱敏日志供诊断，彻底避免管道背压死锁）；
  - 单一总截止时间覆盖握手、建会话、写入与流式读取，所有超时/`NotImplementedError`/`OSError` 统一转为可读 `AcpError`；
  - 严格校验 `session/update` 的 `sessionId`、响应无 `method` 字段以及 `stopReason == "end_turn"`；
  - Windows 退出清理使用 `taskkill /PID <pid> /T /F` 彻底回收 `.cmd` 衍生进程树。

---

## 2. 日报、周报与月报

ACP 用于周期报告生成和润色。AI 报告中心提供状态检测、报告生成、列表与详情。神兵数据由 Playwright 采集写入镜像，操作者通过工作台决定本地合并。报告采用北京时间周期发生增量与生成时刻风险快照。风险段注明快照时点，并显示团队并行未发布月版本数 / 3。

- 接口：`POST /api/v1/ai/reports/generate`（支持 `report_type`、`date_from`/`date_to`、`version_id`、`include_uat_support`、`use_ai_polish`）。
- **周期真实性**：后端按北京时间（`Asia/Shanghai`）转换为 UTC 半开区间 `[start, end_excl)`，严格区分「本周期真实流转/上线/打回/缺陷/UAT 增量」与「截至当前风险存量」。
- **确定性模板兜底**：后端先渲染可直接使用的确定性 Markdown 模板（`use_ai_polish=false` 时直接返回 `status="template_only"`，OpenCode 不可用时不阻塞周报产出）；启用润色时由 OpenCode 润色归纳。
- **服务端反异化合规审核**：上下文剥离个人姓名，生成后经 `validate_report_ethics()` 校验；若检出个人排名/末位点名表述，自动置 `status="rejected_ethics"`、禁用复制并回退为安全模板；若 ACP 返回 `stopReason != "end_turn"` 或空文本，绝不标为 `completed`。

---

## 3. Windows 10 x64 无管理员运行手册（CMD / Git Bash，严禁 PowerShell）

### 3.1 关键防踩坑规范（已固化在脚本与代码中）
1. **Windows 禁用 `uvicorn --reload`**：Uvicorn 在 Windows 开启 `--reload` 时会切到 `SelectorEventLoop`，导致 `asyncio.create_subprocess_exec` 抛 `NotImplementedError` 破坏 ACP。`deveff.bat` 与 Windows Git Bash 下的 `scripts/deveff.sh` 已默认关闭 `--reload` 并固定 `--workers 1`。
2. **CMD 安全写法**：`deveff.bat` 禁用 `enabledelayedexpansion`（防止路径/URL 中的 `!` 被吞），禁用 `set VAR=1 &&` 行内写法（避免 `PYTHONUTF8="1 "` 尾随空格致 Python 启动崩溃），并自动保存/恢复原始代码页。
3. **参数与路径解析**：Windows 下使用非 POSIX `split_command_args` 保留反斜杠；可执行文件优先解析 `.exe` 再回退 `.cmd`/`.bat`；数据库必须落在本地磁盘短路径。
4. **离线免构建运行（`serve-prebuilt`）**：若目标内网主机无 npm 镜像，可在构建机产好 `frontend/dist/` 与对应 `win_amd64` Python 依赖后拷贝至目标机，直接运行 `deveff.bat serve-prebuilt` 启动，无需现场编译前端。

### 3.2 常用命令对照

| 操作 | Windows CMD (`cmd.exe`) | Windows Git Bash | macOS 开发机 |
| --- | --- | --- | --- |
| 初始化依赖与建库 | `deveff.bat setup` | `bash scripts/deveff.sh setup` | `make setup` |
| 灌入隔离演示库 | `deveff.bat seed-mock` | `bash scripts/deveff.sh seed-mock` | `make seed-mock` |
| SQLite 在线备份 | `deveff.bat backup-db` | `bash scripts/deveff.sh backup-db` | `make backup-db` |
| 单进程运行（免构建，推荐） | `deveff.bat serve-prebuilt` | `bash scripts/deveff.sh serve-prebuilt` | `make serve-prebuilt` |
| 单进程构建并运行 | `deveff.bat serve-single` | `bash scripts/deveff.sh serve-single` | `make build-frontend && SERVE_FRONTEND_DIST=true make backend` |
| 开发态双启 | `deveff.bat dev` | `bash scripts/deveff.sh dev` | `make dev` |
| 校验 Chrome SSO | `deveff.bat browser-login` | `bash scripts/deveff.sh browser-login` | `make browser-login` |
| 抓取脱敏快照 | `deveff.bat inspect-snapshot "<URL>"` | `bash scripts/deveff.sh inspect-snapshot "<URL>"` | `make inspect-snapshot URL="<URL>"` |
| 同步神兵 | `deveff.bat sync-shenbing` | `bash scripts/deveff.sh sync-shenbing` | `make sync-shenbing` |
| 检测 OpenCode ACP | `deveff.bat acp-check` | `bash scripts/deveff.sh acp-check` | `make acp-check` |
| Lint 与测试 | `deveff.bat lint && deveff.bat test` | `bash scripts/deveff.sh lint && bash scripts/deveff.sh test` | `make lint && make test` |
