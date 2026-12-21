import { AlertTriangle, CalendarRange, RotateCcw } from 'lucide-react';
import {
  STAGE_LABELS,
  type ScheduleBarItem,
  type WorkbenchScheduleResponse,
} from '../api/types';

interface ScheduleGanttProps {
  schedule?: WorkbenchScheduleResponse;
  isLoading?: boolean;
  isError?: boolean;
  errorMessage?: string | null;
  weeks: number;
  onChangeWeeks: (weeks: number) => void;
  onSelectRequirement: (requirementId: number) => void;
}

const VERSION_BAR_STYLES: Record<string, { bg: string; dot: string; border: string }> = {
  sky: { bg: 'bg-sky-500/90 text-white', dot: 'bg-sky-500', border: 'border-sky-600' },
  violet: { bg: 'bg-violet-500/90 text-white', dot: 'bg-violet-500', border: 'border-violet-600' },
  emerald: {
    bg: 'bg-emerald-600/90 text-white',
    dot: 'bg-emerald-600',
    border: 'border-emerald-700',
  },
  amber: { bg: 'bg-amber-500/95 text-slate-950', dot: 'bg-amber-500', border: 'border-amber-600' },
  rose: { bg: 'bg-rose-500/90 text-white', dot: 'bg-rose-500', border: 'border-rose-600' },
  slate: { bg: 'bg-slate-600 text-white', dot: 'bg-slate-600', border: 'border-slate-700' },
};

function parseIsoDay(iso: string): number {
  const [y, m, d] = iso.split('-').map(Number);
  return Math.floor(Date.UTC(y, m - 1, d) / 86_400_000);
}

function buildDayList(
  startIso: string,
  endIso: string,
): { iso: string; label: string; isMonday: boolean; isWeekend: boolean }[] {
  const startDay = parseIsoDay(startIso);
  const endDay = parseIsoDay(endIso);
  const days: { iso: string; label: string; isMonday: boolean; isWeekend: boolean }[] = [];
  for (let d = startDay; d <= endDay; d += 1) {
    const dt = new Date(d * 86_400_000);
    const iso = dt.toISOString().slice(0, 10);
    const dow = dt.getUTCDay();
    days.push({
      iso,
      label: `${dt.getUTCMonth() + 1}/${dt.getUTCDate()}`,
      isMonday: dow === 1,
      isWeekend: dow === 0 || dow === 6,
    });
  }
  return days;
}

function computeBarGeometry(
  bar: ScheduleBarItem,
  windowStartDay: number,
  totalDays: number,
): { leftPct: number; widthPct: number } {
  const s = Math.max(windowStartDay, parseIsoDay(bar.start_date));
  const e = Math.min(windowStartDay + totalDays - 1, parseIsoDay(bar.end_date));
  const span = Math.max(1, e - s + 1);
  const leftPct = ((s - windowStartDay) / totalDays) * 100;
  const rawWidthPct = Math.max((span / totalDays) * 100, 4);
  // Clamp width so bar NEVER overflows past the right edge of the timeline window
  const widthPct = Math.min(rawWidthPct, Math.max(2, 100 - leftPct));
  return { leftPct, widthPct };
}

