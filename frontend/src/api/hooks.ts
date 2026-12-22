import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, ApiError } from './client';
import type {
  AiReportGenerateRequest,
  DefectCreateRequest,
  DefectStatus,
  DeploymentCreate,
  InsightsQueryParams,
  RequirementPatchRequest,
  ReworkTagCreate,
  MergeResolve,
  MirrorLinkRequest,
  StageName,
  TriggerableSyncMode,
  UatSupportCreateRequest,
  UatSupportPatchRequest,
  UatSupportStatus,
  VersionPatch,
} from './types';

export const queryKeys = {
  syncStatus: ['sync', 'status'] as const,
  summary: ['workbench', 'summary'] as const,
  workload: (filters: {
    version_id?: number | null;
    stage?: StageName | null;
    alerts_only?: boolean;
  }) => ['workbench', 'workload', filters] as const,
  schedule: (weeks: number, versionId?: number | null) =>
    ['workbench', 'schedule', weeks, versionId ?? null] as const,
  timeline: (id: number) => ['requirements', id, 'timeline'] as const,
  uatSupport: (filters: {
    version_id?: number | null;
    assignee_id?: number | null;
    status?: UatSupportStatus | null;
  }) => ['uat-support', filters] as const,
  acpStatus: ['ai', 'acp', 'status'] as const,
  aiReports: ['ai', 'reports'] as const,
};

export function useSyncStatus() {
  return useQuery({
    queryKey: queryKeys.syncStatus,
    queryFn: api.getSyncStatus,
    refetchInterval: 30_000,
  });
}

export function useWorkbenchSummary() {
  return useQuery({
    queryKey: queryKeys.summary,
    queryFn: api.getWorkbenchSummary,
  });
}

export function useWorkbenchWorkload(filters: {
  version_id?: number | null;
  stage?: StageName | null;
  alerts_only?: boolean;
}) {
  return useQuery({
    queryKey: queryKeys.workload(filters),
    queryFn: () => api.getWorkbenchWorkload(filters),
  });
}

export function useWorkbenchSchedule(weeks: number, versionId?: number | null) {
  return useQuery({
    queryKey: queryKeys.schedule(weeks, versionId),
    queryFn: () => api.getWorkbenchSchedule(weeks, versionId),
  });
}

export function useRequirementTimeline(requirementId: number | null) {
  return useQuery({
    queryKey: requirementId ? queryKeys.timeline(requirementId) : ['requirements', 'none'],
    queryFn: () => api.getRequirementTimeline(requirementId!),
    enabled: requirementId !== null,
  });
}

export function useUatSupportList(filters: {
  version_id?: number | null;
  assignee_id?: number | null;
  status?: UatSupportStatus | null;
}) {
  return useQuery({
    queryKey: queryKeys.uatSupport(filters),
    queryFn: () => api.listUatSupport(filters),
  });
}

export function useCreateUatSupport() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: UatSupportCreateRequest) => api.createUatSupport(payload),
    onSuccess: async () => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['uat-support'] }),
        qc.invalidateQueries({ queryKey: ['workbench'] }),
        qc.invalidateQueries({ queryKey: ['requirements'] }),
      ]);
    },
  });
}

export function usePatchUatSupport() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, payload }: { id: number; payload: UatSupportPatchRequest }) =>
      api.patchUatSupport(id, payload),
    onSuccess: async () => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['uat-support'] }),
        qc.invalidateQueries({ queryKey: ['workbench'] }),
        qc.invalidateQueries({ queryKey: ['requirements'] }),
      ]);
    },
  });
}

export function useTriggerSync() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ mode, includeFinished }: { mode: TriggerableSyncMode; includeFinished?: boolean }) =>
      api.triggerSync(mode, includeFinished),
    onSuccess: async () => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: queryKeys.syncStatus }),
        qc.invalidateQueries({ queryKey: ['merge-queue'] }),
        qc.invalidateQueries({ queryKey: ['mirror-items'] }),
        qc.invalidateQueries({ queryKey: ['versions'] }),
        qc.invalidateQueries({ queryKey: ['workbench'] }),
        qc.invalidateQueries({ queryKey: ['uat-support'] }),
        qc.invalidateQueries({ queryKey: ['requirements'] }),
      ]);
    },
  });
}

export function usePatchRequirement() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      requirementId,
      payload,
    }: {
      requirementId: number;
      payload: RequirementPatchRequest;
    }) => api.patchRequirement(requirementId, payload),
    onSuccess: async () => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['requirements'] }),
        qc.invalidateQueries({ queryKey: ['merge-queue'] }),
        qc.invalidateQueries({ queryKey: ['workbench'] }),
      ]);
    },
  });
}

export function useCreateDefect() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      requirementId,
      payload,
    }: {
      requirementId: number;
      payload: DefectCreateRequest;
    }) => api.createDefect(requirementId, payload),
    onSuccess: async (_data, vars) => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: queryKeys.timeline(vars.requirementId) }),
        qc.invalidateQueries({ queryKey: ['workbench'] }),
      ]);
    },
  });
}

export function usePatchDefectStatus() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      defectId,
      status,
    }: {
      requirementId: number;
      defectId: number;
      status: DefectStatus;
    }) => api.patchDefectStatus(defectId, status),
    onSuccess: async (_data, vars) => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: queryKeys.timeline(vars.requirementId) }),
        qc.invalidateQueries({ queryKey: ['workbench'] }),
      ]);
    },
  });
}

// --- OpenCode ACP Hooks ---
export function useAcpStatus() {
  return useQuery({
    queryKey: queryKeys.acpStatus,
    queryFn: api.getAcpStatus,
  });
}

