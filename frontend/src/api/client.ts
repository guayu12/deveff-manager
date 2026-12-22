import type {
  AcpStatusResponse,
  CalibrationOverviewResponse,
  DevExSubmitRequest,
  DevExSubmitResponse,
  DevExSummaryResponse,
  AiReportGenerateRequest,
  AiReportResponse,
  DefectCreateRequest,
  DeploymentCreate,
  DeploymentResponse,
  DefectResponse,
  DefectStatus,
  InsightsMarkdownResponse,
  InsightsOverviewResponse,
  InsightsQueryParams,
  LocalRequirementCreate,
  LocalRequirementChoice,
  MergeBatchResolve,
  MergeBatchResponse,
  MergeCandidate,
  MergeQueue,
  MergeQueueSummary,
  MergeResolve,
  MirrorItem,
  MirrorLinkRequest,
  VersionBrief,
  VersionPatch,
  VersionCreate,
  RequirementDetailResponse,
  RequirementPatchRequest,
  RequirementTimelineResponse,
  ReworkTagCreate,
  StageName,
  SyncRunResponse,
  SyncStatusResponse,
  TriggerableSyncMode,
  UatSupportCreateRequest,
  UatSupportListResponse,
  UatSupportPatchRequest,
  UatSupportResponse,
  UatSupportStatus,
  WorkbenchScheduleResponse,
  WorkbenchSummaryResponse,
  WorkbenchWorkloadResponse,
} from './types';

const API_BASE = '/api/v1';

interface FastApiValidationError {
  loc?: Array<string | number>;
  msg?: string;
}

function formatErrorDetail(detail: unknown, fallback: string): string {
  if (typeof detail === 'string' && detail.trim()) {
    return detail.trim();
  }
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => {
        if (typeof item === 'string') return item;
        if (item && typeof item === 'object') {
          const entry = item as FastApiValidationError;
          const loc = Array.isArray(entry.loc)
            ? entry.loc.filter((part) => part !== 'body').join('.')
            : '';
          const msg = entry.msg ?? JSON.stringify(item);
          return loc ? `${loc}: ${msg}` : msg;
        }
        return String(item);
      })
      .filter(Boolean);
    if (parts.length > 0) return parts.join('；');
  }
  if (detail && typeof detail === 'object') {
    if ('message' in detail && typeof detail.message === 'string') {
      if ('offending_items' in detail && Array.isArray(detail.offending_items)) {
        const reasons = detail.offending_items.flatMap((item) => {
          if (typeof item?.external_id !== 'string' || typeof item.reason !== 'string') return [];
          const number = item.external_id.startsWith('#') ? item.external_id : `#${item.external_id}`;
          const title = item.title ? `（${item.title}）` : '';
          return [`${number}${title}：${item.reason}`];
        });
        return reasons.length ? reasons.join('；') : detail.message;
      }
      const ids = 'candidate_ids' in detail && Array.isArray(detail.candidate_ids)
        ? detail.candidate_ids.join('、')
        : 'candidate_id' in detail && typeof detail.candidate_id === 'number'
          ? String(detail.candidate_id)
          : '';
      return ids ? `${detail.message}（待合并项 ${ids}）` : detail.message;
    }
    return JSON.stringify(detail);
  }
  return fallback;
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
    this.name = 'ApiError';
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
  });

  if (!res.ok) {
    const fallback = `${res.status} ${res.statusText}`;
    let detail = fallback;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (body && body.detail !== undefined) {
        detail = formatErrorDetail(body.detail, fallback);
      }
    } catch {
      // Fallback to HTTP status text
    }
    throw new ApiError(detail, res.status);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

function insightsQuery(params: InsightsQueryParams): string {
  const query = new URLSearchParams({ period: params.period });
  if (params.period === 'custom') {
    if (params.start_date) query.set('start_date', params.start_date);
    if (params.end_date) query.set('end_date', params.end_date);
  }
  if (params.version_id) query.set('version_id', String(params.version_id));
  if (params.include_closed_backlog) query.set('include_closed_backlog', 'true');
  return query.toString();
}

