import { useState, type FormEvent } from 'react';
import { Trash2 } from 'lucide-react';
import { useCreateDeployment, useDeleteDeployment, useDeployments } from '../../api/hooks';
import { ApiError } from '../../api/client';
import type { DeploymentEnvironment, DeploymentResponse, InsightsDelivery, VersionBrief } from '../../api/types';
import { WorkbenchDialog } from '../WorkbenchDialog';
import {
  NO_DATA,
  NO_PROD_DEPLOYMENTS,
  formatDateTime,
  formatPercent,
} from './insightsFormat';
import { Cell, DataTable, Kpi, Section, SubTitle } from './InsightsUi';

function localInputValue(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function DeploymentDialog({ versions, initialVersionId, onClose }: {
  versions: VersionBrief[];
  initialVersionId: number | null;
  onClose: () => void;
}) {
  const create = useCreateDeployment();
  const [versionId, setVersionId] = useState(initialVersionId ? String(initialVersionId) : '');
  const [environment, setEnvironment] = useState<DeploymentEnvironment>('prod');
  const [unplanned, setUnplanned] = useState(false);
  const [deployedAt, setDeployedAt] = useState(() => localInputValue(new Date()));
  const [note, setNote] = useState('');

  function submit(event: FormEvent) {
    event.preventDefault();
    create.mutate({
      version_id: Number(versionId),
      environment,
      is_unplanned_rework: unplanned,
      deployed_at: deployedAt ? new Date(deployedAt).toISOString() : null,
      note: note.trim() || null,
    }, { onSuccess: onClose });
  }

  const field = 'mt-1 block w-full rounded-md border border-slate-300 px-2 py-1 text-sm';
  return (
    <WorkbenchDialog title="登记生产部署" onClose={onClose} closeDisabled={create.isPending}>
      <form onSubmit={submit} className="space-y-3 text-sm">
        <label className="block">版本
          <select required value={versionId} onChange={(e) => setVersionId(e.target.value)} className={field}>
            <option value="">请选择版本</option>
            {versions.map((v) => <option key={v.id} value={v.id}>{v.code}</option>)}
          </select>
        </label>
        <label className="block">环境
          <select value={environment} onChange={(e) => setEnvironment(e.target.value as DeploymentEnvironment)} className={field}>
            <option value="prod">prod</option>
            <option value="staging">staging</option>
          </select>
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={unplanned} onChange={(e) => setUnplanned(e.target.checked)} />
          非计划修复 / 热修部署
        </label>
        <label className="block">部署时间
          <input type="datetime-local" value={deployedAt} onChange={(e) => setDeployedAt(e.target.value)} className={field} />
        </label>
        <label className="block">备注
          <textarea maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} className={field} />
        </label>
        {create.error && (
          <p role="alert" className="text-xs text-rose-700">
            {create.error instanceof ApiError ? create.error.message : '登记失败'}
          </p>
        )}
        <button type="submit" disabled={!versionId || create.isPending} className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50">
          提交登记
        </button>
      </form>
    </WorkbenchDialog>
  );
}

export function DeliverySection({
  manager, delivery, versions, versionId, versionsLoading, versionsError }: {
  manager: boolean;
  delivery: InsightsDelivery;
  versions: VersionBrief[];
  versionId: number | null;
  versionsLoading: boolean;
  versionsError: boolean;
}) {
  const deployments = useDeployments(versionId);
  const remove = useDeleteDeployment();
  const [open, setOpen] = useState(false);

  function confirmDelete(d: DeploymentResponse) {
    const label = `${d.version_code} · ${d.environment} · ${formatDateTime(d.deployed_at)}`;
    if (window.confirm(`确认删除部署记录：${label}？`)) remove.mutate(d.id);
  }

  return (
    <Section id="insights-delivery-title" title="DORA 部署返工率" hint="R = 非计划返工部署数 U / 生产部署数 D（仅 prod，周期内）">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="grid grid-cols-3 gap-3">
          <Kpi label="部署返工率 R" value={formatPercent(delivery.rework_rate, NO_PROD_DEPLOYMENTS)} />
          <Kpi label="生产部署 D" value={String(delivery.deployments_total)} />
          <Kpi label="非计划返工 U" value={String(delivery.unplanned_rework)} />
        </div>
        {manager && <button
          type="button"
          disabled={versionsLoading || versionsError}
          onClick={() => setOpen(true)}
          className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
        >
          登记生产部署
        </button>}
      </div>
      {manager && versionsError && (
        <p role="alert" className="text-xs text-rose-700">版本列表加载失败，暂无法登记生产部署，请刷新后重试。</p>
      )}

      <DataTable
        caption="版本级部署返工率"
        head={['版本', '生产部署', '非计划返工', '返工率']}
        empty={delivery.by_version.length === 0 ? NO_PROD_DEPLOYMENTS : undefined}
      >
        {delivery.by_version.map((v) => (
          <tr key={v.version_id}>
            <Cell>{v.version_code}</Cell>
            <Cell>{v.deployments_total}</Cell>
            <Cell>{v.unplanned_rework}</Cell>
            <Cell>{formatPercent(v.rework_rate)}</Cell>
          </tr>
        ))}
      </DataTable>

      <div className="space-y-1">
        <SubTitle>最近部署记录</SubTitle>
        <p className="text-[11px] text-slate-500">最近 20 条（不限统计周期，含 staging）{versionId ? '，仅当前所选版本' : ''}</p>
        {deployments.isLoading && <p role="status" className="text-xs text-slate-500">正在加载部署记录…</p>}
        {deployments.error && <p role="alert" className="text-xs text-rose-700">{deployments.error.message}</p>}
        {remove.error && <p role="alert" className="text-xs text-rose-700">删除失败：{remove.error.message}</p>}
        <DataTable
          caption="最近部署记录"
          head={['版本', '环境', '非计划', '部署时间', '备注', ...(manager ? ['操作'] : [])]}
          empty={!deployments.isLoading && !deployments.error && (deployments.data ?? []).length === 0 ? NO_DATA : undefined}
        >
          {(deployments.data ?? []).map((d) => (
            <tr key={d.id}>
              <Cell>{d.version_code}</Cell>
              <Cell>{d.environment}</Cell>
              <Cell>{d.is_unplanned_rework ? '是' : '否'}</Cell>
              <Cell>{formatDateTime(d.deployed_at)}</Cell>
              <Cell>{d.note ?? '—'}</Cell>
              {manager && <Cell>
                <button
                  type="button"
                  aria-label={`删除部署记录 ${d.version_code} #${d.id}`}
                  disabled={remove.isPending}
                  onClick={() => confirmDelete(d)}
                  className="rounded p-1 text-slate-500 hover:bg-slate-100 hover:text-rose-700 disabled:opacity-50"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </Cell>}
            </tr>
          ))}
        </DataTable>
      </div>

      {manager && open && <DeploymentDialog versions={versions} initialVersionId={versionId} onClose={() => setOpen(false)} />}
    </Section>
  );
}
