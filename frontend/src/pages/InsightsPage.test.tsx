import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ApiError, api } from '../api/client';
import type {
  DeploymentResponse,
  InsightsOverviewResponse,
  PredictabilityStat,
  ReworkTagCounts,
  StageName,
  StageDwellRow,
  VersionBrief,
} from '../api/types';
import { InsightsPage } from './InsightsPage';

const STAGES: Array<[StageName, string, StageDwellRow['category']]> = [
  ['new', '新建', 'waiting'],
  ['tech_review', '技术方案评审中', 'waiting'],
  ['development', '研发中', 'active'],
  ['uat_test', 'UAT测试中', 'waiting'],
  ['uat_acceptance', 'UAT验收中', 'waiting'],
  ['completed', '完成', 'terminal'],
];
const zeroTags: ReworkTagCounts = { cross_test: 0, code_review: 0, uat_test: 0, uat_acceptance: 0 };
const noPred: PredictabilityStat = {
  population_count: 0, sample_count: 0, missing_date_count: 0, on_time_count: 0, late_count: 0, on_time_rate: null,
};
const DEFECT_STAGES = ['cross_test', 'code_review', 'uat_test', 'uat_acceptance', 'prod_7d', 'prod_14d', 'prod_30d'] as const;
const SEVS = ['P0', 'P1', 'P2', 'P3'] as const;

function build(full: boolean): InsightsOverviewResponse {
  const sevCounts = { P0: 0, P1: 0, P2: 0, P3: 0 };
  return {
    filters: {
      period: '30d', start_date: '2026-02-17', end_date: '2026-03-18', timezone: 'Asia/Shanghai',
      utc_start: '2026-02-16T16:00:00Z', utc_end_excl: '2026-03-18T16:00:00Z', version_id: null,
      version_code: null, include_closed_backlog: false,
      excluded_event_types: ['baseline_import', 'evidence_backfill', 'correction'],
      generated_at: '2026-03-18T04:00:00Z',
    },
    flow: {
      stages: STAGES.map(([stage, label, category]) => ({
        stage, label, category,
        sample_count: full && category !== 'terminal' ? 3 : 0,
        workdays: full && category !== 'terminal' ? { mean: 2.5, p50: 2, p85: 4.1, total: 7.5 } : null,
        hours: full && category !== 'terminal' ? { mean: 60, p50: 48, p85: 100, total: 180 } : null,
        share_of_total: full && category !== 'terminal' ? 0.2 : null,
        is_bottleneck: full && stage === 'tech_review',
      })),
      efficiency: {
        active_workdays: full ? 9 : 0, waiting_workdays: full ? 1.25 : 0,
        efficiency: full ? 0.878 : null, bottleneck_stage: full ? 'tech_review' : null,
      },
      throughput: {
        entered_count: full ? 5 : 0, completed_count: full ? 2 : 0,
        difficulty: (['XS', 'S', 'M', 'L', 'XL', 'unassessed'] as const).map((tier) => ({
          tier, entered_count: full && tier === 'M' ? 5 : 0, completed_count: full && tier === 'M' ? 2 : 0,
        })),
      },
      predictability: {
        test_vs_baseline: full ? { ...noPred, population_count: 4, sample_count: 3, missing_date_count: 1, on_time_count: 2, late_count: 1, on_time_rate: 0.6667 } : noPred,
        test_vs_current_plan: noPred,
        release_vs_version_plan: noPred,
        plan_changed_count: full ? 1 : 0,
      },
    },
    quality: {
      rework_tags: {
        total: full ? 3 : 0,
        counts: full ? { ...zeroTags, cross_test: 2, code_review: 1 } : zeroTags,
        bucket_granularity: 'week',
        trend: [{ bucket_start: '2026-03-12', bucket_end: '2026-03-18', counts: full ? { ...zeroTags, cross_test: 2 } : zeroTags, total: full ? 2 : 0 }],
        by_version: full ? [{ version_id: 1, version_code: '2026.03.0', counts: { ...zeroTags, cross_test: 3 }, total: 3 }] : [],
      },
      reopens: {
        total: full ? 2 : 0,
        transitions: full ? [{ from_stage: 'uat_test', to_stage: 'development', count: 2 }] : [],
      },
      defects: {
        created_total: full ? 4 : 0, closed_total: 0, open_total: full ? 4 : 0, escaped_count: full ? 1 : 0,
        escape_rate: full ? 0.25 : null, hotfix_count: 0, aging_threshold_workdays: 3,
        aged_high_priority_open_count: full ? 1 : 0,
        aged_high_priority_defects: full
          ? [{ defect_id: 7, requirement_external_id: '9001', title: '老化缺陷', severity: 'P0', stage_found: 'uat_test', age_workdays: 5 }]
          : [],
        stages: DEFECT_STAGES.map((stage_found) => ({
          stage_found, label: stage_found, created_count: 0, closed_count: 0, open_count: 0, created_by_severity: { ...sevCounts },
        })),
        severities: SEVS.map((severity) => ({
          severity, created_count: full && severity === 'P1' ? 3 : 0, closed_count: full && severity === 'P1' ? 1 : 0, open_count: full && severity === 'P1' ? 2 : 0,
        })),
      },
      bad_cases: full
        ? [{
          requirement_id: 1, external_id: '#9001', title: '支付回调异常', version_code: '2026.03.0',
          current_stage: 'development', reasons: ['multi_reopen', 'prod_escape'], reopen_count: 2,
          rework_tag_counts: { ...zeroTags, cross_test: 2 },
          defects: { total: 1, open_count: 1, prod_escaped_count: 1, hotfix_count: 0, by_severity: { ...sevCounts, P1: 1 }, highlights: ['[P1·线上7天] 回调丢失'] },
        }]
        : [],
      bad_case_total: full ? 1 : 0,
    },
    delivery: {
      deployments_total: full ? 4 : 0, unplanned_rework: full ? 1 : 0, rework_rate: full ? 0.25 : null,
      by_version: full ? [{ version_id: 1, version_code: '2026.03.0', deployments_total: 4, unplanned_rework: 1, rework_rate: 0.25 }] : [],
    },
    collaboration: {
      uat_support: {
        created_count: full ? 3 : 0, resolved_count: full ? 1 : 0, resolved_hours: full ? 3 : 0,
        open_count: full ? 2 : 0, open_estimated_hours: full ? 6 : 0,
        by_category: [
          { category: 'env_setup', label: '环境与造数准备', created_count: 0, resolved_count: 0, resolved_hours: 0, open_count: 0, open_estimated_hours: 0 },
        ],
        rows: full
          ? [{ version_id: 1, version_code: '2026.03.0', category: 'env_setup', created_count: 3, resolved_count: 1, resolved_hours: 3, open_count: 2, open_estimated_hours: 6 }]
          : [],
      },
      credits: {
        count: full ? 2 : 0, weight_total: full ? 3.5 : 0,
        by_type: full ? [{ credit_type: 'cross_test', count: 2, weight_total: 3.5 }] : [],
      },
    },
  };
}

