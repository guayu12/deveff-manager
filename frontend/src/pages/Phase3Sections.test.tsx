import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { ApiError, api } from '../api/client';
import type {
  CalibrationOverviewResponse, DeveloperCalibrationProfile, DevExSummaryResponse, PredictabilityStat,
} from '../api/types';
import { CalibrationSection } from '../components/insights/CalibrationSection';
import { DevExPulseSection } from '../components/insights/DevExPulseSection';
import { DEFAULT_FILTERS } from '../components/insights/insightsFilters';

const noData: PredictabilityStat = {
  sample_count: 0, population_count: 0, on_time_count: 0, late_count: 0,
  missing_date_count: 0, on_time_rate: null,
};
const profile: DeveloperCalibrationProfile = {
  employee_id: 'A', user_id: 2, name: '同事甲', role: 'developer',
  complexity_delivery: {
    completed_count: 0, active_count: 1, assessed_completed_count: 0, unassessed_completed_count: 0,
    weighted_delivery: null, difficulty_breakdown: [], high_complexity_items: [],
  },
  quality_rework: {
    completed_count: 0, first_pass_count: 0, first_pass_rate: null, reopen_events_count: 0,
    rework_tag_counts: { cross_test: 0, code_review: 0, uat_test: 0, uat_acceptance: 0 },
    prod_escaped_defects_count: 0, hotfix_defects_count: 0, context_items: [],
  },
  predictability: {
    test_vs_baseline: noData, test_vs_current_plan: noData, release_vs_version_plan: noData, plan_changed_count: 0,
  },
  collaboration: {
    credits_count: 0, credits_weight_total: 0, credits_by_type: [], uat_support_resolved_count: 1,
    uat_support_resolved_hours: 2, reviewed_completed_count: 0, cross_tested_completed_count: 0,
  },
};
const overview: CalibrationOverviewResponse = {
  filters: {
    period: '30d', start_date: '2026-02-17', end_date: '2026-03-18', timezone: 'Asia/Shanghai',
    utc_start: '2026-02-16T16:00:00Z', utc_end_excl: '2026-03-18T16:00:00Z', version_id: 3,
    version_code: '1.03.0', include_closed_backlog: false,
    excluded_event_types: [], generated_at: '2026-03-18T04:00:00Z',
  },
  profiles: [profile, { ...profile, user_id: 1, employee_id: 'Z', name: '同事乙' }],
};

