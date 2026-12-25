import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import App from './App';
import { RequirementDrawer } from './components/RequirementDrawer';
import { WorkbenchPage } from './pages/WorkbenchPage';
import { api } from './api/client';
import type { Account, RequirementDetailResponse, ReworkTagRecord, SessionAccount, StageName } from './api/types';

function renderWorkspace() {
  return render(<App />);
}

function deferredResponse() {
  let resolve!: (response: Response) => void;
  const response = new Promise<Response>(settle => { resolve = settle; });
  return { response, resolve };
}

const managerAccount: SessionAccount = { id: 1, username: 'fixture', role: 'manager' };

function buildMockFetch(overrides?: {
  onPatchReq?: (url: string, body: Record<string, unknown>) => void;
  workload500?: boolean;
  collaborationOnlyOnStage?: boolean;
  concurrentEdit?: () => boolean;
  getTags?: () => { records: ReworkTagRecord[]; rowVersion: number };
  requirementStage?: StageName;
  actualTestAt?: string;
}) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = typeof input === 'string' ? input : input.toString();
    const method = (init?.method ?? 'GET').toUpperCase();

    if (url.endsWith('/api/v1/auth/me')) {
      return Response.json(managerAccount);
    }
    if (url.endsWith('/api/v1/merge-queue/summary')) {
      return Response.json({ pending_total: 0, pending_new: 0, pending_conflict: 0, pending_missing: 0 });
    }
    if (url.endsWith('/api/v1/merge-queue')) {
      return Response.json({
        pending_total: 0, pending_new: 0, pending_conflict: 0, pending_missing: 0,
        items: [], local_requirements: [],
      });
    }

    if (url.includes('/api/v1/requirements?')) {
      const filters = new URL(url, 'http://localhost').searchParams;
      const q = filters.get('q');
      return Response.json(q === 'LOC-0001' ? [{
        id: 102, external_id: 'LOC-0001', local_code: 'LOC-0001', title: '待分配任务', row_version: 1,
      }] : []);
    }

    if (url.endsWith('/api/v1/versions')) {
      return Response.json([
        { id: 1, code: 'v2.14.0', name: '进行中版本', status: 'active' },
        { id: 7, code: 'v3.0.0', name: '目标版本', status: 'planning' },
        { id: 6, code: 'v1.0.0', name: '历史版本', status: 'released' },
      ]);
    }

    if (url.includes('/api/v1/sync/status')) {
      return Response.json({ latest_run: {
        status: 'failed', started_at: '2026-12-16T08:00:00Z',
        finished_at: '2026-12-16T08:00:05Z', total_fetched: 0,
        unmapped_count: 0, activity_failed_count: 0, error_code: 'SHENBING_AUTH_REQUIRED',
      }, last_success: null, due_at: null, due_received: false });
    }

    if (url.includes('/api/v1/workbench/summary')) {
      return new Response(
        JSON.stringify({
          unreleased_versions: [
            {
              id: 1,
              code: 'v2.14.0',
              name: 'v2.14 支付对账封板',
              version_kind: 'monthly',
              product_prefix: 'v',
              status: 'frozen',
              planned_freeze_date: '2026-12-18',
              planned_release_date: '2026-12-21',
              total_requirements: 8,
              uat_passed_count: 2,
              stage_counts: {
                new: 0,
                tech_review: 0,
                development: 6,
                uat_test: 1,
                uat_acceptance: 0,
                completed: 1,
              },
              completion_pct: 72.5,
              participating_developers: 5,
              open_defects: 16,
              p0_p1_open_defects: 4,
              defects_per_developer: 3.2,
              defect_redline_triggered: true,
              reopen_total: 4,
              repeat_reopen_count: 1,
              stalled_count: 2,
              blocked_count: 1,
              xl_warning_count: 1,
              open_uat_support_count: 3,
              deployments_total: 2,
              unplanned_rework_deployments: 1,
              dora_rework_rate: 0.5,
            },
          ],
          parallel_version_count: 1,
          active_unreleased_monthly_versions: 1,
          monthly_versions_count: 1,
          temp_emergency_versions_count: 0,
          maintenance_versions_count: 0,
          closed_backlog_versions_count: 0,
          parallel_version_limit: 3,
          parallel_version_limit_exceeded: false,
          overall_requirements_active: 8,
          overall_reopen_total: 4,
          overall_stalled_count: 2,
          overall_blocked_count: 1,
          overall_open_defects: 16,
          overall_p0_p1_open_defects: 4,
          overall_open_uat_support: 3,
          overall_dora_rework_rate: 0.25,
          developers: [
            {
              id: 4,
              employee_id: 'DEV-004',
              name: '示例开发04',
              role: 'developer',
              shenbing_account: 'demo-dev-04',
            },
            {
              id: 5,
              employee_id: 'DEV-005',
              name: '示例开发05',
              role: 'developer',
              shenbing_account: 'demo-dev-05',
            },
          ],
        }),
        { status: 200 },
      );
    }

    if (url.includes('/api/v1/workbench/workload')) {
      if (overrides?.workload500) {
        return new Response(JSON.stringify({ detail: 'SQLite 临时锁定，请稍后重试' }), {
          status: 500,
        });
      }
      if (overrides?.collaborationOnlyOnStage && new URL(url, 'http://localhost')
        .searchParams.get('stage') === 'development') {
        return Response.json({
          developers: [{
            developer: { id: 29, employee_id: 'DEV-029', name: '纯协同评审人', role: 'developer' },
            active_wip_count: 0, total_owned_count: 0, spanning_unreleased_versions: 0,
            spanning_version_codes: [], is_overloaded: false, code_reviewing_count: 2,
            cross_testing_count: 1, open_uat_support_count: 0, active_requirements: [],
          }],
        });
      }
      return new Response(
        JSON.stringify({
          developers: [
            {
              developer: {
                id: 4,
                employee_id: 'DEV-004',
                name: '示例开发04',
                role: 'developer',
                shenbing_account: 'demo-dev-04',
              },
              active_wip_count: 3,
              total_owned_count: 4,
              spanning_unreleased_versions: 3,
              spanning_version_codes: ['v2.14.0', 'v2.15.0', 'v2.16.0'],
              is_overloaded: true,
              overload_reason: '动手 WIP=3 > 2（超出并发开发上限）；同时跨 3 个未发布版本',
              context_switch_warning: true,
              stage_distribution: {
                new: 0,
                tech_review: 0,
                development: 4,
                uat_test: 0,
                uat_acceptance: 0,
                completed: 0,
              },
              stalled_count: 1,
              blocked_count: 0,
              code_reviewing_count: 1,
              cross_testing_count: 2,
              open_uat_support_count: 1,
              open_uat_support_hours: 3.5,
              collab_load_count: 4,
              active_uat_support_items: [
                {
                  id: 501,
                  title: '银联 UAT 联调造数与环境支持',
                  category: 'env_setup',
                  status: 'in_progress',
                  priority: 'P1',
                  version_id: 1,
                  version_code: 'v2.14.0',
                  requirement_id: 101,
                  requirement_code: 'SB-1001',
                  estimated_hours: 3.5,
                  planned_date: '2026-12-17',
                },
              ],
              active_requirements: [
                {
                  id: 101,
                  external_id: 'SB-1001',
                  title: '银联通道日终对账异步补单机制',
                  version_id: 1,
                  version_code: 'v2.14.0',
                  current_stage: 'development',
                  stage_entered_at: '2026-12-13T00:00:00Z',
                  stage_dwell_hours: 62.0,
                  stage_dwell_workdays: 2.5,
                  is_stalled: true,
                  stall_reason: '当前阶段停留 2.5 工作日 > 阈值 2 工作日',
                  is_blocked: false,
                  blocker_reason: null,
                  difficulty: 'XL',
                  difficulty_weight: 5.0,
                  xl_split_warning: true,
                  reopen_count: 2,
                  repeat_reopen_review: true,
                  open_defect_count: 3,
                  code_reviewer_id: 5,
                  code_reviewer_name: '示例开发05',
                  cross_tester_id: 5,
                  cross_tester_name: '示例开发05',
                  planned_start_date: '2026-12-14',
                  planned_test_date: '2026-12-17',
                  planned_release_date: '2026-12-20',
                },
                {
                  id: 102,
                  external_id: 'SB-1002',
                  title: '商户结算单 PDF 异步导出',
                  version_id: 1,
                  version_code: 'v2.14.0',
                  current_stage: 'development',
                  stage_entered_at: '2026-12-15T00:00:00Z',
                  stage_dwell_hours: 12.0,
                  stage_dwell_workdays: 1.0,
                  is_stalled: false,
                  stall_reason: null,
                  is_blocked: false,
                  blocker_reason: null,
                  difficulty: null,
                  difficulty_weight: null,
                  xl_split_warning: false,
                  reopen_count: 0,
                  repeat_reopen_review: false,
                  open_defect_count: 0,
                  code_reviewer_id: null,
                  code_reviewer_name: null,
                  cross_tester_id: null,
                  cross_tester_name: null,
                  planned_start_date: null,
                  planned_test_date: null,
                  planned_release_date: null,
                },
              ],
            },
          ],
          total_developers: 1,
          overloaded_developer_count: 1,
          stalled_requirement_count: 1,
          blocked_requirement_count: 0,
        }),
        { status: 200 },
      );
    }

    if (url.includes('/api/v1/workbench/schedule')) {
      return new Response(
        JSON.stringify({
          window_start: '2026-12-14',
          window_end: '2027-01-10',
          today_date: '2026-12-16',
          weeks: 4,
          versions: [
            {
              id: 1,
              code: 'v2.14.0',
              name: 'v2.14 支付对账封板',
              status: 'frozen',
              planned_freeze_date: '2026-12-18',
              planned_release_date: '2026-12-21',
            },
          ],
          rows: [
            {
              developer: {
                id: 4,
                employee_id: 'DEV-004',
                name: '示例开发04',
                role: 'developer',
                shenbing_account: 'demo-dev-04',
              },
              spanning_version_count: 2,
              scheduled_count: 1,
              first_tests: [],
              released_to_uat_count: 2,
              has_parallel_version_conflict: true,
              conflict_pairs: ['v2.14.0 × v2.15.0'],
              bars: [
                {
                  requirement_id: 101,
                  external_id: 'SB-1001',
                  title: '银联通道日终对账异步补单机制',
                  version_id: 1,
                  version_code: 'v2.14.0',
                      current_stage: 'development',
                  difficulty: 'XL',
                  xl_split_warning: true,
                  is_stalled: true,
                  is_blocked: false,
                  reopen_count: 2,
                  repeat_reopen_review: true,
                  start_date: '2026-12-14',
                  test_date: '2026-12-17',
                  end_date: '2026-12-17',
                  release_date: '2026-12-20',
                  is_date_inherited: false,
                  has_overlap_conflict: true,
                },
              ],
              unscheduled_items: [
                {
                  requirement_id: 102,
                  external_id: 'SB-1002',
                  title: '商户结算单 PDF 异步导出',
                  version_id: 1,
                  version_code: 'v2.14.0',
                  current_stage: 'development',
                  difficulty: null,
                  reason: '缺少计划开始/提测日期',
                },
              ],
            },
          ],
        }),
        { status: 200 },
      );
    }

    if (url.includes('/api/v1/requirements/101/timeline')) {
      const tags = overrides?.getTags?.();
      return new Response(
        JSON.stringify({
          requirement: {
            id: 101,
            external_id: 'SB-1001',
            title: '银联通道日终对账异步补单机制',
            summary: '补齐银联通道 T+1 异步对账差异单自动补偿',
            version_id: 1,
            version_code: 'v2.14.0',
            current_stage: overrides?.concurrentEdit?.() ? 'uat_test' : 'development',
            stage_entered_at: '2026-12-13T00:00:00Z',
            stage_dwell_hours: 62.0,
            stage_dwell_workdays: 2.5,
            is_stalled: true,
            stall_reason: '当前阶段停留 2.5 工作日 > 阈值 2 工作日',
            owner_id: 4,
            owner_name: '示例开发04',
            code_reviewer_id: 5,
            code_reviewer_name: '示例开发05',
            cross_tester_id: 5,
            cross_tester_name: '示例开发05',
            planned_start_date: '2026-12-14',
            planned_test_date: '2026-12-17',
            planned_release_date: '2026-12-20',
            initial_planned_start_date: '2026-12-14',
            initial_planned_test_date: '2026-12-17',
            actual_test_at: overrides?.actualTestAt ?? null,

            actual_release_date: null,
            local_schedule_override: false,
            difficulty: 'XL',
            difficulty_weight: 5.0,
            xl_split_warning: true,
            xl_split_advice: '当前难度为 XL（系数 5.0），建议拆分为多个 S/M 子需求后再进入开发。',
            is_blocked: false,
            blocker_reason: null,
            blocker_next_action: null,
            blocker_next_check_date: null,
            reopen_count: 2,
            repeat_reopen_review: true,
            row_version: tags?.rowVersion ?? (overrides?.concurrentEdit?.() ? 4 : 3),
            rework_tag_records: tags?.records ?? [],
            rework_tag_counts: { cross_test: 0, code_review: tags?.records.length ?? 0,
              uat_test: 0, uat_acceptance: 0 },
            source_url: 'https://tracker.example.test/requirements/SB-1001',
            last_synced_at: '2026-12-16T08:00:00Z',
            open_defect_count: 1,
          },
          stage_durations_hours: {
            new: 12,
            tech_review: 0,
            development: 122,
            uat_test: 4,
            uat_acceptance: 0,
            completed: 0,
          },
          events: [
            {
              id: 1,
              requirement_id: 101,
              from_stage: 'uat_test',
              to_stage: 'development',
              raw_stage: '开发中',
              event_type: 'reopen',
              source: 'shenbing_diff',
              data_confidence: 'observed_diff',
              actor_id: 5,
              actor_name: '示例开发05',
              occurred_at: '2026-12-14T10:00:00Z',
              observed_at: '2026-12-14T10:00:00Z',
              note: '交叉测试精度问题打回',
            },
          ],
          defects: [],
          uat_support_items: [],
        }),
        { status: 200 },
      );
    }

    if (url.includes('/api/v1/requirements/102/timeline')) {
      return new Response(
        JSON.stringify({
          requirement: {
            id: 102,
            external_id: 'SB-1002',
            title: '商户结算单 PDF 异步导出',
            summary: '未评估难度需求',
            version_id: 1,
            version_code: 'v2.14.0',
            current_stage: overrides?.requirementStage ?? 'development',
            stage_entered_at: '2026-12-15T00:00:00Z',
            stage_dwell_hours: 12.0,
            stage_dwell_workdays: 1.0,
            is_stalled: false,
            stall_reason: null,
            owner_id: 4,
            owner_name: '示例开发04',
            code_reviewer_id: null,
            code_reviewer_name: null,
            cross_tester_id: null,
            cross_tester_name: null,
            planned_start_date: null,
            planned_test_date: null,
            planned_release_date: null,
            initial_planned_start_date: null,
            initial_planned_test_date: null,

            actual_release_date: null,
            local_schedule_override: false,
            difficulty: null,
            difficulty_weight: null,
            xl_split_warning: false,
            xl_split_advice: null,
            is_blocked: false,
            blocker_reason: null,
            blocker_next_action: null,
            blocker_next_check_date: null,
            reopen_count: 0,
            repeat_reopen_review: false,
            row_version: 1,
            source_url: null,
            last_synced_at: '2026-12-16T08:00:00Z',
            open_defect_count: 0,
          },
          stage_durations_hours: {
            new: 2,
            tech_review: 0,
            development: 12,
            uat_test: 0,
            uat_acceptance: 0,
            completed: 0,
          },
          events: [],
          defects: [],
          uat_support_items: [],
        }),
        { status: 200 },
      );
    }

    if (url.includes('/api/v1/requirements/101') && method === 'PATCH') {
      const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>;
      overrides?.onPatchReq?.(url, body);
      return new Response(
        JSON.stringify({
          id: 101,
          external_id: 'SB-1001',
          title: '银联通道日终对账异步补单机制',
          summary: '',
          version_id: 1,
          version_code: 'v2.14.0',
          current_stage: 'development',
          stage_entered_at: '2026-12-13T00:00:00Z',
          stage_dwell_hours: 62.0,
          stage_dwell_workdays: 2.5,
          is_stalled: true,
          stall_reason: null,
          owner_id: 4,
          owner_name: '示例开发04',
          code_reviewer_id: 5,
          code_reviewer_name: '示例开发05',
          cross_tester_id: 5,
          cross_tester_name: '示例开发05',
          planned_start_date: '2026-12-14',
          planned_test_date: '2026-12-17',
          planned_release_date: '2026-12-20',
          initial_planned_start_date: '2026-12-14',
          initial_planned_test_date: '2026-12-17',

          actual_release_date: null,
          local_schedule_override: false,
          difficulty: body.difficulty ?? 'XL',
          difficulty_weight: 1.8,
          xl_split_warning: false,
          xl_split_advice: null,
          is_blocked: false,
          blocker_reason: null,
          blocker_next_action: null,
          blocker_next_check_date: null,
          reopen_count: 2,
          repeat_reopen_review: true,
          row_version: 4,
          source_url: null,
          last_synced_at: '2026-12-16T08:00:00Z',
          open_defect_count: 1,
        }),
        { status: 200 },
      );
    }

    if (url.includes('/api/v1/uat-support')) {
      return new Response(
        JSON.stringify({
          items: [
            {
              id: 501,
              title: '银联 UAT 联调造数与环境支持',
              category: 'env_setup',
              status: 'in_progress',
              priority: 'P1',
              version_id: 1,
              version_code: 'v2.14.0',
              requirement_id: 101,
              requirement_code: 'SB-1001',
              assignee_id: 4,
              assignee_name: '示例开发04',
              requester_name: '财务验收-王敏',
              estimated_hours: 3.5,
              planned_date: '2026-12-17',
              description: '支持测试造数',
              created_at: '2026-12-16T00:00:00Z',
              updated_at: '2026-12-16T01:00:00Z',
              resolved_at: null,
            },
          ],
          open_count: 0,
          in_progress_count: 1,
          resolved_count: 0,
          total_estimated_hours: 3.5,
        }),
        { status: 200 },
      );
    }

    return new Response(JSON.stringify({}), { status: 200 });
  });
}

