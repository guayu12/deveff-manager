export type StageName = 'new' | 'tech_review' | 'development' | 'uat_test' | 'uat_acceptance' | 'completed';

export type DifficultyTier = 'XS' | 'S' | 'M' | 'L' | 'XL';
export type VersionStatus = 'planning' | 'active' | 'frozen' | 'released';
export type VersionKind = 'monthly' | 'temp_emergency' | 'maintenance' | 'closed_backlog' | 'other';

export const VERSION_KIND_LABELS: Record<VersionKind, string> = {
  monthly: '月版本',
  temp_emergency: '临时·紧急',
  maintenance: '日常维护',
  closed_backlog: '关闭搁置池',
  other: '其他',
};
export type ReworkTagCode = 'cross_test' | 'code_review' | 'uat_test' | 'uat_acceptance';
export type DefectStageFound = ReworkTagCode | 'prod_7d' | 'prod_14d' | 'prod_30d';

export const REWORK_TAGS: Record<ReworkTagCode, string> = {
  cross_test: '交叉测试',
  code_review: '代码评审',
  uat_test: 'UAT测试',
  uat_acceptance: 'UAT验收',
};

export interface ReworkTagRecord {
  id: string;
  tag: ReworkTagCode;
  recorded_at: string;
  note: string;
}

export interface ReworkTags {
  rework_tag_records?: ReworkTagRecord[];
  rework_tag_counts?: Record<ReworkTagCode, number>;
}

export interface ReworkTagCreate {
  tag: ReworkTagCode;
  note?: string;
  expected_row_version: number;
}
export type DefectSeverity = 'P0' | 'P1' | 'P2' | 'P3';
export type DefectStatus = 'open' | 'in_progress' | 'resolved' | 'closed';
export type SyncMode = string;
export type TriggerableSyncMode = 'playwright_mcp' | 'mock';
export type SyncStatus =
  | 'running'
  | 'success'
  | 'partial'
  | 'empty'
  | 'auth_required'
  | 'failed';

export type UatSupportCategory = 'env_setup' | 'qa_consult' | 'issue_triage' | 'release_prep';
export type UatSupportStatus = 'open' | 'in_progress' | 'resolved';
export type AiReportType = 'daily' | 'weekly' | 'monthly';
export type ReportStatus =
  | 'completed'
  | 'template_only'
  | 'rejected_ethics'
  | 'cancelled'
  | 'failed';
export type AcpMode = 'mock_acp' | 'opencode_acp';

export const STAGE_ORDER: StageName[] = [
  'new', 'tech_review', 'development', 'uat_test', 'uat_acceptance', 'completed',
];

export const STAGE_LABELS: Record<StageName, string> = {
  new: '新建',
  tech_review: '技术方案评审中',
  development: '研发中',
  uat_test: 'UAT测试中',
  uat_acceptance: 'UAT验收中',
  completed: '完成',
};

export const UAT_CATEGORY_LABELS: Record<UatSupportCategory, string> = {
  env_setup: '环境与造数',
  qa_consult: '验收答疑',
  issue_triage: '异常排查',
  release_prep: '上线演练',
};

export const UAT_STATUS_LABELS: Record<UatSupportStatus, string> = {
  open: '待支持',
  in_progress: '支持中',
  resolved: '已完成',
};

export const DIFFICULTY_META: Record<
  DifficultyTier,
  { weight: number; label: string; hint: string }
> = {
  XS: { weight: 0.5, label: 'XS (0.5)', hint: '≤ 0.5 人日 · 轻量配置/小修（开发阈值 1 工作日）' },
  S: { weight: 1.0, label: 'S (1.0)', hint: '1–2 人日 · 单模块常规需求（开发阈值 2 工作日）' },
  M: { weight: 1.8, label: 'M (1.8)', hint: '3–5 人日 · 多模块联动/中等测试面（开发阈值 5 工作日）' },
  L: { weight: 3.0, label: 'L (3.0)', hint: '6–10 人日 · 跨服务/核心链路改造（开发阈值 10 工作日）' },
  XL: { weight: 5.0, label: 'XL (5.0)', hint: '> 10 人日 · 强烈建议拆分为多个 S/M 子需求' },
};