const versions: VersionBrief[] = [
  { id: 1, code: '2026.03.0', name: 'v1', status: 'active', version_kind: 'monthly', product_prefix: null, planned_freeze_date: null, planned_release_date: null, actual_release_date: null },
  { id: 2, code: '2026.88.0', name: 'v2', status: 'active', version_kind: 'closed_backlog', product_prefix: null, planned_freeze_date: null, planned_release_date: null, actual_release_date: null },
];
const deployment: DeploymentResponse = {
  id: 5, version_id: 1, version_code: '2026.03.0', environment: 'prod', is_unplanned_rework: true,
  deployed_at: '2026-03-17T02:00:00Z', note: '热修上线',
};

function setup(overview: InsightsOverviewResponse = build(true), deployments: DeploymentResponse[] = [deployment]) {
  const spies = {
    overview: vi.spyOn(api, 'getInsightsOverview').mockResolvedValue(overview),
    versions: vi.spyOn(api, 'listVersions').mockResolvedValue(versions),
    deployments: vi.spyOn(api, 'listDeployments').mockResolvedValue(deployments),
  };
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <InsightsPage manager />
    </QueryClientProvider>,
  );
  return spies;
}

beforeEach(() => {
  vi.spyOn(api, 'getCalibration').mockRejectedValue(new ApiError('需管理者权限', 403));
  vi.spyOn(api, 'getDevExSummary').mockResolvedValue({
    quarter: '2026-Q1', available_quarters: ['2026-Q1'], min_anonymous_responses: 5, dimensions: [],
  });
});

afterEach(() => vi.restoreAllMocks());

