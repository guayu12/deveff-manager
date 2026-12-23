# Linux 工作台架构

React 预构建前端、FastAPI API 和 SQLite 由单个服务进程提供。生产模式静态入口只提供首页、站标和构建资源。HTTP 健康接口只返回存活状态。普通网页写请求精确匹配配置的工作台 Origin。

## 数据与角色

| 对象 | 用途 |
| --- | --- |
| `accounts`、`sessions` | 独立工作台账号，包含 member / manager、启停、加盐口令校验值、会话摘要和到期时间 |
| `users_identity_map`、`versions`、`requirements` | 业务人员、版本、工作台需求及本地排期 |
| `shenbing_mirror_items`、`sync_runs`、`sync_merge_candidates` | 源侧镜像、同步结果和待管理员处理项 |
| `requirement_stage_events`、`defects`、`deployments` | 只追加阶段事件、缺陷与部署事实 |
| `collaboration_credits`、`uat_support_items` | 协作贡献信号和 UAT 支持 |
| `devex_pulse_responses` | 匿名季度、维度、评分、建议和北京日期 |

会话用 HttpOnly、SameSite=Lax Cookie。服务端查询会话和账号决定角色。鉴权读使用独立短会话，业务写入先取 SQLite `BEGIN IMMEDIATE`，再在同一事务内复核权限。设置密码时在线程中计算口令校验值，写锁内复核状态及已验证凭据。底稿与业务响应禁止浏览器缓存。退出、换号或失权会取消旧请求并清理上一会话的查询缓存。

## 账本与工作流

工作台与神兵镜像按可见 `#单号` 建立关联。跨项目撞号会中止该批更新。来源内部 ID 供动态查询使用。纯解析保留源字段映射、未知阶段待核和有效流转归一化。扩展推送通过 [三步协议](shenbing-push.md)更新镜像及候选。完整列表才入账，业务字段由管理员确认后采用。

管理员处理新增、字段冲突和来源缺失。维持本地决定绑定镜像状态，来源变动后可重新出现。批量操作按候选、镜像修订与工作台版本号复核，任一条过期则整批回滚。导入遇到倒序来源日期时保留镜像原值并跳过两项本地计划日期。手工填写和确认采用遵守日期约束。

事件表记录源发生时间、本地观察时间和生效时间。逆向移动形成打回事件。工作台在 UAT 释放开发容量。个人卡只展示在手与协作负荷，团队报告保持团队、版本和需求粒度。个人校准由管理员查看并可单独导出。

## 存储与备份

`20261218_0001` 是唯一初始迁移。SQLAlchemy 使用通用列类型。SQLite 默认 WAL、外键开启、忙等待 5 秒。事件的父表外键限制删除，ORM 拒绝更新或删除事件。匿名表只存提交日期。在线备份使用 SQLite Online Backup API；恢复步骤见[运行与恢复](linux-runtime.md)。