export function ScheduleGantt({
  schedule,
  isLoading,
  isError,
  errorMessage,
  weeks,
  onChangeWeeks,
  onSelectRequirement,
}: ScheduleGanttProps) {
  if (isError) {
    return (
      <div
        role="alert"
        className="rounded-xl border border-rose-200 bg-rose-50 p-6 text-center text-xs text-rose-800"
      >
        加载排期甘特图失败：{errorMessage ?? '请检查本地后端服务。'}
      </div>
    );
  }

  if (isLoading || !schedule) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
        正在加载排期甘特图…
      </div>
    );
  }

  const days = buildDayList(schedule.window_start, schedule.window_end);
  const windowStartDay = parseIsoDay(schedule.window_start);
  const totalDays = Math.max(1, days.length);
  const todayIso = schedule.today_date;
  const todayIdx = days.findIndex((d) => d.iso === todayIso);

  return (
    <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
      {/* Toolbar & Legend */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-4 py-3">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
            <CalendarRange className="h-4 w-4 text-slate-600" aria-hidden="true" />
            <span>
              排期窗口：{schedule.window_start} ~ {schedule.window_end}
            </span>
          </div>
          <p className="w-full text-xs text-slate-600">
            研发占用周期：计划开始 → 计划提测（进入 UAT测试 / UAT验收后自动释放开发人力）
          </p>

          <div className="flex flex-wrap items-center gap-2 text-xs">
            {schedule.versions.map((ver) => {
              const style = VERSION_BAR_STYLES[ver.color_key] ?? VERSION_BAR_STYLES.slate;
              return (
                <span
                  key={ver.id}
                  className="inline-flex items-center gap-1.5 rounded-md bg-slate-50 px-2 py-0.5 text-slate-700 ring-1 ring-slate-200"
                >
                  <span className={`h-2.5 w-2.5 rounded-full ${style.dot}`} aria-hidden="true" />
                  <span className="font-mono font-medium">{ver.code}</span>
                </span>
              );
            })}
            <span className="inline-flex items-center gap-1 rounded-md bg-rose-50 px-2 py-0.5 text-rose-700 ring-1 ring-rose-200">
              <AlertTriangle className="h-3 w-3" aria-hidden="true" />
              红框 = 并行版本时间冲突
            </span>
          </div>
        </div>

        <div className="flex items-center gap-1 rounded-lg bg-slate-100 p-0.5 text-xs">
          {[2, 3, 4].map((w) => (
            <button
              key={w}
              type="button"
              onClick={() => onChangeWeeks(w)}
              aria-pressed={weeks === w}
              className={`rounded-md px-2.5 py-1 font-medium transition ${
                weeks === w
                  ? 'bg-white text-slate-900 shadow-2xs'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              未来 {w} 周
            </button>
          ))}
        </div>
      </div>

      {/* Horizontally scrollable Gantt matrix */}
      <div className="overflow-x-auto">
        <div className="min-w-[920px]">
          {/* Timeline Header */}
          <div className="grid grid-cols-[180px_1fr] border-b border-slate-200 bg-slate-50 text-[11px] font-medium text-slate-600">
            <div className="sticky left-0 z-10 border-r border-slate-200 bg-slate-50 px-3 py-2">
              研发成员 / 冲突提示
            </div>
            <div
              className="grid tabular-nums"
              style={{ gridTemplateColumns: `repeat(${totalDays}, minmax(0, 1fr))` }}
            >
              {days.map((day) => (
                <div
                  key={day.iso}
                  className={`border-r border-slate-200/70 py-2 text-center ${
                    day.iso === todayIso
                      ? 'bg-sky-50 font-semibold text-sky-700'
                      : day.isWeekend
                        ? 'bg-slate-100/80 text-slate-400'
                        : ''
                  } ${day.isMonday ? 'border-l border-l-slate-300' : ''}`}
                >
                  {day.isMonday || totalDays <= 14 || day.iso === todayIso
                    ? day.label
                    : day.label.split('/')[1]}
                </div>
              ))}
            </div>
          </div>

          {/* Developer Rows */}
          <div className="divide-y divide-slate-200/80">
            {schedule.rows.map((row) => {
              const rowHeight = Math.max(54, row.bars.length * 32 + 16);
              return (
                <div key={row.developer.id} className="grid grid-cols-[180px_1fr]">
                  {/* Sticky Developer Cell */}
                  <div className="sticky left-0 z-10 flex flex-col justify-center gap-1 border-r border-slate-200 bg-white px-3 py-2">
                    <div className="flex items-center justify-between gap-1">
                      <span className="truncate text-xs font-semibold text-slate-900">
                        {row.developer.name}
                      </span>
                      <span className="font-mono text-[10px] text-slate-400">
                        {row.bars.length} 已排
                      </span>
                    </div>
                    {row.has_parallel_version_conflict ? (
                      <div
                        title={`并行版本排期重叠：${row.conflict_pairs.join('、')}`}
                        className="inline-flex items-center gap-1 rounded bg-rose-50 px-1.5 py-0.5 text-[10px] font-medium text-rose-700 ring-1 ring-rose-200"
                      >
                        <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
                        <span className="truncate">冲突 {row.conflict_pairs[0]}</span>
                      </div>
                    ) : (
                      <span className="text-[10px] text-slate-400">
                        跨 {row.spanning_version_count} 个版本
                      </span>
                    )}
                    {row.unscheduled_items.length > 0 && (
                      <span className="text-[10px] text-amber-700">
                        待排期 {row.unscheduled_items.length} 项
                      </span>
                    )}
                    {(row.released_to_uat_count ?? 0) > 0 && (
                      <span className="rounded bg-teal-50 px-1.5 py-0.5 text-[10px] text-teal-800">
                        UAT/验收已释放 {row.released_to_uat_count} 项
                      </span>
                    )}
                  </div>

                  {/* Timeline Track + Explicit Unscheduled Area */}
                  <div className="flex flex-col">
                    <div className="relative" style={{ minHeight: `${rowHeight}px` }}>
                      {/* Day gridlines */}
                      <div
                        className="pointer-events-none absolute inset-0 grid"
                        style={{ gridTemplateColumns: `repeat(${totalDays}, minmax(0, 1fr))` }}
                      >
                        {days.map((day) => (
                          <div
                            key={day.iso}
                            className={`border-r border-slate-100 ${
                              day.isWeekend ? 'bg-slate-50/80' : ''
                            } ${day.isMonday ? 'border-l border-l-slate-200/90' : ''}`}
                          />
                        ))}
                      </div>

                      {/* Today vertical marker (Asia/Shanghai) */}
                      {todayIdx >= 0 && (
                        <div
                          aria-hidden="true"
                          className="pointer-events-none absolute inset-y-0 z-10 w-0.5 bg-sky-500/70"
                          style={{ left: `${((todayIdx + 0.5) / totalDays) * 100}%` }}
                        />
                      )}

                      {/* Stacked requirement bars */}
                      <div className="relative z-20 space-y-1.5 py-2">
                        {row.bars.length === 0 ? (
                          <div className="px-3 py-2 text-[11px] text-slate-400">
                            当前窗口内无已排期任务
                          </div>
                        ) : (
                          row.bars.map((bar) => {
                            const geom = computeBarGeometry(bar, windowStartDay, totalDays);
                            const style =
                              VERSION_BAR_STYLES[bar.color_key] ?? VERSION_BAR_STYLES.slate;
                            return (
                              <div key={bar.requirement_id} className="relative h-6">
                                <button
                                  type="button"
                                  onClick={() => onSelectRequirement(bar.requirement_id)}
                                  title={`${bar.external_id} ${bar.title} (${bar.version_code ?? '未分配'} · ${STAGE_LABELS[bar.current_stage]} · 开始 ${bar.start_date} ~ ${bar.is_date_inherited ? '研发截止' : '提测'} ${bar.end_date}${bar.is_date_inherited ? ' · 截止日继承自版本封板日' : ''}${bar.release_date ? ` · 版本上线：${bar.release_date}` : ''})`}
                                  style={{
                                    left: `${geom.leftPct}%`,
                                    width: `${geom.widthPct}%`,
                                  }}
                                  className={`absolute top-0 flex h-6 items-center gap-1 overflow-hidden rounded-md border px-2 text-left text-[11px] font-medium shadow-2xs transition hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-slate-900 ${
                                    style.bg
                                  } ${style.border} ${
                                    bar.has_overlap_conflict ? 'ring-2 ring-rose-500 ring-offset-1' : ''
                                  }`}
                                >
                                  <span className="shrink-0 font-mono text-[10px] opacity-90">
                                    {bar.external_id}
                                  </span>
                                  <span className="truncate">{bar.title}</span>
                                  {bar.repeat_reopen_review && (
                                    <RotateCcw className="ml-auto h-3 w-3 shrink-0" aria-hidden="true" />
                                  )}
                                </button>
                              </div>
                            );
                          })
                        )}
                      </div>
                    </div>

                    {/* Explicit Unscheduled Items Strip (NEVER fabricated as fake 7-day bars!) */}
                    {row.unscheduled_items.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5 border-t border-dashed border-amber-200/80 bg-amber-50/40 px-3 py-1.5 text-[11px]">
                        <span className="font-medium text-amber-900">待排期：</span>
                        {row.unscheduled_items.map((item) => (
                          <button
                            key={item.requirement_id}
                            type="button"
                            onClick={() => onSelectRequirement(item.requirement_id)}
                            title={`${item.reason} — 点击设置真实排期日期`}
                            className="inline-flex items-center gap-1 rounded border border-amber-300 bg-white px-2 py-0.5 text-[11px] text-slate-800 hover:border-amber-500"
                          >
                            <span className="font-mono font-semibold">{item.external_id}</span>
                            <span className="max-w-44 truncate">{item.title}</span>
                            <span className="text-[10px] text-amber-700">({item.reason})</span>
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}
