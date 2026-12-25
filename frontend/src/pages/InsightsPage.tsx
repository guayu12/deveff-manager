import { useState } from 'react';
import { ApiError } from '../api/client';
import { useInsightsOverview, useVersions } from '../api/hooks';
import { CollaborationSection } from '../components/insights/CollaborationSection';
import { DeliverySection } from '../components/insights/DeliverySection';
import { FlowSection } from '../components/insights/FlowSection';
import { InsightsFilterBar } from '../components/insights/InsightsFilterBar';
import {
  DEFAULT_FILTERS,
  customRangeValid,
  toQueryParams,
  type FilterState,
} from '../components/insights/insightsFilters';
import { Phase3Cards } from '../components/insights/Phase3Cards';
import { QualitySection } from '../components/insights/QualitySection';

export function InsightsPage({ manager = false }: { manager?: boolean }) {
  const [filters, setFilters] = useState<FilterState>(DEFAULT_FILTERS);
  const versions = useVersions(true);
  const overview = useInsightsOverview(toQueryParams(filters), customRangeValid(filters));
  const data = overview.data;

  return (
    <div className="space-y-4">
      <InsightsFilterBar
        state={filters}
        onChange={setFilters}
        versions={versions.data ?? []}
        filters={data?.filters}
      />
      {overview.isLoading && customRangeValid(filters) && (
        <p role="status" className="text-xs text-ink-muted">正在加载洞察数据…</p>
      )}
      {overview.error && (
        <p role="alert" className="rounded-lg border border-risk-mark bg-risk-bg p-3 text-xs text-risk-ink">
          {overview.error instanceof ApiError ? overview.error.message : '洞察数据加载失败'}
        </p>
      )}
      {data && (
        <>
          <FlowSection flow={data.flow} />
          <QualitySection quality={data.quality} />
          <DeliverySection
            manager={manager}
            delivery={data.delivery}
            versions={versions.data ?? []}
            versionId={filters.versionId ? Number(filters.versionId) : null}
            versionsLoading={versions.isLoading}
            versionsError={versions.isError}
          />
          <CollaborationSection collaboration={data.collaboration} />
        </>
      )}
      <Phase3Cards filters={filters} manager={manager} />
    </div>
  );
}
