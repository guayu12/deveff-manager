# 神兵全量推送与人工合并

服务端接受固定 ID 的 Chrome 扩展提交的单项目全量列表。请求由扩展使用工作台的登录会话发起，账号必须为管理员。普通工作台接口沿用网页 Origin。工作台显示最近尝试与最近成功，待合并内容由管理员进入队列处理。网页保持只读的同步状态入口。

## 服务端配置

`SHENBING_SELECTORS_FILE` 指向服务端独立运行目录内的选择器 YAML。允许绝对路径，或相对 `DEVEFF_STATE_DIR` 的相对路径。请保管在源码目录外。扩展配置中使用相同的 `scope_id`。YAML 可在根设置 `scope_id`，省略时使用项目编号。

`extraction.strategy_order` 包含 `api_fetch`。列表需要非空 endpoint、固定 `project_id`、`full_project_scope: true` 和 `include_completed: true`。省略 `enabled` 时按启用处理，显式 `false` 禁用。服务端按同份文档的字段映射、完成标志和自定义字段配置生成投影。

列表取数优先使用非空的 `params`，缺省或为空时使用 `extra_query_params`，两者均为空时使用空对象。完成项补丁优先取 `completed_extra_params`，其次是 `include_completed_params`。对象和以 JSON 编码的对象逐层合并，补丁只覆盖同名值，保留同层其他条件。数组和标量按值替换。服务端检查合并后的有效参数以及 endpoint 查询参数。空规则可用，完成项开关必须启用。任何剩余的局部规则或无法确认含义的非空过滤条件均返回 409。

动态配置需给出归属字段、类型字段、可信类型和时间映射。可使用结构化阶段字段或流转文本映射。可选的 `duration_regex` 将首个捕获组写入时长，配置时至少要有一个捕获组。示例为 `hold\[(\d+)\]`。配置无捕获组时返回 409 `SELECTOR_CONFIG_INVALID`。[虚构配置样例](../backend/tests/fixtures/shenbing_push.yaml)也用于本地回归。

## Chrome 扩展安装与使用

通用扩展目录为 [chrome-extension](../chrome-extension)。它只含开发者公钥，默认不配置神兵来源。创建现场专用安装目录时，使用现有私有选择器 YAML 和已安装本项目依赖的 Python。从仓库的 `backend` 目录执行以下命令，`--output` 指向源码目录外尚未创建的目录。已有 `target.entry_url` 时无需传入 `--source-entry`。生成器读取原 YAML，不修改原件，仅复制取数所需站点和请求配置。

```cmd
python -m app.shenbing.extension_config --selectors "..\..\isolated\private-selectors.yaml" --output "..\..\isolated\deveff-chrome"
```

1. 在 Chrome 的扩展程序管理页开启开发者模式，选择「加载已解压的扩展程序」，选中刚生成的专用目录。核对扩展 ID 是 `meimmnfcghmcbfgkjfapaakaaeekkcjg`。保管专用目录，其中的 `site.json` 仅供本机安装。
2. 打开扩展，输入工作台的 HTTP 或 HTTPS 地址，可带端口和末尾斜线。点击「保存」并批准选中的工作台和神兵站点。若授权提示使弹窗关闭，再打开扩展即可看到已保存地址。授权拒绝时保留原地址。
3. 点「打开看板」进入新标签，登录工作台。经理可点「立即同步」，扩展也按工作台给出的北京时间 09:00、13:20、15:30 触发。扩展显示最近尝试、最近成功和下一时点。看板上的服务端同步状态约每 30 秒刷新。
4. 神兵登录过期时，完成平常的神兵登录，再手动触发或等待后台检查。工作台登录过期时，从「打开看板」登录后同样可恢复。办公 Chrome 休眠时，恢复后只查当天最近到期批次。连接中断通常在约五分钟后再次检查。
5. 字段映射更新后，下一轮推送从服务端取得新投影，已有安装无需重载。神兵站点、项目、接口或实际请求参数有变更时，用对应 YAML 生成新的专用目录，并更新本机安装。

工作台通过 `GET /api/v1/sync/status` 显示最近尝试、最近成功、到期批次是否已收到及下一时点。办公网断开时，扩展提示连接失败，工作台只显示服务端已掌握的状态。

## 扩展集成接口

路径前缀为 `/api/v1/sync/push`，扩展来源为 `chrome-extension://meimmnfcghmcbfgkjfapaakaaeekkcjg`。三个接口均使用原生 POST 和 `application/json`，由 Chrome 提供 `Origin`。工作台统一检查固定扩展来源和 manager 会话，三个接口响应均禁止缓存。

| 接口 | 约定 |
| --- | --- |
| `POST /context` | 请求体传 `scope_id` 及可选的 `pending_key`。仅查询管理员账号 ID、固定项目、含完成标记、投影 `field_keys`、项目当前 `base_rev`、北京时间的最新到期时点和下一时点，以及对应批次回执、最近一次尝试和最近一次成功。没有当天到期时点时 `due_at` 和当前回执为 null。 |
| `POST /activity-plan` | 提交 `scope_id`、`base_rev`、`batch` 和 `list_pages`。返回候补动态目标 `targets` 和 `activity_max_pages`。每轮默认 20 项，先选未尝试目标，再按失败时间补采。同一观察已核过的有效空结果也会跳过。 |
| `POST /api/v1/sync/push` | 数据提交复用计划载荷，必须带逐目标 `activities` 数组。计划无目标时传 `[]`。成功返回 `run_id`、状态、计数、完成时间和 `replayed`。纯结果上报提交 `scope_id`、`base_rev`、`batch`、`error_code`。过期或已经入账的失败上报返回 `{"ignored":true}`。 |

