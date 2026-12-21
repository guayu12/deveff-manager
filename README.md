# DevEff Manager（研发效能管理器 — Phase 1 本地优先 MVP）

面向 10–20 人研发团队的本地优先研发效能与排期工作台。一期如实定位为 **「组长单机维护 + 站会投屏 + 团队透明同步」**。**macOS 本地开发测试，Windows 10 x64 主机端无管理员权限运行（禁用 PowerShell，提供 CMD `deveff.bat` 与 Git Bash `scripts/deveff.sh` 双入口）**，零 Docker 依赖。

- **六阶段研发流程**。新建 → 技术方案评审中 → 研发中 → UAT测试中 → UAT验收中 → 完成。可以为交叉测试、代码评审、UAT测试和UAT验收快捷记录返工。
- **离线 Playwright MCP 采集（默认复用日常 Chrome）**：通过 `mcp>=2.0.0` 直启 `agent-browser-offline-kit/` 离线 `node` 入口并默认采用 `--extension` 复用当前已登录内网 SSO 的 Chrome Profile（一期正式支持 `playwright` 单一 Provider）。
- **零直连大模型，通过 ACP 对接本地 OpenCode**：站会日报、周报与月报的生成和润色统一走 **ACP 协议（JSON-RPC 2.0 over stdio）**对接 Windows 本地 `opencode acp`（运行在独立只读沙箱 `data/acp_sandbox/` 中）。

> **核心伦理硬护栏**：严禁生成公开的个人效能排行榜或末位淘汰榜单（包括 OpenCode AI 总结报告）。视图 A 个人卡片仅展示实时负荷与协同支援，不展示个人累计打回/负面质量计数；视图 B 个人四维校准底稿仅可信 `manager` 角色可见。

---

研发甘特图画到提测日，缺提测时继承版本封板日，进入 UAT 后释放人力。需求的计划上线日由顶部版本卡维护。神兵开始和提测日倒序时，导入保留需求并提示按卡号补正排期。

## 快速启动

### macOS 开发测试机
```bash
make setup
# 演示/开发可先灌入独立隔离的 Mock 演示库（data/deveff_mock.db，不污染真实业务库）
make seed-mock
make dev
```

### Windows 10 x64 主机端（无管理员权限，严禁 PowerShell）
- **使用 Windows CMD（`cmd.exe`）**：
  ```bat
  deveff.bat setup
  deveff.bat serve-single
  ```
- **纯离线/已预构建前端（跳过 `npm run build`）**：
  ```bat
  deveff.bat serve-prebuilt
  ```
- **或使用 Git Bash**：
  ```bash
  bash scripts/deveff.sh setup
  bash scripts/deveff.sh serve-prebuilt
  ```

> **Windows 重要说明**：`deveff.bat` 与 Windows Git Bash 下的 `scripts/deveff.sh` 已默认关闭 `uvicorn --reload`，保持 `ProactorEventLoop` 以确保 ACP 异步子进程正常启动；请将本仓库放在**本地磁盘短路径**（切勿放在网络盘或 OneDrive 同步目录，SQLite WAL 不兼容网络共享盘）。

---

## 对接公司内网神兵（默认复用日常 Chrome Profile）

本系统**严禁在任何配置或日志中保存明文内网账号密码或原始 Cookie**，默认使用 **`MCP_MODE=extension`** 直接复用当前日常已登录内网 SSO 的 Chrome Profile（无需关闭浏览器或新建独立 Profile）：

1. **在日常 Chrome 加载唯一主力扩展**：
   - 打开 `chrome://extensions`（开发者模式）→「加载已解压的扩展程序」→ 选择 `agent-browser-offline-kit/extensions/playwright-mcp-bridge-unpacked/`（固定 ID：`mmlmfjhmonkocbjadbfplnigmagldckm`）。
   - 同一标签页同一时刻仅启用 **1 个** `chrome.debugger` 扩展；在「扩展详情 → 网站访问权限」中收窄到公司内网神兵域名。
2. **配置 `backend/.env` 与字段映射**：
   - 填写 `SHENBING_BASE_URL`、`SHENBING_LIST_URL`、`MCP_ALLOWED_ORIGINS`（多域名可用逗号或分号，采集器传给 Playwright 时自动转分号），保持 `MCP_MODE=extension` 与 `MCP_BROWSER_PROVIDER=playwright`。
   - 复制模板：`copy backend\config\shenbing_selectors.example.yaml backend\config\shenbing_selectors.yaml` 并指向该文件。
