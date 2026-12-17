# 八阶段研发效能指标体系与反异化口径基线

> 本文档为 DevEff Manager 的**唯一业务口径基线**：统一定义精确 8 阶段流程、状态转移矩阵、分阶段工作日停滞、动手 WIP 与协同负荷、UAT 支持工作项及反异化边界。代码实现、测试用例与 AI 报告均严格对齐本基线。

---

## 1. 方法论骨架与一期聚焦

本系统参考 Google GSM、Flow Framework、阿里 2-1-1 节奏、DORA 部署返工率与 Worktile 混合折算思想，但**一期严守小团队（10–20 人、月均 10–40 需求）实用边界**：
- **一期正式生效**：版本推进与高优缺陷风险、分阶段工作日停滞与外部阻塞、个人动手 WIP + 协同/UAT 负荷、未来 2–4 周真实排期与待排期区、按周期真实增量的周报模板。
- **延后至 Phase 2 验收（表结构预留）**：DORA 部署返工率 $R = U / D$（待具备完整生产部署流水后启用）、全量缺陷深度分析、流效率等待热力图、AI 月报深度趋势。
- **延后至 Phase 3**：管理者个人四维校准底稿、匿名 DevEx 调查。

---

## 2. 精确八阶段研发流程与状态转移矩阵

严格顺序：
`clarification` → `development` → `self_test` → `cross_test` → `code_review` → `code_review_fix` → `uat_test` → `prd_release`

| 序号 | 阶段标识 | 中文名 | 阶段分类 | 工作日停滞阈值 |
| --- | --- | --- | --- | --- |
| 0 | `clarification` | 需求澄清 | 等外部确认 | `5` 工作日 |
| 1 | `development` | 开发 | **动手执行 (WIP)** | 按难度：`XS=1d / S=2d / M=5d / L/XL=10d / 未评估=3d`（或超计划提测日） |
| 2 | `self_test` | 开发自测 | **动手执行 (WIP)** | `2` 工作日 |
| 3 | `cross_test` | 交叉测试 | 排队协同 | `2` 工作日 |
| 4 | `code_review` | 代码评审 | 排队协同 | `2` 工作日 |
| 5 | `code_review_fix` | 代码评审修改 | **动手执行 (WIP)** | `2` 工作日 |
| 6 | `uat_test` | UAT 测试 | 等外部验收 | `5` 工作日 |
| 7 | `prd_release` | 生产上线 | 发布/收尾 | 不触发停滞告警（以 `actual_release_date` 区分待上线与已上线） |

### 统一状态转移与返工口径（`stage_diff_service.classify_stage_transition`）
1. **同阶段不变**：`noop`，保持原 `stage_entered_at` 不变，不追加事件。
2. **任意向前流转（`to_index > from_index`）**：`forward`（追加 `exit` + `enter`）。
   - `code_review → code_review_fix` 属于正常工程前进，**绝不计为返工**；
   - 因同步间隔跨越阶段（如 `cross_test → code_review_fix`）属于向前观察，**绝不误判为打回**；
   - 正向离开 `cross_test` 或 `code_review` 时，自动给对应协作人记录可追溯的 `collaboration_credits`（`source_type='stage_event'`）。
3. **评审修改后回归验证（`code_review_fix → cross_test` 且勾选 `needs_regression=true`）**：记为独立的 `event_type='regression'`，**不计入打回次数或重复打回告警**。
4. **其余向后回退（`to_index < from_index`）**：记为 `event_type='reopen'` 并 `reopen_count += 1`（包含交叉测试打回开发、代码评审驳回开发、UAT 退回、生产回滚，事件表保留源阶段用于按类型细分复盘）。
5. **未知神兵状态**：跳过不改阶段并计入 `sync_runs.unmapped_count`，**严禁默认回落到 `clarification`**。

---

## 3. UAT 测试支持工作项（`uat_support_items`）