export interface DeveloperBrief {
  id: number;
  employee_id: string;
  name: string;
  role: string;
  shenbing_account: string;
  identity_confidence?: string;
}

export interface VersionHealthSummary {
  updated_at?: string;
  in_flight_requirements?: number;
  id: number;
  code: string;
  name: string;
  status: VersionStatus;
  version_kind: VersionKind;
  product_prefix: string | null;
  planned_freeze_date: string | null;
  planned_release_date: string | null;
  total_requirements: number;
  uat_passed_count: number;
  stage_counts: Record<StageName, number>;
  completion_pct: number;
  participating_developers: number;
  open_defects: number;
  p0_p1_open_defects: number;
  defects_per_developer: number;
  defect_redline_triggered: boolean;
  defect_redline_reason: string | null;
  reopen_total: number;
  repeat_reopen_count: number;
  stalled_count: number;
  blocked_count: number;
  xl_warning_count: number;
  open_uat_support_count: number;
  deployments_total: number;
  unplanned_rework_deployments: number;
  dora_rework_rate: number | null;
}

export interface WorkbenchSummaryResponse {
  unreleased_versions: VersionHealthSummary[];
  released_versions?: VersionBrief[];
  parallel_version_count: number;
  parallel_version_limit: number;
  parallel_version_limit_exceeded: boolean;
  active_unreleased_monthly_versions: number;
  monthly_versions_count: number;
  temp_emergency_versions_count: number;
  maintenance_versions_count: number;
  closed_backlog_versions_count: number;
  overall_requirements_active: number;
  overall_reopen_total: number;
  overall_stalled_count: number;
  overall_blocked_count: number;
  overall_open_defects: number;
  overall_open_p0_p1_defects: number;
  overall_open_uat_support: number;
  overall_dora_rework_rate: number | null;
  developers: DeveloperBrief[];
}

export interface UatSupportBrief {
  id: number;
  title: string;
  category: UatSupportCategory;
  status: UatSupportStatus;
  priority: DefectSeverity;
  version_id: number | null;
  version_code: string | null;
  requirement_id: number | null;
  requirement_code: string | null;
  estimated_hours: number;
  planned_date: string | null;
}

export interface UatSupportResponse extends UatSupportBrief {
  assignee_id: number | null;
  assignee_name: string | null;
  requester_name: string;
  description: string;
  created_at: string;
  updated_at: string;
  resolved_at: string | null;
}

export interface UatSupportListResponse {
  items: UatSupportResponse[];
  open_count: number;
  in_progress_count: number;
  resolved_count: number;
  total_estimated_hours: number;
}

export interface UatSupportCreateRequest {
  title: string;
  category: UatSupportCategory;
  priority: DefectSeverity;
  version_id?: number | null;
  requirement_id?: number | null;
  assignee_id?: number | null;
  requester_name?: string;
  estimated_hours?: number;
  planned_date?: string | null;
  description?: string;
}

export interface UatSupportPatchRequest {
  title?: string;
  category?: UatSupportCategory;
  status?: UatSupportStatus;
  priority?: DefectSeverity;
  assignee_id?: number | null;
  estimated_hours?: number;
  planned_date?: string | null;
  description?: string;
}

