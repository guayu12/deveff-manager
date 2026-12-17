import { Activity, BookOpenCheck, Lock, ShieldCheck, Users2 } from 'lucide-react';

const ROADMAP_MODULES = [
  {
    phase: 'Phase 2 · 团队流程透明复盘',
    title: '八阶段耗时与等待卡点热力图（Flow Efficiency）',
    icon: Activity,
    visibility: '团队可见',
    description:
      '基于 append-only `requirement_stage_events` 与 Git MR 评审事件，区分“有效加工时间”与“排队等待时间”，定位需求澄清、交叉测试、代码评审或 UAT 验收环节的系统性瓶颈。',
  },
  {
    phase: 'Phase 2 · 质量护栏与复盘',
    title: 'DORA 部署返工率（R = U / D）与 BadCase 复盘库',
    icon: BookOpenCheck,
    visibility: '团队可见',
    description:
      '联动 `deployments` 与上线后 7d/14d/30d 逃逸缺陷，在具备完整生产部署流水后追踪非计划生产热修占比与根因分布，沉淀团队工程改进行动。',
  },
  {
    phase: 'Phase 3 · 管理者专属校准底稿',
    title: '个人四维校准画像（含非编码协同贡献显性折算）',
    icon: Lock,
    visibility: '仅管理者视图（manager）',
    description:
      '综合「复杂度加权交付」「工程质量与返工控制」「交付可预测性」「非编码协同贡献（代码评审、交叉测试、高危缺陷检出、UAT 支持、风险提前暴露）」四个均衡维度，仅服务一对一沟通与周期校准。',
  },
  {
    phase: 'Phase 3 · 研发体验防异化平衡',
    title: '季度匿名 DevEx 脉搏调查',
    icon: Users2,
    visibility: '严格匿名聚合',
    description:
      '通过零个人标识与粗粒度日期的 `devex_pulse_responses` 表收集工具链摩擦、测试环境稳定性与工作负荷可持续性反馈，防止客观度量指标脱离一线真实体验。',
  },
];

export function InsightsPlaceholderPage() {
  return (
    <div className="space-y-5">
      {/* Ethical Guardrail Callout */}
      <section className="rounded-xl border border-emerald-300 bg-emerald-50/70 p-4 text-emerald-950">
        <div className="flex items-start gap-3">
          <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-emerald-700" aria-hidden="true" />
          <div className="space-y-1">
            <h1 className="text-sm font-semibold">
              视图 B：度量洞察与绩效校准底稿（二/三期演进占位）
            </h1>
            <p className="text-xs leading-relaxed text-emerald-900">
              反异化伦理硬护栏已写入架构与数据库约束：本平台<strong>严禁生成公开的个人效能排行榜或末位淘汰榜单</strong>。个人四维校准底稿受后端{' '}
              <code className="rounded bg-emerald-100 px-1 py-0.5 font-mono">require_manager_role</code>{' '}
              可信鉴权严格保护，仅限管理者在上下文复盘场景使用，且必须显性折算代码评审、交叉测试、缺陷检出与 UAT 支持等非编码协同贡献。
            </p>
          </div>
        </div>
      </section>

      {/* Planned Modules Grid */}
      <section className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {ROADMAP_MODULES.map((mod) => {
          const Icon = mod.icon;
          const isManagerOnly = mod.visibility.includes('manager');
          return (
            <article
              key={mod.title}
              className="flex flex-col justify-between rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
            >
              <div className="space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                    {mod.phase}
                  </span>
                  <span
                    className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${
                      isManagerOnly
                        ? 'bg-amber-100 text-amber-900'
                        : 'bg-sky-50 text-sky-700'
                    }`}
                  >
                    {mod.visibility}
                  </span>
                </div>

                <div className="flex items-center gap-2">
                  <Icon className="h-4 w-4 shrink-0 text-slate-700" aria-hidden="true" />
                  <h2 className="text-sm font-semibold text-slate-900">{mod.title}</h2>
                </div>

                <p className="text-xs leading-relaxed text-slate-600">{mod.description}</p>
              </div>
            </article>
          );
        })}
      </section>
    </div>
  );
}
