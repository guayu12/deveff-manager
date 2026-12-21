import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactElement } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { ApiError, api } from '../api/client';
import type { MergeCandidate, MirrorItem, RequirementDetailResponse } from '../api/types';
import { CreateLocalRequirementModal } from './CreateLocalRequirementModal';
import { MergeQueueModal } from './MergeQueueModal';
import { RequirementMirrorPanel } from './RequirementMirrorPanel';
import { SyncStatusBar } from './SyncStatusBar';

const mirror: MirrorItem = {
  id: 4, revision: 'source-r1', external_id: '#9006', title: '同步样本', summary: '', project_id: '9',
  raw_stage: 'UAT测试中', mapped_stage: 'uat_test', last_synced_at: '2026-12-17T08:00:00Z',
  owner_name: null, owner_account: null, version_code: 'v3', version_name: null, version_status: null,
  code_reviewer_account: null, code_reviewer_name: null, cross_tester_account: null, cross_tester_name: null,
  priority: null, estimation: null, due_date: null, planned_start_date: null, planned_test_date: null,
  is_completed_or_archived: false, source_url: null,
  sync_state: 'active', is_ignored: false,
};

function show(view: ReactElement) {
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    {view}
  </QueryClientProvider>);
}

afterEach(() => vi.restoreAllMocks());

it('sends the checked mirror fields with the displayed conflict signature', async () => {
  const row: MergeCandidate = {
    id: 8, candidate_type: 'field_conflict', requirement_id: 21, status: 'pending',
    mirror, decision_token: 'snapshot', expected_local_row_version: 2, resolved_at: null, resolved_note: '',
    diff_json: [
      { field: 'current_stage', label: '阶段', local_value: 'development', mirror_value: 'uat_test',
        raw_mirror_value: 'UAT测试中', activity_occurred_at: '2026-12-17T08:00:00Z', local_schedule_override: false },
      { field: 'version_code', label: '版本', local_value: 'v2', mirror_value: 'v3',
        raw_mirror_value: null, activity_occurred_at: null, local_schedule_override: false },
    ],
  };
  vi.spyOn(api, 'getMergeQueue').mockResolvedValue({
    pending_total: 1, pending_new: 0, pending_conflict: 1, pending_missing: 0,
    items: [row], local_requirements: [],
  });
  const resolve = vi.spyOn(api, 'resolveMerge').mockResolvedValue({ ...row, status: 'applied' });
  show(<MergeQueueModal onClose={() => {}} />);
  expect(await screen.findByText('研发中')).toBeVisible();
  fireEvent.click(screen.getByRole('checkbox', { name: '版本' }));
  fireEvent.click(screen.getByRole('button', { name: '采用神兵' }));
  await waitFor(() => expect(resolve).toHaveBeenCalledWith(8, {
    action: 'apply_mirror', decision_token: 'snapshot', expected_local_row_version: 2, selected_fields: ['current_stage'],
  }));
});

it('creates a local requirement with nullable difficulty and opens its new id', async () => {
  vi.spyOn(api, 'listVersions').mockResolvedValue([{
    id: 7, code: 'v3', name: '新版', status: 'planning', version_kind: 'other', product_prefix: null,
    planned_freeze_date: null, planned_release_date: null, actual_release_date: null,
  }]);
  const create = vi.spyOn(api, 'createLocalRequirement').mockResolvedValue({
    id: 21, external_id: 'LOC-0001',
  } as RequirementDetailResponse);
  const onCreated = vi.fn();
  show(<CreateLocalRequirementModal developers={[]} onClose={() => {}} onCreated={onCreated} />);
  await screen.findByRole('option', { name: 'v3 · 新版' });
  fireEvent.change(screen.getByLabelText('任务标题'), { target: { value: '校验到期提醒' } });
  fireEvent.change(screen.getByLabelText('所属版本'), { target: { value: '7' } });
  fireEvent.change(screen.getByLabelText('初始阶段'), { target: { value: 'development' } });
  fireEvent.click(screen.getByRole('button', { name: '创建本地任务' }));
  await waitFor(() => expect(onCreated).toHaveBeenCalledWith(21));
  expect(create.mock.calls[0][0]).toMatchObject({
    title: '校验到期提醒', version_id: 7, current_stage: 'development', difficulty: null,
  });
});

