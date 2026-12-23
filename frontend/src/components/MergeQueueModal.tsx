import { useState } from 'react';
import { ApiError } from '../api/client';
import { useMergeQueue, useResolveMerge, useResolveMergeBatch } from '../api/hooks';
import { STAGE_LABELS, type LocalRequirementChoice, type MergeAction, type MergeBatchResolve, type MergeCandidate, type MirrorField, type MergeResolve, type MergeValue, type SkippedPlanDates, type StageName } from '../api/types';
import { WorkbenchDialog } from './WorkbenchDialog';

const groups = [
  ['field_conflict', '状态与字段冲突'],
  ['missing_from_source', '神兵未返回（可能已完结或归档）'],
] as const;
const button = 'rounded-md border border-slate-300 px-3 py-1.5 text-xs font-medium disabled:opacity-50';
const planDates = [
  ['planned_start_date', '计划开始'],
  ['planned_test_date', '计划提测'],
] as const;

function displayValue(value: MergeValue, field: MirrorField) {
  if (value === null) return field === 'difficulty' ? '未评估' : '—';
  if (typeof value === 'object') return [value.name, value.account].filter(Boolean).join(' · ') || '—';
  return field === 'current_stage' ? STAGE_LABELS[value as StageName] ?? value : value;
}

function sourceStage(mapped: StageName | null, raw: string | null) {
  const label = mapped ? STAGE_LABELS[mapped] : '阶段未映射';
  return raw && raw !== label && raw !== mapped ? `${label}（原始：${raw}）` : label;
}