export interface WorkloadRequirementItem extends ReworkTags {
  id: number;
  external_id: string;
  title: string;
  version_id: number | null;
  version_code: string | null;
  current_stage: StageName;
  stage_entered_at: string;
  stage_dwell_hours: number;
  stage_dwell_workdays: number;
  is_stalled: boolean;
  stall_reason: string | null;
  is_blocked: boolean;
  blocker_reason: string | null;
  blocker_next_action: string | null;
  blocker_next_check_date: string | null;
  difficulty: DifficultyTier | null;
  difficulty_weight: number | null;
  xl_split_warning: boolean;
  reopen_count: number;
  repeat_reopen_review: boolean;
  open_defect_count: number;
  code_reviewer_id: number | null;
  code_reviewer_name: string | null;
  cross_tester_id: number | null;
  cross_tester_name: string | null;
  planned_start_date: string | null;
  planned_test_date: string | null;
  planned_release_date: string | null;
  actual_release_date: string | null;
}

export interface DeveloperWorkloadCard {
  developer: DeveloperBrief;
  active_wip_count: number;
  total_owned_count: number;
  spanning_unreleased_versions: number;
  spanning_version_codes: string[];
  is_overloaded: boolean;
  overload_reason: string | null;
  context_switch_warning: boolean;
  stage_distribution: Record<StageName, number>;
  stalled_count: number;
  blocked_count: number;
  code_reviewing_count: number;
  cross_testing_count: number;
  open_uat_support_count: number;
  open_uat_support_hours: number;
  collab_load_count: number;
  active_uat_support_items: UatSupportBrief[];
  active_requirements: WorkloadRequirementItem[];
}

export interface WorkbenchWorkloadResponse {
  developers: DeveloperWorkloadCard[];
  total_developers: number;
  overloaded_developer_count: number;
  stalled_requirement_count: number;
  blocked_requirement_count: number;
}

export interface ScheduleVersionMeta {
  id: number;
  code: string;
  name: string;
  status: VersionStatus;
  color_key: string;
  planned_freeze_date: string | null;
  planned_release_date: string | null;
}

export interface ScheduleBarItem {
  requirement_id: number;
  external_id: string;
  title: string;
  version_id: number | null;
  version_code: string | null;
  color_key: string;
  current_stage: StageName;
  difficulty: DifficultyTier | null;
  xl_split_warning: boolean;
  is_stalled: boolean;
  is_blocked: boolean;
  reopen_count: number;
  repeat_reopen_review: boolean;
  start_date: string;
  test_date: string | null;
  end_date: string;
  release_date?: string | null;
  is_date_inherited: boolean;
  has_overlap_conflict: boolean;
}

export interface UnscheduledRequirementItem {
  requirement_id: number;
  external_id: string;
  title: string;
  version_id: number | null;
  version_code: string | null;
  current_stage: StageName;
  difficulty: DifficultyTier | null;
  reason: string;
}

export interface DeveloperScheduleRow {
  developer: DeveloperBrief;
  spanning_version_count: number;
  released_to_uat_count?: number;
  has_parallel_version_conflict: boolean;
  conflict_pairs: string[];
  bars: ScheduleBarItem[];
  unscheduled_items: UnscheduledRequirementItem[];
}

export interface WorkbenchScheduleResponse {
  window_start: string;
  window_end: string;
  today_date: string;
  weeks: number;
  versions: ScheduleVersionMeta[];
  rows: DeveloperScheduleRow[];
}

export interface DefectResponse {
  id: number;
  requirement_id: number;
  version_id: number | null;
  stage_found: DefectStageFound;
  severity: DefectSeverity;
  title: string;
  description: string;
  reporter_id: number | null;
  reporter_name: string | null;
  assignee_id: number | null;
  assignee_name: string | null;
  status: DefectStatus;
  is_hotfix: boolean;
  created_at: string;
  resolved_at: string | null;
}

export interface StageEventResponse {
  id: number;
  requirement_id: number;
  from_stage: string | null;
  to_stage: string;
  raw_stage?: string | null;
  event_type: string;
  source: string;
  data_confidence?: string;
  actor_id: number | null;
  actor_name: string | null;
  occurred_at: string;
  observed_at?: string;
  note: string | null;
}

