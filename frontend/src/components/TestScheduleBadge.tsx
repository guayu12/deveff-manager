import { AlertCircle, ArrowLeft, Check, Clock, Minus } from 'lucide-react';
import type { TestScheduleStatus } from '../api/types';
import { beijingInput, testResultText } from '../api/testSchedule';

const statusStyle = {
  due: ['state-warn', Clock],
  overdue: ['state-risk', AlertCircle],
  early: ['state-success', ArrowLeft],
  late: ['state-late', Check],
  on_time: ['state-neutral', Check],
  recorded: ['state-neutral', Check],
  unrecorded: ['state-neutral', Minus],
  pending: ['state-neutral', Minus],
} as const;

export function TestScheduleBadge({ value, time = false, seconds = false, stagePending = false }: {
  value: TestScheduleStatus; time?: boolean; seconds?: boolean; stagePending?: boolean;
}) {
  const [tone, Icon] = statusStyle[value.status];
  const actual = value.actual_test_at && time
    ? beijingInput(value.actual_test_at).replace('T', ' ').slice(0, seconds ? 19 : 16)
    : value.actual_date;
  const actualText = actual ?? (value.status === 'unrecorded' ? '未记录' : '未提测');
  return (
    <span className="inline-flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px] tabular-nums">
      <span className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-semibold ${tone}`}>
        <Icon className="h-3 w-3 shrink-0" aria-hidden="true" />
        {testResultText(value)}
      </span>
      <span className="text-ink-muted">计划提测 {value.planned_date ?? '未记录'}</span>
      <span className="text-ink-muted">实际提测 {actualText}</span>
      {stagePending && (value.actual_date || value.returned_from_uat) && (
        <span className="text-ink-muted">{value.returned_from_uat ? '打回后开发' : '已记提测 · 请核对阶段'}</span>
      )}
    </span>
  );
}