3. **第 0 周只读探测与校验**：
   - `deveff.bat browser-login`（或 `make browser-login`）：验证当前 Chrome 会话已登录且未停留在 SSO 登录页。
   - `deveff.bat inspect-snapshot "https://<神兵列表页>"`：抓取脱敏 XHR 列表与无障碍树快照至 `data/snapshots/`（若命中 SSO 会直接返回 `AUTH_REQUIRED` 且不保存登录页）。
   - 更新 `shenbing_selectors.yaml` 后执行 `deveff.bat sync-shenbing` 或点击前端「同步神兵」。

神兵以可见 `#单号` 与本地账本关联，业务标题、正文和状态原样保留。同步先更新镜像，待合并队列由操作者确认后更新本地阶段、负责人、版本或排期。

备选模式仅在明确需要时切换：`MCP_MODE=cdp_endpoint`（附着 `127.0.0.1:9222`）或 `MCP_MODE=persistent_profile`（独立 `data/browser_profile/`）。

---

## 常用命令速查

| 操作 | macOS (`make`) | Windows CMD (`deveff.bat`) | Windows Git Bash |
| --- | --- | --- | --- |
| 初始化依赖与建库 | `make setup` | `deveff.bat setup` | `bash scripts/deveff.sh setup` |
| 执行 SQLite 迁移 | `make migrate` | `deveff.bat migrate` | `bash scripts/deveff.sh migrate` |
| 灌入隔离演示库 | `make seed-mock` | `deveff.bat seed-mock` | `bash scripts/deveff.sh seed-mock` |
| SQLite 在线一致性备份 | `make backup-db` | `deveff.bat backup-db` | `bash scripts/deveff.sh backup-db` |
| 单进程运行（预构建免编译） | `make serve-prebuilt` | `deveff.bat serve-prebuilt` | `bash scripts/deveff.sh serve-prebuilt` |
| 单进程构建并运行 | `make build-frontend && SERVE_FRONTEND_DIST=true make backend` | `deveff.bat serve-single` | `bash scripts/deveff.sh serve-single` |
| 开发态双启动 | `make dev` | `deveff.bat dev` | `bash scripts/deveff.sh dev` |
| 校验 Chrome SSO 登录态 | `make browser-login` | `deveff.bat browser-login` | `bash scripts/deveff.sh browser-login` |
| 抓取脱敏页面快照 | `make inspect-snapshot URL=...` | `deveff.bat inspect-snapshot URL` | `bash scripts/deveff.sh inspect-snapshot URL` |
| 触发真实神兵同步 | `make sync-shenbing` | `deveff.bat sync-shenbing` | `bash scripts/deveff.sh sync-shenbing` |
| 检测 OpenCode ACP 握手 | `make acp-check` | `deveff.bat acp-check` | `bash scripts/deveff.sh acp-check` |
| 全套静态检查与测试 | `make lint && make test` | `deveff.bat lint && deveff.bat test` | `bash scripts/deveff.sh lint && bash scripts/deveff.sh test` |

---

## 核心设计文档（Single Source of Truth）

- [docs/architecture.md](docs/architecture.md)：本地优先架构、12 张 SQLite WAL 表设计与二期迁往 PostgreSQL 路径
- [docs/mcp-shenbing-collection.md](docs/mcp-shenbing-collection.md)：离线 Playwright MCP `0.0.87` 契约、日常 Chrome 复用、脱敏规则与状态 Diff
- [docs/acp-opencode-and-windows.md](docs/acp-opencode-and-windows.md)：ACP 只读沙箱对接本地 OpenCode、周期增量日报、周报、月报与 Windows 无管理员运行手册
- [docs/metrics-and-gsm.md](docs/metrics-and-gsm.md) 介绍六阶段流转、工作日停滞、研发容量和 UAT 支持。
- [docs/difficulty-and-evaluation.md](docs/difficulty-and-evaluation.md)：五档难度评估（默认未评估）、四维个人校准底稿与反异化伦理护栏
- [docs/roadmap.md](docs/roadmap.md)：Phase 1 → Phase 1.5 → Phase 2 → Phase 3 演进路线图

## 多 Agent 协同说明

本仓库按 Google Antigravity、OpenAI Codex 与 Devin 通用规范配置：
- 根指令：`AGENTS.md`（子目录约束：`backend/AGENTS.md`、`frontend/AGENTS.md`）
- 扁平规则：`.agents/rules/`
- 开放技能：`.agents/skills/`
- 验证工作流：`.agents/workflows/mvp-verify.md`