独立跟踪验收期隐性投入（`env_setup` 环境造数、`qa_consult` 业务答疑、`issue_triage` 异常排查、`release_prep` 上线演练）：
- 关联需求与所属版本强制做一致性校验；
- 列表顶部的状态统计基于过滤前的范围计算，不会因切换状态筛选归零；
- **完成后计贡献（防刷分）**：仅当工作项状态变为 `resolved` 时给当前支持人记录/更新唯一关联的 `collaboration_credits(source_type='uat_support', source_ref_id=item.id)`；若重新打开则自动置 `is_valid=false`。

---

## 4. 一期校准后的告警与负荷规则

1. **月版本并行红线**：未发布（`planning`、`active`、`frozen`）的月版本超过 3 个时提示。
   适用于任意主版本号 `X.xx.y`。版本号须恰有三段数字，第二段为 88 且末段为 0 时归入关闭搁置池，第二段为 99 且末段为 0 时归入日常维护。
   其余末段为 0 的归入月版本，末段大于 0 的归入临时或紧急版本，无法匹配的归入其他待核。工作台 WIP、活跃协同与默认排期
   排除关闭搁置池，保留符合各自条件的临时、紧急和维护事项。关闭搁置池仍可在需求搜索中查看。
2. **个人动手 WIP + 协同负荷（消除冗余与盲区）**：
   - **动手 WIP（`active_wip_count`）**：仅统计未发布版本中处于 `development` / `self_test` / `code_review_fix` 的主责需求（排除 `clarification`、`uat_test` 与 `prd_release`）。超过 `2` 项触发过载提示。
   - **跨版本上下文切换警示（`context_switch_warning`）**：独立条件——在途未上线需求跨 `>= 3` 个未发布版本即提示切换风险。
   - **活跃协同负荷**：`code_reviewing_count` 仅统计当前正处于 `code_review` 的需求，`cross_testing_count` 仅统计当前正处于 `cross_test` 的需求，并列展示未完成 UAT 支持件数与预估工时；待处理 UAT 支持 `>= 8h` 或「动手 WIP `>= 2` 且并行协同 `>= 3` 项」触发负荷协调提示。
3. **分阶段工作日停滞 + 外部阻塞暂停**：
   - 仅按周一至周五北京时间（`Asia/Shanghai`）核算工作日，扣除周末，消除周一早上的集体误报；
   - 比较严格使用原始时长，展示时单独四舍五入；
   - 需求标记 `is_blocked=true` 且尚未超过 `blocker_next_check_date` 时暂停停滞告警噪声，保留在版本阻塞清单。
4. **重复打回待复盘（原“自测失效”更名中性化）**：
   - 仅当滚动 24 小时内发生 `>= 2` 次 `cross_test → development` 打回，且最近一次打回发生在 72 小时内时，在**需求详情与需求卡片**标示中性徽章「重复打回待复盘」，随时间自然消退，不再永久残留。
5. **版本缺陷风险红灯（高优优先）**：
   - 封板版本存在未闭环 `P0/P1` 高优缺陷，或版本人均未闭环 Bug `> 3.0` 时高亮告警，并清晰展示原因。
6. **缺失不伪装原则**：
   - 难度默认为 `null`（`未评估`），不再伪装成 `S`；
   - 排期甘特图对缺少计划开始/上线日期的需求归入独立「待排期」区，绝不伪造 7 天假条和虚假冲突；
   - 版本卡片同时展示「已进上线 X/Y」与「阶段估算 %」。

---

## 5. 视图 A 与视图 B 反异化隔离边界

- **视图 A（日常排期工作台 — 团队透明）**：
  - 个人卡片**严格只展示实时负荷与协同支援**（动手 WIP、跨版本数、评审中、交测中、UAT 支持），**不聚合展示个人累计打回数或个人负向质量计数**；
  - 质量与返工信号只挂在**需求事项与版本层**，回归“对事不对人”。
- **视图 B（度量洞察与校准底稿）**：
  - 团队级分析用于版本复盘；个人四维校准底稿严格限制可信 `manager` 角色，且严禁生成任何个人横向排行榜。
