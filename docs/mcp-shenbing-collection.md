# MCP 浏览器采集神兵数据方案与接入指南

> 本文档定义基于 Python `mcp>=2.0.0` 与离线套件 `@playwright/mcp@0.0.87` 采集公司内网神兵数据的真实工具契约、日常 Chrome Profile 复用、统一脱敏边界与状态 Diff 机制。

---

## 1. 神兵采集与双账本

Playwright MCP 复用日常 Chrome 的 SSO 会话。采集依次尝试同源 API、XHR 响应体和 DOM，并将观察行写入神兵镜像。工作台的本地实际阶段与计划由操作者确认合入。显式诊断快照用于定位采集问题。

两套账本按可见 `#单号` 关联。内部 `source_internal_id` 仅用于动态接口。同号的两个非空项目冲突时中止该批更新，重复返回的单号会显式报告。

> **一期 Provider 边界**：`MCP_BROWSER_PROVIDER` 仅正式支持并验证 `playwright`；切换为 `browser-mcp` / `opencode-browse` / `chrome-devtools` 将显式抛出 `NotImplementedError`，避免用错误的工具名静默失败。

---

## 2. Python MCP SDK (`mcp>=2.0.0`) 编码规范

1. **单一 asyncio 任务生命周期**：`async with Client(params, read_timeout_seconds=...) as client:` 必须在同一任务内开启和关闭。
2. **显式检查 `is_error`**：每次 `call_tool` 后必须检查 `if getattr(result, "is_error", None) is True:`，读取 `snake_case` 字段（`result.content`、`result.structured_content`）。
3. **AnyIO `ExceptionGroup` 防踩坑**：**严禁**在 `async with Client(...)` 内部直接抛出 `AuthRequiredError`（否则 `mcp==2.3.0` 退出 TaskGroup 时会将其包装为嵌套 `ExceptionGroup` 导致状态误判为 `failed`）。采集器先记录 `auth_error`，正常退出 `async with` 后再抛出，且 `sync_runner.py` 提供递归 `unwrap_auth_required()` 双重保险。
4. **未来自建 MCP Server**：必须使用 `from mcp.server.mcpserver import MCPServer`（v2 已移除 `FastMCP`）。

---

## 3. Windows 离线工具包与「复用当前 Chrome Profile」接入规范

本地根目录配套已 gitignore 的 `agent-browser-offline-kit/`（**严禁提交或扫描**）。

### 3.1 默认接入：复用当前日常 Chrome Profile（`MCP_MODE=extension`）
不要要求用户关闭日常 Chrome 或新建独立 `--user-data-dir` Profile：
1. 在日常 Chrome 打开 `chrome://extensions`（开发者模式），仅加载并启用 **1 个** 主力扩展：
   `agent-browser-offline-kit/extensions/playwright-mcp-bridge-unpacked/`（v0.7.0，固定 ID：`mmlmfjhmonkocbjadbfplnigmagldckm`）。
2. 在「扩展详情 → 网站访问权限」中收窄到公司内网神兵域名（如需 SSO 跳转可按需包含 SSO 域）。
3. 同一标签页同一时刻只允许挂载 **1 个** `chrome.debugger` 扩展，避免与其他调试扩展或 DevTools 抢占断连。
4. `backend/.env` 配置 `MCP_MODE=extension`；如活跃 Profile 非 `Default`（查 `chrome://version`），配置 `MCP_PROFILE_DIR_NAME`；可选环境变量 `PLAYWRIGHT_MCP_EXTENSION_TOKEN` 免重复弹窗（建议优先进程环境注入而非长期落盘）。

### 3.2 离线启动方式（方式 A：直接 `node` 启动真实 JS 入口）
**严禁调用 `runtime/node_modules/.bin/*` 符号链接**（macOS 打包生成，在无管理员权限的 Windows 上无法执行）。`mcp_client.py` 固定启动：
```text
node <KIT_ROOT>\offline-packages\runtime\node_modules\@playwright\mcp\cli.js \
  --extension --background \
  --allowed-origins "https://tracker.example.test;https://sso.example.test" \
  --codegen none --snapshot-mode none \
  --redact-url-params "token,access_token,code,ticket,session,auth,key,password,secret"
```
- 子进程仅继承最小环境白名单 + `PYTHONUTF8=1` + `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1` + `OPENCODE_BROWSER_AUTO_UPDATE=off`（不透传完整父进程环境）。
- **关于 `--allowed-origins` 重要说明**：Playwright MCP v0.0.87 使用**分号 `;`** 分隔多域名（`.env` 中逗号/分号均可，代码自动转换）；且官方文档明确说明 `--allowed-origins` **不构成独立安全边界也不约束重定向**，因此采集器在空 allowlist 时拒绝启动，并在每次 `browser_navigate` 后独立校验实际页面 `origin` 与 SSO 规则。