function managerRequest(token?: string): RequestInit {
  return {
    cache: 'no-store',
    redirect: 'error',
    headers: token?.trim() ? { 'X-DevEff-Manager-Token': token.trim() } : {},
  };
}

export const api = {
  getCalibration: (params: InsightsQueryParams & { user_id?: number }, managerToken?: string) => {
    const query = new URLSearchParams(insightsQuery(params));
    if (params.user_id !== undefined) query.set('user_id', String(params.user_id));
    return requestJson<CalibrationOverviewResponse>(
      '/insights/calibration?' + query, managerRequest(managerToken),
    );
  },
  getCalibrationMarkdown: (userId: number, params: InsightsQueryParams, managerToken?: string) =>
    requestJson<InsightsMarkdownResponse>(
      '/insights/calibration/' + userId + '/markdown?' + insightsQuery(params),
      managerRequest(managerToken),
    ),
  getDevExSummary: (quarter?: string) =>
    requestJson<DevExSummaryResponse>(
      '/insights/devex' + (quarter ? '?' + new URLSearchParams({ quarter }) : ''),
      { cache: 'no-store' },
    ),
  submitDevExPulse: (payload: DevExSubmitRequest) =>
    requestJson<DevExSubmitResponse>('/insights/devex', {
      method: 'POST', body: JSON.stringify(payload),
    }),
  getSyncStatus: () => requestJson<SyncStatusResponse>('/sync/status'),

  triggerSync: (mode: TriggerableSyncMode, includeFinished?: boolean) =>
    requestJson<SyncRunResponse>('/sync/trigger', {
      method: 'POST',
      body: JSON.stringify({ mode, include_completed: includeFinished }),
    }),

  getMergeQueue: () => requestJson<MergeQueue>('/merge-queue'),
  getMergeQueueSummary: () => requestJson<MergeQueueSummary>('/merge-queue/summary'),
  searchRequirements: (q: string, unassigned: boolean, includeArchived: boolean) =>
    requestJson<LocalRequirementChoice[]>(`/requirements?${new URLSearchParams({
      q, unassigned_only: String(unassigned), include_archived: String(includeArchived),
    })}`),
  resolveMerge: (id: number, payload: MergeResolve) =>
    requestJson<MergeCandidate>(`/merge-queue/${id}/resolve`, {
      method: 'POST', body: JSON.stringify(payload),
    }),
  resolveMergeBatch: (payload: MergeBatchResolve) =>
    requestJson<MergeBatchResponse>('/merge-queue/batch-resolve', {
      method: 'POST', body: JSON.stringify(payload),
    }),
  getUnlinkedMirrors: () => requestJson<MirrorItem[]>('/mirror-items?linked_status=unlinked'),
  createLocalRequirement: (payload: LocalRequirementCreate) =>
    requestJson<RequirementDetailResponse>('/requirements', {
      method: 'POST', body: JSON.stringify(payload),
    }),
  linkShenbing: (id: number, payload: MirrorLinkRequest) =>
    requestJson<RequirementDetailResponse>(`/requirements/${id}/link-shenbing`, {
      method: 'POST', body: JSON.stringify(payload),
    }),
  patchVersion: (id: number, payload: VersionPatch) =>
    requestJson<VersionBrief>(`/versions/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  listVersions: () => requestJson<VersionBrief[]>('/versions'),
  createVersion: (payload: VersionCreate) =>
    requestJson<VersionBrief>('/versions', { method: 'POST', body: JSON.stringify(payload) }),

  getWorkbenchSummary: () => requestJson<WorkbenchSummaryResponse>('/workbench/summary'),

  getWorkbenchWorkload: (params?: {
    version_id?: number | null;
    stage?: StageName | null;
    alerts_only?: boolean;
  }) => {
    const query = new URLSearchParams();
    if (params?.version_id) query.set('version_id', String(params.version_id));
    if (params?.stage) query.set('stage', params.stage);
    if (params?.alerts_only) query.set('alerts_only', 'true');
    const qs = query.toString();
    return requestJson<WorkbenchWorkloadResponse>(`/workbench/workload${qs ? `?${qs}` : ''}`);
  },

  getWorkbenchSchedule: (weeks = 4, versionId?: number | null) => {
    const query = new URLSearchParams({ weeks: String(weeks) });
    if (versionId) query.set('version_id', String(versionId));
    return requestJson<WorkbenchScheduleResponse>(`/workbench/schedule?${query.toString()}`);
  },

  getRequirementTimeline: (id: number) =>
    requestJson<RequirementTimelineResponse>(`/requirements/${id}/timeline`),

  addReworkTag: (id: number, payload: ReworkTagCreate) =>
    requestJson<RequirementDetailResponse>(`/requirements/${id}/rework-tags`, {
      method: 'POST', body: JSON.stringify(payload),
    }),
  undoReworkTag: (id: number, recordId: string, expectedRowVersion: number) =>
    requestJson<RequirementDetailResponse>(
      `/requirements/${id}/rework-tags/${encodeURIComponent(recordId)}?expected_row_version=${expectedRowVersion}`,
      { method: 'DELETE' },
    ),

  patchRequirement: (id: number, payload: RequirementPatchRequest) =>
    requestJson<RequirementDetailResponse>(`/requirements/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  createDefect: (requirementId: number, payload: DefectCreateRequest) =>
    requestJson<DefectResponse>(`/requirements/${requirementId}/defects`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  patchDefectStatus: (defectId: number, status: DefectStatus) =>
    requestJson<DefectResponse>(`/defects/${defectId}`, {
      method: 'PATCH',
      body: JSON.stringify({ status }),
    }),

  // UAT test support work items
  listUatSupport: (params?: {
    version_id?: number | null;
    assignee_id?: number | null;
    status?: UatSupportStatus | null;
  }) => {
    const query = new URLSearchParams();
    if (params?.version_id) query.set('version_id', String(params.version_id));
    if (params?.assignee_id) query.set('assignee_id', String(params.assignee_id));
    if (params?.status) query.set('status', params.status);
    const qs = query.toString();
    return requestJson<UatSupportListResponse>(`/uat-support${qs ? `?${qs}` : ''}`);
  },

  createUatSupport: (payload: UatSupportCreateRequest) =>
    requestJson<UatSupportResponse>('/uat-support', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  patchUatSupport: (itemId: number, payload: UatSupportPatchRequest) =>
    requestJson<UatSupportResponse>(`/uat-support/${itemId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  // OpenCode ACP AI endpoints
  getAcpStatus: () => requestJson<AcpStatusResponse>('/ai/acp/status'),

  generateAiReport: (payload: AiReportGenerateRequest) =>
    requestJson<AiReportResponse>('/ai/reports/generate', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listAiReports: () => requestJson<AiReportResponse[]>('/ai/reports?limit=20'),

  getInsightsOverview: (params: InsightsQueryParams) =>
    requestJson<InsightsOverviewResponse>(`/insights/overview?${insightsQuery(params)}`),
  getInsightsMarkdown: (params: InsightsQueryParams) =>
    requestJson<InsightsMarkdownResponse>(`/insights/overview/markdown?${insightsQuery(params)}`),
  listDeployments: (versionId?: number | null) =>
    requestJson<DeploymentResponse[]>(`/deployments?${new URLSearchParams({
      limit: '20', ...(versionId ? { version_id: String(versionId) } : {}),
    })}`),
  createDeployment: (payload: DeploymentCreate) =>
    requestJson<DeploymentResponse>('/deployments', { method: 'POST', body: JSON.stringify(payload) }),
  deleteDeployment: (id: number) =>
    requestJson<void>(`/deployments/${id}`, { method: 'DELETE' }),
};
