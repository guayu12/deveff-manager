import { useState } from 'react';
import { CheckCircle2, Clock, Headset, Plus } from 'lucide-react';
import {
  useCreateUatSupport,
  usePatchUatSupport,
  useUatSupportList,
} from '../api/hooks';
import {
  UAT_CATEGORY_LABELS,
  UAT_STATUS_LABELS,
  type DefectSeverity,
  type DeveloperBrief,
  type UatSupportCategory,
  type UatSupportStatus,
  type VersionHealthSummary,
} from '../api/types';

interface UatSupportPanelProps {
  manager: boolean;
  versions: VersionHealthSummary[];
  developers: DeveloperBrief[];
  selectedVersionId: number | null;
  onSelectRequirement: (requirementId: number) => void;
}

const CATEGORIES: UatSupportCategory[] = ['env_setup', 'qa_consult', 'issue_triage', 'release_prep'];
const STATUSES: UatSupportStatus[] = ['open', 'in_progress', 'resolved'];

export function UatSupportPanel({
  manager,
  versions,
  developers,
  selectedVersionId,
  onSelectRequirement,
}: UatSupportPanelProps) {
  const [statusFilter, setStatusFilter] = useState<UatSupportStatus | ''>('');
  const [title, setTitle] = useState('');
  const [category, setCategory] = useState<UatSupportCategory>('qa_consult');
  const [priority, setPriority] = useState<DefectSeverity>('P1');
  const [versionId, setVersionId] = useState<string>('');
  const [assigneeId, setAssigneeId] = useState<string>('');
  const [requesterName, setRequesterName] = useState('');
  const [estimatedHours, setEstimatedHours] = useState('2.0');
  const [plannedDate, setPlannedDate] = useState('');
  const [actionError, setActionError] = useState<string | null>(null);

  const listQuery = useUatSupportList({
    version_id: selectedVersionId,
    status: statusFilter || null,
  });
  const createMut = useCreateUatSupport();
  const patchMut = usePatchUatSupport();

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (title.trim().length < 2) return;
    setActionError(null);
    try {
      await createMut.mutateAsync({
        title: title.trim(),
        category,
        priority,
        version_id: versionId ? Number(versionId) : selectedVersionId,
        assignee_id: assigneeId ? Number(assigneeId) : null,
        requester_name: requesterName.trim(),
        estimated_hours: Number(estimatedHours) || 2.0,
        planned_date: plannedDate || null,
      });
      setTitle('');
      setRequesterName('');
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '登记 UAT 支持项失败');
    }
  };

  const handlePatchStatus = async (itemId: number, status: UatSupportStatus) => {
    setActionError(null);
    try {
      await patchMut.mutateAsync({ id: itemId, payload: { status } });
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '更新 UAT 支持状态失败');
    }
  };

  const data = listQuery.data;

  return (
    <div className="space-y-4">
      {/* KPI summary (computed before status filter) */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <div className="rounded-xl border border-edge bg-white p-3.5 shadow-xs">
          <div className="text-xs text-ink-muted">待支持</div>
          <div className="mt-1 text-xl font-semibold text-warn-ink tabular-nums">
            {data?.open_count ?? 0}
          </div>
        </div>
        <div className="rounded-xl border border-edge bg-white p-3.5 shadow-xs">
          <div className="text-xs text-ink-muted">支持中</div>
          <div className="mt-1 text-xl font-semibold text-info-ink tabular-nums">
            {data?.in_progress_count ?? 0}
          </div>
        </div>
        <div className="rounded-xl border border-edge bg-white p-3.5 shadow-xs">
          <div className="text-xs text-ink-muted">已完成</div>
          <div className="mt-1 text-xl font-semibold text-success-ink tabular-nums">
            {data?.resolved_count ?? 0}
          </div>
        </div>
        <div className="rounded-xl border border-edge bg-white p-3.5 shadow-xs">
          <div className="text-xs text-ink-muted">预估累计工时</div>
          <div className="mt-1 text-xl font-semibold text-ink tabular-nums">
            {data?.total_estimated_hours ?? 0}h
          </div>
        </div>
      </div>

      {/* Quick Create Form */}
      {manager && <form
        onSubmit={handleCreate}
        className="space-y-3 rounded-xl border border-edge bg-white p-4 shadow-xs"
      >
        <div className="flex items-center gap-2 text-xs font-semibold text-slate-800">
          <Headset className="h-4 w-4 text-info-ink" aria-hidden="true" />
          <span>新增 UAT 测试支持工作项（状态标记为「已完成」后自动计入支持人非编码协同贡献）</span>
        </div>

        <div className="grid grid-cols-1 gap-2.5 md:grid-cols-6">
          <input
            type="text"
            required
            minLength={2}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="例如：v2.14 银联 UAT 测试仿真造数与异常日志排查"
            className="rounded-lg border border-control bg-white px-3 py-1.5 text-xs md:col-span-3"
          />

          <select
            aria-label="UAT 支持类型"
            value={category}
            onChange={(e) => setCategory(e.target.value as UatSupportCategory)}
            className="rounded-lg border border-control bg-white px-2.5 py-1.5 text-xs"
          >
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {UAT_CATEGORY_LABELS[c]}
              </option>
            ))}
          </select>

          <select
            aria-label="优先级"
            value={priority}
            onChange={(e) => setPriority(e.target.value as DefectSeverity)}
            className="rounded-lg border border-control bg-white px-2.5 py-1.5 text-xs"
          >
            {(['P0', 'P1', 'P2', 'P3'] as DefectSeverity[]).map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>

          <select
            aria-label="所属版本"
            value={versionId}
            onChange={(e) => setVersionId(e.target.value)}
            className="rounded-lg border border-control bg-white px-2.5 py-1.5 text-xs"
          >
            <option value="">版本（默认当前筛选）</option>
            {versions.map((v) => (
              <option key={v.id} value={v.id}>
                {v.code}
              </option>
            ))}
          </select>
        </div>

        <div className="grid grid-cols-2 gap-2.5 md:grid-cols-6">
          <select
            aria-label="支持开发人"
            value={assigneeId}
            onChange={(e) => setAssigneeId(e.target.value)}
            className="rounded-lg border border-control bg-white px-2.5 py-1.5 text-xs md:col-span-2"
          >
            <option value="">指派支持开发人（可选）</option>
            {developers.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name} ({d.employee_id})
              </option>
            ))}
          </select>

          <input
            type="text"
            value={requesterName}
            onChange={(e) => setRequesterName(e.target.value)}
            placeholder="业务/UAT 提单人"
            className="rounded-lg border border-control bg-white px-2.5 py-1.5 text-xs"
          />

          <input
            type="number"
            step="0.5"
            min="0.5"
            max="200"
            value={estimatedHours}
            onChange={(e) => setEstimatedHours(e.target.value)}
            aria-label="预估工时(小时)"
            placeholder="预估工时(h)"
            className="rounded-lg border border-control bg-white px-2.5 py-1.5 text-xs"
          />

          <input
            type="date"
            value={plannedDate}
            onChange={(e) => setPlannedDate(e.target.value)}
            aria-label="计划支持日期"
            className="rounded-lg border border-control bg-white px-2.5 py-1.5 text-xs"
          />

          <button
            type="submit"
            disabled={createMut.isPending}
            className="inline-flex items-center justify-center gap-1 rounded-lg bg-action px-3 py-1.5 text-xs font-medium text-white transition hover:bg-action-hover active:bg-action-pressed disabled:opacity-60"
          >
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            <span>登记支持项</span>
          </button>
        </div>

        {actionError && (
          <div role="alert" className="rounded-lg bg-risk-bg px-3 py-2 text-xs text-risk-ink">
            操作失败：{actionError}
          </div>
        )}
      </form>}

      {/* Filter & List */}
      <div className="rounded-xl border border-edge bg-white shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-edge px-4 py-3">
          <span className="text-sm font-semibold text-ink">
            UAT 测试支持工作项列表（{data?.items.length ?? 0}）
          </span>
          <div className="flex items-center gap-1.5 text-xs">
            <button
              type="button"
              onClick={() => setStatusFilter('')}
              className={`rounded-md px-2.5 py-1 font-medium ${
                statusFilter === '' ? 'bg-action hover:bg-action-hover active:bg-action-pressed text-white' : 'bg-slate-100 text-slate-700'
              }`}
            >
              全部
            </button>
            {STATUSES.map((st) => (
              <button
                key={st}
                type="button"
                onClick={() => setStatusFilter(st)}
                className={`rounded-md px-2.5 py-1 font-medium ${
                  statusFilter === st ? 'bg-action hover:bg-action-hover active:bg-action-pressed text-white' : 'bg-slate-100 text-slate-700'
                }`}
              >
                {UAT_STATUS_LABELS[st]}
              </button>
            ))}
          </div>
        </div>

        <div className="divide-y divide-slate-200/80">
          {listQuery.isError ? (
            <div role="alert" className="p-6 text-center text-xs text-risk-ink">
              加载 UAT 支持项失败：
              {listQuery.error instanceof Error ? listQuery.error.message : '未知错误'}
            </div>
          ) : listQuery.isLoading ? (
            <div className="p-6 text-center text-xs text-ink-muted">正在加载 UAT 支持项…</div>
          ) : !data || data.items.length === 0 ? (
            <div className="p-6 text-center text-xs text-ink-muted">暂无 UAT 测试支持工作项</div>
          ) : (
            data.items.map((item) => (
              <div
                key={item.id}
                className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs"
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                        (item.priority === 'P0' || item.priority === 'P1') && item.status !== 'resolved'
                          ? 'bg-risk-bg text-risk-ink'
                          : 'bg-slate-100 text-slate-700'
                      }`}
                    >
                      {item.priority}
                    </span>
                    <span className="rounded bg-info-bg px-1.5 py-0.5 text-[10px] font-medium text-info-ink">
                      {UAT_CATEGORY_LABELS[item.category]}
                    </span>
                    {item.version_code && (
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-700">
                        {item.version_code}
                      </span>
                    )}
                    {item.requirement_id && item.requirement_code && (
                      <button
                        type="button"
                        onClick={() => onSelectRequirement(item.requirement_id!)}
                        className="rounded bg-info-bg px-1.5 py-0.5 font-mono text-[10px] font-medium text-info-ink hover:underline"
                      >
                        {item.requirement_code}
                      </button>
                    )}
                    <span className="font-medium text-ink">{item.title}</span>
                  </div>

                  <div className="flex flex-wrap items-center gap-3 text-[11px] text-ink-muted tabular-nums">
                    <span>支持人：{item.assignee_name ?? '待指派'}</span>
                    <span>提单方：{item.requester_name || '未填'}</span>
                    <span className="inline-flex items-center gap-0.5">
                      <Clock className="h-3 w-3" aria-hidden="true" />
                      预估 {item.estimated_hours}h
                    </span>
                    {item.planned_date && <span>计划日：{item.planned_date}</span>}
                    {item.status === 'resolved' && (
                      <span className="inline-flex items-center gap-0.5 text-success-ink">
                        <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                        已完成
                      </span>
                    )}
                  </div>
                </div>

                {manager ? <select
                  aria-label={`修改 ${item.title} 状态`}
                  value={item.status}
                  disabled={patchMut.isPending}
                  onChange={(e) => handlePatchStatus(item.id, e.target.value as UatSupportStatus)}
                  className="shrink-0 rounded-lg border border-control bg-slate-50 px-2 py-1 text-xs font-medium text-slate-800"
                >
                  {STATUSES.map((st) => (
                    <option key={st} value={st}>
                      {UAT_STATUS_LABELS[st]}
                    </option>
                  ))}
                </select> : item.status !== 'resolved' && (
                  <span className={`rounded px-1.5 py-0.5 text-xs ${item.status === 'in_progress' ? 'state-info' : 'state-warn'}`}>
                    {UAT_STATUS_LABELS[item.status]}
                  </span>
                )}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