export interface RequirementDetailResponse extends ReworkTags {
  source_kind: 'linked_shenbing' | 'local_only';
  local_code: string | null;
  shenbing_mirror_id: number | null;
  mirror_summary: MirrorSummary | null;
  id: number;
  external_id: string;
  title: string;
  summary: string;
  version_id: number | null;
  version_code: string | null;
  current_stage: StageName;
  stage_entered_at: string;
  stage_dwell_hours: number;
  stage_dwell_workdays: number;
  is_stalled: boolean;
  stall_reason: string | null;
  owner_id: number | null;
  owner_name: string | null;
  code_reviewer_id: number | null;
  code_reviewer_name: string | null;
  cross_tester_id: number | null;
  cross_tester_name: string | null;
  planned_start_date: string | null;
  planned_test_date: string | null;
  planned_release_date: string | null;
  initial_planned_start_date?: string | null;
  initial_planned_test_date?: string | null;
  actual_release_date: string | null;
  local_schedule_override: boolean;
  difficulty: DifficultyTier | null;
  difficulty_weight: number | null;
  xl_split_warning: boolean;
  xl_split_advice: string | null;
  is_blocked: boolean;
  blocker_reason: string | null;
  blocker_next_action: string | null;
  blocker_next_check_date: string | null;
  reopen_count: number;
  repeat_reopen_review: boolean;
  row_version: number;
  source_url: string | null;
  last_synced_at: string | null;
  open_defect_count: number;
}

export interface RequirementPatchRequest {
  migrate_open_children?: boolean;
  version_id?: number | null;
  difficulty?: DifficultyTier | null;
  owner_id?: number | null;
  code_reviewer_id?: number | null;
  cross_tester_id?: number | null;
  planned_start_date?: string | null;
  planned_test_date?: string | null;
  actual_release_date?: string | null;
  current_stage?: StageName;
  is_blocked?: boolean;
  blocker_reason?: string | null;
  blocker_next_action?: string | null;
  blocker_next_check_date?: string | null;
  expected_row_version?: number;
  expected_stage?: StageName;
  note?: string;
}

export interface RequirementTimelineResponse {
  requirement: RequirementDetailResponse;
  stage_durations_hours: Record<StageName, number>;
  events: StageEventResponse[];
  defects: DefectResponse[];
  uat_support_items: UatSupportResponse[];
}

export interface DefectCreateRequest {
  stage_found: DefectStageFound;
  severity: DefectSeverity;
  title: string;
  description?: string;
  reporter_id?: number | null;
  assignee_id?: number | null;
  is_hotfix?: boolean;
}

export interface SyncRunResponse {
  selector?: SelectorInfo | null;
  id: number;
  mode: SyncMode;
  status: SyncStatus;
  started_at: string;
  finished_at: string | null;
  total_fetched: number;
  created_count: number;
  updated_count: number;
  reopen_detected_count: number;
  unmapped_count: number;
  error_code: string | null;
  error_message: string | null;
}

export interface SelectorInfo {
  file: string | null;
  strategy: string | null;
  project_id: string | null;
  include_completed?: boolean | null;
}

export interface SyncStatusResponse {
  selector?: SelectorInfo | null;
  latest_run: SyncRunResponse | null;
  recent_runs: SyncRunResponse[];
  auth_required: boolean;
  auth_message: string | null;
  mcp_mode: string;
  mcp_browser_provider?: string;
  mcp_launch_strategy?: string;
  shenbing_list_url: string;
  allow_mock_write: boolean;
}

// --- OpenCode ACP AI Types ---
export interface AcpStatusResponse {
  mode: AcpMode;
  reachable: boolean;
  protocol_version: number | null;
  agent_name: string;
  agent_version: string;
  command_resolved: string;
  message: string;
  direct_llm_enabled: boolean;
  platform: {
    os?: string;
    is_windows?: boolean;
    recommended_shells?: string[];
    powershell_allowed?: boolean;
    admin_required?: boolean;
    node_found?: boolean;
    offline_mcp_js_ready?: boolean;
    selectors_file_exists?: boolean;
    acp_sandbox_ready?: boolean;
    event_loop?: string | null;
    acp_subprocess_supported?: boolean;
    npx_found?: boolean;
    opencode_found?: boolean;
  };
}

