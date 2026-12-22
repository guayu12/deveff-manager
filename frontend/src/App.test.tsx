import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import App from './App';
import { api, ApiError } from './api/client';
import type { RequirementDetailResponse, ReworkTagRecord } from './api/types';

function renderWithQueryClient() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={qc}>
      <App />
    </QueryClientProvider>,
  );
  return { ...view, qc };
}

function buildMockFetch(overrides?: {
  onPatchReq?: (url: string, body: Record<string, unknown>) => void;
  workload500?: boolean;
  collaborationOnlyOnStage?: boolean;
  concurrentEdit?: () => boolean;
  getTags?: () => { records: ReworkTagRecord[]; rowVersion: number };
}) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = typeof input === 'string' ? input : input.toString();
    const method = (init?.method ?? 'GET').toUpperCase();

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
      return new Response(
        JSON.stringify({
          latest_run: {
            id: 1,
            mode: 'playwright_mcp',
            status: 'auth_required',
            started_at: '2026-12-16T08:00:00Z',
            finished_at: '2026-12-16T08:00:05Z',
            total_fetched: 0,
            created_count: 0,
            updated_count: 0,
            reopen_detected_count: 0,
            unmapped_count: 0,
            error_code: 'AUTH_REQUIRED',
            error_message: '检测到跳转至企业 SSO 登录页',
          },
          recent_runs: [],
          auth_required: true,
          auth_message: '检测到跳转至企业 SSO 登录页，请运行 deveff.bat browser-login / make browser-login',
          mcp_mode: 'extension',
          mcp_browser_provider: 'playwright',
          mcp_launch_strategy: 'offline_kit',
          shenbing_list_url: 'https://tracker.example.test/requirements',
          allow_mock_write: false,
        }),
        { status: 200 },
      );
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
              color_key: 'sky',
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
                  color_key: 'sky',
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
              source: 'mcp_diff',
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
            current_stage: 'development',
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

    if (url.includes('/api/v1/ai/acp/status')) {
      return new Response(
        JSON.stringify({
          mode: 'mock_acp',
          reachable: true,
          protocol_version: 1,
          agent_name: 'opencode-acp-mock',
          agent_version: 'mock-1.0',
          command_resolved: 'opencode acp',
          message: 'ACP 就绪',
          direct_llm_enabled: false,
          platform: { powershell_allowed: false, admin_required: false },
        }),
        { status: 200 },
      );
    }

    if (url.includes('/api/v1/ai/reports')) {
      return new Response(JSON.stringify([]), { status: 200 });
    }

    return new Response(JSON.stringify({}), { status: 200 });
  });
}

describe('DevEff Manager Workbench UI (Wave 1 Calibrated)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('keeps a collaboration-only workload card after selecting a stage', async () => {
    buildMockFetch({ collaborationOnlyOnStage: true });
    renderWithQueryClient();
    expect(await screen.findByRole('heading', { name: '示例开发04' })).toBeVisible();
    fireEvent.change(screen.getByLabelText('按阶段筛选'), { target: { value: 'development' } });
    expect(await screen.findByRole('heading', { name: '纯协同评审人' })).toBeVisible();
    expect(screen.getByText('待评审 2')).toBeVisible();
    expect(screen.getByText('待交测 1')).toBeVisible();
    expect(screen.getByText('当前筛选条件下无在途主责需求')).toBeVisible();
  });

  it('renders View A calibrated workload, neutral repeat-reopen, unscheduled Gantt, AI reports, and View B guardrail', async () => {
    buildMockFetch();

    renderWithQueryClient();

    // Verify AUTH_REQUIRED banner, version redline, hands-on WIP, neutral repeat-reopen label, and NO "自测失效"
    await waitFor(() => {
      expect(screen.getByText(/AUTH_REQUIRED/)).toBeInTheDocument();
      expect(screen.getAllByText(/browser-login/).length).toBeGreaterThanOrEqual(1);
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
    await waitFor(() => {
      expect(screen.getAllByText(/银联 UAT 联调造数与环境支持/).length).toBeGreaterThanOrEqual(1);
    });

    fireEvent.click(screen.getByRole('button', { name: /AI 报告中心/ }));
    expect(await screen.findByRole('button', { name: /站会日报/ })).toBeInTheDocument();
    expect(screen.queryByText(/结构化回传/)).not.toBeInTheDocument();

    // A member sees the privacy notice and unlock prompt, never the personal dossier.
    vi.spyOn(api, 'getInsightsOverview').mockRejectedValue(new Error('offline'));
    vi.spyOn(api, 'getCalibration').mockRejectedValue(new ApiError('仅管理者', 403));
    vi.spyOn(api, 'getDevExSummary').mockResolvedValue({
      quarter: '2026-Q4', available_quarters: ['2026-Q4'], min_anonymous_responses: 5, dimensions: [],
    });
    fireEvent.click(screen.getByRole('button', { name: /视图 B/ }));
    expect(screen.getByText(/严禁公开比较个人表现或用于末位淘汰/)).toBeVisible();
    expect(await screen.findByLabelText(/DEVEFF_MANAGER_TOKEN/)).toHaveAttribute('type', 'password');
    expect(screen.queryByText('复杂度加权交付')).toBeNull();
  });

  it('finds unassigned tasks by local code after loading the workbench', async () => {
    buildMockFetch();
    renderWithQueryClient();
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
      onPatchReq: (_url, body) => patches.push(body),
    });
    const { qc } = renderWithQueryClient();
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
    renderWithQueryClient();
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

  it('resets RequirementDrawer defect drafts on switch (P1-18) and sends diff-only PATCH with expected_row_version', async () => {
    const patchCalls: Record<string, unknown>[] = [];
    buildMockFetch({ onPatchReq: (_url, body) => patchCalls.push(body) });

    renderWithQueryClient();

    // 1. Open Req 101 drawer
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /SB-1001/ })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: /SB-1001/ }));
    await waitFor(() => {
      expect(screen.getByText(/XL 拆分建议/)).toBeInTheDocument();
    });

    // 2. Type unsaved defect draft + check Hotfix checkbox on Req 101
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
    renderWithQueryClient();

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
