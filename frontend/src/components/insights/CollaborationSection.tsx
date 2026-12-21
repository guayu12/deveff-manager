import type { InsightsCollaboration, UatSupportMetrics } from '../../api/types';
import { NO_DATA, creditTypeLabel } from './insightsFormat';
import { Cell, DataTable, Kpi, Section, SubTitle } from './InsightsUi';

export function CollaborationSection({ collaboration }: { collaboration: InsightsCollaboration }) {
  const { uat_support: uat, credits } = collaboration;
  const head = ['新增', '已完成', '已完成预估工时', '待处理', '待处理预估工时'];
  const metrics = (m: UatSupportMetrics) => [m.created_count, m.resolved_count, m.resolved_hours, m.open_count, m.open_estimated_hours];
  return (
    <Section id="insights-collab-title" title="协同与 UAT 支持" hint="团队聚合口径；待处理为当前快照">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Kpi label="UAT 支持新增" value={String(uat.created_count)} />
        <Kpi label="已完成" value={String(uat.resolved_count)} />
        <Kpi label="已完成预估工时" value={`${uat.resolved_hours}h`} />
        <Kpi label="待处理" value={String(uat.open_count)} />
        <Kpi label="待处理预估工时" value={`${uat.open_estimated_hours}h`} />
      </div>

      <DataTable caption="UAT 支持按分类" head={['分类', ...head]}>
        {uat.by_category.map((c) => (
          <tr key={c.category}>
            <Cell>{c.label}</Cell>
            {metrics(c).map((v, i) => <Cell key={i}>{v}</Cell>)}
          </tr>
        ))}
      </DataTable>

      <DataTable
        caption="UAT 支持按版本与分类"
        head={['版本', '分类', ...head]}
        empty={uat.rows.length === 0 ? NO_DATA : undefined}
      >
        {uat.rows.map((r) => (
          <tr key={`${r.version_id ?? 'none'}-${r.category}`}>
            <Cell>{r.version_code ?? '未分配版本'}</Cell>
            <Cell>{uat.by_category.find((c) => c.category === r.category)?.label ?? r.category}</Cell>
            {metrics(r).map((v, i) => <Cell key={i}>{v}</Cell>)}
          </tr>
        ))}
      </DataTable>

      <div className="space-y-1">
        <SubTitle>协同贡献（按类型，团队聚合）</SubTitle>
        <DataTable
          caption="协同贡献按类型"
          head={['类型', '条数', '权重合计']}
          empty={credits.by_type.length === 0 ? NO_DATA : undefined}
        >
          {credits.by_type.map((c) => (
            <tr key={c.credit_type}>
              <Cell>{creditTypeLabel(c.credit_type)}</Cell>
              <Cell>{c.count}</Cell>
              <Cell>{c.weight_total}</Cell>
            </tr>
          ))}
        </DataTable>
      </div>
    </Section>
  );
}