### 3.3 已验证的 `@playwright/mcp@0.0.87` 真实工具契约
- 启动后自动调用 `list_tools()` 校验必备工具存在；严禁调用 `browser_run_code_unsafe`。
- **响应解析**：`@playwright/mcp@0.0.87` 返回 `### Result ...` Markdown 文本（不返回 `structuredContent`），`mcp_client.py` 先切出 `### Result` 小节并按最早出现的 `[` / `{` 顺序用 `JSONDecoder.raw_decode` 解析，防止单元素 JSON 数组被截断。
- **XHR 抓取**：
  - `browser_network_requests` 必传 `{"static": false}`（按行解析 `^\s*(\d+)\.\s+\[[A-Z]+\]\s+(\S+)` 取得 1 起整数序号）；
  - `browser_network_request` 传 `{"index": n, "part": "response-body"}`——**仅拉取响应体，绝不拉取含 Authorization/Cookie 的请求头**；
  - 遍历并聚合去重全部匹配 XHR 响应，结合 `data.total` 检查分页截断（若拉取不全或存在未映射状态，标记 `status="partial"`）。
- **只读 DOM 提取**：`browser_evaluate` 传 `{"function": "...", "format": "json"}`。
- **兜底快照**：若 API、XHR 与 DOM 均未提取到有效需求，标记 `status="empty"`（**绝不标为 `success`**）。

---

### 3.4 页面内同源分页采集

`api_fetch` 可配置为首选策略，`target.entry_url` 用于初始化同源上下文，未配置时使用列表 URL。采集调用 `browser_evaluate` 运行页面原生 `fetch`，浏览器自行附带同源会话。页面来源和请求目标均经过同源校验，认证重定向、401、403 或 HTML 响应触发 `AUTH_REQUIRED`。


将受控的私有选择器安装为 `backend/config/shenbing_selectors.yaml`。在本机环境中填写
`SHENBING_BASE_URL`、`SHENBING_LIST_URL` 和 `MCP_ALLOWED_ORIGINS`，需要覆盖时设置
`SHENBING_SELECTORS_FILE`。日常 Chrome 登录后先运行 `browser-login`，交互式授权至少等待
120 秒，然后执行 `sync-shenbing`。`browser-login` 保留 MCP 子进程的启动诊断，应用生成的错误摘要仍会脱敏。

列表路径、分页键、请求参数、默认及完成项过滤都由私有配置声明。额外参数递归合并到默认参数，标量和列表由额外值替换。仅在确认查询覆盖整个项目后设置 `full_project_scope: true`。采集成功、分页总数稳定并等于唯一单号数、包含完成项且所有条目匹配配置的项目时，才允许标记缺失。

同步状态返回生效选择器的文件名和 `api_fetch.include_completed` 布尔值。未配置时「按配置」默认仅未完成，界面显示当前范围。

自定义字段集合、主开发者选择、状态及终态字段由配置映射。动态接口的类型字段、实体字段、
已信任事件类型、状态变化及耗时表达式均由私有配置声明。无时区的时间按 `Asia/Shanghai`
转为 UTC。同秒同流转优先保留带停留时长的记录。明确流转但日期无效时保留待补采状态。

使用 `api_fetch` 时打开一个新标签后导航。采集在导航后检查 SSO 和域名白名单，接受同源页面追加的查询参数或 SPA 路由片段。采集会话保留已有浏览器标签。


## 4. 统一脱敏边界与 SSO 熔断

- 业务标题、摘要、状态、编号等字段原样保留。浏览器 Cookie、Authorization 请求头和登录密码不得主动读取或持久化。
- 应用生成的日志、诊断文本与配置 URL 经 `backend/app/core/redaction.py` 清理认证字段、扩展令牌和 URL 查询参数。结构化载荷过滤明确的凭据键。
- `MCP_SAVE_RAW_SNAPSHOT` 默认关闭，排障时可显式启用诊断快照。
- `collect()`、`inspect_snapshot()` 与 `browser-login` 共用统一 SSO 校验；命中 SSO 登录页立即中止并返回 `AUTH_REQUIRED`（CLI 退出码 2），绝不保存登录页快照。

---

## 5. 身份归一与字段归属规则

1. **禁止同名强身份错并（`identity.py`）**：
   - 优先匹配 `shenbing_account` → `employee_id` → `git_emails`；
   - 若提供了强账号/工号但未命中，**绝不按姓名合并到已有同名人员**；
   - 仅凭姓名匹配时仅在库中存在唯一同名人员时复用，否则新建 `identity_confidence="pending_review"` 记录；绝不伪造 `@corp.example.com` 邮箱。
2. **本地排期字段归属保护（`stage_diff_service.py`）**：
   - 在工作台抽屉手工调整过排期或评审人/交测人后自动置 `local_schedule_override=true`，后续神兵同步不再覆盖已设置的本地排期与协作人；只有人工选择合入时才改变本地计划，且永久保留首次计划日期基线 `initial_planned_*_date`。
   - 单条或批量新导入遇到倒序计划日期时，跳过本地两项计划日期，保留源日期并显示卡号和原因。源日期合法后恢复差异比对。神兵计划上线日不参与本地排期冲突，需求跟随版本上线日。手工排期与显式采纳日期仍严格校验。
3. **最长匹配优先状态映射**：先精确匹配，再按映射键长度降序匹配，彻底避免「UAT测试中」误落研发中；API/XHR 的未映射状态保留在镜像并计入 `unmapped_count`，本地实绩不会因此流转。
   - UAT测试中映射至 `uat_test`，与本地 `uat_acceptance` 相容。生产部署中、生产验收中和完成精确映射至 `completed`。未完成不按完成处理。