export interface AiReportGenerateRequest {
  report_type: AiReportType;
  version_id?: number | null;
  date_from?: string | null;
  date_to?: string | null;
  include_uat_support?: boolean;
  use_ai_polish?: boolean;
  focus_notes?: string;
  mode_override?: AcpMode | null;
}

export interface AiReportResponse {
  id: number;
  report_type: AiReportType;
  title: string;
  period_start: string;
  period_end: string;
  version_id: number | null;
  provider: string;
  acp_session_id: string | null;
  status: ReportStatus;
  content_markdown: string;
  error_message: string | null;
  created_at: string;
}

export type MirrorField =
  | 'current_stage' | 'version_code' | 'owner' | 'difficulty'
  | 'planned_start_date' | 'planned_test_date';

export type MergeAction =
  | 'import_as_new' | 'link_existing' | 'apply_mirror' | 'keep_local'
  | 'ignore' | 'mark_released' | 'archive_local';

export interface MirrorSummary {
  raw_stage: string;
  mapped_stage: StageName | null;
  plan_date_warning?: string | null;
  owner_name: string | null;
  version_code: string | null;
  estimation: string | null;
  mapped_difficulty: DifficultyTier | null;
  last_synced_at: string;
  has_pending_conflict: boolean;
}

export interface MirrorItem extends Omit<MirrorSummary, 'has_pending_conflict'> {
  owner_source?: string | null;
  developer_count?: number | null;
  source_done_at?: string | null;
  activity_checked_at?: string | null;
  activity_synced_at?: string | null;
  activity_sync_error?: string | null;
  id: number;
  revision: string;
  external_id: string;
  title: string;
  summary: string;
  project_id: string | null;
  owner_account: string | null;
  version_name: string | null;
  version_status: string | null;
  code_reviewer_account: string | null;
  code_reviewer_name: string | null;
  cross_tester_account: string | null;
  cross_tester_name: string | null;
  priority: string | null;
  due_date: string | null;
  planned_start_date: string | null;
  planned_test_date: string | null;
  is_completed_or_archived: boolean;
  source_url: string | null;
  sync_state: 'active' | 'missing_from_latest';
  is_ignored: boolean;
  first_seen_at?: string;
  updated_at?: string;
  last_sync_run_id?: number | null;
  raw_json?: Record<string, unknown> | null;
  raw_activity_json?: Record<string, unknown>[] | null;
}

export type MergeValue = string | null | { account: string | null; name: string | null };
export interface MergeDiff {
  field: MirrorField | 'needs_manual_stage';
  label: string;
  local_value: MergeValue;
  mirror_value: MergeValue;
  raw_mirror_value: string | null;
  activity_occurred_at: string | null;
  activity_time_note?: string | null;
  local_schedule_override: boolean;
}

export interface MergeLocalSummary {
  id: number;
  external_id: string;
  local_code: string | null;
  title: string;
  current_stage: StageName;
  row_version: number;
  owner_id: number | null;
  version_id: number | null;
  planned_start_date: string | null;
  planned_test_date: string | null;
  planned_release_date: string | null;
  local_schedule_override: boolean;
  is_archived: boolean;
}

export interface MergeCandidate {
  needs_manual_stage?: boolean;
  is_historical?: boolean;
  id: number;
  candidate_type: 'new_item' | 'field_conflict' | 'missing_from_source';
  status: 'pending' | 'applied' | 'kept_local' | 'linked_existing' | 'ignored' | 'archived';
  requirement_id: number | null;
  mirror: MirrorItem;
  local?: MergeLocalSummary | null;
  diff_json: MergeDiff[];
  decision_token: string;
  expected_local_row_version: number | null;
  resolved_at: string | null;
  resolved_note: string;
  plan_date_skipped_warning?: string | null;
}