export function useAiReports() {
  return useQuery({
    queryKey: queryKeys.aiReports,
    queryFn: api.listAiReports,
  });
}

export function useGenerateAiReport() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: AiReportGenerateRequest) => api.generateAiReport(payload),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: queryKeys.aiReports });
    },
  });
}

export function useRequirementSearch(
  q: string, unassigned: boolean, includeArchived: boolean, enabled: boolean,
) {
  return useQuery({
    queryKey: ['requirements', 'search', q, unassigned, includeArchived],
    queryFn: () => api.searchRequirements(q, unassigned, includeArchived),
    enabled,
  });
}

export function useMergeQueue() {
  return useQuery({ queryKey: ['merge-queue'], queryFn: api.getMergeQueue });
}

export function useMergeQueueSummary() {
  return useQuery({ queryKey: ['merge-queue', 'summary'], queryFn: api.getMergeQueueSummary });
}

export function useUnlinkedMirrors(enabled: boolean) {
  return useQuery({ queryKey: ['mirror-items', 'unlinked'], queryFn: api.getUnlinkedMirrors, enabled });
}

export function useVersions(enabled: boolean) {
  return useQuery({ queryKey: ['versions'], queryFn: api.listVersions, enabled });
}

function useRefreshLedger() {
  const client = useQueryClient();
  return async () => {
    await Promise.all(['merge-queue', 'mirror-items', 'workbench', 'requirements', 'uat-support', 'versions']
      .map((key) => client.invalidateQueries({ queryKey: [key] })));
  };
}

export function useResolveMerge() {
  const refresh = useRefreshLedger();
  return useMutation({
    mutationFn: ({ id, payload }: { id: number; payload: MergeResolve }) => api.resolveMerge(id, payload),
    onSuccess: refresh,
  });
}

export function useResolveMergeBatch() {
  const refresh = useRefreshLedger();
  return useMutation({ mutationFn: api.resolveMergeBatch, onSuccess: refresh });
}

export function useCreateLocalRequirement() {
  const refresh = useRefreshLedger();
  return useMutation({ mutationFn: api.createLocalRequirement, onSuccess: refresh });
}

export function useLinkShenbing() {
  const refresh = useRefreshLedger();
  return useMutation({
    mutationFn: ({ id, payload }: { id: number; payload: MirrorLinkRequest }) => api.linkShenbing(id, payload),
    onSuccess: refresh,
    onError: (error) => error instanceof ApiError && error.status === 409 ? refresh() : undefined,
  });
}

export function useCreateVersion() {
  const refresh = useRefreshLedger();
  return useMutation({ mutationFn: api.createVersion, onSuccess: refresh });
}

export function usePatchVersion() {
  const refresh = useRefreshLedger();
  return useMutation({
    mutationFn: ({ id, payload }: { id: number; payload: VersionPatch }) => api.patchVersion(id, payload),
    onSuccess: refresh,
    onError: (error) => error instanceof ApiError && error.status === 409 ? refresh() : undefined,
  });
}

export function useRecordReworkTag() {
  const client = useQueryClient();
  const refresh = () => Promise.all([
    client.invalidateQueries({ queryKey: ['requirements'] }),
    client.invalidateQueries({ queryKey: ['workbench'] }),
  ]);
  return useMutation({
    mutationFn: (action: { id: number } & (
      { payload: ReworkTagCreate } | { recordId: string; rowVersion: number }
    )) => 'payload' in action
      ? api.addReworkTag(action.id, action.payload)
      : api.undoReworkTag(action.id, action.recordId, action.rowVersion),
    onSuccess: refresh,
    onError: (error) => error instanceof ApiError && error.status === 409 ? refresh() : undefined,
  });
}

export function useInsightsOverview(params: InsightsQueryParams, enabled: boolean) {
  return useQuery({
    queryKey: ['insights', 'overview', params],
    queryFn: () => api.getInsightsOverview(params),
    enabled,
    staleTime: 0,
  });
}

export function useDeployments(versionId: number | null) {
  return useQuery({
    queryKey: ['deployments', versionId],
    queryFn: () => api.listDeployments(versionId),
  });
}

function useRefreshDeployments() {
  const qc = useQueryClient();
  return () => Promise.all([
    qc.invalidateQueries({ queryKey: ['insights'] }),
    qc.invalidateQueries({ queryKey: ['deployments'] }),
    qc.invalidateQueries({ queryKey: ['workbench'] }),
  ]);
}

export function useCreateDeployment() {
  const refresh = useRefreshDeployments();
  return useMutation({
    mutationFn: (payload: DeploymentCreate) => api.createDeployment(payload),
    onSuccess: refresh,
  });
}

export function useDeleteDeployment() {
  const refresh = useRefreshDeployments();
  return useMutation({ mutationFn: (id: number) => api.deleteDeployment(id), onSuccess: refresh });
}

// A new, non-secret session identifier separates each unlock attempt and page mount.
export function useCalibration(
  params: InsightsQueryParams, session: string, managerToken?: string, enabled = true,
) {
  return useQuery({
    queryKey: ['insights', 'calibration', session, params],
    queryFn: () => api.getCalibration(params, managerToken),
    enabled,
    staleTime: 0,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  });
}

export function useDevExSummary(quarter?: string) {
  return useQuery({
    queryKey: ['insights', 'devex', quarter],
    queryFn: () => api.getDevExSummary(quarter),
  });
}

export function useSubmitDevExPulse() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.submitDevExPulse,
    gcTime: 0,
    retry: false,
    onSuccess: () => client.invalidateQueries({ queryKey: ['insights', 'devex'] }),
  });
}
