import type { InsightsQuality, ReworkTagCounts } from '../../api/types';
import {
  DEFECT_STAGE_LABELS,
  NO_DATA,
  REASON_LABELS,
  SEVERITIES,
  TAG_CODES,
  TAG_LABELS,
  formatPercent,
  issueNumber,
  stageLabel,
} from './insightsFormat';
import { Cell, DataTable, Kpi, Section, SubTitle } from './InsightsUi';

function tagSummary(counts: ReworkTagCounts): string {
  const parts = TAG_CODES.filter((t) => counts[t] > 0).map((t) => `${TAG_LABELS[t]}×${counts[t]}`);
  return parts.length ? parts.join('、') : '—';
}

function heat(count: number): string {
  if (count === 0) return 'bg-slate-50 text-slate-400';
  return count === 1 ? 'bg-amber-100 text-amber-900' : 'bg-amber-300 text-amber-950';
}

export function QualitySection({ quality }: { quality: InsightsQuality }) {
  const { rework_tags: tags, reopens, defects, bad_cases: badCases } = quality;
  return (
    <Section id="insights-quality-title" title="返工、缺陷与 BadCase" hint="新增 / 已闭环为所选周期内，未闭环为当前快照">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Kpi label="返工标签（周期内）" value={String(tags.total)} />
        <Kpi label="打回次数（周期内）" value={String(reopens.total)} />
        <Kpi label="线上逃逸率" value={formatPercent(defects.escape_rate, NO_DATA)} sub={`逃逸 ${defects.escaped_count} · 热修 ${defects.hotfix_count}`} />
        <Kpi label="高优老化未闭环" value={String(defects.aged_high_priority_open_count)} sub={`P0/P1 超过 ${defects.aging_threshold_workdays} 工作日`} />
      </div>

      <div className="space-y-1">
        <SubTitle>返工标签趋势（{tags.bucket_granularity === 'day' ? '按日' : '按周'}）</SubTitle>
        <div className="flex flex-wrap gap-2 text-xs">
          {TAG_CODES.map((t) => <span key={t} className="rounded border border-slate-200 px-2 py-0.5">{TAG_LABELS[t]}：{tags.counts[t]}</span>)}
        </div>
        <DataTable caption="返工标签趋势热力矩阵" head={['时间桶', ...TAG_CODES.map((t) => TAG_LABELS[t])]}>
          {tags.trend.map((b) => (
            <tr key={b.bucket_start}>
              <Cell>{b.bucket_start === b.bucket_end ? b.bucket_start : `${b.bucket_start} ~ ${b.bucket_end}`}</Cell>
              {TAG_CODES.map((t) => <Cell key={t} className={`text-center ${heat(b.counts[t])}`}>{b.counts[t]}</Cell>)}
            </tr>
          ))}
        </DataTable>
      </div>

      <DataTable
        caption="返工标签按版本"
        head={['版本', ...TAG_CODES.map((t) => TAG_LABELS[t]), '合计']}
        empty={tags.by_version.length === 0 ? NO_DATA : undefined}
      >
        {tags.by_version.map((r) => (
          <tr key={r.version_id ?? 'none'}>
            <Cell>{r.version_code ?? '未分配版本'}</Cell>
            {TAG_CODES.map((t) => <Cell key={t}>{r.counts[t]}</Cell>)}
            <Cell>{r.total}</Cell>
          </tr>
        ))}
      </DataTable>

      <DataTable
        caption="打回流向分布"
        head={['打回流向', '次数']}
        empty={reopens.transitions.length === 0 ? NO_DATA : undefined}
      >
        {reopens.transitions.map((t) => (
          <tr key={`${t.from_stage}-${t.to_stage}`}>
            <Cell>{stageLabel(t.from_stage)} → {stageLabel(t.to_stage)}</Cell>
            <Cell>{t.count}</Cell>
          </tr>
        ))}
      </DataTable>

      <DataTable
        caption="缺陷漏斗（按发现阶段）"
        head={['发现阶段', '新增（周期内）', '已闭环（周期内）', '未闭环（当前快照）', ...SEVERITIES.map((s) => `新增 ${s}`)]}
      >
        {defects.stages.map((r) => (
          <tr key={r.stage_found}>
            <Cell>{DEFECT_STAGE_LABELS[r.stage_found]}</Cell>
            <Cell>{r.created_count}</Cell>
            <Cell>{r.closed_count}</Cell>
            <Cell>{r.open_count}</Cell>
            {SEVERITIES.map((s) => <Cell key={s}>{r.created_by_severity[s]}</Cell>)}
          </tr>
        ))}
        <tr className="font-medium">
          <Cell>合计</Cell>
          <Cell>{defects.created_total}</Cell>
          <Cell>{defects.closed_total}</Cell>
          <Cell>{defects.open_total}</Cell>
          {defects.severities.map((s) => <Cell key={s.severity}>{s.created_count}</Cell>)}
        </tr>
      </DataTable>

      <DataTable
        caption="缺陷按严重级别"
        head={['级别', '新增（周期内）', '已闭环（周期内）', '未闭环（当前快照）']}
      >
        {defects.severities.map((r) => (
          <tr key={r.severity}>
            <Cell>{r.severity}</Cell>
            <Cell>{r.created_count}</Cell>
            <Cell>{r.closed_count}</Cell>
            <Cell>{r.open_count}</Cell>
          </tr>
        ))}
      </DataTable>

      <div className="space-y-1">
        <SubTitle>高优老化缺陷</SubTitle>
        <DataTable
          caption="高优老化缺陷清单"
          head={['单号', '缺陷', '级别', '发现阶段', '老化（工作日）']}
          empty={defects.aged_high_priority_defects.length === 0 ? NO_DATA : undefined}
        >
          {defects.aged_high_priority_defects.map((d) => (
            <tr key={d.defect_id}>
              <Cell>{issueNumber(d.requirement_external_id)}</Cell>
              <Cell>{d.title}</Cell>
              <Cell>{d.severity}</Cell>
              <Cell>{DEFECT_STAGE_LABELS[d.stage_found]}</Cell>
              <Cell>{d.age_workdays}</Cell>
            </tr>
          ))}
        </DataTable>
      </div>

      <div className="space-y-1">
        <SubTitle>BadCase 复盘清单（共 {quality.bad_case_total} 条）</SubTitle>
        <DataTable
          caption="BadCase 需求事项"
          head={['单号', '标题', '版本', '命中原因', '返工标签', '缺陷摘要']}
          empty={badCases.length === 0 ? NO_DATA : undefined}
        >
          {badCases.map((b) => (
            <tr key={b.requirement_id} className="align-top">
              <Cell>{issueNumber(b.external_id)}</Cell>
              <Cell>{b.title}</Cell>
              <Cell>{b.version_code ?? '未分配'}</Cell>
              <Cell>{b.reasons.map((r) => REASON_LABELS[r]).join('、')}</Cell>
              <Cell>{tagSummary(b.rework_tag_counts)}</Cell>
              <Cell>
                {b.defects.total === 0 ? '—' : (
                  <>
                    共 {b.defects.total}（未闭环 {b.defects.open_count} / 线上逃逸 {b.defects.prod_escaped_count} / 热修 {b.defects.hotfix_count}）
                    {b.defects.highlights.map((h, i) => <div key={i} className="text-[11px] text-slate-500">{h}</div>)}
                  </>
                )}
              </Cell>
            </tr>
          ))}
        </DataTable>
      </div>
    </Section>
  );
}
