import { useMemo, useState } from 'react';
import { AlertCircle, CalendarRange, Filter, Headset, Search, Users } from 'lucide-react';
import {
  useMergeQueueSummary,
  usePatchVersion,
  useRequirementSearch,
  useSyncStatus,
  useTriggerSync,
  useWorkbenchSchedule,
  useWorkbenchSummary,
  useWorkbenchWorkload,
} from '../api/hooks';
import { STAGE_LABELS, STAGE_ORDER, type StageName, type TriggerableSyncMode } from '../api/types';
import { CreateLocalRequirementModal } from '../components/CreateLocalRequirementModal';
import { MergeQueueModal } from '../components/MergeQueueModal';
import { RequirementDrawer } from '../components/RequirementDrawer';
import { ScheduleGantt } from '../components/ScheduleGantt';
import { SyncStatusBar } from '../components/SyncStatusBar';
import { UatSupportPanel } from '../components/UatSupportPanel';
import { VersionHealthGrid } from '../components/VersionHealthGrid';
import { WorkloadCard } from '../components/WorkloadCard';

type WorkbenchTab = 'workload' | 'schedule' | 'uat_support';
const TAB_ORDER: WorkbenchTab[] = ['workload', 'schedule', 'uat_support'];

export function WorkbenchPage() {
  const [activeTab, setActiveTab] = useState<WorkbenchTab>('workload');
  const [selectedVersionId, setSelectedVersionId] = useState<number | null>(null);
  const [selectedStage, setSelectedStage] = useState<StageName | ''>('');
  const [alertsOnly, setAlertsOnly] = useState<boolean>(false);
  const [searchTerm, setSearchTerm] = useState<string>('');
  const [scheduleWeeks, setScheduleWeeks] = useState<number>(4);
  const [selectedRequirementId, setSelectedRequirementId] = useState<number | null>(null);

  const [mergeOpen, setMergeOpen] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const mergeQuery = useMergeQueueSummary();
  const patchVersion = usePatchVersion();
  const [searchOpen, setSearchOpen] = useState(false);
  const [requirementSearch, setRequirementSearch] = useState('');
  const [unassignedOnly, setUnassignedOnly] = useState(true);
  const [includeArchived, setIncludeArchived] = useState(false);
  const requirements = useRequirementSearch(
    requirementSearch.trim(), unassignedOnly, includeArchived, searchOpen,
  );
  const syncStatusQuery = useSyncStatus();
  const triggerSync = useTriggerSync();
  const summaryQuery = useWorkbenchSummary();
  const workloadQuery = useWorkbenchWorkload({
    version_id: selectedVersionId,
    stage: selectedStage || null,
    alerts_only: alertsOnly,
  });
  const scheduleQuery = useWorkbenchSchedule(scheduleWeeks, selectedVersionId);

  const handleTriggerSync = (mode: TriggerableSyncMode, includeFinished?: boolean) => {
    triggerSync.mutate({ mode, includeFinished });
  };

  const handleTabKeyDown = (e: React.KeyboardEvent, current: WorkbenchTab) => {
    const idx = TAB_ORDER.indexOf(current);
    if (e.key === 'ArrowRight') {
      e.preventDefault();
      setActiveTab(TAB_ORDER[(idx + 1) % TAB_ORDER.length]);
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      setActiveTab(TAB_ORDER[(idx - 1 + TAB_ORDER.length) % TAB_ORDER.length]);
    }
  };

  const filteredCards = useMemo(() => {
    const cards = workloadQuery.data?.developers ?? [];
    const q = searchTerm.trim().toLowerCase();
    if (!q) return cards;
    return cards.filter(
      (c) =>
        c.developer.name.toLowerCase().includes(q) ||
        c.developer.employee_id.toLowerCase().includes(q) ||
        c.active_requirements.some(
          (r) => r.external_id.toLowerCase().includes(q) || r.title.toLowerCase().includes(q),
        ),
    );
  }, [workloadQuery.data?.developers, searchTerm]);

  return (
    <div className="space-y-5">
      {/* Top 1: Shenbing MCP Collector Sync Status Bar */}
      <SyncStatusBar
        syncStatus={syncStatusQuery.data}
        isLoading={syncStatusQuery.isLoading}
        isSyncing={triggerSync.isPending}
        syncError={triggerSync.isError ? triggerSync.error.message : null}
        onTriggerSync={handleTriggerSync}
        pendingCount={mergeQuery.data?.pending_total}
        onOpenQueue={() => setMergeOpen(true)}
      />

      {/* Top 2: Parallel <=3 Versions Health Summary */}
      <VersionHealthGrid
        summary={summaryQuery.data}
        isError={summaryQuery.isError}
        errorMessage={summaryQuery.error instanceof Error ? summaryQuery.error.message : null}
        selectedVersionId={selectedVersionId}
        onSelectVersion={setSelectedVersionId}
        versionChangePending={patchVersion.isPending}
        versionChangeError={patchVersion.error?.message}
        onSaveVersionSchedule={(id, payload) => patchVersion.mutateAsync({ id, payload })}
        onChangeVersionStatus={(version, status) => patchVersion.mutate({
          id: version.id, payload: { status, expected_updated_at: version.updated_at },
        }, { onSuccess: () => {
          if (selectedVersionId === version.id && status === 'released') setSelectedVersionId(null);
        } })}
      />

      {/* Main Workspace Tabs */}
      <section aria-label="人员负荷与排期工作台" className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200">
          <div
            role="tablist"
            aria-label="工作台视图切换"
            className="flex flex-nowrap items-center gap-1 overflow-x-auto"
          >
            <button
              type="button"
              id="tab-workload"
              role="tab"
              aria-selected={activeTab === 'workload'}
              aria-controls="panel-workload"
              tabIndex={activeTab === 'workload' ? 0 : -1}
              onClick={() => setActiveTab('workload')}
              onKeyDown={(e) => handleTabKeyDown(e, 'workload')}
              className={`inline-flex shrink-0 items-center gap-1.5 px-3.5 py-2.5 text-sm font-medium transition ${
                activeTab === 'workload'
                  ? 'text-slate-900'
                  : 'text-slate-500 hover:text-slate-800'
              }`}
            >
              <Users className="h-4 w-4" aria-hidden="true" />
              <span>个人作战负荷卡</span>
              {workloadQuery.data && (
                <span className="rounded-full bg-slate-100 px-1.5 py-0.5 text-[11px] tabular-nums text-slate-600">
                  {workloadQuery.data.total_developers}
                </span>
              )}
            </button>

            <button
              type="button"
              id="tab-schedule"
              role="tab"
              aria-selected={activeTab === 'schedule'}
              aria-controls="panel-schedule"
              tabIndex={activeTab === 'schedule' ? 0 : -1}
              onClick={() => setActiveTab('schedule')}
              onKeyDown={(e) => handleTabKeyDown(e, 'schedule')}
              className={`inline-flex shrink-0 items-center gap-1.5 px-3.5 py-2.5 text-sm font-medium transition ${
                activeTab === 'schedule'
                  ? 'text-slate-900'
                  : 'text-slate-500 hover:text-slate-800'
              }`}
            >
              <CalendarRange className="h-4 w-4" aria-hidden="true" />
              <span>人员 × 时间轴排期甘特图</span>
            </button>

            <button
              type="button"
              id="tab-uat-support"
              role="tab"
              aria-selected={activeTab === 'uat_support'}
              aria-controls="panel-uat-support"
              tabIndex={activeTab === 'uat_support' ? 0 : -1}
              onClick={() => setActiveTab('uat_support')}
              onKeyDown={(e) => handleTabKeyDown(e, 'uat_support')}
              className={`inline-flex shrink-0 items-center gap-1.5 px-3.5 py-2.5 text-sm font-medium transition ${
                activeTab === 'uat_support'
                  ? 'text-slate-900'
                  : 'text-slate-500 hover:text-slate-800'
              }`}
            >
              <Headset className="h-4 w-4" aria-hidden="true" />
              <span>UAT 测试支持工作项</span>
              {(summaryQuery.data?.overall_open_uat_support ?? 0) > 0 && (
                <span className="rounded-full bg-indigo-100 px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-indigo-800">
                  {summaryQuery.data?.overall_open_uat_support}
                </span>
              )}
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-2 pb-2">
            <button type="button" aria-expanded={searchOpen} onClick={() => setSearchOpen(!searchOpen)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium">
              待分配 / 全部需求检索
            </button>
            <button type="button" onClick={() => setCreateOpen(true)}
              className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white">+ 新建本地任务</button>
          </div>

          {activeTab === 'workload' && (
            <div className="flex flex-wrap items-center gap-2 pb-2">
              <div className="relative">
                <Search
                  className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400"
                  aria-hidden="true"
                />
                <input
                  type="search"
                  value={searchTerm}
                  onChange={(e) => setSearchTerm(e.target.value)}
                  placeholder="搜姓名 / 单号 / 需求标题…"
                  aria-label="筛选开发人员或需求"
                  className="w-48 rounded-lg border border-slate-300 bg-white py-1.5 pl-8 pr-2.5 text-xs text-slate-900 placeholder:text-slate-400"
                />
              </div>

              <div className="flex items-center gap-1">
                <Filter className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
                <select
                  aria-label="按阶段筛选"
                  value={selectedStage}
                  onChange={(e) => setSelectedStage(e.target.value as StageName | '')}
                  className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-700"
                >
                  <option value="">全部阶段</option>
                  {STAGE_ORDER.map((s) => (
                    <option key={s} value={s}>
                      {STAGE_LABELS[s]}
                    </option>
                  ))}
                </select>
              </div>

              <button
                type="button"
                aria-pressed={alertsOnly}
                onClick={() => setAlertsOnly((prev) => !prev)}
                className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                  alertsOnly
                    ? 'border-rose-300 bg-rose-50 text-rose-800'
                    : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-50'
                }`}
              >
                <AlertCircle className="h-3.5 w-3.5" aria-hidden="true" />
                <span>仅看负荷/阻塞预警</span>
              </button>
            </div>
          )}
        </div>

        {searchOpen && (
          <section aria-label="需求检索" className="space-y-2 rounded-lg border border-slate-200 bg-white p-3">
            <div className="flex flex-wrap items-center gap-4 text-sm">
              <label className="flex items-center gap-2">
                需求搜索
                <input className="rounded border border-slate-300 px-2 py-1"
                  placeholder="LOC 编号、#单号或标题" value={requirementSearch}
                  onChange={(event) => setRequirementSearch(event.target.value)} />
              </label>
              <label className="flex items-center gap-1">
                <input type="checkbox" checked={unassignedOnly}
                  onChange={(event) => setUnassignedOnly(event.target.checked)} />
                仅待分配
              </label>
              <label className="flex items-center gap-1">
                <input type="checkbox" checked={includeArchived}
                  onChange={(event) => setIncludeArchived(event.target.checked)} />
                含归档
              </label>
            </div>
            {requirements.isPending && <p className="text-sm">查询中…</p>}
            {requirements.error && <p role="alert" className="text-sm">{requirements.error.message}</p>}
            {requirements.isSuccess && !requirements.data.length && <p className="text-sm">暂无匹配需求。</p>}
            <ul className="max-h-52 divide-y divide-slate-100 overflow-y-auto">
              {requirements.data?.map((item) => (
                <li key={item.id}>
                  <button type="button" onClick={() => setSelectedRequirementId(item.id)}
                    className="w-full px-1 py-1.5 text-left text-sm text-sky-800 hover:bg-sky-50">
                    {item.external_id}{item.local_code && item.local_code !== item.external_id
                      ? ` · ${item.local_code}` : ''} · {item.title}
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}

        {/* Tab Panel 1: Workload Cards */}
        <div
          id="panel-workload"
          role="tabpanel"
          aria-labelledby="tab-workload"
          hidden={activeTab !== 'workload'}
        >
          {workloadQuery.isError ? (
            <div
              role="alert"
              className="rounded-xl border border-rose-200 bg-rose-50 p-6 text-center text-xs text-rose-800"
            >
              加载人员实时负荷失败：
              {workloadQuery.error instanceof Error ? workloadQuery.error.message : '后端接口异常'}
            </div>
          ) : workloadQuery.isLoading ? (
            <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
              正在加载人员实时手头事项…
            </div>
          ) : filteredCards.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500">
              暂无匹配人员卡片。可调整筛选条件、点击顶部「同步神兵」或在「AI 协同」中导入神兵数据。
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
              {filteredCards.map((card) => (
                <WorkloadCard
                  key={card.developer.id}
                  card={card}
                  onSelectRequirement={setSelectedRequirementId}
                />
              ))}
            </div>
          )}
        </div>

        {/* Tab Panel 2: Schedule Gantt */}
        <div
          id="panel-schedule"
          role="tabpanel"
          aria-labelledby="tab-schedule"
          hidden={activeTab !== 'schedule'}
        >
          <ScheduleGantt
            schedule={scheduleQuery.data}
            isLoading={scheduleQuery.isLoading}
            isError={scheduleQuery.isError}
            errorMessage={scheduleQuery.error instanceof Error ? scheduleQuery.error.message : null}
            weeks={scheduleWeeks}
            onChangeWeeks={setScheduleWeeks}
            onSelectRequirement={setSelectedRequirementId}
          />
        </div>

        {/* Tab Panel 3: UAT Test Support Work Items */}
        <div
          id="panel-uat-support"
          role="tabpanel"
          aria-labelledby="tab-uat-support"
          hidden={activeTab !== 'uat_support'}
        >
          <UatSupportPanel
            versions={summaryQuery.data?.unreleased_versions ?? []}
            developers={summaryQuery.data?.developers ?? []}
            selectedVersionId={selectedVersionId}
            onSelectRequirement={setSelectedRequirementId}
          />
        </div>
      </section>

      {/* Right Governance Drawer */}
      <RequirementDrawer
        requirementId={selectedRequirementId}
        developers={summaryQuery.data?.developers ?? []}
        onClose={() => setSelectedRequirementId(null)}
        onOpenQueue={() => { setSelectedRequirementId(null); setMergeOpen(true); }}
      />
      {mergeOpen && <MergeQueueModal onClose={() => setMergeOpen(false)} />}
      {createOpen && <CreateLocalRequirementModal
        developers={summaryQuery.data?.developers ?? []}
        onClose={() => setCreateOpen(false)}
        onCreated={(id) => { setCreateOpen(false); setSelectedRequirementId(id); }}
      />}
    </div>
  );
}
