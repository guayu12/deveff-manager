import type { InsightsPeriod, InsightsQueryParams } from '../../api/types';

export interface FilterState {
  period: InsightsPeriod;
  startDate: string;
  endDate: string;
  versionId: string;
  includeBacklog: boolean;
}

export const DEFAULT_FILTERS: FilterState = {
  period: '30d', startDate: '', endDate: '', versionId: '', includeBacklog: false,
};

export function customRangeValid(state: FilterState): boolean {
  return state.period !== 'custom'
    || (Boolean(state.startDate) && Boolean(state.endDate) && state.startDate <= state.endDate);
}

export function toQueryParams(state: FilterState): InsightsQueryParams {
  const params: InsightsQueryParams = { period: state.period };
  if (state.period === 'custom') {
    params.start_date = state.startDate;
    params.end_date = state.endDate;
  }
  if (state.versionId) params.version_id = Number(state.versionId);
  if (state.includeBacklog && !state.versionId) params.include_closed_backlog = true;
  return params;
}
