import type { SyncRunResponse, SyncStatusResponse } from '../api/types';
import { AlertCircle, Check, Clock, LoaderCircle } from 'lucide-react';

const labels: Record<SyncRunResponse['status'], string> = {
  success: '同步成功',
  partial: '部分同步',
  empty: '来源列表为空',
  failed: '同步失败',
};

function beijingTime(value: string) {
  return new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' });
}

export function SyncStatusBar({ status, loading, failed, pendingCount, onOpenQueue }: {
  status?: SyncStatusResponse;
  loading: boolean;
  failed: boolean;
  pendingCount?: number;
  onOpenQueue?: () => void;
}) {
  const latest = status?.latest_run;
  const success = status?.last_success;
  const result = latest?.error_code === 'SHENBING_AUTH_REQUIRED' ? '同步需要重新登录神兵'
    : latest ? labels[latest.status] : '暂无同步记录';
  const tone = loading ? 'state-info' : failed || latest?.status === 'failed' ? 'state-risk'
    : latest?.status === 'success' ? 'state-success' : latest?.status === 'partial' ? 'state-warn' : 'state-neutral';
  const Icon = loading ? LoaderCircle : failed || latest?.status === 'failed' ? AlertCircle
    : latest?.status === 'success' ? Check : Clock;
  return (
    <section aria-label="神兵同步状态" className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 text-sm">
      <div className="space-y-1">
        <h2 className="font-semibold">神兵同步</h2>
        <p className="text-xs text-ink-muted" role={failed ? 'alert' : 'status'}>
          <span className={`mr-1 inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-medium ${tone}`}>
            <Icon className="h-3 w-3" aria-hidden="true" />
            {loading ? '正在读取同步状态…' : failed ? '同步状态读取失败' : result}
          </span>
          {latest && <> · {latest.total_fetched} 条 · {beijingTime(latest.finished_at ?? latest.started_at)}</>}
          {!!latest?.unmapped_count && <> · {latest.unmapped_count} 条阶段待核</>}
          {!!latest?.activity_failed_count && <> · {latest.activity_failed_count} 条动态待补采</>}
        </p>
        {success && <p className="text-xs text-slate-600">
          最近成功 · {success.total_fetched} 条 · {beijingTime(success.finished_at ?? success.started_at)}
        </p>}
        {status?.next_due_at && <p className="text-xs text-slate-600">
          下一次定时 · {beijingTime(status.next_due_at)}
        </p>}
        {status?.due_at && !status.due_received && <p className="text-xs text-slate-600">
          {beijingTime(status.due_at)} 定时批次尚未收到
        </p>}
      </div>
      {onOpenQueue && (
        <button type="button" onClick={onOpenQueue}
          className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium">
          待合并{pendingCount === undefined ? '' : `（${pendingCount}）`}
        </button>
      )}
    </section>
  );
}
