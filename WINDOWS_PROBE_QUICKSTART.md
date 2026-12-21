# Windows 10 x64 环境探路

使用普通用户权限。把 ZIP 解压到短路径，例如在文件资源管理器中解压到
`%LOCALAPPDATA%\d`，使主脚本位于 `%LOCALAPPDATA%\d\deveff\deveff.bat`。
准备用户态 CPython 3.11 或 3.12 x64。页面探路另需已登录内网的 Chrome 和可用的
Node.js，ACP 握手另需用户态 OpenCode。解压包内的 Node 模块由本机 Node 加载。

## 解压部署包

在普通 CMD 里切换到 ZIP 所在目录，运行 Windows 自带的解压程序：

```bat
"%SystemRoot%\System32\tar.exe" -xf deveff-windows-probe-bundle-20261217.zip
```

Git Bash 中调用同一个 Windows 程序，例如 `/c/Windows/System32/tar.exe -xf <zip>`。
Git Bash 自带的 GNU `tar` 无法解开这个 ZIP。

## 安装和启动

CMD 中进入解压目录后执行

```bat
cd /d "%LOCALAPPDATA%\d\deveff"
deveff.bat setup-offline
deveff.bat probe-env
deveff.bat serve-prebuilt
```

使用 Git Bash 时，在解压的 `deveff` 目录中执行

```bash
bash scripts/deveff.sh setup-offline
bash scripts/deveff.sh probe-env
bash scripts/deveff.sh serve-prebuilt
```

`setup-offline` 创建 `backend/.venv`，从匹配 Python 版本的 wheels 安装运行时依赖，
初始化缺失的 `backend/.env` 并迁移 SQLite。浏览器访问 `http://127.0.0.1:8000`，
同时确认 `/api/v1/health` 返回正常。按 Ctrl+C 停止服务。
查看 `data/probe_env_report.md` 和 `data/probe_env_report.json`。
诊断命令正常退出表示报告已生成，逐项确认工具、MCP、端口、SQLite 和 ACP 状态。
该报告包含本机用户名、路径和 IP，回传前删去无需共享的字段。

## Chrome 与 Playwright MCP

1. 在日常已登录 Chrome Profile 中打开 `chrome://extensions`，开启开发者模式，加载已解压的
   `agent-browser-offline-kit/extensions/playwright-mcp-bridge-unpacked`。
   核对扩展 ID `mmlmfjhmonkocbjadbfplnigmagldckm`。
   将站点访问权限限定为内网域名，同一标签页只启用一个使用 `chrome.debugger` 的扩展。
2. 使用本地编辑器更新 `backend/.env`。设 `MCP_MODE=extension`、
   `MCP_LAUNCH_STRATEGY=offline_kit`，填入现场的 `SHENBING_BASE_URL`、
   `SHENBING_LIST_URL`、`MCP_ALLOWED_ORIGINS` 和扩展连接所需的本地 token。
   若 Node 未加入 PATH，在 `MCP_NODE_COMMAND` 填用户态可执行文件路径。
3. 执行 `deveff.bat browser-login` 和 `deveff.bat inspect-snapshot`，
   或执行 `bash scripts/deveff.sh browser-login` 和 `bash scripts/deveff.sh inspect-snapshot`。
   遇到 `AUTH_REQUIRED` 后，在同一 Chrome Profile 中恢复内网登录态再复测。
   从 `data/snapshots/` 提取脱敏证据。

### 安装私有来源配置

在执行迁移前，将现场受控交付的选择器复制到本机私有路径。先核对目标文件是否已存在，保留现有配置的备份。

    copy /-Y "<PRIVATE_SELECTORS_FILE>" backend\config\shenbing_selectors.yaml

在本机 `backend/.env` 设置 `SHENBING_BASE_URL`、`SHENBING_LIST_URL` 和
`MCP_ALLOWED_ORIGINS`。实际值来自现场清单，同源地址示例为 `https://tracker.example.test`。
启动沿用平时登录的 Chrome Profile。先执行 `deveff.bat browser-login`，再用 `deveff.bat sync-shenbing`。
诊断中的选择器和项目范围按现场清单核对。公开包只提供通用模板，缺少私有配置时可运行 mock 工作台。


## OpenCode ACP

将 `backend/.env` 中的 `ACP_MODE` 设为 `opencode_acp`。如 OpenCode 未加入 PATH，
用 `ACP_OPENCODE_COMMAND` 指定用户态可执行文件路径。运行 `deveff.bat acp-check`
或 `bash scripts/deveff.sh acp-check`，以 `mode=opencode_acp`、
`reachable=true`、`protocol_version=1` 确认 initialize 握手。初始 `mock_acp`
用于本地模拟。保留现场命令退出码和脱敏后的结果，供 TASK-002 验收。


## 更新已有离线部署

增量包 `deveff-windows-delta-<日期>.zip` 复用已验收的 Windows venv、离线 wheels 与 Playwright 套件。
在普通 CMD 停止服务后，执行 `deveff.bat backup-db`。从旧探路版本切换到
`deveff-windows-delta-20261221.zip` 时，确认待清理的数据库均为测试数据并保留备份，
再清空旧测试 `data/*.db*`（包括 SQLite 的 WAL 和 SHM 文件）与旧
`backend/alembic/versions/*.py`。即使旧库也显示 `20261218_0001`，仍需按以下步骤解压增量包，
再执行 `migrate` 创建新库。

切换到 `deveff` 的父目录，
使用 Windows `tar.exe -xf` 解压增量包覆盖代码；然后进入 `deveff`，
执行 `deveff.bat migrate`，完成后运行 `deveff.bat serve-prebuilt`。Git Bash 可通过
`bash scripts/deveff.sh` 执行相同命令。更新后首页可打开待合并队列及本地任务创建弹窗。

升级前用发布方提供的 SHA-256 核对 ZIP，并保留当前部署目录和在线备份。增量包按文件覆盖，
部署目录中可能留有旧版本的文件。迁移前先确认目标为普通目录且服务已停。
升级后的端点由新代码定义，ACP 页面仅提供周期报告。

需要回退时，恢复同一版本的应用目录和配套数据库备份。
