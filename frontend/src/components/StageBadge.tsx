import { STAGE_LABELS, type DifficultyTier, type StageName } from '../api/types';

const STAGE_STYLES: Record<StageName, string> = {
  clarification: 'bg-slate-100 text-slate-700 ring-slate-300/80',
  development: 'bg-sky-50 text-sky-700 ring-sky-300/80',
  self_test: 'bg-violet-50 text-violet-700 ring-violet-300/80',
  cross_test: 'bg-amber-50 text-amber-800 ring-amber-300/80',
  code_review: 'bg-cyan-50 text-cyan-800 ring-cyan-300/80',
  code_review_fix: 'bg-fuchsia-50 text-fuchsia-800 ring-fuchsia-300/80',
  uat_test: 'bg-indigo-50 text-indigo-800 ring-indigo-300/80',
  prd_release: 'bg-emerald-50 text-emerald-700 ring-emerald-300/80',
};

const DIFFICULTY_STYLES: Record<DifficultyTier, string> = {
  XS: 'bg-slate-100 text-slate-600 ring-slate-200',
  S: 'bg-teal-50 text-teal-700 ring-teal-200',
  M: 'bg-blue-50 text-blue-700 ring-blue-200',
  L: 'bg-indigo-50 text-indigo-700 ring-indigo-200',
  XL: 'bg-orange-100 text-orange-800 ring-orange-300 font-semibold',
};

export function StageBadge({ stage, compact = false }: { stage: StageName; compact?: boolean }) {
  return (
    <span
      className={`inline-flex items-center rounded-md ring-1 ring-inset font-medium whitespace-nowrap ${
        compact ? 'px-1.5 py-0.5 text-[11px]' : 'px-2 py-0.5 text-xs'
      } ${STAGE_STYLES[stage]}`}
    >
      {STAGE_LABELS[stage]}
    </span>
  );
}

export function DifficultyBadge({
  difficulty,
  xlWarning = false,
}: {
  difficulty: DifficultyTier | null;
  xlWarning?: boolean;
}) {
  if (!difficulty) {
    return (
      <span
        title="尚未进行五档难度评估（点击需求卡片补充评估）"
        className="inline-flex items-center rounded-md bg-slate-50 px-1.5 py-0.5 text-[11px] text-slate-400 ring-1 ring-inset ring-slate-200/80"
      >
        未评估
      </span>
    );
  }
  return (
    <span
      title={xlWarning ? '建议拆分为多个 S/M 子需求' : `开发难度 ${difficulty}`}
      className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] ring-1 ring-inset tabular-nums ${DIFFICULTY_STYLES[difficulty]}`}
    >
      <span>{difficulty}</span>
      {xlWarning && <span className="text-[10px]">· 建议拆分</span>}
    </span>
  );
}