export interface SkippedPlanDates {
  candidate_id: number;
  external_id: string;
  title: string;
  warning: string;
}

export interface MergeBatchResponse {
  resolved_count: number;
  plan_dates_skipped_items: SkippedPlanDates[];
}

export interface LocalRequirementChoice {
  id: number;
  external_id: string;
  local_code: string | null;
  title: string;
  row_version: number;
}

export interface MergeQueueSummary {
  pending_total: number;
  pending_new: number;
  pending_conflict: number;
  pending_missing: number;
}

export interface MergeQueue extends MergeQueueSummary {
  items: MergeCandidate[];
  local_requirements: LocalRequirementChoice[];
}

export interface MergeDecisionVersion {
  decision_token: string;
  expected_local_row_version: number | null;
}

export interface MergeResolve extends MergeDecisionVersion {
  action: MergeAction;
  migrate_open_children?: boolean;
  treat_as_correction?: boolean;
  selected_fields?: MirrorField[];
  target_requirement_id?: number;
  expected_target_row_version?: number;
  apply_fields?: MirrorField[];
  resolved_note?: string;
}

export interface MergeBatchResolve {
  action: 'import_as_new' | 'apply_mirror' | 'keep_local';
  candidate_ids: number[];
  expected_decisions: Record<number, MergeDecisionVersion>;
}

export interface LocalRequirementCreate {
  title: string;
  summary?: string;
  current_stage: StageName;
  owner_id: number | null;
  version_id: number | null;
  difficulty: DifficultyTier | null;
  planned_start_date: string | null;
  planned_test_date: string | null;
}

export interface MirrorLinkRequest {
  mirror_item_id: number;
  expected_row_version: number;
  expected_mirror_signature: string;
  apply_mirror_fields?: MirrorField[];
}

export interface VersionBrief {
  updated_at?: string;
  id: number;
  code: string;
  name: string;
  status: VersionStatus;
  version_kind: VersionKind;
  product_prefix: string | null;
  planned_freeze_date: string | null;
  planned_release_date: string | null;
  actual_release_date: string | null;
}

export type VersionCreate = Pick<VersionBrief, 'name' | 'code'> & { version_kind?: VersionKind };

export type VersionPatch = Partial<Pick<VersionBrief, 'status' | 'version_kind' | 'planned_freeze_date' | 'planned_release_date'>> & {
  expected_updated_at?: string;
};

export type InsightsPeriod = '7d' | '30d' | '90d' | 'custom';
export type StageCategory = 'active' | 'waiting' | 'terminal';
export type DifficultyBucket = 'XS' | 'S' | 'M' | 'L' | 'XL' | 'unassessed';
export type BadCaseReason = 'multi_reopen' | 'multi_rework_tags' | 'prod_escape' | 'hotfix';
export type DeploymentEnvironment = 'prod' | 'staging';

export interface InsightsQueryParams {
  period: InsightsPeriod;
  start_date?: string;
  end_date?: string;
  version_id?: number | null;
  include_closed_backlog?: boolean;
}

export interface InsightsFilters {
  period: InsightsPeriod;
  start_date: string;
  end_date: string;
  timezone: string;
  utc_start: string;
  utc_end_excl: string;
  version_id: number | null;
  version_code: string | null;
  include_closed_backlog: boolean;
  excluded_event_types: string[];
  generated_at: string;
}

export interface DurationStats { mean: number; p50: number; p85: number; total: number }

export interface StageDwellRow {
  stage: StageName;
  label: string;
  category: StageCategory;
  sample_count: number;
  workdays: DurationStats | null;
  hours: DurationStats | null;
  share_of_total: number | null;
  is_bottleneck: boolean;
}

export interface FlowEfficiency {
  active_workdays: number;
  waiting_workdays: number;
  efficiency: number | null;
  bottleneck_stage: StageName | null;
}

