import type { ReactNode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, renderHook, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { useRefreshTestScheduleAtMidnight } from '../api/hooks';
import type { ScheduleBarItem, TestScheduleStatus, WorkbenchScheduleResponse } from '../api/types';
import { ScheduleGantt } from './ScheduleGantt';
import { TestScheduleBadge } from './TestScheduleBadge';

it('clips plan and deviation independently and retains clickable status and dates', () => {
  const overdue: TestScheduleStatus = {
    status: 'overdue', planned_date: '2026-12-19', actual_date: null, days: 3,
    segment_start: '2026-12-20', segment_end: '2026-12-22',
  };
  const bar: ScheduleBarItem = {
    requirement_id: 10, external_id: '#0010', title: '测试跨窗', version_id: 1, version_code: '1.7.0',
    current_stage: 'development', difficulty: null, xl_split_warning: false,
    is_stalled: false, is_blocked: false, reopen_count: 0, repeat_reopen_review: false,
    start_date: '2026-12-18', test_date: '2026-12-19', end_date: '2026-12-19',
    is_date_inherited: false, has_overlap_conflict: false, test_schedule: overdue,
  };
  const schedule: WorkbenchScheduleResponse = {
    window_start: '2026-12-22', window_end: '2027-01-04', today_date: '2026-12-22', weeks: 2,
    versions: [],
    rows: [{
      developer: { id: 1, employee_id: '01', name: '合成成员', role: 'developer', shenbing_account: 'sample' },
      spanning_version_count: 1, released_to_uat_count: 1, has_parallel_version_conflict: false,
      conflict_pairs: [], scheduled_count: 1,
      bars: [bar, {
        ...bar, requirement_id: 11, external_id: '#0011', title: '测试右边界',
        start_date: '2027-01-04', end_date: '2027-01-06', test_date: '2027-01-06', test_schedule: null,
      }],
      first_tests: [{
        requirement_id: 12, external_id: '#0012', current_stage: 'uat_test', first_plan_start: null, first_plan_end: null, title: '测试已提测', version_code: '1.7.0',
        test_schedule: {
          status: 'early', planned_date: '2026-12-23', actual_date: '2026-12-20', days: 3,
          segment_start: '2026-12-21', segment_end: '2026-12-23',
        },
      }, {
        requirement_id: 14, external_id: '#0014', current_stage: 'uat_test', first_plan_start: null, first_plan_end: null, title: '测试晚提测', version_code: '1.7.0',
        test_schedule: {
          status: 'late', planned_date: '2026-12-19', actual_date: '2026-12-22', days: 3,
          segment_start: '2026-12-20', segment_end: '2026-12-22',
        },
      }],
      unscheduled_items: [{
        requirement_id: 13, external_id: '#0013', title: '测试待排期', version_id: null,
        version_code: null, current_stage: 'new', difficulty: null, reason: '缺少计划开始日期',
        test_schedule: overdue,
      }, {
        requirement_id: 15, external_id: '#0015', title: '仅有封板日', version_id: 1,
        version_code: '1.7.0', current_stage: 'new', difficulty: null, reason: '缺少计划开始日期',
        test_schedule: null,
      }],
    }],
  };
  const select = vi.fn();
  render(<ScheduleGantt schedule={schedule} weeks={2} onChangeWeeks={() => {}} onSelectRequirement={select} />);

  const delay = screen.getByRole('button', { name: '#0010 已延期 3 天' });
  const width = 100 / 14;
  const shortPlan = screen.getByRole('button', { name: /#0011.*研发计划/ });
  const early = screen.getByRole('button', { name: '#0012 提前 3 天提测' });
  const late = screen.getByRole('button', { name: '#0014 晚 3 天提测' });
  const waiting = screen.getByRole('button', { name: '#0013 已延期 3 天' });
  expect(delay.style.left).toBe('0%');
  expect(parseFloat(delay.style.width)).toBeCloseTo(width);
  expect(parseFloat(shortPlan.style.left) + parseFloat(shortPlan.style.width)).toBeCloseTo(100);
  expect(parseFloat(early.style.width)).toBeCloseTo(width * 2);
  expect(parseFloat(late.style.width)).toBeCloseTo(width);
  expect(parseFloat(waiting.style.width)).toBeCloseTo(width);
  for (const segment of [delay, waiting]) {
    expect(segment.style.left).toBe('0%');
    expect(segment).toHaveClass('gantt-overdue');
  }
  expect(early.style.left).toBe('0%');
  expect(early).toHaveClass('gantt-early');
  expect(late).toHaveClass('gantt-late');
  expect(screen.queryByRole('button', { name: /#(?:0010|0012|0013|0014|0015).*研发计划/ }))
    .not.toBeInTheDocument();
  expect(screen.getByText('1 已排')).toBeVisible();
  const label = screen.getByRole('button', { name: /#0010 测试跨窗/ });
  expect(within(label).getByText('计划提测 2026-12-19')).toBeVisible();
  const earlyButton = screen.getByRole('button', { name: /#0012 测试已提测/ });
  const lateButton = screen.getByRole('button', { name: /#0014 测试晚提测/ });
  const waitingButton = screen.getByRole('button', { name: /#0013.*缺少计划开始日期.*已延期/ });
  const earlyLabel = within(earlyButton);
  expect(earlyLabel.getByText('实际提测 2026-12-20')).toBeVisible();
  expect(earlyLabel.queryByText('待排期')).not.toBeInTheDocument();
  expect(within(lateButton).queryByText('待排期')).not.toBeInTheDocument();
  expect(screen.getAllByRole('button', { name: /#0015/ })).toHaveLength(1);
  fireEvent.click(label);
  for (const button of [early, earlyButton, waiting, waitingButton, late, lateButton]) {
    fireEvent.click(button);
  }
  expect(select.mock.calls).toEqual([[10], [12], [12], [13], [13], [14], [14]]);
});

it('keeps the conflict frame on top of single-day and clipped due markers', () => {
  const today = '2026-12-22';
  const due: ScheduleBarItem = {
    requirement_id: 21, external_id: '#0021', title: '当天计划', version_id: 1, version_code: '1.7.0',
    current_stage: 'development', difficulty: null, xl_split_warning: false,
    is_stalled: false, is_blocked: false, reopen_count: 0, repeat_reopen_review: false,
    start_date: today, test_date: today, end_date: today,
    is_date_inherited: false, has_overlap_conflict: true,
    test_schedule: {
      status: 'due', planned_date: today, actual_date: null, days: 0, segment_start: null, segment_end: null,
    },
  };
  const dev = { id: 1, employee_id: '01', name: '成员甲', role: 'developer', shenbing_account: 'sample' };
  const row = {
    developer: dev, spanning_version_count: 2, has_parallel_version_conflict: true,
    conflict_pairs: ['1.7.0 × 1.8.0'], scheduled_count: 2, unscheduled_items: [], first_tests: [],
    bars: [due, {
      ...due, requirement_id: 22, external_id: '#0022', title: '裁剪只剩当天',
      version_id: 2, version_code: '1.8.0', start_date: '2026-12-18',
    }],
  };
  const schedule: WorkbenchScheduleResponse = {
    window_start: today, window_end: '2027-01-04', today_date: today, weeks: 2, versions: [],
    rows: [row, {
      ...row, developer: { ...dev, id: 2, name: '成员乙' }, spanning_version_count: 1,
      has_parallel_version_conflict: false, conflict_pairs: [], scheduled_count: 1,
      bars: [{ ...due, requirement_id: 23, external_id: '#0023', has_overlap_conflict: false }],
    }],
  };
  const select = vi.fn();
  render(<ScheduleGantt schedule={schedule} weeks={2} onChangeWeeks={() => {}} onSelectRequirement={select} />);
  for (const id of ['#0021', '#0022']) {
    const marker = screen.getByRole('button', { name: `${id} 今日应提测 · 并行版本冲突` });
    expect(marker).toHaveClass('gantt-due', 'gantt-conflict');
    expect(marker.style.left).toBe('0%');
    expect(parseFloat(marker.style.width)).toBeCloseTo(100 / 14);
    fireEvent.click(marker);
  }
  const control = screen.getByRole('button', { name: '#0023 今日应提测' });
  expect(control).toHaveClass('gantt-due');
  expect(control).not.toHaveClass('gantt-conflict');
  expect(screen.getByText('2 已排')).toBeVisible();
  expect(screen.getByText('1 已排')).toBeVisible();
  fireEvent.click(control);
  expect(select.mock.calls).toEqual([[21], [22], [23]]);
});

it('labels a same-day handoff as 按期提测', () => {
  render(<TestScheduleBadge value={{
    status: 'on_time', planned_date: '2026-12-22', actual_date: '2026-12-22',
    days: 0, segment_start: null, segment_end: null,
  }} />);
  expect(screen.getByText('按期提测')).toBeVisible();
});

it('shows five planned days, five late days and handoff on day ten in one history lane', () => {
  const schedule: WorkbenchScheduleResponse = {
    window_start: '2026-12-17', window_end: '2026-12-30', today_date: '2026-12-26',
    weeks: 2, versions: [],
    rows: [{
      developer: null, spanning_version_count: 0, has_parallel_version_conflict: false,
      conflict_pairs: [], scheduled_count: 0, bars: [], unscheduled_items: [],
      first_tests: [{
        requirement_id: 50, external_id: '#0050', title: '计划与实际',
        version_code: null, current_stage: 'uat_test',
        first_plan_start: '2026-12-17', first_plan_end: '2026-12-21',
        test_schedule: {
          status: 'late', planned_date: '2026-12-21', actual_date: '2026-12-26', days: 5,
          segment_start: '2026-12-22', segment_end: '2026-12-26',
          planned_days: 5, elapsed_days: 10,
        },
      }],
    }],
  };
  const onSelect = vi.fn();
  render(<ScheduleGantt schedule={schedule} weeks={2} onChangeWeeks={() => {}} onSelectRequirement={onSelect} />);
  const plan = screen.getByRole('button', { name: '#0050 首次开发计划内时段' });
  const late = screen.getByRole('button', { name: '#0050 晚 5 天提测' });
  expect(plan.style.width).toEqual(late.style.width);
  expect(parseFloat(late.style.left)).toBeCloseTo(parseFloat(plan.style.width));
  expect(within(late).getByText('延期 5 天')).toBeVisible();
  expect(screen.getAllByText('计划 5 天').length).toBeGreaterThanOrEqual(1);
  expect(screen.getAllByText('第 10 天提测').length).toBeGreaterThanOrEqual(1);
  fireEvent.click(screen.getByRole('button', { name: '#0050 首次实际提测 2026-12-26' }));
  expect(onSelect).toHaveBeenCalledWith(50);
});

it('refreshes only schedule, workload and timeline reads at Beijing midnight', () => {
  vi.useFakeTimers();
  try {
    vi.setSystemTime(new Date('2026-12-26T15:59:59Z'));
    const client = new QueryClient();
    for (const key of [
      ['workbench', 'schedule', 2], ['workbench', 'workload', {}],
      ['requirements', 1, 'timeline'], ['workbench', 'summary'], ['sync', 'status'],
    ]) client.setQueryData(key, {});
    const { unmount } = renderHook(useRefreshTestScheduleAtMidnight, {
      wrapper: ({ children }: { children: ReactNode }) =>
        <QueryClientProvider client={client}>{children}</QueryClientProvider>,
    });
    vi.advanceTimersByTime(999);
    expect(client.getQueryCache().getAll().some((query) => query.state.isInvalidated)).toBe(false);
    vi.advanceTimersByTime(1);
    expect(client.getQueryCache().getAll().filter((query) => query.state.isInvalidated)
      .map((query) => query.queryKey)).toEqual([
      ['workbench', 'schedule', 2], ['workbench', 'workload', {}], ['requirements', 1, 'timeline'],
    ]);
    unmount();
  } finally {
    vi.useRealTimers();
  }
});