定时 `batch` 示例为 `{"due_at":"2026-12-23T13:20:00+08:00"}`。北京时间每天 09:00、13:20、15:30，恢复时只补当天最近到期批次。手动示例为 `{"manual_id":"c862e2d7-3c17-4e35-bf6d-5d7741b1025a"}`。这两个字段互斥。丢回执时将 `scheduled/<due_at>` 或 `manual/<manual_id>` 原样作为 context JSON 的 `pending_key` 查询。新批次的项目版本或定时时点过期时收到 409 `STALE_BATCH`，重查 context 后重采。相同已入账批次返回原回执。

手动批次的计划、数据提交及纯结果上报都带顶层 `expected_account_id`，取自发起时 context 的 `account_id`。同一 UUID 续传时沿用原发起账号。服务端按请求当时的工作台会话核对账号并据此记账。中途换号返回 409 `PUSH_ACCOUNT_CHANGED`，扩展结束并清除旧批次。新账号可主动发起新 UUID。定时批次省略该字段。

页对象含 `page`、`page_size`、`total`、`rows`，页从 1 开始，页大小按配置。列表总数、每页条数、项目、可见号与内部 ID 必须一致且完整。每项动态结果都带 `external_id`、`source_internal_id` 和 `pages`。读取失败传 `pages: []` 和 `error_code: "ACTIVITY_FETCH_FAILED"`，下一轮仍可补采。真正的空动态提交完整第 1 页、`total: 0`、`rows: []`，会记录已检查水位。分页前缀只有证实本次所观察的阶段流转且已越过该流转时间时才计为已核过。完全查完但没有流转，也可记为已检查。动态归属或目标集合不匹配时拒绝整批。

示例行使用虚构键。实际投影保留 context 中的 `field_keys.list`、`field_keys.activity` 及 `custom` 指定的集合、名称和值键。需要主责备选或新增映射时，由同份 YAML 返回更新后的业务子路径。服务端再次投影收到的行。

```json
{
  "scope_id": "sample-whole-project",
  "base_rev": 0,
  "expected_account_id": 1,
  "batch": {"manual_id": "c862e2d7-3c17-4e35-bf6d-5d7741b1025a"},
  "list_pages": [{
    "page": 1, "page_size": 2, "total": 1,
    "rows": [{"number": 101, "key": 10101, "scope": {"key": 9901},
      "caption": "合成业务标题", "phase": {"label": "研发中"},
      "customValues": [{"label": "estimate", "value": "2.5"}]}]
  }]
}
```

对这个计划，有效空动态示例为 `{"external_id":"#101","source_internal_id":"10101","pages":[{"page":1,"page_size":2,"total":0,"rows":[]}]}`。若读取失败，示例为 `{"external_id":"#101","source_internal_id":"10101","pages":[],"error_code":"ACTIVITY_FETCH_FAILED"}`。扩展把实际结果放进最终提交的 `activities` 数组。实际请求与断言见[协议用例](../backend/tests/test_push.py)。

## 结果处理

- `success` 与 `partial` 入账并结束本批。只有完整且阶段全部可映射的 `success` 才能标记缺失。普通动态失败计入待补采数量，列表仍可成功。
- 动态待补采沿用同步栏提示与后续批次的补采顺序。合并队列依据业务差异、阶段映射及完成或归档状态生成。选择维持本地后，动态失败或补采成功不会重新提示同一业务差异。采用阶段时，只有唯一可信且早于本地阶段记录的源动态可自动判为纠偏。
- 阶段未映射时返回 `partial`，列表原值入镜像，工作台阶段不变。修正映射后手动重采或等待下次计划。待核项可以手工关联到本地任务，采用镜像字段须先修正映射。
- 列表读取中断或神兵认证失效时，由扩展上报一次。神兵认证失败使用 `SHENBING_AUTH_REQUIRED`。工作台 401 需重新登录，403 需检查权限或来源。收到 `SCOPE_MISMATCH` 时修正作用域配置。失败和空批次均不写镜像。
- 镜像、候选和有效回执在一个数据库事务写入。人工采用仍核对决策标识与本地需求行版本，任一项过期则整批回滚。迟到的历史流转只追加证据，已确认的实际上线日和行版本保持。

### 422 处理

| 分支 | 响应与处理 |
| --- | --- |
| 计划业务 422 | 计划校验列表失败，返回 `{"detail":{"code":"EMPTY_LIST"}}` 等业务码。计划只读。扩展按该业务码向最终提交接口上报一次。 |
| 最终业务 422 | 返回 `detail.code` 和 `detail.run_id`，服务端已登记本次结果。扩展只用同记录号的摘要补充错误时间，无需再上报。当前定时是否收到由相应时点的回执决定。 |
| 请求结构 422 | `detail` 是校验项数组，本次未登记。修正请求结构后再提交。数据提交省略整个 `activities` 或任一动态项省略 `pages` 均属于此分支。 |