export interface DifficultyRow { tier: DifficultyBucket; entered_count: number; completed_count: number }

export interface Throughput {
  entered_count: number;
  completed_count: number;
  difficulty: DifficultyRow[];
}

export interface PredictabilityStat {
  population_count: number;
  sample_count: number;
  missing_date_count: number;
  on_time_count: number;
  late_count: number;
  on_time_rate: number | null;
}

export interface Predictability {
  test_vs_baseline: PredictabilityStat;
  test_vs_current_plan: PredictabilityStat;
  release_vs_version_plan: PredictabilityStat;
  plan_changed_count: number;
}

export interface InsightsFlow {
  stages: StageDwellRow[];
  efficiency: FlowEfficiency;
  throughput: Throughput;
  predictability: Predictability;
}

export type ReworkTagCounts = Record<ReworkTagCode, number>;

export interface ReworkTagBucket {
  bucket_start: string;
  bucket_end: string;
  counts: ReworkTagCounts;
  total: number;
}

export interface ReworkTagVersionRow {
  version_id: number | null;
  version_code: string | null;
  counts: ReworkTagCounts;
  total: number;
}

export interface ReworkTagSummary {
  total: number;
  counts: ReworkTagCounts;
  bucket_granularity: 'day' | 'week';
  trend: ReworkTagBucket[];
  by_version: ReworkTagVersionRow[];
}

export interface ReopenTransitionRow { from_stage: string; to_stage: string; count: number }
export interface ReopenSummary { total: number; transitions: ReopenTransitionRow[] }

export interface DefectStageRow {
  stage_found: DefectStageFound;
  label: string;
  created_count: number;
  closed_count: number;
  open_count: number;
  created_by_severity: Record<DefectSeverity, number>;
}

export interface DefectSeverityRow {
  severity: DefectSeverity;
  created_count: number;
  closed_count: number;
  open_count: number;
}

export interface AgedDefectItem {
  defect_id: number;
  requirement_external_id: string;
  title: string;
  severity: DefectSeverity;
  stage_found: DefectStageFound;
  age_workdays: number;
}

export interface DefectFunnel {
  created_total: number;
  closed_total: number;
  open_total: number;
  escaped_count: number;
  escape_rate: number | null;
  hotfix_count: number;
  aging_threshold_workdays: number;
  aged_high_priority_open_count: number;
  aged_high_priority_defects: AgedDefectItem[];
  stages: DefectStageRow[];
  severities: DefectSeverityRow[];
}

export interface BadCaseDefectSummary {
  total: number;
  open_count: number;
  prod_escaped_count: number;
  hotfix_count: number;
  by_severity: Record<DefectSeverity, number>;
  highlights: string[];
}

export interface BadCaseItem {
  requirement_id: number;
  external_id: string;
  title: string;
  version_code: string | null;
  current_stage: StageName;
  reasons: BadCaseReason[];
  reopen_count: number;
  rework_tag_counts: ReworkTagCounts;
  defects: BadCaseDefectSummary;
}

export interface InsightsQuality {
  rework_tags: ReworkTagSummary;
  reopens: ReopenSummary;
  defects: DefectFunnel;
  bad_cases: BadCaseItem[];
  bad_case_total: number;
}

export interface DoraVersionRow {
  version_id: number;
  version_code: string;
  deployments_total: number;
  unplanned_rework: number;
  rework_rate: number | null;
}

export interface InsightsDelivery {
  deployments_total: number;
  unplanned_rework: number;
  rework_rate: number | null;
  by_version: DoraVersionRow[];
}

export interface UatSupportMetrics {
  created_count: number;
  resolved_count: number;
  resolved_hours: number;
  open_count: number;
  open_estimated_hours: number;
}

export interface UatSupportCategoryRow extends UatSupportMetrics { category: string; label: string }

export interface UatSupportVersionRow extends UatSupportMetrics {
  version_id: number | null;
  version_code: string | null;
  category: string;
}

