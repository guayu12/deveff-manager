import { useState } from 'react';
import {
  AlertOctagon,
  AlertTriangle,
  Pause,
  Check,
  LockKeyhole,
  ArrowRight,
  Circle,
  Bug,
  Clock,
  GitPullRequestDraft,
  Layers,
} from 'lucide-react';
import {
  STAGE_LABELS,
  STAGE_ORDER,
  VERSION_KIND_LABELS,
  type VersionBrief,
  type VersionHealthSummary,
  type VersionPatch,
  type VersionStatus,
  type WorkbenchSummaryResponse,
} from '../api/types';

interface VersionHealthGridProps {
  summary?: WorkbenchSummaryResponse;
  isError?: boolean;
  errorMessage?: string | null;
  selectedVersionId: number | null;
  onSelectVersion: (versionId: number | null) => void;
  onChangeVersionStatus?: (version: Pick<VersionBrief, 'id' | 'updated_at'>, status: VersionStatus) => void;
  onSaveVersionSchedule?: (id: number, patch: VersionPatch) => Promise<unknown>;
  versionChangePending?: boolean;
  versionChangeError?: string;
}

const STATUS_BADGE = {
  planning: { label: '计划中', cls: 'state-neutral', Icon: Circle },
  active: { label: '推进中', cls: 'state-info', Icon: ArrowRight },
  frozen: { label: '封板', cls: 'state-neutral', Icon: LockKeyhole },
  released: { label: '已发布', cls: 'state-neutral', Icon: Check },
};


const actionStyle = 'rounded-md border border-edge px-2 py-1 text-xs text-slate-700 disabled:opacity-50';

function VersionScheduleEditor({ version, save, busy }: {
  version: VersionHealthSummary;
  save: NonNullable<VersionHealthGridProps['onSaveVersionSchedule']>;
  busy: boolean;
}) {
  const [draft, setDraft] = useState<{ freeze: string; release: string; updatedAt: string }>();
  return draft ? (
    <form className="grid gap-2 rounded-lg border border-edge bg-slate-50 p-2 sm:grid-cols-2"
      aria-label={`编辑 ${version.code} 排期`}
      onSubmit={async (event) => {
        event.preventDefault();
        if (busy) return;
        try {
          await save(version.id, {
            planned_freeze_date: draft.freeze || null,
            planned_release_date: draft.release || null,
            expected_updated_at: draft.updatedAt,
          });
          setDraft(undefined);
        } catch {
          // The mutation error appears above the grid. Keep the draft available for review.
        }
      }}
    >
      <label className="flex flex-col gap-1 text-xs">计划封板日
        <input type="date" value={draft.freeze} disabled={busy}
          className="rounded border border-control bg-white p-1.5"
          onChange={(event) => setDraft({ ...draft, freeze: event.target.value })} />
      </label>
      <label className="flex flex-col gap-1 text-xs">计划上线日
        <input type="date" value={draft.release} disabled={busy}
          className="rounded border border-control bg-white p-1.5"
          onChange={(event) => setDraft({ ...draft, release: event.target.value })} />
      </label>
      <div className="flex gap-2 sm:col-span-2">
        <button type="submit" className={actionStyle} disabled={busy}>保存排期</button>
        <button type="button" className={actionStyle} disabled={busy}
          onClick={() => setDraft(undefined)}>取消</button>
      </div>
    </form>
  ) : (
    <button type="button" className={actionStyle} disabled={busy || !version.updated_at}
      onClick={() => version.updated_at && setDraft({
        freeze: version.planned_freeze_date ?? '',
        release: version.planned_release_date ?? '',
        updatedAt: version.updated_at,
      })}>
      编辑排期
    </button>
  );
}

