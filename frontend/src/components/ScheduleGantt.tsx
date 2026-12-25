import type { ReactNode } from 'react';
import { AlertTriangle, CalendarRange, Clock3, RotateCcw } from 'lucide-react';
import { STAGE_LABELS, type StageName, type TestScheduleStatus, type WorkbenchScheduleResponse } from '../api/types';
import { testResultText } from '../api/testSchedule';
import { TestScheduleBadge } from './TestScheduleBadge';
import { StageBadge } from './StageBadge';

interface ScheduleGanttProps {
  schedule?: WorkbenchScheduleResponse;
  isLoading?: boolean;
  isError?: boolean;
  errorMessage?: string | null;
  weeks: number;
  onChangeWeeks: (weeks: number) => void;
  onChangeStart?: (date: string | null) => void;
  onSelectRequirement: (requirementId: number) => void;
}

const LANE = 'gantt-lane';
const STICKY_CELL = 'sticky left-0 z-20 min-w-0 border-r border-edge';
const DAY_MS = 86_400_000;

function dayNumber(iso: string) {
  return Date.parse(iso) / DAY_MS;
}

function TimelineSegment({ start, end, windowStart, days, tone, label, caption, onClick }: {
  start: string;
  end: string;
  windowStart: number;
  days: number;
  tone: string;
  label: string;
  caption?: string;
  onClick: () => void;
}) {
  const first = Math.max(0, dayNumber(start) - windowStart);
  const last = Math.min(days - 1, dayNumber(end) - windowStart);
  if (first > last) return null;
  const span = last - first + 1;
  return (
    <button
      type="button"
      aria-label={label}
      title={`${label} · ${start} 至 ${end}`}
      onClick={onClick}
      className={`gantt-segment ${tone}`}
      style={{ left: `${100 * first / days}%`, width: `${100 * span / days}%` }}
    >
      {caption && span >= 3 && <span className="gantt-caption" aria-hidden="true">{caption}</span>}
      {tone.startsWith('gantt-due') && <Clock3 className="h-3 w-3" aria-hidden="true" />}
    </button>
  );
}

function TimelinePoint({ date, windowStart, days, actual = false, externalId, onClick }: {
  date: string | null;
  windowStart: number;
  days: number;
  actual?: boolean;
  externalId: string;
  onClick: () => void;
}) {
  if (!date) return null;
  const offset = dayNumber(date) - windowStart;
  if (offset < 0 || offset >= days) return null;
  const label = `${externalId} ${actual ? '首次实际提测' : '计划提测'} ${date}`;
  return (
    <button type="button" aria-label={label} title={label} onClick={onClick}
      className={`gantt-point ${actual ? 'gantt-point-actual' : ''}`}
      style={{ left: `clamp(8px, ${100 * (offset + 1) / days}%, calc(100% - 8px))` }} />
  );
}

function TestDeviationSegment({ status, externalId, windowStart, days, onClick }: {
  status: TestScheduleStatus | null;
  externalId: string;
  windowStart: number;
  days: number;
  onClick: () => void;
}) {
  if (!status?.segment_start || !status.segment_end) return null;
  const label = testResultText(status);
  const caption = status.status === 'late' ? `延期 ${status.days} 天` : label;
  return (
    <TimelineSegment start={status.segment_start} end={status.segment_end} windowStart={windowStart}
      days={days} tone={`gantt-${status.status}`} label={`${externalId} ${label}`}
      caption={caption} onClick={onClick} />
  );
}

function ScheduleTotals({ status }: { status: TestScheduleStatus | null }) {
  if (!status) return null;
  return <>
    {status.planned_days != null && <span>计划 {status.planned_days} 天</span>}
    {status.elapsed_days != null && (
      <strong className="font-semibold text-ink">
        第 {status.elapsed_days} 天{status.actual_date ? '提测' : '未提测'}
      </strong>
    )}
  </>;
}