it('sends filter changes as overview query params', async () => {
  const { overview } = setup();
  await waitFor(() => expect(overview).toHaveBeenLastCalledWith({ period: '30d' }));

  fireEvent.click(screen.getByRole('button', { name: '近 7 天' }));
  await waitFor(() => expect(overview).toHaveBeenLastCalledWith({ period: '7d' }));

  const callsBefore = overview.mock.calls.length;
  fireEvent.click(screen.getByRole('button', { name: '自定义' }));
  expect(await screen.findByText('请选择有效的起止日期')).toBeVisible();
  expect(overview.mock.calls.length).toBe(callsBefore);
  fireEvent.change(screen.getByLabelText('起始日期'), { target: { value: '2026-03-10' } });
  fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: '2026-03-01' } });
  expect(screen.getByText('请选择有效的起止日期')).toBeVisible();
  fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: '2026-03-12' } });
  await waitFor(() => expect(overview).toHaveBeenLastCalledWith({
    period: 'custom', start_date: '2026-03-10', end_date: '2026-03-12',
  }));

  fireEvent.click(screen.getByRole('button', { name: '近 30 天' }));
  fireEvent.click(screen.getByLabelText('纳入关闭搁置池（X.88.0）'));
  await waitFor(() => expect(overview).toHaveBeenLastCalledWith({ period: '30d', include_closed_backlog: true }));

  await screen.findByRole('option', { name: '2026.03.0' });
  fireEvent.change(screen.getByLabelText('版本'), { target: { value: '1' } });
  await waitFor(() => expect(overview).toHaveBeenLastCalledWith({ period: '30d', version_id: 1 }));
  expect(screen.getByLabelText('纳入关闭搁置池（X.88.0）')).toBeDisabled();
});

it('renders the full overview without personal columns', async () => {
  const overview = build(true);
  for (const row of overview.flow.stages) {
    if (row.category !== 'terminal') row.share_of_total = row.stage === 'uat_acceptance' ? 0 : 0.25;
  }
  setup(overview);
  expect(await screen.findByText('支付回调异常')).toBeVisible();
  const badCase = within(screen.getByRole('table', { name: 'BadCase 需求事项' }));
  expect(badCase.getByText('#9001')).toBeVisible();
  expect(badCase.getByText('#9001').closest('tr')).toHaveTextContent('多次打回、线上逃逸缺陷');
  expect(badCase.getByText('#9001').closest('tr')).toHaveTextContent('交叉测试×2');
  expect(within(screen.getByRole('table', { name: '高优老化缺陷清单' })).getByText('#9001')).toBeVisible();
  expect(screen.getByRole('table', { name: '六阶段停留时长' })).toHaveTextContent('2.5 / 2 / 4.1');
  expect(screen.getByRole('table', { name: '六阶段停留时长' })).toHaveTextContent('最大等待瓶颈');
  expect(screen.getAllByText('最大等待瓶颈').length).toBeGreaterThan(1);
  for (const [label, fill, width] of [
    ['技术方案评审中占比 25.0%', 'bg-warn-mark', '25%'],
    ['研发中占比 25.0%', 'bg-action', '25%'],
    ['新建占比 25.0%', 'bg-plan-mark', '25%'],
    ['UAT验收中占比 0.0%', 'bg-plan-mark', '0%'],
  ]) {
    const bar = screen.getByRole('img', { name: label }).firstElementChild;
    expect(bar).toHaveClass(fill);
    expect(bar).toHaveStyle({ width });
  }
  const sev = within(screen.getByRole('table', { name: '缺陷按严重级别' }));
  expect(sev.getByText('P1').closest('tr')).toHaveTextContent('P1312');
  expect(screen.getByText('87.8%')).toBeVisible();
  expect(screen.getByText('66.7%')).toBeVisible();
  expect(screen.getAllByText('25.0%').length).toBeGreaterThan(1);
  expect(screen.getByText('新增 / 已闭环为所选周期内，未闭环为当前快照')).toBeVisible();
  expect(screen.getByRole('table', { name: '协同贡献按类型' })).toHaveTextContent('交叉测试');
  expect(screen.getByRole('table', { name: 'UAT 支持按分类' })).toHaveTextContent('已完成预估工时');
  const text = document.body.textContent ?? '';
  for (const word of ['负责人', '排名', '排行榜 Top', '报告人', '处理人']) expect(text).not.toContain(word);
});

it('renders honest empty states without 0%', async () => {
  setup(build(false), []);
  expect((await screen.findAllByText('待登记生产部署记录')).length).toBeGreaterThan(0);
  const text = document.body.textContent ?? '';
  expect(text).toContain('样本不足');
  expect(text).toContain('暂无数据');
  expect(text).not.toMatch(/0%/);
});

it('shows API failures as an alert', async () => {
  vi.spyOn(api, 'listVersions').mockResolvedValue(versions);
  vi.spyOn(api, 'listDeployments').mockResolvedValue([]);
  vi.spyOn(api, 'getInsightsOverview').mockRejectedValue(new ApiError('自定义周期必须同时提供起止日期。', 422));
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <InsightsPage />
    </QueryClientProvider>,
  );
  expect(await screen.findByRole('alert')).toHaveTextContent('自定义周期必须同时提供起止日期。');
});