function VersionCard({
  version,
  selected,
  onSelect,
}: {
  version: VersionHealthSummary;
  selected: boolean;
  onSelect: () => void;
}) {
  const { label, cls, Icon } = STATUS_BADGE[version.status];

  return (
    <button
      type="button"
      onClick={onSelect}
      aria-pressed={selected}
      className={`group flex w-full flex-col rounded-xl border bg-white p-4 text-left transition ${
        selected ? 'border-action ring-2 ring-action/15' : 'border-edge hover:border-control'
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="font-mono text-sm font-semibold text-ink">{version.code}</span>
            <span className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-medium ${cls}`}>
              <Icon className="h-3 w-3" aria-hidden="true" />{label}
            </span>
            <span className="rounded-md bg-slate-100 px-1.5 py-0.5 text-[11px] font-medium text-slate-700">
              {VERSION_KIND_LABELS[version.version_kind]}
            </span>
          </div>
          <p className="mt-0.5 truncate text-xs text-ink-muted">{version.name}</p>
        </div>
        <div className="text-right tabular-nums">
          <div className="text-sm font-semibold text-ink">
            在途 {version.in_flight_requirements ?? version.total_requirements - version.uat_passed_count} / 总计 {version.total_requirements}
          </div>
          <div className="text-[11px] text-ink-muted">阶段估算 {version.completion_pct}%</div>
        </div>
      </div>

      {/* Progress bar */}
      <div className="mt-3 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
        <div
          className="h-full rounded-full bg-plan-mark transition-all"
          style={{ width: `${Math.min(100, Math.max(4, version.completion_pct))}%` }}
        />
      </div>

      <div className="mt-3 grid grid-cols-3 gap-1 text-center tabular-nums">
        {STAGE_ORDER.map((stage) => (
          <div key={stage} className="rounded bg-slate-50 px-1 py-1">
            <div className="text-xs font-semibold text-slate-800">
              {version.stage_counts[stage] ?? 0}
            </div>
            <div className="truncate text-[10px] text-ink-muted">{STAGE_LABELS[stage]}</div>
          </div>
        ))}
      </div>

      {/* Key dates + severity-first defect/blocker/UAT health footer */}
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2.5 text-[11px] text-ink-muted tabular-nums">
        <span>
          封板 {version.planned_freeze_date ?? '--'} · 上线 {version.planned_release_date ?? '--'}
        </span>
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1">
            <Bug className="h-3 w-3 text-ink-muted" aria-hidden="true" />
            未闭环 <strong>{version.open_defects}</strong>
            {version.p0_p1_open_defects > 0 && version.version_kind !== 'closed_backlog' && (
              <span className="font-semibold text-risk-ink">
                (P0/P1:{version.p0_p1_open_defects})
              </span>
            )}
          </span>
          {version.open_uat_support_count > 0 && (
            <span className="rounded bg-info-bg px-1.5 py-0.5 font-medium text-indigo-700">
              UAT支持 {version.open_uat_support_count}
            </span>
          )}
          {version.blocked_count > 0 && (
            <span className="inline-flex items-center gap-0.5 text-slate-700">
              <Pause className="h-3 w-3 text-ink-muted" aria-hidden="true" />
              阻塞 {version.blocked_count}
            </span>
          )}
          {version.reopen_total > 0 && version.version_kind !== 'closed_backlog' && (
            <span className="inline-flex items-center gap-0.5 text-warn-ink">
              <GitPullRequestDraft className="h-3 w-3" aria-hidden="true" />
              打回 {version.reopen_total}
            </span>
          )}
          {version.stalled_count > 0 && (
            <span className="inline-flex items-center gap-0.5 text-warn-ink">
              <Clock className="h-3 w-3" aria-hidden="true" />
              停滞 {version.stalled_count}
            </span>
          )}
        </div>
      </div>

      {version.defect_redline_triggered && (
        <div className="mt-2.5 flex items-center gap-1.5 rounded-lg bg-risk-bg px-2.5 py-1.5 text-xs font-medium text-risk-ink">
          <AlertOctagon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>
            缺陷风险红灯：
            {version.defect_redline_reason ??
              `人均未闭环 Bug ${version.defects_per_developer} > 3.0`}
            （建议优先收敛缺陷）
          </span>
        </div>
      )}
    </button>
  );
}