function RequirementLabel({ externalId, title, versionCode, stage, status, children, onClick }: {
  externalId: string;
  title: string;
  versionCode: string | null;
  stage: StageName;
  status: TestScheduleStatus | null;
  children?: ReactNode;
  onClick: () => void;
}) {
  return (
    <div className={`${STICKY_CELL} bg-white`}>
      <button
        type="button"
        title={`${externalId} ${title}`}
        onClick={onClick}
        className="block h-full w-full px-2.5 py-1.5 text-left hover:bg-canvas focus-visible:-outline-offset-2"
      >
        <span className="flex items-center gap-1.5 text-xs font-semibold text-ink">
          <span className="shrink-0 font-mono">{externalId}</span>
          <span className="truncate">{title}</span>
        </span>
        <span className="my-0.5 flex flex-wrap items-center gap-1.5 text-[11px] text-ink-muted">
          {versionCode && <span>{versionCode}</span>}
          <StageBadge stage={stage} compact />
        </span>
        {children}
        {status && <span className="block"><TestScheduleBadge value={status} /></span>}
        <span className="gantt-totals-inline"><ScheduleTotals status={status} /></span>
      </button>
    </div>
  );
}

export function ScheduleGantt({
  schedule, isLoading, isError, errorMessage, weeks, onChangeWeeks, onChangeStart, onSelectRequirement,
}: ScheduleGanttProps) {
  if (isError) {
    return (
      <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-6 text-center text-xs text-rose-800">
        加载排期甘特图失败：{errorMessage ?? '请检查本地后端服务。'}
      </div>
    );
  }
  if (isLoading || !schedule) {
    return <div className="rounded-xl border border-edge bg-white p-8 text-center text-sm text-slate-500">正在加载排期甘特图…</div>;
  }

  const windowStart = dayNumber(schedule.window_start);
  const totalDays = dayNumber(schedule.window_end) - windowStart + 1;
  const todayIndex = dayNumber(schedule.today_date) - windowStart;
  const shift = (n: number) => new Date((windowStart + n) * DAY_MS).toISOString().slice(0, 10);
  const days = Array.from({ length: totalDays }, (_, index) => {
    const day = new Date((windowStart + index) * DAY_MS);
    return { day, monday: day.getUTCDay() === 1, weekend: [0, 6].includes(day.getUTCDay()) };
  });
  const dayColumns = { gridTemplateColumns: `repeat(${totalDays}, minmax(0, 1fr))` };
  const timeline = (children: ReactNode) => (
    <div className="relative min-h-9">
      <div aria-hidden="true" className="pointer-events-none absolute inset-0 grid" style={dayColumns}>
        {days.map(({ monday, weekend }, index) => (
          <div key={index} className={`border-r border-slate-100 ${monday ? 'border-l border-l-slate-200' : ''} ${weekend ? 'bg-slate-50' : ''}`} />
        ))}
      </div>
      {todayIndex >= 0 && todayIndex < totalDays && (
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 border-l border-dashed border-plan-mark"
          style={{ left: `${(todayIndex + 0.5) * 100 / totalDays}%` }}
        />
      )}
      {children}
    </div>
  );

  return (
    <div className="rounded-xl border border-edge bg-white shadow-xs">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-edge px-4 py-3">
        <div>
          <div className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
            <CalendarRange className="h-4 w-4 text-slate-600" aria-hidden="true" />
            排期窗口：{schedule.window_start} ~ {schedule.window_end}
          </div>
          <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-700">
            <span className="text-plan-ink">灰蓝段：计划内时段</span>
            <span className="text-plan-ink">│ 计划提测</span>
            <span className="text-ink">◆ 首次实际提测</span>
            <span className="text-warn-ink">◷ 今日应提测</span>
            <span className="text-risk-ink">红实线：仍在延期</span>
            <span className="text-late-ink">淡红斜纹：晚提测</span>
            <span className="text-success-ink">绿虚线：提前提测</span>
            <span className="text-conflict-ink">紫框：排期冲突</span>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {onChangeStart && (
            <div className="flex gap-1">
              <button type="button" className="rounded-md border border-control px-2 py-1" onClick={() => onChangeStart(shift(-7))}>前一周</button>
              <button type="button" className="rounded-md border border-control px-2 py-1" onClick={() => onChangeStart(null)}>本周</button>
              <button type="button" className="rounded-md border border-control px-2 py-1" onClick={() => onChangeStart(shift(7))}>后一周</button>
            </div>
          )}
          <div className="flex gap-1 rounded-lg bg-canvas p-0.5">
          {[2, 3, 4].map((w) => (
            <button
              key={w}
              type="button"
              onClick={() => onChangeWeeks(w)}
              aria-pressed={weeks === w}
              className={`rounded-md px-2.5 py-1 font-medium transition ${weeks === w ? 'bg-white text-slate-900 shadow-2xs' : 'text-slate-600 hover:text-slate-900'}`}
            >
              {w} 周
            </button>
          ))}
          </div>
        </div>
      </div>

      <div className="overflow-x-auto" role="region" tabIndex={0} aria-label="排期时间轴">
        <div className="min-w-[880px]">
          <div className={`${LANE} border-b border-edge bg-slate-50 text-[11px] font-medium text-slate-600`}>
            <div className={`${STICKY_CELL} bg-slate-50 px-3 py-2`}>研发成员 / 需求</div>
            <div className="grid tabular-nums" style={dayColumns}>
              {days.map(({ day, monday, weekend }, index) => (
                <div key={index} className={`border-r border-edge/70 py-2 text-center ${index === todayIndex
                  ? 'bg-info-bg font-semibold text-info-ink' : weekend ? 'bg-slate-100/80 text-slate-600' : ''}`}>
                  {monday || totalDays <= 14 || index === todayIndex
                    ? `${day.getUTCMonth() + 1}/${day.getUTCDate()}` : day.getUTCDate()}
                </div>
              ))}
            </div>
            <div className="gantt-totals">从计划开始日算起</div>
          </div>
          {schedule.rows.map((row) => (
            <div key={row.developer?.id ?? 'unassigned'} className="divide-y divide-slate-100 border-b border-edge">
              <div className={`${LANE} bg-slate-50`}>
                <div className={`${STICKY_CELL} space-y-1 bg-slate-50 px-3 py-2`}>
                  <div className="flex items-baseline justify-between gap-1 text-xs">
                    <span className="truncate font-semibold text-slate-900">{row.developer?.name ?? '待分配需求'}</span>
                    {row.developer && <span className="shrink-0 text-slate-600">{row.scheduled_count} 已排</span>}
                  </div>
                  {row.developer && (
                    <div className="flex flex-wrap gap-x-2 text-[10px] text-slate-600">
                      <span>跨 {row.spanning_version_count} 个版本</span>
                      {!!row.released_to_uat_count && <span className="text-success-ink">UAT/验收已释放 {row.released_to_uat_count} 项</span>}
                    </div>
                  )}
                  {row.has_parallel_version_conflict && (
                    <div title={row.conflict_pairs.join('、')} className="flex items-center gap-1 text-[10px] text-conflict-ink">
                      <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
                      <span className="truncate">冲突 {row.conflict_pairs[0]}</span>
                    </div>
                  )}
                </div>
                {timeline(row.bars.length === 0 && row.first_tests.length === 0 && (
                  <span className="relative inline-block px-3 py-2 text-[11px] text-slate-600">当前窗口内无已排期任务</span>
                ))}
              </div>

              {row.bars.map((bar) => {
                const open = () => onSelectRequirement(bar.requirement_id);
                const status = bar.test_schedule;
                const conflictRing = bar.has_overlap_conflict ? 'gantt-conflict' : '';
                const conflictLabel = bar.has_overlap_conflict ? ' · 并行版本冲突' : '';
                return (
                  <div key={bar.requirement_id} className={LANE}>
                    <RequirementLabel externalId={bar.external_id} title={bar.title} versionCode={bar.version_code}
                      stage={bar.current_stage} status={status} onClick={open}>
                      <span className="block text-[10px] text-slate-600"
                        title={`开始 ${bar.start_date} ~ ${bar.is_date_inherited ? '封板' : '提测'} ${bar.end_date}${bar.release_date ? ` · 版本上线：${bar.release_date}` : ''}`}>
                        {status?.actual_date || status?.returned_from_uat ? '当前计划 ' : ''}{bar.start_date} ~ {bar.end_date}{bar.is_date_inherited ? '（封板）' : ''}
                        {bar.repeat_reopen_review && <RotateCcw className="ml-1 inline h-3 w-3" aria-label="重复打回待复盘" />}
                      </span>
                    </RequirementLabel>
                    {timeline(<>
                      <TimelineSegment start={bar.start_date} end={bar.end_date} windowStart={windowStart} days={totalDays}
                        tone={`gantt-plan ${conflictRing}`}
                        label={`${bar.external_id} ${STAGE_LABELS[bar.current_stage]}研发计划${conflictLabel}`}
                        caption={status?.planned_days ? `计划 ${status.planned_days} 天` : undefined} onClick={open} />
                      <TimelinePoint date={status?.planned_date ?? null} externalId={bar.external_id}
                        windowStart={windowStart} days={totalDays} onClick={open} />
                      {status?.status === 'due' && status.planned_date && (
                        <TimelineSegment start={status.planned_date} end={status.planned_date} windowStart={windowStart} days={totalDays}
                          tone={`gantt-due ${conflictRing}`}
                          label={`${bar.external_id} 今日应提测${conflictLabel}`} onClick={open} />
                      )}
                      {status?.status === 'overdue' && <TestDeviationSegment status={status} externalId={bar.external_id}
                        windowStart={windowStart} days={totalDays} onClick={open} />}
                    </>)}
                    <div className="gantt-totals"><ScheduleTotals status={status} /></div>
                  </div>
                );
              })}

              {row.first_tests.length > 0 && (
                <div className={`${LANE} bg-slate-50`}>
                  <p className={`${STICKY_CELL} bg-slate-50 px-3 py-1 text-[11px] font-medium text-slate-700`}>首次提测</p>
                </div>
              )}
              {row.first_tests.map((item) => {
                const open = () => onSelectRequirement(item.requirement_id);
                return (
                  <div key={item.requirement_id} className={LANE}>
                    <RequirementLabel externalId={item.external_id} title={item.title} versionCode={item.version_code}
                      stage={item.current_stage} status={item.test_schedule} onClick={open} />
                    {timeline(<>
                      {item.first_plan_start && item.first_plan_end && (
                        <TimelineSegment start={item.first_plan_start} end={item.first_plan_end}
                          windowStart={windowStart} days={totalDays} tone="gantt-plan"
                          label={`${item.external_id} 首次开发计划内时段`}
                          caption={item.test_schedule.status !== 'early' && item.test_schedule.planned_days
                            ? `计划 ${item.test_schedule.planned_days} 天` : undefined} onClick={open} />
                      )}
                      <TestDeviationSegment status={item.test_schedule} externalId={item.external_id}
                        windowStart={windowStart} days={totalDays} onClick={open} />
                      <TimelinePoint date={item.test_schedule.planned_date} externalId={item.external_id}
                        windowStart={windowStart} days={totalDays} onClick={open} />
                      <TimelinePoint date={item.test_schedule.actual_date} actual externalId={item.external_id}
                        windowStart={windowStart} days={totalDays} onClick={open} />
                    </>)}
                    <div className="gantt-totals"><ScheduleTotals status={item.test_schedule} /></div>
                  </div>
                );
              })}

              {row.unscheduled_items.length > 0 && (
                <div className={`${LANE} bg-amber-50/40`}>
                  <p className={`${STICKY_CELL} bg-amber-50 px-3 py-1 text-[11px] font-medium text-amber-900`}>待排期：</p>
                </div>
              )}
              {row.unscheduled_items.map((item) => {
                const open = () => onSelectRequirement(item.requirement_id);
                return (
                  <div key={item.requirement_id} className={LANE}>
                    <RequirementLabel externalId={item.external_id} title={item.title} versionCode={item.version_code}
                      stage={item.current_stage} status={item.test_schedule} onClick={open}>
                      <span className="text-[10px] text-amber-900">{item.reason}</span>
                    </RequirementLabel>
                    {timeline(<>
                      {item.test_schedule?.status === 'overdue' && <TestDeviationSegment
                        status={item.test_schedule} externalId={item.external_id}
                        windowStart={windowStart} days={totalDays} onClick={open} />}
                      {item.test_schedule?.status === 'due' && item.test_schedule.planned_date && (
                        <TimelineSegment start={item.test_schedule.planned_date} end={item.test_schedule.planned_date}
                          windowStart={windowStart} days={totalDays} tone="gantt-due"
                          label={`${item.external_id} 今日应提测`} onClick={open} />
                      )}
                      <TimelinePoint date={item.test_schedule?.planned_date ?? null} externalId={item.external_id}
                        windowStart={windowStart} days={totalDays} onClick={open} />
                    </>)}
                    <div className="gantt-totals"><ScheduleTotals status={item.test_schedule} /></div>
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