it('links a local requirement using the selected source and current local version', async () => {
  vi.spyOn(api, 'getUnlinkedMirrors').mockResolvedValue([mirror]);
  const link = vi.spyOn(api, 'linkShenbing').mockResolvedValue({ id: 21 } as RequirementDetailResponse);
  show(<RequirementMirrorPanel requirement={{
    id: 21, row_version: 3, source_kind: 'local_only', current_stage: 'development', mirror_summary: null,
  }} />);
  fireEvent.click(screen.getByRole('button', { name: '关联神兵需求' }));
  await screen.findByRole('option', { name: '#9006 · 同步样本' });
  fireEvent.change(screen.getByLabelText('选择未关联神兵需求'), { target: { value: '4' } });
  fireEvent.click(screen.getByRole('button', { name: '确认关联' }));
  await waitFor(() => expect(link).toHaveBeenCalledWith(21, {
    mirror_item_id: 4, expected_row_version: 3, expected_mirror_signature: 'source-r1',
  }));
});

it('refreshes a 409 decision and resets selections while leaving manual schedule opt-in unchecked', async () => {
  const row: MergeCandidate = {
    id: 8, candidate_type: 'field_conflict', requirement_id: 21, status: 'pending',
    mirror, decision_token: 'old', expected_local_row_version: 2,
    resolved_at: null, resolved_note: '',
    diff_json: [
      { field: 'current_stage', label: '阶段', local_value: 'development', mirror_value: 'uat_test',
        raw_mirror_value: 'UAT测试中', activity_occurred_at: null, local_schedule_override: false },
      { field: 'planned_test_date', label: '计划提测', local_value: '2026-12-17', mirror_value: '2026-12-18',
        raw_mirror_value: null, activity_occurred_at: null, local_schedule_override: true },
    ],
  };
  const queue = {
    pending_total: 1, pending_new: 0, pending_conflict: 1, pending_missing: 0,
    items: [row], local_requirements: [],
  };
  const fetchQueue = vi.spyOn(api, 'getMergeQueue').mockResolvedValueOnce(queue).mockResolvedValue({
    ...queue, items: [{ ...row, decision_token: 'updated', expected_local_row_version: 3 }],
  });
  const resolve = vi.spyOn(api, 'resolveMerge').mockRejectedValueOnce(new ApiError('stale', 409));
  show(<MergeQueueModal onClose={() => {}} />);
  const dates = await screen.findByRole('checkbox', { name: '计划提测' });
  expect(dates).not.toBeChecked();
  fireEvent.click(dates);
  fireEvent.click(screen.getByRole('checkbox', { name: '阶段' }));
  fireEvent.click(screen.getByRole('button', { name: '采用神兵' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('重新确认');
  await waitFor(() => expect(fetchQueue).toHaveBeenCalledTimes(2));
  expect(screen.getByRole('checkbox', { name: '阶段' })).toBeChecked();
  expect(screen.getByRole('checkbox', { name: '计划提测' })).not.toBeChecked();
  expect(resolve).toHaveBeenCalledWith(8, expect.objectContaining({
    decision_token: 'old', expected_local_row_version: 2, selected_fields: ['planned_test_date'],
  }));
});

it('keeps the create dialog open while its save is pending', async () => {
  vi.spyOn(api, 'listVersions').mockResolvedValue([]);
  let complete!: (req: RequirementDetailResponse) => void;
  vi.spyOn(api, 'createLocalRequirement').mockReturnValue(new Promise((resolve) => { complete = resolve; }));
  const close = vi.fn();
  const created = vi.fn();
  show(<CreateLocalRequirementModal developers={[]} onClose={close} onCreated={created} />);
  fireEvent.change(screen.getByLabelText('任务标题'), { target: { value: '待分配任务' } });
  fireEvent.click(screen.getByRole('button', { name: '创建本地任务' }));
  const button = screen.getByRole('button', { name: '关闭' });
  await waitFor(() => expect(button).toBeDisabled());
  fireEvent.click(button);
  fireEvent(screen.getByRole('dialog'), new Event('cancel', { bubbles: true, cancelable: true }));
  expect(close).not.toHaveBeenCalled();
  complete({ id: 2 } as RequirementDetailResponse);
  await waitFor(() => expect(created).toHaveBeenCalledWith(2));
});

it('keeps an inline-created backlog version outside the local task payload', async () => {
  const backlog = {
    id: 88, code: '1.88.0', name: '历史搁置池', status: 'active' as const,
    version_kind: 'closed_backlog' as const, product_prefix: null,
    planned_freeze_date: null, planned_release_date: null, actual_release_date: null,
  };
  vi.spyOn(api, 'listVersions').mockResolvedValue([backlog]);
  vi.spyOn(api, 'createVersion').mockResolvedValue(backlog);
  const create = vi.spyOn(api, 'createLocalRequirement').mockResolvedValue({ id: 9 } as RequirementDetailResponse);
  show(<CreateLocalRequirementModal developers={[]} onClose={() => {}} onCreated={() => {}} />);
  fireEvent.click(screen.getByRole('button', { name: '新建版本' }));
  fireEvent.change(screen.getByLabelText('版本编号'), { target: { value: '1.88.0' } });
  fireEvent.change(screen.getByLabelText('版本名称'), { target: { value: '历史搁置池' } });
  fireEvent.click(screen.getByRole('button', { name: '保存版本' }));
  expect(await screen.findByRole('status')).toHaveTextContent('不能作为新任务');
  expect(screen.getByLabelText('所属版本')).toHaveValue('');
  fireEvent.change(screen.getByLabelText('任务标题'), { target: { value: '独立任务' } });
  fireEvent.click(screen.getByRole('button', { name: '创建本地任务' }));
  await waitFor(() => expect(create.mock.calls[0]?.[0]).toMatchObject({ version_id: null }));
});

it('sends all three completed-item selection states without collapsing explicit false', () => {
  const trigger = vi.fn();
  render(<SyncStatusBar isLoading={false} isSyncing={false} syncError={null}
    onOpenQueue={() => {}} onTriggerSync={trigger} />);
  const select = screen.getByLabelText('完成项范围');
  const sync = screen.getByRole('button', { name: '同步神兵' });
  fireEvent.click(sync);
  fireEvent.change(select, { target: { value: 'included' } });
  fireEvent.click(sync);
  fireEvent.change(select, { target: { value: 'excluded' } });
  fireEvent.click(sync);
  expect(trigger.mock.calls).toEqual([
    ['playwright_mcp', undefined], ['playwright_mcp', true], ['playwright_mcp', false],
  ]);
});

it('disables bulk selection for a candidate with conflicting terminal evidence', async () => {
  const row: MergeCandidate = {
    id: 8, candidate_type: 'new_item', status: 'pending', requirement_id: null,
    mirror: { ...mirror, raw_stage: '未完成', mapped_stage: null },
    needs_manual_stage: true, diff_json: [], expected_local_row_version: null,
    decision_token: 'snapshot', resolved_at: null, resolved_note: '',
  };
  vi.spyOn(api, 'getMergeQueue').mockResolvedValue({
    items: [row], local_requirements: [], pending_total: 1, pending_new: 1,
    pending_conflict: 0, pending_missing: 0,
  });
  show(<MergeQueueModal onClose={() => {}} />);
  expect(await screen.findByRole('checkbox', { name: '选择 #9006' })).toBeDisabled();
  expect(screen.getByRole('button', { name: '批量导入选中项（0）' })).toBeDisabled();
});

it('shows historic candidates in a collapsed group and limits a batch to selected rows', async () => {
  const items: MergeCandidate[] = Array.from({ length: 383 }, (_, i) => ({
    id: i + 1, candidate_type: 'new_item', status: 'pending', requirement_id: null,
    mirror: { ...mirror, id: i + 1, external_id: `#${i + 1}`, title: `样本 ${i + 1}` },
    is_historical: i > 19, diff_json: [], expected_local_row_version: null,
    decision_token: `decision-${i + 1}`, resolved_at: null, resolved_note: '',
  }));
  vi.spyOn(api, 'getMergeQueue').mockResolvedValue({
    items, local_requirements: [], pending_total: 383, pending_new: 383,
    pending_conflict: 0, pending_missing: 0,
  });
  const batch = vi.spyOn(api, 'resolveMergeBatch').mockResolvedValue({
    resolved_count: 1, plan_dates_skipped_items: [],
  });
  show(<MergeQueueModal onClose={() => {}} />);
  const history = await screen.findByText('历史已完成 / 搁置池（363）');
  expect(history.closest('details')?.open).toBe(false);
  expect(screen.getByRole('heading', { name: '当前在研 / 优先处理（20）' })).toBeVisible();
  expect(screen.queryByRole('checkbox', { name: '选择 #383' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('checkbox', { name: '选择 #1' }));
  fireEvent.click(screen.getByRole('button', { name: '批量导入选中项（1）' }));
  await waitFor(() => expect(batch.mock.calls[0]?.[0]).toEqual({
    action: 'import_as_new', candidate_ids: [1],
    expected_decisions: { 1: { decision_token: 'decision-1', expected_local_row_version: null } },
  }));
});

it('drops a checked import when its owner and decision token change on refresh', async () => {
  const row: MergeCandidate = {
    id: 55, candidate_type: 'new_item', requirement_id: null, status: 'pending',
    mirror: { ...mirror, owner_name: '负责人 A' }, decision_token: 'reviewed-a',
    expected_local_row_version: null, resolved_at: null, resolved_note: '', diff_json: [],
  };
  const queue = {
    items: [row], pending_total: 1, pending_new: 1, pending_conflict: 0, pending_missing: 0,
    local_requirements: [],
  };
  vi.spyOn(api, 'getMergeQueue').mockResolvedValueOnce(queue).mockResolvedValue({
    ...queue, items: [{ ...row, mirror: { ...mirror, owner_name: '负责人 B' }, decision_token: 'unreviewed-b' }],
  });
  const submit = vi.spyOn(api, 'resolveMergeBatch').mockResolvedValue({
    resolved_count: 1, plan_dates_skipped_items: [],
  });
  const client = new QueryClient();
  render(<QueryClientProvider client={client}><MergeQueueModal onClose={() => {}} /></QueryClientProvider>);
  const checkbox = await screen.findByRole('checkbox', { name: '选择 #9006' });
  fireEvent.click(checkbox);
  expect(checkbox).toBeChecked();
  void client.invalidateQueries({ queryKey: ['merge-queue'], exact: true });
  expect(await screen.findByText('主开发 负责人 B')).toBeVisible();
  expect(screen.getByRole('checkbox', { name: '选择 #9006' })).not.toBeChecked();
  expect(screen.getByText('部分已选条目内容已更新，请核对后重新勾选')).toBeVisible();
  expect(screen.getByRole('button', { name: '批量导入选中项（0）' })).toBeDisabled();
  expect(submit).not.toHaveBeenCalled();
});

it.each([
  [true, '按配置（当前：包含已完成）'],
  [false, '按配置（当前：仅未完成）'],
  [null, '按配置（默认：仅未完成）'],
] as const)('shows the configured completed range for %s', (include_completed, label) => {
  render(<SyncStatusBar isLoading={false} isSyncing={false} syncError={null}
    onOpenQueue={() => {}} onTriggerSync={() => {}} syncStatus={{
      latest_run: null, recent_runs: [], auth_required: false, auth_message: null,
      mcp_mode: 'extension', shenbing_list_url: '', allow_mock_write: false,
      selector: { file: 'example.yaml', strategy: 'api_fetch', project_id: null, include_completed },
    }} />);
  expect(screen.getByRole('option', { name: label })).toBeVisible();
  expect(screen.getByLabelText('完成项范围')).toHaveAttribute(
    'title', '默认值来自 example.yaml 的 api_fetch.include_completed',
  );
});

it.each(['single', 'batch'])('keeps a dismissible warning after a %s import', async (mode) => {
  const warning = '计划开始 2026-12-22 晚于 计划提测 2026-12-19';
  const row: MergeCandidate = {
    id: 55, candidate_type: 'new_item', status: 'pending', requirement_id: null,
    mirror: {
      ...mirror, planned_start_date: '2026-12-22', planned_test_date: '2026-12-19',
      plan_date_warning: warning,
    },
    diff_json: [], expected_local_row_version: null, decision_token: 'reviewed',
    resolved_at: null, resolved_note: '',
  };
  const queue = {
    items: [row], pending_total: 1, pending_new: 1, pending_conflict: 0, pending_missing: 0,
    local_requirements: [],
  };
  vi.spyOn(api, 'getMergeQueue').mockResolvedValueOnce(queue).mockResolvedValue({
    ...queue, items: [], pending_total: 0, pending_new: 0,
  });
  vi.spyOn(api, 'resolveMerge').mockResolvedValue({
    ...row, status: 'applied', plan_date_skipped_warning: warning,
  });
  vi.spyOn(api, 'resolveMergeBatch').mockResolvedValue({
    resolved_count: 1,
    plan_dates_skipped_items: [{ candidate_id: row.id, external_id: mirror.external_id,
      title: mirror.title, warning }],
  });
  show(<MergeQueueModal onClose={() => {}} />);
  expect(await screen.findByText('计划提测')).toBeVisible();
  expect(screen.queryByText('计划上线')).not.toBeInTheDocument();
  expect(screen.getByText(/导入时将跳过异常计划日期/)).toBeVisible();
  if (mode === 'batch') {
    fireEvent.click(screen.getByRole('checkbox', { name: '选择 #9006' }));
    fireEvent.click(screen.getByRole('button', { name: '批量导入选中项（1）' }));
  } else {
    fireEvent.click(screen.getByRole('button', { name: '导入为本地需求' }));
  }
  expect(await screen.findByText(`#9006（同步样本）：${warning}`)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '关闭提示' }));
  expect(screen.queryByText(/以下需求已导入/)).not.toBeInTheDocument();
});

it('formats application failures using the visible card number and title', async () => {
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({
    detail: {
      message: '日期异常', candidate_id: 55,
      offending_items: [{ candidate_id: 55, external_id: '#9006', title: '同步样本', reason: '提测晚于上线' }],
    },
  }), { status: 422, headers: { 'Content-Type': 'application/json' } }));
  await expect(api.resolveMerge(55, {
    action: 'apply_mirror', decision_token: 'reviewed', expected_local_row_version: 1,
  })).rejects.toThrow('#9006（同步样本）：提测晚于上线');
});

it('renders batch validation errors only for the offending card and any batch-wide error', async () => {
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({
    detail: {
      message: '请求参数无效。action: 无效操作',
      general_errors: ['action: 无效操作'],
      offending_items: [{ candidate_id: 8, external_id: '#9006', title: '同步样本', reason: '令牌长度错误' }],
    },
  }), { status: 422, headers: { 'Content-Type': 'application/json' } }));
  await expect(api.resolveMergeBatch({
    action: 'import_as_new', candidate_ids: [8, 9],
    expected_decisions: {
      8: { decision_token: 'invalid', expected_local_row_version: null },
      9: { decision_token: 'valid', expected_local_row_version: null },
    },
  })).rejects.toThrow(/^请求参数无效。action: 无效操作；#9006（同步样本）：令牌长度错误$/);
});