export function VersionHealthGrid({
  summary,
  isError,
  errorMessage,
  selectedVersionId,
  onSelectVersion,
  onChangeVersionStatus,
  onSaveVersionSchedule,
  versionChangePending,
  versionChangeError,
}: VersionHealthGridProps) {
  if (isError) {
    return (
      <div
        role="alert"
        className="rounded-xl border border-risk-mark bg-risk-bg px-4 py-3 text-xs text-risk-ink"
      >
        加载版本健康摘要失败：{errorMessage ?? '请检查本地后端服务状态。'}
      </div>
    );
  }

  if (!summary) return null;

  const activeVersions = summary.unreleased_versions.filter((version) => version.version_kind !== 'closed_backlog');
  const backlogVersions = summary.unreleased_versions.filter((version) => version.version_kind === 'closed_backlog');
  const renderVersion = (version: VersionHealthSummary) => (
    <article key={version.id} className="space-y-1">
      <VersionCard
        version={version}
        selected={selectedVersionId === version.id}
        onSelect={() => onSelectVersion(selectedVersionId === version.id ? null : version.id)}
      />
      <div className="flex flex-wrap items-start gap-2">
        {onChangeVersionStatus && (
          <button type="button" disabled={versionChangePending}
            aria-label={`标为已发布 ${version.code}`}
            onClick={() => onChangeVersionStatus(version, 'released')}
            className={actionStyle}>
            标为已发布
          </button>
        )}
        {onSaveVersionSchedule && (
          <VersionScheduleEditor version={version} save={onSaveVersionSchedule}
            busy={Boolean(versionChangePending)} />
        )}
      </div>
    </article>
  );

  return (
    <section aria-label="并行版本健康摘要" className="space-y-3">
      {versionChangeError && <p role="alert" className="text-xs text-risk-ink">{versionChangeError}</p>}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Layers className="h-4 w-4 text-ink-muted" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-ink">
            并行月版本 {summary.active_unreleased_monthly_versions} / {summary.parallel_version_limit}
          </h2>
          {selectedVersionId !== null && (
            <button
              type="button"
              onClick={() => onSelectVersion(null)}
              className="rounded-md bg-slate-200/80 px-2 py-0.5 text-xs text-slate-700 hover:bg-slate-200"
            >
              清除版本筛选
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-3 text-xs text-ink-muted tabular-nums">
          <span>
            在途需求 <strong className="text-ink">{summary.overall_requirements_active}</strong>
          </span>
          <span>
            高优缺陷 P0/P1{' '}
            <strong className="text-risk-ink">{summary.overall_open_p0_p1_defects ?? 0}</strong>
          </span>
          <span>
            外部阻塞 <strong className="text-slate-800">{summary.overall_blocked_count ?? 0}</strong>
          </span>
          <span>
            工作日停滞 <strong className="text-warn-ink">{summary.overall_stalled_count}</strong>
          </span>
          <span>
            待处理 UAT 支持{' '}
            <strong className="text-indigo-700">{summary.overall_open_uat_support ?? 0}</strong>
          </span>
        </div>
      </div>

      {summary.parallel_version_limit_exceeded && (
        <div
          role="alert"
          className="flex items-center gap-2 rounded-xl border border-amber-300 bg-warn-bg px-4 py-2.5 text-xs font-medium text-warn-ink"
        >
          <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" aria-hidden="true" />
          <span>
            当前有 {summary.active_unreleased_monthly_versions} 个未发布月版本，超过并行上限 {summary.parallel_version_limit} 个。
          </span>
        </div>
      )}

      {summary.unreleased_versions.length === 0 ? (
        <div className="rounded-xl border border-dashed border-control bg-white px-6 py-8 text-center text-sm text-ink-muted">
          当前没有未发布版本。
        </div>
      ) : null}
      {activeVersions.length > 0 && (
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
          {activeVersions.map(renderVersion)}
        </div>
      )}
      {backlogVersions.length > 0 && (
        <details className="rounded-lg border border-edge bg-slate-50 px-3 py-2 text-ink-muted">
          <summary className="cursor-pointer text-xs font-medium">
            关闭搁置版本（{backlogVersions.length}）
          </summary>
          <div className="mt-2 grid grid-cols-1 gap-3 lg:grid-cols-3">
            {backlogVersions.map(renderVersion)}
          </div>
        </details>
      )}
      {!!summary.released_versions?.length && (
        <details className="rounded-lg border border-edge bg-slate-50 px-3 py-2 text-sm">
          <summary className="cursor-pointer font-medium">已发布版本（{summary.released_versions.length}）</summary>
          <ul className="mt-2 space-y-1">
            {summary.released_versions.map((version) => (
              <li key={version.id} className="flex items-center gap-2">
                <span>{version.code} · {version.name}</span>
                {onChangeVersionStatus && <button type="button" disabled={versionChangePending}
                  aria-label={`恢复进行中 ${version.code}`}
                  className="rounded-md border border-edge px-2 py-1 text-xs"
                  onClick={() => onChangeVersionStatus(version, 'active')}>恢复进行中</button>}
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
