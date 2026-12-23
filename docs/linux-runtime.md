# DevEff Manager 运行与恢复

运行入口是 `scripts/deveff.sh`。安装与构建见[项目首页](../README.md)。脚本默认使用 `backend/.venv/bin/python`，也可用 `DEVEFF_PYTHON` 指定绝对路径。所有进程以当前用户运行。

## 目录与服务地址

`DEVEFF_STATE_DIR` 默认为仓库根目录。隔离验证请为每个实例指定新的绝对路径。该目录下的 `data/deveff-linux.db`、`run/`、`logs/` 和 `backups/` 分别保存 SQLite、进程记录、运行错误日志和在线备份。前端预构建目录默认为 `frontend/dist`，可用 `FRONTEND_DIST_DIR` 指定。

在运行目录的 `config/deveff.env` 配置服务，也可用 `DEVEFF_ENV_FILE` 选择配置文件。进程环境变量优先。默认地址与监听分别是 `DEVEFF_ORIGIN=http://127.0.0.1:8000` 和 `DEVEFF_BIND_HOST=127.0.0.1`。对其他机器开放时把前者改成浏览器实际打开的完整地址，后者改为对应监听地址。写请求的 Origin 必须匹配配置的协议、主机和端口。选用可信证书时设置 HTTPS 地址、`DEVEFF_TLS_CERT` 和 `DEVEFF_TLS_KEY`，应用直接提供 TLS。HTTP 内网直连时，登录凭据与会话按 HTTP 传输。

`DATABASE_URL` 可指向独立的本地磁盘 SQLite 文件。使用 `sqlite:////绝对路径/deveff-linux.db`。初始化从空库开始。已有的同版账号库可重复执行 `init`。正式实例使用 `DEVEFF_ENV=production`，接口文档关闭。

## 初始化和启停

1. 在交互终端运行 `./scripts/deveff.sh init`。空库应用迁移并创建 `admin`，初始口令只显示一次。使用本次口令登录，从账号管理创建成员。
2. 运行 `./scripts/deveff.sh start`，再用 `./scripts/deveff.sh status` 核对本次进程。访问工作台地址，或从 `/api/v1/health` 核对存活。脚本启动单 worker，将输入与启动终端解耦。服务仅记录运行日志。
3. 运行 `./scripts/deveff.sh stop` 向本次实例发送 SIGTERM。重启用同一路径依次执行 stop 和 start。

## 在线备份和独立恢复

执行 `./scripts/deveff.sh backup-db`。也可附加一个尚不存在的绝对目标文件路径。备份完成完整性与外键检查后才发布文件。包含账号、会话和匿名答卷的数据库备份应放在受当前用户权限保护的目录。

恢复验证时先建独立运行目录，复制备份到其 `data/deveff-linux.db`。在启动恢复实例前，仅对恢复副本执行 `DELETE FROM sessions`，让恢复实例重新登录。依次检查完整性、外键、需求、镜像、合并候选、需求事件与 DevEx 汇总，再用独立端口启动并验证登录和视图。SQLite 文件处于运行状态时，使用在线备份命令获取一致性副本。

七天会话固定到期。个人改密、管理员重设密码、变更角色或停用账号会撤销该账号全部会话。退出当前浏览器只撤销当次会话。