export interface UatSupportInsights extends UatSupportMetrics {
  by_category: UatSupportCategoryRow[];
  rows: UatSupportVersionRow[];
}

export interface CreditTypeRow { credit_type: string; count: number; weight_total: number }
export interface CreditInsights { count: number; weight_total: number; by_type: CreditTypeRow[] }
export interface InsightsCollaboration { uat_support: UatSupportInsights; credits: CreditInsights }

export interface InsightsOverviewResponse {
  filters: InsightsFilters;
  flow: InsightsFlow;
  quality: InsightsQuality;
  delivery: InsightsDelivery;
  collaboration: InsightsCollaboration;
}

export interface InsightsMarkdownResponse { filename: string; markdown: string }

export interface DeploymentCreate {
  version_id: number;
  environment?: DeploymentEnvironment;
  is_unplanned_rework?: boolean;
  deployed_at?: string | null;
  note?: string | null;
}

export interface DeploymentResponse {
  id: number;
  version_id: number;
  version_code: string;
  environment: DeploymentEnvironment;
  is_unplanned_rework: boolean;
  deployed_at: string;
  note: string | null;
}

export interface DifficultyCountRow { tier: DifficultyBucket; count: number }
export interface CalibrationItemBrief {
  requirement_id: number;
  external_id: string;
  title: string;
  version_code: string | null;
  difficulty: 'L' | 'XL';
}
export interface ComplexityDelivery {
  completed_count: number;
  active_count: number;
  assessed_completed_count: number;
  unassessed_completed_count: number;
  weighted_delivery: number | null;
  difficulty_breakdown: DifficultyCountRow[];
  high_complexity_items: CalibrationItemBrief[];
}
export interface CalibrationQualityContext {
  external_id: string;
  title: string;
  version_code: string | null;
  reopen_count: number;
  rework_tags_total: number;
  prod_escaped_count: number;
  hotfix_count: number;
}
export interface QualityRework {
  completed_count: number;
  first_pass_count: number;
  first_pass_rate: number | null;
  reopen_events_count: number;
  rework_tag_counts: ReworkTagCounts;
  prod_escaped_defects_count: number;
  hotfix_defects_count: number;
  context_items: CalibrationQualityContext[];
}
export interface CalibrationCreditTypeRow extends CreditTypeRow { label: string }
export interface CalibrationCollaboration {
  credits_count: number;
  credits_weight_total: number;
  credits_by_type: CalibrationCreditTypeRow[];
  uat_support_resolved_count: number;
  uat_support_resolved_hours: number;
  reviewed_completed_count: number;
  cross_tested_completed_count: number;
}
export interface DeveloperCalibrationProfile {
  user_id: number;
  employee_id: string;
  name: string;
  role: string;
  complexity_delivery: ComplexityDelivery;
  quality_rework: QualityRework;
  predictability: Predictability;
  collaboration: CalibrationCollaboration;
}
export interface CalibrationOverviewResponse {
  filters: InsightsFilters;
  profiles: DeveloperCalibrationProfile[];
}
export type DevExDimension =
  | 'toolchain_friction' | 'test_env_stability' | 'review_wait' | 'workload_sustainability';
export interface DevExSubmitItem {
  dimension: DevExDimension;
  score: number;
  comment?: string | null;
}
export interface DevExSubmitRequest { quarter?: string | null; items: DevExSubmitItem[] }
export interface DevExSubmitResponse { quarter: string; submitted_count: number; submitted_date: string }
export interface DevExDimensionSummary {
  dimension: DevExDimension;
  label: string;
  response_count: number;
  meets_threshold: boolean;
  avg_score: number | null;
  score_distribution: Record<number, number> | null;
  comments: string[];
}
export interface DevExSummaryResponse {
  quarter: string;
  available_quarters: string[];
  min_anonymous_responses: number;
  dimensions: DevExDimensionSummary[];
}