function MergeCard({ item, locals, onResolve, disabled }: {
  item: MergeCandidate;
  locals: LocalRequirementChoice[];
  onResolve: (id: number, payload: MergeResolve) => void;
  disabled: boolean;
}) {
  const [unchecked, setUnchecked] = useState<string[]>(
    () => item.diff_json.filter((row) => row.local_schedule_override).map((row) => row.field),
  );
  const [keepChildren, setKeepChildren] = useState(false);
  const [correction, setCorrection] = useState(false);
  const [target, setTarget] = useState<LocalRequirementChoice>();
  const fields = item.diff_json.flatMap((row) => row.field === 'needs_manual_stage'
    ? [] : [{ ...row, field: row.field }]);
  const mapped = Boolean(item.mirror.mapped_stage);
  const selected = mapped
    ? fields.filter((row) => !unchecked.includes(row.field)).map((row) => row.field) : [];
  const applyVersion = selected.includes('version_code');
  const applyStage = selected.includes('current_stage');
  const resolve = (action: MergeAction, extra?: Partial<MergeResolve>) =>
    onResolve(item.id, {
      action,
      decision_token: item.decision_token,
      expected_local_row_version: item.expected_local_row_version,
      ...extra,
    });

  return (
    <article className="space-y-3 rounded-lg border border-slate-200 p-3">
      {item.candidate_type === 'new_item' && item.mirror.plan_date_warning && (
        <p className="rounded-md bg-amber-100 px-2 py-1.5 text-xs text-amber-950">
          {item.mirror.plan_date_warning}。导入时将跳过异常计划日期，保留神兵镜像对照，请导入后在本地补正排期。
        </p>
      )}
      <div>
        <h4 className="font-medium">{item.mirror.external_id} · {item.mirror.title}</h4>
        <p className="text-xs text-slate-600">{sourceStage(item.mirror.mapped_stage, item.mirror.raw_stage)} · {item.mirror.version_code ?? '版本未标注'}</p>
        {(item.mirror.owner_name || item.mirror.owner_account) && (
          <p className="text-xs text-slate-600">
            主开发 {[item.mirror.owner_name, item.mirror.owner_account].filter(Boolean).join(' · ')}
          </p>
        )}
        {item.mirror.owner_source === 'current_owner_fallback' && (
          <p className="text-xs text-amber-800">回退自当前处理人，可能非研发本人。</p>
        )}
        {(item.mirror.developer_count ?? 0) > 1 && (
          <p className="text-xs text-slate-600">来源有 {item.mirror.developer_count} 位开发人员，镜像记录首位。</p>
        )}
        {item.needs_manual_stage && (
          <p className="text-xs text-amber-800">{item.stage_review_reason ?? '来源阶段待人工核对。'}</p>
        )}
        {item.mirror.activity_sync_error && <p className="text-xs text-amber-800">动态待补采或核对。</p>}
      </div>
      {item.candidate_type === 'new_item' && (
        <dl className="grid grid-cols-2 gap-2 text-xs text-slate-600">
          {planDates.map(([key, label]) => (
            <div key={key}><dt>{label}</dt><dd className="font-medium">{item.mirror[key] ?? '—'}</dd></div>
          ))}
          <div>
            <dt>神兵估算（人日）</dt>
            <dd className="font-medium">{item.mirror.estimation ?? '—'} → {item.mirror.mapped_difficulty ?? '未评估'}</dd>
          </div>
        </dl>
      )}
      {item.candidate_type === 'field_conflict' && (
        <>
          {!!fields.length && <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-slate-600"><tr><th>合入字段</th><th>本地实际</th><th>神兵镜像</th></tr></thead>
              <tbody>
                {fields.map((row) => (
                  <tr key={row.field} className="border-t border-slate-100">
                    <td className="py-2 pr-3">
                      <label className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          disabled={disabled || !mapped}
                          checked={selected.includes(row.field)}
                          onChange={() => setUnchecked((old) => old.includes(row.field)
                            ? old.filter((value) => value !== row.field) : [...old, row.field])}
                        />
                        {row.label}
                      </label>
                      {row.local_schedule_override && <span className="text-xs text-amber-800">本地排期已手动调整</span>}
                    </td>
                    <td className="pr-3">{displayValue(row.local_value, row.field)}</td>
                    <td>{row.field === 'current_stage'
                      ? sourceStage(item.mirror.mapped_stage, row.raw_mirror_value)
                      : row.raw_mirror_value || displayValue(row.mirror_value, row.field)}
                      {row.activity_occurred_at && (
                        <time dateTime={row.activity_occurred_at} className="block text-xs text-slate-600">
                          {new Date(row.activity_occurred_at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' })}
                        </time>
                      )}
                      {row.activity_time_note && <p className="text-xs text-amber-800">{row.activity_time_note}</p>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>}
          {applyVersion && (
            <label className="block text-xs">
              <input type="checkbox" checked={keepChildren}
                onChange={(event) => setKeepChildren(event.target.checked)} /> 保留未闭环缺陷和待办支持的原版本（仅单条采用生效）
            </label>
          )}
          {applyStage && (
            <label className="block text-xs">
              <input type="checkbox" checked={correction}
                onChange={(event) => setCorrection(event.target.checked)} /> 作为阶段纠偏处理（仅单条采用生效）
            </label>
          )}
          <div className="flex flex-wrap gap-2">
            <button type="button" className={button} disabled={disabled || !selected.length}
              onClick={() => resolve('apply_mirror', {
                selected_fields: selected,
                ...(applyVersion && keepChildren ? { migrate_open_children: false } : {}),
                ...(applyStage && correction ? { treat_as_correction: true } : {}),
              })}>采用神兵</button>
            <button type="button" className={button} disabled={disabled}
              onClick={() => resolve('keep_local')}>维持本地</button>
          </div>
          <p className="text-xs text-slate-600">维持本地后，神兵业务字段再次变更时才会重新提示。</p>
        </>
      )}
      {item.candidate_type === 'new_item' && (
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className={button} disabled={disabled || !item.mirror.mapped_stage}
            onClick={() => resolve('import_as_new')}>导入为本地需求</button>
          <label className="text-xs">关联已有本地任务
            <select className="ml-2 rounded border border-slate-300 p-1" value={target?.id ?? ''}
              onChange={(event) => setTarget(locals.find((row) => row.id === Number(event.target.value)))}>
              <option value="">选择本地任务</option>
              {locals.map((local) => <option key={local.id} value={local.id}>{local.local_code ?? local.external_id} · {local.title}</option>)}
            </select>
          </label>
          <button type="button" className={button} disabled={disabled || !target}
            onClick={() => target && resolve('link_existing', {
              target_requirement_id: target.id, expected_target_row_version: target.row_version ?? undefined,
            })}>确认关联</button>
          <button type="button" className={button} disabled={disabled} onClick={() => resolve('ignore')}>忽略</button>
        </div>
      )}
      {item.candidate_type === 'missing_from_source' && (
        <div className="flex flex-wrap gap-2">
          <button type="button" className={button} disabled={disabled} onClick={() => resolve('keep_local')}>维持本地</button>
          <button type="button" className={button} disabled={disabled} onClick={() => resolve('mark_released')}>标为生产上线</button>
          <button type="button" className={button} disabled={disabled} onClick={() => resolve('archive_local')}>归档本地需求</button>
        </div>
      )}
    </article>
  );
}

type Selection = { decision_token: string; local_row_version: number | null };

function freezeDecision(item: MergeCandidate): Selection {
  return { decision_token: item.decision_token, local_row_version: item.expected_local_row_version };
}

function isImportable(item: MergeCandidate): boolean {
  return item.candidate_type === 'new_item' && Boolean(item.mirror.mapped_stage) && !item.needs_manual_stage;
}

function matchesDecision(item: MergeCandidate, decision: Selection): boolean {
  return item.decision_token === decision.decision_token
    && item.expected_local_row_version === decision.local_row_version;
}

export function MergeQueueModal({ onClose }: { onClose: () => void }) {
  const query = useMergeQueue();
  const single = useResolveMerge();
  const batch = useResolveMergeBatch();
  const items = query.data?.items ?? [];
  const [resetCount, setResetCount] = useState(0);
  const [conflict, setConflict] = useState<string>();
  const [skippedDates, setSkippedDates] = useState<SkippedPlanDates[]>([]);
  const [selected, setSelected] = useState(new Map<number, Selection>());
  const [selectionChanged, setSelectionChanged] = useState(false);
  const currentSelections = new Map(items.filter(isImportable).flatMap((item) => {
    const decision = selected.get(item.id);
    return decision && matchesDecision(item, decision) ? [[item.id, decision] as const] : [];
  }));
  if (query.data && currentSelections.size !== selected.size) {
    setSelected(currentSelections);
    setSelectionChanged(true);
  }
  const [showHistory, setShowHistory] = useState(false);
  const disabled = single.isPending || batch.isPending || query.isFetching || query.isError;
  const rememberSkippedDates = (items: SkippedPlanDates[] = []) => {
    if (!items.length) return;
    setSkippedDates((previous) => [...previous, ...items]);
  };
  const handleError = async (error: Error) => {
    if (error instanceof ApiError && error.status === 409) {
      setConflict(`${error.message} 已清空选择，请核对最新数据后重新确认。`);
      setSelected(new Map());
      setResetCount((count) => count + 1);
      await query.refetch();
    }
  };
  const batchAction = (action: MergeBatchResolve['action'], rows: MergeCandidate[]) => {
    if (rows.length === 0 || rows.length > 500) {
      setConflict('每批请选择 1 至 500 条待合并项。');
      return;
    }
    const decisions = rows.map((row) => {
      const decision = action === 'import_as_new' ? currentSelections.get(row.id) : freezeDecision(row);
      return { row, decision };
    });
    if (decisions.some(({ row, decision }) => !decision || !matchesDecision(row, decision)
      || row.needs_manual_stage || (action === 'import_as_new' && !isImportable(row)))) {
      setSelectionChanged(true);
      return;
    }
    setConflict(undefined);
    single.reset();
    batch.mutate({
      action, candidate_ids: rows.map((row) => row.id),
      expected_decisions: Object.fromEntries(decisions.flatMap(({ row, decision }) => decision
        ? [[row.id, {
          decision_token: decision.decision_token, expected_local_row_version: decision.local_row_version,
        }]]
        : [])),
    }, { onError: handleError, onSuccess: (result) => {
      rememberSkippedDates(result.plan_dates_skipped_items);
      setSelected(new Map());
    } });
  };
  const newItems = items.filter((item) => item.candidate_type === 'new_item');
  const active = newItems.filter((item) => !item.is_historical);
  const historical = newItems.filter((item) => item.is_historical);
  const renderCard = (item: MergeCandidate) => (
    <MergeCard key={`${item.id}:${item.decision_token}:${resetCount}`} item={item}
      locals={query.data?.local_requirements ?? []} disabled={disabled}
      onResolve={(id, payload) => {
        setConflict(undefined);
        batch.reset();
        single.mutate({ id, payload }, { onError: handleError, onSuccess: (result) => {
          if (result.plan_date_skipped_warning) {
            rememberSkippedDates([{
              candidate_id: result.id,
              external_id: result.mirror.external_id,
              title: result.mirror.title,
              warning: result.plan_date_skipped_warning,
            }]);
          }
        } });
      }} />
  );
  const renderNewItems = (rows: MergeCandidate[]) => {
    const selectedRows = rows.filter((row) => currentSelections.has(row.id));
    const importable = rows.filter(isImportable);
    return (
      <div className="space-y-2">
        <div className="flex flex-wrap gap-2">
          <button type="button" className={button} disabled={disabled || !importable.length}
            onClick={() => {
              setSelectionChanged(false);
              setSelected(new Map(importable.slice(0, 500).map((row) => [row.id, freezeDecision(row)])));
            }}>
            选中本组前 {Math.min(importable.length, 500)} 项可导入需求
          </button>
          <button type="button" className={button}
            disabled={disabled || !selectedRows.length || selectedRows.length > 500}
            onClick={() => batchAction('import_as_new', selectedRows)}>
            批量导入选中项（{selectedRows.length}）
          </button>
        </div>
        {rows.map((item) => (
          <div key={item.id} className="space-y-1">
            <label className="text-xs">
              <input type="checkbox" checked={currentSelections.has(item.id)}
                disabled={disabled || !isImportable(item)
                  || (currentSelections.size >= 500 && !currentSelections.has(item.id))}
                onChange={() => {
                  const next = new Map(currentSelections);
                  if (!next.delete(item.id)) next.set(item.id, freezeDecision(item));
                  setSelected(next);
                  setSelectionChanged(false);
                }} />
              选择 {item.mirror.external_id}
            </label>
            {renderCard(item)}
          </div>
        ))}
      </div>
    );
  };
  const error = query.error ?? single.error ?? batch.error;
  return (
    <WorkbenchDialog title="待合并确认" onClose={onClose} wide closeDisabled={single.isPending || batch.isPending}>
      {!!skippedDates.length && (
        <div role="status" className="space-y-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950">
          <div className="flex items-start justify-between gap-2">
            <p>以下需求的神兵计划日期已跳过。请在本地需求抽屉核对排期。</p>
            <button type="button" className={button} onClick={() => setSkippedDates([])}>关闭提示</button>
          </div>
          <ul className="list-disc space-y-1 pl-5">
            {skippedDates.map((item) => (
              <li key={item.candidate_id}>{item.external_id}（{item.title}）：{item.warning}</li>
            ))}
          </ul>
        </div>
      )}
      {(conflict || error) && <p role="alert" className="text-sm text-rose-700">{conflict ?? error?.message}</p>}
      {conflict && query.error && <p role="alert" className="text-sm text-rose-700">{query.error.message}</p>}
      {selectionChanged && (
        <p role="status" className="text-sm text-amber-800">部分已选条目内容已更新，请核对后重新勾选</p>
      )}
      {query.isLoading && <p className="text-sm">正在加载待合并项…</p>}
      {query.isSuccess && !items.length && <p className="text-sm text-slate-600">暂无待合并项。</p>}
      {!!active.length && (
        <section className="space-y-2">
          <h3 className="font-semibold">当前在研 / 优先处理（{active.length}）</h3>
          {renderNewItems(active)}
        </section>
      )}
      {!!historical.length && (
        <details onToggle={(event) => setShowHistory(event.currentTarget.open)}>
          <summary className="cursor-pointer font-semibold">历史已完成 / 搁置池（{historical.length}）</summary>
          {showHistory && renderNewItems(historical)}
        </details>
      )}
      {groups.map(([kind, label]) => {
        const rows = items.filter((row) => row.candidate_type === kind);
        if (!rows.length) return null;
        const applyMirror = kind === 'field_conflict';
        const needsReview = rows.some((row) => row.needs_manual_stage);
        return (
          <section className="space-y-2" key={kind}>
            <div className="flex items-center justify-between gap-2">
              <h3 className="font-semibold">{label} · {rows.length}</h3>
              <button type="button" className={button} disabled={disabled || rows.length > 500 || needsReview}
                onClick={() => batchAction(applyMirror ? 'apply_mirror' : 'keep_local', rows)}>
                {applyMirror ? '批量采用神兵' : '批量维持本地'}
              </button>
            </div>
            {applyMirror && (
              <p className="text-xs text-slate-600">
                批量采用将按神兵镜像更新本组所有可合并字段（默认按正常流转并迁移未闭环子项，包括已手动调整的计划日期；如需阶段纠偏或保留原版本请先逐条处理）。
              </p>
            )}
            {rows.length > 500 && <p className="text-xs">超过 500 项，请逐条确认。</p>}
            {needsReview && <p className="text-xs text-amber-800">来源阶段待核对，请逐条处理。</p>}
            {rows.map(renderCard)}
          </section>
        );
      })}
    </WorkbenchDialog>
  );
}
