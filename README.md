# DevEff Manager · Linux 服务端

面向 10–20 人研发团队的排期与效能工作台。工作台保留六阶段需求、版本治理、需求时间线、UAT 支持、团队复盘、管理者个人校准和季度匿名 DevEx。前端和 API 从同一服务地址访问，使用本地盘上的 SQLite WAL。

## macOS 本地启动

在仓库根目录安装依赖并预构建前端。

```sh
make setup
make build
export DEVEFF_STATE_DIR="$(mktemp -d)"
./scripts/deveff.sh init
./scripts/deveff.sh start
./scripts/deveff.sh status
```

打开 <http://127.0.0.1:8000>，使用初始化终端一次显示的 `admin` 口令登录。重复执行 `init` 保留现有账号。需要更换端口或启用 HTTPS 时，按[运行与恢复手册](docs/linux-runtime.md)设置地址。使用 `./scripts/deveff.sh stop` 停止当前实例，使用 `./scripts/deveff.sh backup-db` 创建在线一致性备份。独立实例使用各自的运行目录和端口。

## 日常使用

- **成员**可查看工作台、需求、排期、同步状态和团队报告，可导出团队 Markdown 和提交匿名问卷。
- **管理员**还可以维护账号、修改业务、处理待合并项、查看镜像和导出单人成员的一对一底稿。
- 两角色均可在个人菜单中修改本人密码和退出。角色变更、停用和重设密码会撤销该账号的现有会话。
- 工作台展示最近同步尝试和最近成功。服务端接受已登记的扩展推送，合并由管理员确认。阶段事件保留历史。扩展安装及现场集成随对应阶段交付。
- 个人工作负荷卡仅展示当前动手、跨版本和协作负荷。个人底稿仅供一对一校准。问卷按维度达到五份才展示聚合和建议。

## Linux 发布和运维

常规发布交付应用 ZIP，复用匹配的 Linux aarch64 共享环境。新装或依赖变化时单独准备离线环境，办公室扩展独立交付。部署账号可在实例根目录直接执行 `./deveff start|stop|restart|status|backup-db`。分包构建、目录、迁移与回退见[运行与发布手册](docs/linux-runtime.md)。

## 开发和文档

执行 `make lint`、`make test`、`make build`。后端测试各用临时 SQLite 库，前端测试使用合成数据。

- [运行与备份恢复](docs/linux-runtime.md)
- [架构与数据边界](docs/architecture.md)
- [神兵推送接口与人工合并](docs/shenbing-push.md)
- [流程、负荷和匿名指标](docs/metrics-and-gsm.md)
- [难度评估与校准](docs/difficulty-and-evaluation.md)
- [首版路线](docs/roadmap.md)