describe('DevEff Manager Workbench UI (Wave 1 Calibrated)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it.each([401, 403])('discards old accounts and an in-flight identity after a business %i', async status => {
    const oldList = deferredResponse();
    const oldIdentity = deferredResponse();
    const newestIdentity = deferredResponse();
    const request = buildMockFetch();
    const base = request.getMockImplementation()!;
    const verificationSignals: (AbortSignal | null | undefined)[] = [];
    let oldListSignal: AbortSignal | null | undefined;
    request.mockImplementation((input, init) => {
      if (input === '/api/v1/auth/me') {
        verificationSignals.push(init?.signal);
        if (verificationSignals.length === 2) return oldIdentity.response;
        if (verificationSignals.length === 3) return newestIdentity.response;
      }
      if (input === '/api/v1/accounts') {
        if (init?.method === 'POST') return Promise.resolve(new Response(null, { status }));
        oldListSignal = init?.signal;
        return oldList.response;
      }
      return base(input, init);
    });

    renderWorkspace();
    fireEvent.click(await screen.findByRole('button', { name: '账号管理' }));
    await screen.findByText('正在加载账号…');
    fireEvent(window, new Event('focus'));
    await waitFor(() => expect(verificationSignals).toHaveLength(2));

    fireEvent.click(screen.getByRole('button', { name: '新建账号' }));
    fireEvent.change(screen.getByLabelText('用户名'), { target: { value: '合成账号' } });
    fireEvent.change(screen.getByLabelText('初始密码'), { target: { value: 'fictional-password' } });
    fireEvent.click(screen.getByRole('button', { name: '保存账号' }));
    await screen.findByText('正在核对工作台会话…');
    expect(verificationSignals).toHaveLength(3);
    expect(verificationSignals[1]?.aborted).toBe(true);
    expect(oldListSignal?.aborted).toBe(true);
    expect(screen.queryByRole('button', { name: '账号管理' })).not.toBeInTheDocument();

    const retiredList = [{ id: 8, username: '迟到的合成账号', role: 'member', is_active: true }];
    await act(async () => {
      oldList.resolve(Response.json(retiredList));
      if (status === 401) oldIdentity.resolve(Response.json(managerAccount));
    });
    expect(screen.queryByText('迟到的合成账号')).not.toBeInTheDocument();
    expect(screen.getByText('正在核对工作台会话…')).toBeVisible();

    await act(async () => {
      newestIdentity.resolve(status === 401
        ? new Response(null, { status: 401 })
        : Response.json({ id: 2, username: '新成员', role: 'member' }));
    });
    if (status === 401) {
      expect(await screen.findByRole('button', { name: '登录' })).toBeVisible();
    } else {
      expect(await screen.findByText('新成员 · 成员')).toBeVisible();
      await act(async () => oldIdentity.resolve(Response.json(managerAccount)));
      expect(screen.getByText('新成员 · 成员')).toBeVisible();
    }
    expect(screen.queryByRole('button', { name: '账号管理' })).not.toBeInTheDocument();
    expect(screen.queryByText('迟到的合成账号')).not.toBeInTheDocument();
    expect(verificationSignals).toHaveLength(3);
  });

  it('uses the latest focus check when the account changes in another tab', async () => {
    const oldIdentity = deferredResponse();
    const me = vi.spyOn(api, 'me')
      .mockResolvedValueOnce(managerAccount)
      .mockImplementationOnce(signal => {
        // The mocked transport still delivers a response after cancellation.
        expect(signal?.aborted).toBe(false);
        return oldIdentity.response.then(response => response.json());
      })
      .mockResolvedValue({ id: 2, username: '另一位成员', role: 'member' });
    buildMockFetch();
    renderWorkspace();
    await screen.findByRole('button', { name: '账号管理' });
    fireEvent(window, new Event('focus'));
    await waitFor(() => expect(me).toHaveBeenCalledTimes(2));
    fireEvent(window, new Event('focus'));
    expect(await screen.findByText('另一位成员 · 成员')).toBeVisible();
    expect(me.mock.calls[1][0]?.aborted).toBe(true);
    await act(async () => oldIdentity.resolve(Response.json(managerAccount)));
    expect(screen.getByText('另一位成员 · 成员')).toBeVisible();
    expect(screen.queryByRole('button', { name: '账号管理' })).not.toBeInTheDocument();
  });

  it('sends only edited account fields when another manager has changed the account', async () => {
    const request = buildMockFetch();
    const base = request.getMockImplementation()!;
    let target: Account = { id: 4, username: '合成目标', role: 'manager', is_active: true };
    const patches: Record<string, unknown>[] = [];
    request.mockImplementation((input, init) => {
      if (input === '/api/v1/accounts') return Promise.resolve(Response.json([target]));
      if (input === '/api/v1/accounts/4' && init?.method === 'PATCH') {
        const changes = JSON.parse(String(init.body));
        patches.push(changes);
        target = {
          ...target,
          role: changes.role ?? target.role,
          is_active: changes.is_active ?? target.is_active,
        };
        return Promise.resolve(Response.json(target));
      }
      return base(input, init);
    });

    renderWorkspace();
    fireEvent.click(await screen.findByRole('button', { name: '账号管理' }));
    fireEvent.click(await screen.findByRole('button', { name: '编辑账号 合成目标' }));
    target = { ...target, role: 'member', is_active: false };
    fireEvent.change(screen.getByLabelText('重设密码（选填）'), { target: { value: 'fictional-new-password' } });
    fireEvent.click(screen.getByRole('button', { name: '保存账号' }));
    const updatedRow = await screen.findByRole('row', { name: /合成目标 成员 停用/ });
    expect(patches).toEqual([{ password: 'fictional-new-password' }]);

    fireEvent.click(within(updatedRow).getByRole('button', { name: '编辑账号 合成目标' }));
    fireEvent.change(screen.getByLabelText('角色'), { target: { value: 'manager' } });
    fireEvent.click(screen.getByLabelText('启用账号'));
    fireEvent.click(screen.getByRole('button', { name: '保存账号' }));
    await screen.findByRole('row', { name: /合成目标 管理员 启用/ });
    expect(patches[1]).toEqual({ role: 'manager', is_active: true });

    fireEvent.click(screen.getByRole('button', { name: '编辑账号 合成目标' }));
    fireEvent.click(screen.getByLabelText('启用账号'));
    fireEvent.click(screen.getByRole('button', { name: '保存账号' }));
    await screen.findByRole('row', { name: /合成目标 管理员 停用/ });
    expect(patches[2]).toEqual({ is_active: false });
  });

  it('gives both roles a usable empty-workbench hint', async () => {
    buildMockFetch();
    vi.spyOn(api, 'getWorkbenchWorkload').mockResolvedValue({
      developers: [], total_developers: 0, overloaded_developer_count: 0,
      stalled_requirement_count: 0, blocked_requirement_count: 0, unassigned_requirements: [],
    });
    const client = new QueryClient();
    const view = render(<QueryClientProvider client={client}><WorkbenchPage manager={false} /></QueryClientProvider>);
    expect(await screen.findByText('当前范围暂无人员负荷数据。可调整版本或阶段筛选。')).toBeVisible();
    view.rerender(<QueryClientProvider client={client}><WorkbenchPage manager /></QueryClientProvider>);
    expect(screen.getByText('当前范围暂无人员负荷数据。可调整版本或阶段筛选。')).toBeVisible();
    expect(screen.queryByText(/点击顶部「同步神兵」|「AI 协同」/)).not.toBeInTheDocument();
  });

  it('keeps a collaboration-only workload card after selecting a stage', async () => {
    buildMockFetch({ collaborationOnlyOnStage: true });
    renderWorkspace();
    expect(await screen.findByRole('heading', { name: '示例开发04' })).toBeVisible();
    fireEvent.change(screen.getByLabelText('按阶段筛选'), { target: { value: 'development' } });
    expect(await screen.findByRole('heading', { name: '纯协同评审人' })).toBeVisible();
    expect(screen.getByText('待评审 2')).toBeVisible();
    expect(screen.getByText('待交测 1')).toBeVisible();
    expect(screen.getByText('当前筛选条件下无在途主责需求')).toBeVisible();
  });

  it.each([
    ['development', '待排期'],
    ['uat_test', '未记录'],
    ['uat_acceptance', '未记录'],
    ['completed', '未记录'],
  ] as const)('shows missing development plan dates for a member in %s', async (stage, label) => {
    buildMockFetch({ requirementStage: stage });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <RequirementDrawer manager={false} requirementId={102} developers={[]} onClose={() => {}} />
      </QueryClientProvider>,
    );
    const schedule = within(await screen.findByRole('region', { name: '需求排期' }));
    expect(schedule.getByText(`计划开始：${label}`)).toBeVisible();
    expect(schedule.getByText(`计划提测：${label}`)).toBeVisible();
  });

  it('renders View A calibrated workload, neutral repeat-reopen, unscheduled Gantt, and role-based View B', async () => {
    buildMockFetch();

    renderWorkspace();

    // Verify AUTH_REQUIRED banner, version redline, hands-on WIP, neutral repeat-reopen label, and NO "自测失效"
    await waitFor(() => {
      expect(screen.getByText(/同步需要重新登录神兵/)).toBeInTheDocument();
      expect(screen.getByText(/缺陷风险红灯/)).toBeInTheDocument();
      expect(screen.getByText(/动手 WIP 3/)).toBeInTheDocument();
      expect(screen.getByText(/重复打回待复盘/)).toBeInTheDocument();
      expect(screen.getByText(/· 建议拆分/)).toBeInTheDocument();
      expect(screen.getByText(/未评估/)).toBeInTheDocument();
    });
    expect(screen.queryByText(/自测失效/)).not.toBeInTheDocument();
    // Mock seed button MUST be hidden when allow_mock_write=false
    expect(screen.queryByRole('button', { name: /载入 Mock/ })).not.toBeInTheDocument();

    // Switch to Schedule Gantt tab & verify explicit 待排期 (unscheduled_items) section
    fireEvent.click(screen.getByRole('tab', { name: /排期甘特图/ }));
    expect(screen.getByText(/冲突 v2\.14\.0 × v2\.15\.0/)).toBeInTheDocument();
    expect(screen.getAllByText(/待排期/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/SB-1002/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('UAT/验收已释放 2 项')).toBeVisible();
    expect(screen.getByTitle(/提测 2026-12-17 · 版本上线：2026-12-20/)).toBeVisible();

    // Switch to UAT Test Support tab
    fireEvent.click(screen.getByRole('tab', { name: /UAT 测试支持工作项/ }));
    const registerSupport = await screen.findByRole('button', { name: '登记支持项' });
    expect(registerSupport).toHaveClass('bg-action', 'hover:bg-action-hover', 'active:bg-action-pressed');
    expect(screen.getByText('支持中', { selector: 'div' }).nextElementSibling).toHaveClass('text-info-ink');
    expect(registerSupport.closest('form')?.querySelector('svg')).toHaveClass('text-info-ink');
    await waitFor(() => {
      expect(screen.getAllByText(/银联 UAT 联调造数与环境支持/).length).toBeGreaterThanOrEqual(1);
    });

    vi.spyOn(api, 'getInsightsOverview').mockRejectedValue(new Error('offline'));
    const calibration = vi.spyOn(api, 'getCalibration').mockRejectedValue(new Error('offline'));
    vi.spyOn(api, 'getDevExSummary').mockResolvedValue({
      quarter: '2026-Q4', available_quarters: ['2026-Q4'], min_anonymous_responses: 5, dimensions: [],
    });
    fireEvent.click(screen.getByRole('button', { name: /视图 B/ }));
    expect(screen.getByText(/仅供管理者开展/)).toBeVisible();
    await waitFor(() => expect(calibration).toHaveBeenCalled());

  });

  it('finds unassigned tasks by local code after loading the workbench', async () => {
    buildMockFetch();
    renderWorkspace();
    fireEvent.click(await screen.findByRole('button', { name: '待分配 / 全部需求检索' }));
    fireEvent.change(screen.getByLabelText('需求搜索'), { target: { value: 'LOC-0001' } });
    fireEvent.click(await screen.findByRole('button', { name: /LOC-0001 · 待分配任务/ }));
    expect(await screen.findByLabelText('主开发人')).toBeInTheDocument();
    expect(await screen.findByRole('option', { name: /v3.0.0 · 目标版本/ })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /历史版本/ })).not.toBeInTheDocument();
  });

  it('keeps the dirty drawer on its base version after a concurrent stage change', async () => {
    let concurrent = false;
    const patches: Record<string, unknown>[] = [];
    buildMockFetch({
      concurrentEdit: () => concurrent,
      actualTestAt: '2026-12-16T02:15:31Z',
      onPatchReq: (_url, body) => patches.push(body),
    });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={qc}><WorkbenchPage manager /></QueryClientProvider>);
    fireEvent.click(await screen.findByRole('button', { name: /SB-1001/ }));
    const difficulty = await screen.findByRole('button', { name: /M\s*×1\.8/ });
    fireEvent.click(difficulty);
    expect(difficulty).toHaveAttribute('aria-pressed', 'true');
    fireEvent.change(screen.getByLabelText('主开发人'), { target: { value: '5' } });
    const drawer = within(screen.getByRole('dialog'));
    await drawer.findByRole('option', { name: /目标版本/ });
    fireEvent.change(drawer.getByLabelText('所属版本'), { target: { value: '7' } });
    concurrent = true;
    await qc.invalidateQueries({ queryKey: ['requirements', 101, 'timeline'] });
    expect(await screen.findByText('该需求已被其他操作更新，请刷新比对后再保存。')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '保存治理变更' }));
    await waitFor(() => expect(patches).toEqual([{
      expected_row_version: 3, difficulty: 'M', owner_id: 5, version_id: 7,
    }]));
  });

  it('records and undoes a requirement rework tag with the current row version', async () => {
    let rowVersion = 3;
    const records: ReworkTagRecord[] = [];
    buildMockFetch({ getTags: () => ({ records, rowVersion }) });
    const add = vi.spyOn(api, 'addReworkTag').mockImplementation(async (_id, payload) => {
      records.push({ id: 'entry', tag: payload.tag, note: payload.note ?? '',
        recorded_at: '2026-12-18T08:00:00Z' });
      return { id: 101, row_version: ++rowVersion } as RequirementDetailResponse;
    });
    const undo = vi.spyOn(api, 'undoReworkTag').mockImplementation(async () => {
      records.pop();
      return { id: 101, row_version: ++rowVersion } as RequirementDetailResponse;
    });
    renderWorkspace();
    fireEvent.click(await screen.findByRole('button', { name: /SB-1001/ }));
    const panel = within(await screen.findByRole('region', { name: '返工标签（快捷记录）' }));
    fireEvent.click(panel.getByRole('button', { name: '代码评审 ×0' }));
    fireEvent.change(panel.getByLabelText('返工备注（选填）'), { target: { value: '补齐边界检查' } });
    fireEvent.click(panel.getByRole('button', { name: '+ 记一次返工' }));
    await panel.findByRole('button', { name: '代码评审 ×1' });
    expect(add).toHaveBeenCalledWith(101, { tag: 'code_review', note: '补齐边界检查', expected_row_version: 3 });
    fireEvent.click(panel.getByRole('button', { name: '撤销最新一次代码评审返工' }));
    await panel.findByRole('button', { name: '代码评审 ×0' });
    expect(undo).toHaveBeenCalledWith(101, 'entry', 4);
  });

  it.each([
    ['edit', '2026-12-16T23:59:07', '2026-12-16T23:59:07+08:00'],
    ['clear', '', null],
  ] as const)('sends a Beijing handoff time on explicit %s only', async (mode, input, payload) => {
    const patches: Record<string, unknown>[] = [];
    buildMockFetch({
      actualTestAt: '2026-12-16T02:15:31Z',
      onPatchReq: (_url, body) => patches.push(body),
    });
    renderWorkspace();
    fireEvent.click(await screen.findByRole('button', { name: /SB-1001/ }));
    const field = await screen.findByLabelText('首次实际提测时间（北京时间）');
    expect((field as HTMLInputElement).value.replace(/\.000$/, '')).toBe('2026-12-16T10:15:31');
    if (mode === 'edit') fireEvent.change(field, { target: { value: input } });
    else fireEvent.click(screen.getByRole('button', { name: '清空实际时间' }));
    fireEvent.click(screen.getByRole('button', { name: '保存治理变更' }));
    await waitFor(() => {
      const [patch] = patches;
      const sent = patch?.actual_test_at;
      expect(patches).toHaveLength(1);
      expect({ ...patch, actual_test_at: typeof sent === 'string' ? sent.replace('.000+08:00', '+08:00') : sent })
        .toEqual({ expected_row_version: 3, actual_test_at: payload });
    });
  });

  it('resets RequirementDrawer defect drafts on switch (P1-18) and sends diff-only PATCH with expected_row_version', async () => {
    const patchCalls: Record<string, unknown>[] = [];
    buildMockFetch({ onPatchReq: (_url, body) => patchCalls.push(body) });

    renderWorkspace();

    // 1. Open Req 101 drawer
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /SB-1001/ })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: /SB-1001/ }));
    await waitFor(() => {
      expect(screen.getByText(/XL 拆分建议/)).toBeInTheDocument();
    });

    // 2. Type unsaved defect draft + check Hotfix checkbox on Req 101
    expect(screen.getByText('打回返工').closest('li')?.firstElementChild).toHaveClass('bg-risk-mark');
    expect(screen.getByRole('button', { name: '登记缺陷' }))
      .toHaveClass('bg-action', 'hover:bg-action-hover', 'active:bg-action-pressed');
    const defectInput = screen.getByPlaceholderText(/登记关键缺陷/) as HTMLInputElement;
    const defectStage = screen.getByLabelText('缺陷发现阶段') as HTMLSelectElement;
    expect(Array.from(defectStage.options, (option) => [option.value, option.label]))
      .toEqual(expect.arrayContaining([['uat_test', 'UAT测试'], ['uat_acceptance', 'UAT验收']]));
    const hotfixCheckbox = screen.getByLabelText(/标记为生产热修关联缺陷/) as HTMLInputElement;
    fireEvent.change(defectInput, { target: { value: '绝不应串单到 SB-1002 的缺陷草稿' } });
    fireEvent.click(hotfixCheckbox);
    expect(defectInput.value).toBe('绝不应串单到 SB-1002 的缺陷草稿');
    expect(hotfixCheckbox.checked).toBe(true);

    // 3. Change difficulty only (XL -> M) and save -> verify diff-only PATCH + expected_row_version
    fireEvent.click(screen.getByRole('button', { name: /M\s*×1\.8/ }));
    fireEvent.click(screen.getByRole('button', { name: /保存治理变更/ }));
    await waitFor(() => {
      expect(patchCalls.length).toBe(1);
    });
    expect(patchCalls[0]).toMatchObject({
      difficulty: 'M',
      expected_row_version: 3,
    });
    expect(patchCalls[0]).not.toHaveProperty('current_stage');

    // 4. Close Req 101 drawer and open Req 102 -> defect draft & Hotfix MUST be cleanly reset!
    fireEvent.click(screen.getByRole('button', { name: /关闭需求详情抽屉/ }));
    fireEvent.click(screen.getByRole('button', { name: /SB-1002/ }));
    await waitFor(() => {
      expect(screen.getByText(/未评估难度需求/)).toBeInTheDocument();
    });

    const defectInput2 = screen.getByPlaceholderText(/登记关键缺陷/) as HTMLInputElement;
    const hotfixCheckbox2 = screen.getByLabelText(/标记为生产热修关联缺陷/) as HTMLInputElement;
    expect(defectInput2.value).toBe('');
    expect(hotfixCheckbox2.checked).toBe(false);
  });

  it('surfaces backend 500 query errors cleanly and parses 422 Pydantic validation arrays without [object Object]', async () => {
    buildMockFetch({ workload500: true });
    renderWorkspace();

    await waitFor(() => {
      expect(screen.getByText(/SQLite 临时锁定，请稍后重试/)).toBeInTheDocument();
    });

    // Directly verify api client formats FastAPI 422 Pydantic validation array cleanly
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          detail: [
            { loc: ['body', 'planned_test_date'], msg: '计划提测日期不能早于计划开始日期' },
          ],
        }),
        { status: 422 },
      ),
    );
    await expect(api.patchRequirement(101, {})).rejects.toThrow(
      /planned_test_date.*计划提测日期不能早于计划开始日期/,
    );
  });
});
