import { useState } from 'react';
import { ApiError } from '../api/client';
import { useLinkShenbing, useUnlinkedMirrors } from '../api/hooks';
import { STAGE_LABELS, type RequirementDetailResponse, type MirrorLinkRequest } from '../api/types';

export function RequirementMirrorPanel({ requirement, onOpenQueue }: {
  requirement: Pick<RequirementDetailResponse,
    'source_kind' | 'mirror_summary' | 'current_stage' | 'id' | 'external_id' | 'row_version'>;
  onOpenQueue?: () => void;
}) {
  const [choosing, setChoosing] = useState(false);
  const [target, setTarget] = useState<MirrorLinkRequest>();
  const mirrors = useUnlinkedMirrors(choosing && requirement.source_kind === 'local_only');
  const link = useLinkShenbing();
  const mirror = requirement.mirror_summary;
  if (requirement.source_kind === 'linked_shenbing' && mirror) {
    return (
      <section aria-label="神兵镜像对照" className="flex flex-wrap items-center gap-2 rounded-lg border border-sky-200 bg-sky-50 p-3 text-sm text-sky-950">
        <span>关联编号 {requirement.external_id}（不可修改）</span>
        <span>神兵镜像：{mirror.raw_stage || '未标注'}</span>
        <span>·</span>
        <span>本地实际：{STAGE_LABELS[requirement.current_stage]}</span>
        {mirror.version_code && <span>· {mirror.version_code}</span>}
        {mirror.owner_name && <span>· {mirror.owner_name}</span>}
        <span>估算（人日）{mirror.estimation ?? '—'} → {mirror.mapped_difficulty ?? '未评估'}</span>
        {mirror.plan_date_warning && (
          <p className="w-full rounded-md bg-amber-100 px-2 py-1 text-xs text-amber-950">
            神兵计划日期异常：{mirror.plan_date_warning}。请以本地排期为准。
          </p>
        )}
        {mirror.has_pending_conflict && onOpenQueue && (
          <button type="button" className="ml-auto rounded border border-sky-300 px-2 py-1"
            onClick={onOpenQueue}>查看待合并差异</button>
        )}
      </section>
    );
  }
  if (requirement.source_kind !== 'local_only') return null;
  const error = mirrors.error ?? link.error;
  return (
    <section aria-label="本地任务来源" className="space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="rounded bg-slate-200 px-2 py-1 font-medium">本地自建</span>
        <button type="button" className="rounded border border-slate-300 bg-white px-2 py-1"
          aria-expanded={choosing} disabled={link.isPending}
          onClick={() => { if (choosing) setTarget(undefined); setChoosing(!choosing); }}>关联神兵需求</button>
      </div>
      {error && <p role="alert" className="text-rose-700">{error.message}</p>}
      {choosing && (
        <div className="flex flex-wrap items-end gap-2">
          <label className="flex min-w-0 flex-1 flex-col gap-1">选择未关联神兵需求
            <select className="rounded border border-slate-300 bg-white p-1.5"
              value={target?.mirror_item_id ?? ''} onChange={(event) => {
                const selected = mirrors.data?.find((item) => item.id === Number(event.target.value));
                setTarget(selected && requirement.row_version !== null ? {
                  mirror_item_id: selected.id, expected_row_version: requirement.row_version,
                  expected_mirror_signature: selected.revision,
                } : undefined);
              }}>
              <option value="">{mirrors.isLoading ? '加载中…' : '选择需求'}</option>
              {(mirrors.data ?? []).map((item) => <option key={item.id} value={item.id}>{item.external_id} · {item.title}</option>)}
            </select>
          </label>
          <button type="button" className="rounded bg-slate-900 px-2 py-1.5 text-white disabled:opacity-50"
            disabled={!target || link.isPending}
            onClick={() => target && link.mutate({ id: requirement.id, payload: target }, {
              onError: (error) => {
                if (error instanceof ApiError && error.status === 409) {
                  setTarget(undefined);
                }
              },
            })}>确认关联</button>
        </div>
      )}
    </section>
  );
}
