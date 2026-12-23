import { CalibrationSection } from './CalibrationSection';
import { DevExPulseSection } from './DevExPulseSection';
import type { FilterState } from './insightsFilters';

export function Phase3Cards({ filters, manager }: { filters: FilterState; manager: boolean }) {
  return (
    <>
      {manager && <CalibrationSection filters={filters} />}
      <DevExPulseSection />
    </>
  );
}
