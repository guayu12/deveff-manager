import { useState, type FormEvent } from 'react';
import { useCreateLocalRequirement, useCreateVersion, useVersions } from '../api/hooks';
import { DIFFICULTY_META, STAGE_LABELS, STAGE_ORDER, type DeveloperBrief, type DifficultyTier, type StageName } from '../api/types';
import { VersionReleaseNote } from './VersionReleaseNote';
import { WorkbenchDialog } from './WorkbenchDialog';

const fieldStyle = 'flex flex-col gap-1 text-sm [&>input]:rounded [&>input]:border [&>input]:border-control [&>input]:px-2 [&>input]:py-1.5 [&>select]:rounded [&>select]:border [&>select]:border-control [&>select]:p-1.5';

export function CreateLocalRequirementModal({ developers, onClose, onCreated }: {
  developers: DeveloperBrief[];
  onClose: () => void;
  onCreated: (id: number) => void;
}) {
  const versions = useVersions(true);
  const create = useCreateLocalRequirement();
  const createVersion = useCreateVersion();
  const [version, setVersion] = useState('');
  const [creatingVersion, setCreatingVersion] = useState(false);
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [versionNotice, setVersionNotice] = useState('');
  const selectableVersions = (versions.data ?? []).filter(
    (entry) => entry.status !== 'released' && entry.version_kind !== 'closed_backlog',
  );

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (create.isPending || createVersion.isPending) return;
    const form = new FormData(event.currentTarget);
    const value = (key: string) => String(form.get(key) ?? '').trim();
    create.mutate({
      title: value('title'),
      current_stage: value('stage') as StageName,
      version_id: selectableVersions.some((entry) => String(entry.id) === version) ? Number(version) : null,
      owner_id: value('owner') ? Number(value('owner')) : null,
      difficulty: (value('difficulty') || null) as DifficultyTier | null,
      planned_start_date: value('start') || null,
      planned_test_date: value('test') || null,
    }, { onSuccess: (req) => onCreated(req.id) });
  }

  const selectedVersion = selectableVersions.find((entry) => String(entry.id) === version);
  const error = create.error ?? versions.error ?? createVersion.error;
  return (
    <WorkbenchDialog title="新建本地任务" onClose={onClose} closeDisabled={create.isPending || createVersion.isPending}>
      {versionNotice && <p role="status" className="text-sm text-slate-700">{versionNotice}</p>}
      {error && <p role="alert" className="text-sm text-risk-ink">{error.message}</p>}
      <form className="space-y-4" onSubmit={handleSubmit}>
        <label className={fieldStyle}>任务标题<input required maxLength={255} name="title" /></label>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label className={fieldStyle}>所属版本
            <select value={version} onChange={(event) => setVersion(event.target.value)}>
              <option value="">暂不关联版本</option>
              {selectableVersions.map((entry) => <option key={entry.id} value={entry.id}>{entry.code} · {entry.name}</option>)}
            </select>
          </label>
          <label className={fieldStyle}>初始阶段
            <select name="stage">
              {STAGE_ORDER.map((stage) => <option key={stage} value={stage}>{STAGE_LABELS[stage]}</option>)}
            </select>
          </label>
          <label className={fieldStyle}>主开发
            <select name="owner">
              <option value="">待分配</option>
              {developers.map((dev) => <option key={dev.id} value={dev.id}>{dev.name}</option>)}
            </select>
          </label>
          <label className={fieldStyle}>难度
            <select name="difficulty">
              <option value="">未评估</option>
              {Object.keys(DIFFICULTY_META).map((level) => <option key={level} value={level}>{level}</option>)}
            </select>
          </label>
        </div>
        <button type="button" aria-expanded={creatingVersion} onClick={() => setCreatingVersion(!creatingVersion)}
          className="text-sm font-medium text-sky-800">新建版本</button>
        {creatingVersion && (
          <fieldset className="grid gap-2 rounded-lg border border-edge p-3 sm:grid-cols-2">
            <legend className="text-sm">版本信息</legend>
            <label className={fieldStyle}>版本编号<input value={code} onChange={(e) => setCode(e.target.value)} maxLength={64} /></label>
            <label className={fieldStyle}>版本名称<input value={name} onChange={(e) => setName(e.target.value)} maxLength={128} /></label>
            <button type="button" disabled={!code.trim() || !name.trim() || createVersion.isPending}
              className="rounded border border-control p-1.5 text-sm disabled:opacity-50"
              onClick={() => createVersion.mutate({ code: code.trim(), name: name.trim() }, {
                onSuccess: (entry) => {
                  const unavailable = entry.status === 'released' || entry.version_kind === 'closed_backlog';
                  setVersion(unavailable ? '' : String(entry.id));
                  setVersionNotice(unavailable
                    ? `版本 ${entry.code} 已创建。已发布或关闭搁置版本不能作为新任务的所属版本。`
                    : '');
                  setCreatingVersion(false);
                },
              })}>保存版本</button>
          </fieldset>
        )}
        <div className="grid gap-3 sm:grid-cols-2">
          <label className={fieldStyle}>计划开始<input name="start" type="date" /></label>
          <label className={fieldStyle}>计划提测<input name="test" type="date" /></label>
        </div>
        <VersionReleaseNote code={selectedVersion?.code} date={selectedVersion?.planned_release_date} />
        <button type="submit" disabled={create.isPending || createVersion.isPending}
          className="rounded-lg bg-action hover:bg-action-hover active:bg-action-pressed px-4 py-2 text-sm font-medium text-white disabled:opacity-50">
          {create.isPending ? '创建中…' : '创建本地任务'}
        </button>
      </form>
    </WorkbenchDialog>
  );
}
