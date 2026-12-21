import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import {
  STAGE_ORDER,
  type VersionHealthSummary,
  type VersionKind,
  type WorkbenchSummaryResponse,
} from '../api/types';
import { VersionHealthGrid } from './VersionHealthGrid';

const versionKinds: VersionKind[] = ['monthly', 'temp_emergency', 'maintenance', 'closed_backlog', 'other'];

function versionCard(version_kind: VersionKind, id: number): VersionHealthSummary {
  return {
    id, version_kind, code: `v${id}`, name: `版本 ${id}`, status: 'active', product_prefix: 'v',
    planned_freeze_date: null, planned_release_date: null, total_requirements: 0,
    uat_passed_count: 0,
    stage_counts: Object.fromEntries(STAGE_ORDER.map((stage) => [stage, 0])) as VersionHealthSummary['stage_counts'],
    completion_pct: 0, participating_developers: 0, open_defects: 0, p0_p1_open_defects: 0,
    defects_per_developer: 0, defect_alert: false, defect_redline_triggered: false,
    defect_redline_reason: null, reopen_total: 0, repeat_reopen_count: 0, stalled_count: 0,
    blocked_count: 0, xl_warning_count: 0, open_uat_support_count: 0, deployments_total: 0,
    unplanned_rework_deployments: 0, dora_rework_rate: null,
  };
}

const sampleSummary: WorkbenchSummaryResponse = {
    unreleased_versions: versionKinds.map(versionCard),
    parallel_version_count: 5, parallel_version_limit: 3, parallel_version_limit_exceeded: false,
    max_parallel_versions_exceeded: false, active_unreleased_monthly_versions: 3,
    monthly_versions_count: 3, temp_emergency_versions_count: 1, maintenance_versions_count: 1,
    closed_backlog_versions_count: 1, overall_requirements_active: 0, overall_reopen_total: 0,
    overall_stalled_count: 0, overall_blocked_count: 0, overall_open_defects: 0,
    overall_open_p0_p1_defects: 0, overall_open_uat_support: 0, overall_dora_rework_rate: null,
    developers: [],
};

it('labels five kinds, collapses the backlog and reports the monthly-only cap', () => {
  const summary = sampleSummary;
  const onSelectVersion = vi.fn();
  const { rerender } = render(<VersionHealthGrid
    summary={summary} selectedVersionId={null} onSelectVersion={onSelectVersion}
  />);
  expect(screen.getByRole('heading', { name: '并行月版本 3 / 3' })).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
  ['月版本', '临时·紧急', '日常维护', '其他'].forEach((label) => {
    expect(screen.getByText(label)).toBeVisible();
  });
  const backlog = screen.getByText('关闭搁置版本（1）').closest('details')!;
  expect(backlog.open).toBe(false);
  expect(within(backlog).getByText('关闭搁置池')).toBeInTheDocument();

  rerender(<VersionHealthGrid
    summary={{ ...summary, active_unreleased_monthly_versions: 4, max_parallel_versions_exceeded: true }}
    selectedVersionId={null} onSelectVersion={onSelectVersion}
  />);
  expect(screen.getByRole('heading', { name: '并行月版本 4 / 3' })).toBeVisible();
  expect(screen.getByRole('alert')).toHaveTextContent('4 个未发布月版本');
});

it('saves two version dates with the revision captured when editing began', async () => {
  const updatedAt = '2026-12-18T08:00:00Z';
  const version = { ...versionCard('monthly', 1), updated_at: updatedAt };
  const save = vi.fn().mockResolvedValue(undefined);
  const { rerender } = render(<VersionHealthGrid
    summary={{ ...sampleSummary, unreleased_versions: [version] }}
    selectedVersionId={null} onSelectVersion={() => {}} onSaveVersionSchedule={save}
  />);
  fireEvent.click(screen.getByRole('button', { name: '编辑排期' }));
  fireEvent.change(screen.getByLabelText('计划封板日'), { target: { value: '2026-12-19' } });
  fireEvent.change(screen.getByLabelText('计划上线日'), { target: { value: '2026-12-22' } });
  rerender(<VersionHealthGrid summary={{ ...sampleSummary, unreleased_versions: [
    { ...version, updated_at: '2026-12-18T08:05:00Z' },
  ] }} selectedVersionId={null} onSelectVersion={() => {}} onSaveVersionSchedule={save} />);
  fireEvent.click(screen.getByRole('button', { name: '保存排期' }));
  expect(save).toHaveBeenCalledWith(1, {
    expected_updated_at: updatedAt,
    planned_freeze_date: '2026-12-19',
    planned_release_date: '2026-12-22',
  });
  await waitFor(() => expect(screen.getByRole('button', { name: '编辑排期' })).toBeVisible());
});
