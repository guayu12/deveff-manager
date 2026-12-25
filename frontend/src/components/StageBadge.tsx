import { Circle, ClipboardCheck, Code2, FileText, FlaskConical, Check } from 'lucide-react';
import { STAGE_LABELS, type DifficultyTier, type StageName } from '../api/types';

const STAGE_ICONS = {
  new: Circle,
  tech_review: FileText,
  development: Code2,
  uat_test: FlaskConical,
  uat_acceptance: ClipboardCheck,
  completed: Check,
};

export function StageBadge({ stage, compact = false }: { stage: StageName; compact?: boolean }) {
  const Icon = STAGE_ICONS[stage];
  return (
    <span data-stage={stage}
      className={`stage-badge inline-flex items-center gap-1 rounded-md font-medium whitespace-nowrap ${
        compact ? 'px-1.5 py-0.5 text-[11px]' : 'px-2 py-0.5 text-xs'
      }`}
    >
      <Icon className="h-3 w-3 shrink-0" aria-hidden="true" />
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
  return (
    <span
      title={xlWarning ? '建议拆分为多个 S/M 子需求' : undefined}
      className="state-neutral inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] tabular-nums"
    >
      {difficulty ?? '未评估'}
      {xlWarning && <span className="text-[10px]">· 建议拆分</span>}
    </span>
  );
}
