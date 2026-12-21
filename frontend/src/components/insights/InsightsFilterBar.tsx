import { useState } from 'react';
import { ClipboardCopy, Download } from 'lucide-react';
import { api } from '../../api/client';
import type {
  InsightsFilters,
  InsightsPeriod,
  VersionBrief,
} from '../../api/types';
import { customRangeValid, toQueryParams, type FilterState } from './insightsFilters';
import { formatBeijing } from './insightsFormat';

const PERIODS: Array<{ value: InsightsPeriod; label: string }> = [
  { value: '7d', label: '近 7 天' },
  { value: '30d', label: '近 30 天' },
  { value: '90d', label: '近 90 天' },
  { value: 'custom', label: '自定义' },
];

const controlCls = 'rounded-md border border-slate-300 bg-white px-2 py-1 text-xs';

export function InsightsFilterBar({ state, onChange, versions, filters }: {
  state: FilterState;
  onChange: (next: FilterState) => void;
  versions: VersionBrief[];
  filters: InsightsFilters | undefined;
}) {
  const [message, setMessage] = useState<string | null>(null);
  const valid = customRangeValid(state);
  const patch = (partial: Partial<FilterState>) => onChange({ ...state, ...partial });

  async function fetchMarkdown() {
    return api.getInsightsMarkdown(toQueryParams(state));
  }

  async function copy() {
    try {
      const { markdown } = await fetchMarkdown();
      await navigator.clipboard.writeText(markdown);
      setMessage('已复制复盘摘要');
    } catch (error) {
      setMessage(`复制失败：${error instanceof Error ? error.message : '未知错误'}`);
    }
  }

  async function exportFile() {
    try {
      const { markdown, filename } = await fetchMarkdown();
      const url = URL.createObjectURL(new Blob([markdown], { type: 'text/markdown;charset=utf-8' }));
      const link = document.createElement('a');
      link.href = url;
      link.download = filename;
      link.click();
      URL.revokeObjectURL(url);
      setMessage(`已导出 ${filename}`);
    } catch (error) {
      setMessage(`导出失败：${error instanceof Error ? error.message : '未知错误'}`);
    }
  }

  return (
    <section aria-labelledby="insights-filter-title" className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 id="insights-filter-title" className="text-sm font-semibold text-slate-900">视图 B · 团队度量洞察</h1>
        <div className="flex flex-wrap gap-2">
          <button type="button" disabled={!valid} onClick={copy} className="inline-flex items-center gap-1 rounded-md border border-slate-300 px-2.5 py-1 text-xs hover:bg-slate-50 disabled:opacity-50">
            <ClipboardCopy className="h-3.5 w-3.5" aria-hidden="true" />复制复盘摘要
          </button>
          <button type="button" disabled={!valid} onClick={exportFile} className="inline-flex items-center gap-1 rounded-md border border-slate-300 px-2.5 py-1 text-xs hover:bg-slate-50 disabled:opacity-50">
            <Download className="h-3.5 w-3.5" aria-hidden="true" />导出 Markdown
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <div role="group" aria-label="统计周期" className="flex gap-1 rounded-lg bg-slate-100 p-1">
          {PERIODS.map((p) => (
            <button
              key={p.value}
              type="button"
              aria-pressed={state.period === p.value}
              onClick={() => patch({ period: p.value })}
              className={`rounded-md px-2.5 py-1 text-xs font-medium ${
                state.period === p.value ? 'bg-white text-slate-900 shadow-2xs' : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              {p.label}
            </button>
          ))}
        </div>
        {state.period === 'custom' && (
          <>
            <label className="text-xs text-slate-600">起始日期
              <input type="date" value={state.startDate} onChange={(e) => patch({ startDate: e.target.value })} className={`${controlCls} ml-1`} />
            </label>
            <label className="text-xs text-slate-600">结束日期
              <input type="date" value={state.endDate} onChange={(e) => patch({ endDate: e.target.value })} className={`${controlCls} ml-1`} />
            </label>
          </>
        )}
        <label className="text-xs text-slate-600">版本
          <select value={state.versionId} onChange={(e) => patch({ versionId: e.target.value })} className={`${controlCls} ml-1`}>
            <option value="">全部版本</option>
            {versions.map((v) => <option key={v.id} value={v.id}>{v.code}</option>)}
          </select>
        </label>
        <label className="inline-flex items-center gap-1 text-xs text-slate-600">
          <input
            type="checkbox"
            checked={state.includeBacklog}
            disabled={Boolean(state.versionId)}
            onChange={(e) => patch({ includeBacklog: e.target.checked })}
          />
          纳入关闭搁置池（X.88.0）
        </label>
      </div>

      {!valid && <p role="alert" className="text-xs text-rose-700">请选择有效的起止日期</p>}
      {filters && valid && (
        <p className="text-[11px] leading-relaxed text-slate-500">
          口径：{filters.start_date} 至 {filters.end_date}（{filters.timezone}）；UTC 区间{' '}
          {filters.utc_start} ~ {filters.utc_end_excl}（右开）；已排除事件类型：
          {filters.excluded_event_types.join('、')}；生成时间 {formatBeijing(filters.generated_at)}
        </p>
      )}
      {message && <p role="status" className="text-xs text-slate-700">{message}</p>}
    </section>
  );
}
