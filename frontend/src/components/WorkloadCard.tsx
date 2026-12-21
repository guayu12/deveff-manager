import {
  AlertOctagon,
  Ban,
  Bug,
  Clock,
  Code2,
  GitPullRequestDraft,
  Handshake,
  Headset,
  Layers,
  RotateCcw,
} from 'lucide-react';
import {
  UAT_CATEGORY_LABELS,
  REWORK_TAGS,
  type ReworkTagCode,
  type DeveloperWorkloadCard,
} from '../api/types';
import { DifficultyBadge, StageBadge } from './StageBadge';

interface WorkloadCardProps {
  card: DeveloperWorkloadCard;
  onSelectRequirement: (requirementId: number) => void;
}

const ROLE_LABELS: Record<string, string> = {
  manager: '管理者',
  tech_lead: 'Tech Lead',
  developer: '开发',
};

export function WorkloadCard({ card, onSelectRequirement }: WorkloadCardProps) {
  const { developer } = card;

  return (
    <article
      className={`flex flex-col rounded-xl border bg-white p-4 shadow-xs transition ${
        card.is_overloaded
          ? 'border-rose-300 ring-1 ring-rose-200/80'
          : card.stalled_count > 0
            ? 'border-amber-300/90'
            : 'border-slate-200'
      }`}
    >
      {/* Card Header: Workload & Collaboration Focus ONLY (Anti-Gaming: NO personal reopen/quality totals) */}
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h3 className="truncate text-sm font-semibold text-slate-900">{developer.name}</h3>
            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">
              {ROLE_LABELS[developer.role] ?? developer.role}
            </span>
            <span className="font-mono text-[11px] text-slate-400">{developer.employee_id}</span>
          </div>

          <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-600 tabular-nums">
            <span
              className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 ring-1 ${
                card.context_switch_warning
                  ? 'bg-amber-50 text-amber-900 ring-amber-200'
                  : 'bg-slate-50 text-slate-600 ring-slate-200/80'
              }`}
            >
              <Layers className="h-3 w-3 opacity-70" aria-hidden="true" />
              跨 <strong>{card.spanning_unreleased_versions}</strong> 个版本
              {card.spanning_version_codes.length > 0 && (
                <span className="opacity-70">({card.spanning_version_codes.join(', ')})</span>
              )}
            </span>
            {card.code_reviewing_count > 0 && (
              <span
                title="研发中且已指派给此人的代码评审需求数"
                className="inline-flex items-center gap-1 rounded-md bg-cyan-50 px-1.5 py-0.5 text-cyan-800 ring-1 ring-cyan-200/70"
              >
                <Code2 className="h-3 w-3" aria-hidden="true" />
                待评审 {card.code_reviewing_count}
              </span>
            )}
            {card.cross_testing_count > 0 && (
              <span
                title="研发中且已指派给此人的交叉测试需求数"
                className="inline-flex items-center gap-1 rounded-md bg-teal-50 px-1.5 py-0.5 text-teal-700 ring-1 ring-teal-200/70"
              >
                <Handshake className="h-3 w-3" aria-hidden="true" />
                待交测 {card.cross_testing_count}
              </span>
            )}
            {card.open_uat_support_count > 0 && (
              <span
                title="名下进行中或待支持的 UAT 测试支持工作项"
                className="inline-flex items-center gap-1 rounded-md bg-indigo-50 px-1.5 py-0.5 text-indigo-800 ring-1 ring-indigo-200/70"
              >
                <Headset className="h-3 w-3" aria-hidden="true" />
                UAT 支持 {card.open_uat_support_count} ({card.open_uat_support_hours}h)
              </span>
            )}
          </div>
        </div>

        <div className="shrink-0 text-right tabular-nums">
          <div
            title="动手 WIP 为当前处于研发中的主责需求数"
            className={`inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-semibold ${
              card.is_overloaded
                ? 'bg-rose-100 text-rose-800'
                : 'bg-slate-100 text-slate-800'
            }`}
          >
            <span>动手 WIP {card.active_wip_count}</span>
          </div>
          {card.total_owned_count > card.active_wip_count && (
            <div className="mt-0.5 text-[10px] text-slate-400">
              在途共 {card.total_owned_count} 项
            </div>
          )}
        </div>
      </div>

      {/* Overload / capacity coordination alert banner */}
      {card.is_overloaded && card.overload_reason && (
        <div className="mt-3 flex items-center gap-1.5 rounded-lg bg-rose-50 px-2.5 py-1.5 text-xs font-medium text-rose-800 ring-1 ring-rose-200">
          <AlertOctagon className="h-3.5 w-3.5 shrink-0 text-rose-600" aria-hidden="true" />
          <span>{card.overload_reason}</span>
        </div>
      )}

      {/* Requirement list (Risk signals attached strictly at the requirement level) */}
      <div className="mt-3 flex-1 space-y-2">
        {card.active_requirements.length === 0 ? (
          <div className="rounded-lg border border-dashed border-slate-200 px-3 py-4 text-center text-xs text-slate-400">
            当前筛选条件下无在途主责需求
          </div>
        ) : (
          card.active_requirements.map((req) => (
            <button
              key={req.id}
              type="button"
              onClick={() => onSelectRequirement(req.id)}
              className={`block w-full rounded-lg border p-2.5 text-left transition hover:shadow-xs focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-slate-900 ${
                req.is_blocked
                  ? 'border-slate-300 bg-slate-100/70 hover:border-slate-400'
                  : req.repeat_reopen_review
                    ? 'border-rose-200 bg-rose-50/40 hover:border-rose-300'
                    : req.is_stalled
                      ? 'border-amber-200 bg-amber-50/40 hover:border-amber-300'
                      : 'border-slate-200/90 bg-slate-50/40 hover:border-slate-300 hover:bg-white'
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-mono text-[11px] font-semibold text-slate-700">
                    {req.external_id}
                  </span>
                  {req.version_code && (
                    <span className="rounded bg-slate-200/70 px-1.5 py-0.5 font-mono text-[10px] text-slate-700">
                      {req.version_code}
                    </span>
                  )}
                  <DifficultyBadge difficulty={req.difficulty} xlWarning={req.xl_split_warning} />
                </div>
                <StageBadge stage={req.current_stage} compact />
              </div>

              <p className="mt-1.5 line-clamp-2 text-xs font-medium text-slate-900">{req.title}</p>

              {/* Requirement-level operational risk & status chips */}
              <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px] tabular-nums">
                {req.is_blocked && (
                  <span
                    title={req.blocker_reason ?? '外部阻塞中（暂停停滞告警）'}
                    className="inline-flex items-center gap-0.5 rounded bg-slate-700 px-1.5 py-0.5 font-medium text-white"
                  >
                    <Ban className="h-3 w-3" aria-hidden="true" />
                    外部阻塞
                  </span>
                )}
                {req.is_stalled && (
                  <span
                    title={req.stall_reason ?? undefined}
                    className="inline-flex items-center gap-0.5 rounded bg-amber-100 px-1.5 py-0.5 font-medium text-amber-900"
                  >
                    <Clock className="h-3 w-3" aria-hidden="true" />
                    停滞 {req.stage_dwell_workdays}工作日
                  </span>
                )}
                {req.repeat_reopen_review && (
                  <span className="inline-flex items-center gap-0.5 rounded bg-rose-600 px-1.5 py-0.5 font-medium text-white">
                    <RotateCcw className="h-3 w-3" aria-hidden="true" />
                    重复打回待复盘
                  </span>
                )}
                {req.reopen_count > 0 && (
                  <span className="inline-flex items-center gap-0.5 rounded bg-rose-100 px-1.5 py-0.5 font-medium text-rose-800">
                    <GitPullRequestDraft className="h-3 w-3" aria-hidden="true" />
                    打回 {req.reopen_count} 次
                  </span>
                )}
                {(Object.keys(REWORK_TAGS) as ReworkTagCode[]).map((tag) => {
                  const count = req.rework_tag_counts?.[tag] ?? 0;
                  return count > 0 && (
                    <span key={tag} className="rounded bg-amber-50 px-1.5 py-0.5 text-amber-900">
                      {REWORK_TAGS[tag]}×{count}
                    </span>
                  );
                })}
                {req.open_defect_count > 0 && (
                  <span className="inline-flex items-center gap-0.5 rounded bg-slate-200/70 px-1.5 py-0.5 text-slate-700">
                    <Bug className="h-3 w-3" aria-hidden="true" />
                    Bug {req.open_defect_count}
                  </span>
                )}
                <span className="ml-auto text-[10px] text-slate-500">
                  {req.code_reviewer_name ? `CR：${req.code_reviewer_name} · ` : ''}
                  {req.cross_tester_name ? `交叉：${req.cross_tester_name}` : '未指派交测'}
                  {req.planned_release_date ? ` · ${req.planned_release_date.slice(5)}` : ''}
                </span>
              </div>
            </button>
          ))
        )}

        {/* Active UAT Support Work Items attached to this developer */}
        {card.active_uat_support_items && card.active_uat_support_items.length > 0 && (
          <div className="rounded-lg border border-indigo-200/80 bg-indigo-50/40 p-2">
            <div className="mb-1 flex items-center gap-1 text-[11px] font-semibold text-indigo-900">
              <Headset className="h-3 w-3 text-indigo-600" aria-hidden="true" />
              <span>UAT 测试支持事项（{card.active_uat_support_items.length}）</span>
            </div>
            <ul className="space-y-1">
              {card.active_uat_support_items.map((uat) => (
                <li
                  key={uat.id}
                  className="flex items-center justify-between gap-2 text-[11px] text-indigo-950"
                >
                  <span className="truncate">
                    <span className="mr-1 rounded bg-indigo-100 px-1 py-0.5 text-[10px] font-medium text-indigo-800">
                      {UAT_CATEGORY_LABELS[uat.category]}
                    </span>
                    {uat.title}
                  </span>
                  <span className="shrink-0 font-mono text-[10px] text-indigo-700">
                    {uat.estimated_hours}h
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </article>
  );
}
