import { CalibrationSection } from './CalibrationSection';
import { DevExPulseSection } from './DevExPulseSection';
import type { FilterState } from './insightsFilters';

export function Phase3Cards({ filters }: { filters: FilterState }) {
  return (
    <>
      <CalibrationSection filters={filters} />
      <DevExPulseSection />
    </>
  );
}