it('registers and deletes deployments', async () => {
  const { deployments } = setup();
  const create = vi.spyOn(api, 'createDeployment').mockResolvedValue({ ...deployment, id: 6 });
  const remove = vi.spyOn(api, 'deleteDeployment').mockResolvedValue(undefined);
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);

  await screen.findByText('热修上线');
  fireEvent.click(screen.getByRole('button', { name: '登记生产部署' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByLabelText('版本'), { target: { value: '1' } });
  fireEvent.click(within(dialog).getByLabelText('非计划修复 / 热修部署'));
  fireEvent.change(within(dialog).getByLabelText('部署时间'), { target: { value: '2026-03-17T10:30' } });
  fireEvent.change(within(dialog).getByLabelText('备注'), { target: { value: ' 修复回调 ' } });
  fireEvent.click(within(dialog).getByRole('button', { name: '提交登记' }));
  await waitFor(() => expect(create).toHaveBeenCalledWith({
    version_id: 1,
    environment: 'prod',
    is_unplanned_rework: true,
    deployed_at: new Date('2026-03-17T10:30').toISOString(),
    note: '修复回调',
  }));
  await waitFor(() => expect(deployments.mock.calls.length).toBeGreaterThan(1));

  fireEvent.click(screen.getByRole('button', { name: '删除部署记录 2026.03.0 #5' }));
  expect(confirm.mock.calls[0][0]).toMatch(/2026\.03\.0 · prod · /);
  await waitFor(() => expect(remove).toHaveBeenCalledWith(5));
});

it('copies and exports the markdown summary', async () => {
  setup();
  const markdown = vi.spyOn(api, 'getInsightsMarkdown').mockResolvedValue({
    filename: 'view-b-review-2026-02-17_2026-03-18.md', markdown: '# 视图 B 团队复盘摘要',
  });
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
  await screen.findByText('支付回调异常');

  fireEvent.click(screen.getByRole('button', { name: '复制复盘摘要' }));
  await waitFor(() => expect(writeText).toHaveBeenCalledWith('# 视图 B 团队复盘摘要'));
  expect(markdown).toHaveBeenCalledWith({ period: '30d' });
  expect(await screen.findByRole('status')).toHaveTextContent('已复制复盘摘要');

  const createUrl = vi.fn().mockReturnValue('blob:mock');
  const revokeUrl = vi.fn();
  Object.assign(URL, { createObjectURL: createUrl, revokeObjectURL: revokeUrl });
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  fireEvent.click(screen.getByRole('button', { name: '导出 Markdown' }));
  await waitFor(() => expect(click).toHaveBeenCalled());
  expect(revokeUrl).toHaveBeenCalledWith('blob:mock');
  expect(await screen.findByText('已导出 view-b-review-2026-02-17_2026-03-18.md')).toBeVisible();
});

it('scopes deployments to the selected version, preselects it and cancels deletes', async () => {
  const { deployments } = setup();
  const remove = vi.spyOn(api, 'deleteDeployment').mockResolvedValue(undefined);
  vi.spyOn(window, 'confirm').mockReturnValue(false);
  await waitFor(() => expect(deployments).toHaveBeenCalledWith(null));
  expect(screen.getByText('最近 20 条（不限统计周期，含 staging）')).toBeVisible();

  await screen.findByRole('option', { name: '2026.03.0' });
  fireEvent.change(screen.getByLabelText('版本'), { target: { value: '1' } });
  await waitFor(() => expect(deployments).toHaveBeenLastCalledWith(1));

  fireEvent.click(await screen.findByRole('button', { name: '删除部署记录 2026.03.0 #5' }));
  expect(window.confirm).toHaveBeenCalled();
  expect(remove).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: '登记生产部署' }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByLabelText('版本')).toHaveValue('1');
});

it('disables deployment registration when versions fail to load', async () => {
  vi.spyOn(api, 'getInsightsOverview').mockResolvedValue(build(true));
  vi.spyOn(api, 'listDeployments').mockResolvedValue([]);
  vi.spyOn(api, 'listVersions').mockRejectedValue(new ApiError('500 Internal Server Error', 500));
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <InsightsPage manager />
    </QueryClientProvider>,
  );
  expect(await screen.findByText('版本列表加载失败，暂无法登记生产部署，请刷新后重试。')).toHaveAttribute('role', 'alert');
  expect(screen.getByRole('button', { name: '登记生产部署' })).toBeDisabled();
});
