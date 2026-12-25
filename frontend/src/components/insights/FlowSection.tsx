import type { InsightsFlow, PredictabilityStat } from '../../api/types';
import {
  DIFFICULTY_LABELS,
  NO_DATA,
  NO_SAMPLE,
  formatNumber,
  formatPercent,
  stageLabel,
} from './insightsFormat';
import { Bar, Cell, DataTable, Kpi, Section, SubTitle } from './InsightsUi';

const PRED_CARDS: Array<{ key: 'test_vs_baseline' | 'test_vs_current_plan' | 'release_vs_version_plan'; label: string }> = [
  { key: 'test_vs_baseline', label: '首提与初始基线' },
  { key: 'test_vs_current_plan', label: '首提与当前计划' },
  { key: 'release_vs_version_plan', label: '交付与版本计划' },
];

function PredictabilityCard({ label, stat }: { label: string; stat: PredictabilityStat }) {
  return (
    <div className="rounded-lg border border-edge p-3 text-xs">
      <div className="font-medium text-slate-800">{label}</div>
      <div className="mt-1 text-lg font-semibold text-ink">{formatPercent(stat.on_time_rate)}</div>
      <div className="text-[11px] text-ink-muted">
        按期率 · 样本 {stat.sample_count}/{stat.population_count} · 缺失日期 {stat.missing_date_count}
      </div>
    </div>
  );
}

export function FlowSection({ flow }: { flow: InsightsFlow }) {
  const { efficiency, throughput, predictability } = flow;
  const dwellStages = flow.stages.filter((s) => s.category !== 'terminal');
  const hasSamples = dwellStages.some((s) => s.sample_count > 0);
  return (
    <Section id="insights-flow-title" title="流动与瓶颈" hint="阶段停留来自真实流转事件；已排除基线导入、证据补录与更正事件">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Kpi label="流效率（研发工作日占比）" value={formatPercent(efficiency.efficiency)} />
        <Kpi label="最大等待瓶颈" value={efficiency.bottleneck_stage ? stageLabel(efficiency.bottleneck_stage) : NO_SAMPLE} />
        <Kpi label="新进入" value={String(throughput.entered_count)} />
        <Kpi label="完成" value={String(throughput.completed_count)} />
      </div>

      <DataTable
        caption="六阶段停留时长"
        head={['阶段', '样本数', '均值 / P50 / P85（工作日（周一至周五，北京时间））', '均值 / P50 / P85（自然小时）']}
      >
        {flow.stages.map((s) => (
          <tr key={s.stage}>
            <Cell>
              {s.label}
              {s.is_bottleneck && <span className="ml-1 rounded bg-warn-bg px-1 text-[10px] text-warn-ink">最大等待瓶颈</span>}
            </Cell>
            <Cell>{s.sample_count}</Cell>
            <Cell>
              {s.workdays
                ? `${formatNumber(s.workdays.mean, 2)} / ${formatNumber(s.workdays.p50, 2)} / ${formatNumber(s.workdays.p85, 2)}`
                : s.category === 'terminal' ? '—' : NO_SAMPLE}
            </Cell>
            <Cell>
              {s.hours
                ? `${formatNumber(s.hours.mean)} / ${formatNumber(s.hours.p50)} / ${formatNumber(s.hours.p85)}`
                : s.category === 'terminal' ? '—' : NO_SAMPLE}
            </Cell>
          </tr>
        ))}
      </DataTable>

      <div className="space-y-1">
        <SubTitle>阶段耗时占比（动手 vs 等待）</SubTitle>
        {hasSamples ? (
          <div className="space-y-1.5">
            {dwellStages.map((s) => (
              <div key={s.stage} className="flex items-center gap-2 text-xs">
                <span className="w-32 shrink-0 text-slate-700">{s.label}</span>
                <Bar
                  ratio={s.share_of_total ?? 0}
                  label={`${s.label}占比 ${formatPercent(s.share_of_total)}`}
                  className={s.is_bottleneck ? 'bg-warn-mark' : s.category === 'active' ? 'bg-action' : 'bg-plan-mark'}
                />
                <span className="w-16 shrink-0 text-right text-ink-muted">{formatPercent(s.share_of_total, '—')}</span>
              </div>
            ))}
            <p className="text-[11px] text-ink-muted">蓝色为动手阶段，灰色为等待阶段，橙色为最大等待瓶颈。</p>
          </div>
        ) : (
          <p className="text-xs text-ink-muted">{NO_SAMPLE}</p>
        )}
      </div>

      <div className="space-y-1">
        <SubTitle>难度分布（新进入 / 完成）</SubTitle>
        {throughput.entered_count + throughput.completed_count === 0 ? (
          <p className="text-xs text-ink-muted">{NO_DATA}</p>
        ) : (
          <div className="flex flex-wrap gap-2">
            {throughput.difficulty.map((d) => (
              <div key={d.tier} className="rounded border border-edge px-2 py-1 text-xs">
                {DIFFICULTY_LABELS[d.tier]}：{d.entered_count} / {d.completed_count}
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="space-y-1">
        <SubTitle>交付可预测性</SubTitle>
        <p className="text-[11px] text-ink-muted">提测按已记录的首次实际提测统计，以北京时间归期。缺计划的样本不计入按期率。</p>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          {PRED_CARDS.map((c) => <PredictabilityCard key={c.key} label={c.label} stat={predictability[c.key]} />)}
        </div>
        <p className="text-[11px] text-ink-muted">提测计划被调整的需求：{predictability.plan_changed_count}</p>
      </div>
    </Section>
  );
}