function renderSection(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
  return client;
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('unlocks, exports one member, then clears private data and retries without credentials', async () => {
  const writeStorage = vi.spyOn(Storage.prototype, 'setItem');
  const get = vi.spyOn(api, 'getCalibration').mockImplementation(async (_, token) => {
    if (token === 'test-only') return overview;
    throw new ApiError('仅管理者', 403);
  });
  const markdown = vi.spyOn(api, 'getCalibrationMarkdown').mockResolvedValue({
    filename: 'one.md', markdown: '# 1-on-1',
  });
  Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:one'), revokeObjectURL: vi.fn() });
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  const client = renderSection(<CalibrationSection filters={{ ...DEFAULT_FILTERS, versionId: '3' }} />);
  const password = await screen.findByLabelText(/DEVEFF_MANAGER_TOKEN/);
  expect(password).toHaveAttribute('type', 'password');
  expect(get).toHaveBeenCalledTimes(1);
  for (const token of ['incorrect', 'test-only']) {
    fireEvent.change(screen.getByLabelText(/DEVEFF_MANAGER_TOKEN/), { target: { value: token } });
    fireEvent.click(screen.getByRole('button', { name: '解锁' }));
    if (token === 'incorrect') expect(await screen.findByRole('alert')).toHaveTextContent('令牌无效');
  }
  const select = await screen.findByLabelText('成员（按工号）');
  expect(within(select).getAllByRole('option').map(o => o.textContent)).toEqual(['A · 同事甲', 'Z · 同事乙']);
  for (const name of ['复杂度加权交付', '工程质量与返工控制', '交付节奏与可预测性', '非编码团队协同贡献']) {
    expect(screen.getByRole('heading', { name })).toBeVisible();
  }
  expect(document.body.textContent).toContain('样本不足 / 暂无数据');
  expect(document.body.textContent).not.toMatch(/排名|总分|排行榜|0%/);
  expect(JSON.stringify(client.getQueryCache().getAll().map(q => q.queryKey))).not.toContain('test-only');
  expect(writeStorage).not.toHaveBeenCalled();
  expect(document.cookie).not.toContain('test-only');
  fireEvent.change(select, { target: { value: '1' } });
  fireEvent.click(screen.getByText('导出 1-on-1 底稿 Markdown'));
  await screen.findByText('已导出底稿');
  expect(markdown).toHaveBeenCalledWith(1, { period: '30d', version_id: 3 }, 'test-only');
  expect(click).toHaveBeenCalledOnce();
  expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:one');
  fireEvent.click(screen.getByText('重新锁定'));
  expect(await screen.findByLabelText(/DEVEFF_MANAGER_TOKEN/)).toHaveValue('');
  expect(get).toHaveBeenLastCalledWith({ period: '30d', version_id: 3 }, undefined);
  expect(screen.queryByText('复杂度加权交付')).toBeNull();
  expect(client.getQueryCache().getAll().some(q => q.state.data)).toBe(false);
});

it('passes through a trusted manager and discards a late export after leaving', async () => {
  vi.spyOn(api, 'getCalibration').mockResolvedValue(overview);
  let finish!: (value: { filename: string; markdown: string }) => void;
  vi.spyOn(api, 'getCalibrationMarkdown').mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  const view = render(<QueryClientProvider client={new QueryClient()}>
    <CalibrationSection filters={DEFAULT_FILTERS} />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByText('导出 1-on-1 底稿 Markdown'));
  expect(screen.queryByText('重新锁定')).toBeNull();
  view.unmount();
  finish({ filename: 'old.md', markdown: 'private' });
  await Promise.resolve();
  expect(click).not.toHaveBeenCalled();
});

it('sends manager credentials only in the two private request headers', async () => {
  const fetchMock = vi.fn<typeof fetch>().mockImplementation(async () => Response.json({}));
  vi.stubGlobal('fetch', fetchMock);
  await api.getCalibration({ period: '7d' }, 'test-only');
  await api.getCalibrationMarkdown(7, { period: '7d' }, 'test-only');
  await api.getCalibration({ period: '7d' }, '  ');
  await api.getDevExSummary('2026-Q2');
  await api.submitDevExPulse({ items: [{ dimension: 'review_wait', score: 4 }] });
  fetchMock.mock.calls.forEach(([url, init], i) => {
    expect(String(url)).not.toContain('test-only');
    expect(new Headers(init?.headers).get('X-DevEff-Manager-Token')).toBe(i < 2 ? 'test-only' : null);
  });
});

const dimensions = ['toolchain_friction', 'test_env_stability', 'review_wait', 'workload_sustainability'] as const;
function summary(count: number): DevExSummaryResponse {
  return {
    quarter: '2026-Q4', available_quarters: ['2026-Q4', '2026-Q3'], min_anonymous_responses: 5,
    dimensions: dimensions.map((dimension, i) => ({
      dimension, label: ['工具链', '环境', '评审', '工作负荷'][i], response_count: i ? 0 : count,
      meets_threshold: !i && count >= 5, avg_score: 3.2,
      score_distribution: { 1: 1, 2: 0, 3: 2, 4: 1, 5: 1 },
      comments: ['建议改进流程'],
    })),
  };
}

it('hides small samples, submits all four dimensions and refreshes the distribution', async () => {
  const get = vi.spyOn(api, 'getDevExSummary').mockResolvedValueOnce(summary(4)).mockResolvedValue(summary(5));
  const post = vi.spyOn(api, 'submitDevExPulse').mockResolvedValue({
    submitted_count: 4, submitted_date: '2026-12-22', quarter: '2026-Q4',
  });
  renderSection(<DevExPulseSection />);
  expect(await screen.findByText(/已收集 4 .*小样本隐私保护/)).toBeVisible();
  expect(screen.queryByText('建议改进流程')).toBeNull();
  expect(screen.queryByText(/均值 3/)).toBeNull();
  expect(screen.queryByRole('img')).toBeNull();
  fireEvent.click(screen.getByText('匿名提交本季反馈'));
  const form = within(await screen.findByRole('dialog'));
  expect(form.getByText(/不记录用户、IP 或提交时刻/)).toBeVisible();
  form.getAllByRole('group').forEach(group => fireEvent.click(within(group).getByLabelText('4 分')));
  fireEvent.change(form.getByLabelText('工具链建议（选填）'), { target: { value: ' 改进 ' } });
  fireEvent.click(form.getByText('确认匿名提交'));
  expect(await screen.findByText('建议改进流程')).toBeVisible();
  expect(post.mock.calls[0][0]).toEqual({
    items: dimensions.map((dimension, i) => ({ dimension, score: 4, comment: i ? null : '改进' })),
  });
  expect(await screen.findByText('2026-Q4 匿名反馈已提交')).toBeVisible();
  expect(screen.getByText('3.20')).toBeVisible();
  expect(screen.getByRole('img', { name: '3 分 2 份' })).toBeVisible();
  expect(get).toHaveBeenCalledTimes(2);
  fireEvent.change(screen.getByLabelText('反馈季度'), { target: { value: '2026-Q3' } });
  await waitFor(() => expect(get).toHaveBeenLastCalledWith('2026-Q3'));
});
