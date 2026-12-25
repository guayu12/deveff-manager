import { useEffect, useId, useRef, useState } from 'react';
import {
  AlertTriangle,
  Pause,
  Bug,
  Clock,
  ExternalLink,
  GitPullRequestDraft,
  RotateCcw,
  Save,
  X,
} from 'lucide-react';
import {
  useCreateDefect,
  usePatchDefectStatus,
  usePatchRequirement,
  useRequirementTimeline,
  useRecordReworkTag,
  useVersions,
} from '../api/hooks';
import {
  DIFFICULTY_META,
  STAGE_LABELS,
  STAGE_ORDER,
  REWORK_TAGS,
  type ReworkTagCode,
  type ReworkTagRecord,
  type DefectSeverity,
  type DefectStageFound,
  type DefectStatus,
  type DeveloperBrief,
  type DifficultyTier,
  type RequirementPatchRequest,
  type RequirementDetailResponse,
  type StageName,
} from '../api/types';
import { VersionReleaseNote } from './VersionReleaseNote';
import { RequirementMirrorPanel } from './RequirementMirrorPanel';
import { DifficultyBadge, StageBadge } from './StageBadge';

import { TestScheduleBadge } from './TestScheduleBadge';
import { beijingInput, describeTestDelta } from '../api/testSchedule';

interface RequirementDrawerProps {
  manager?: boolean;
  requirementId: number | null;
  developers: DeveloperBrief[];
  onClose: () => void;
  onOpenQueue?: () => void;
}

const DIFFICULTY_TIERS: DifficultyTier[] = ['XS', 'S', 'M', 'L', 'XL'];

const DEFECT_STAGE_LABELS: Record<DefectStageFound, string> = {
  ...REWORK_TAGS,
  prod_7d: '线上 7 天内',
  prod_14d: '线上 14 天内',
  prod_30d: '线上 30 天内',
};

const DEFECT_STATUS_LABELS: Record<DefectStatus, string> = {
  open: '待处理',
  in_progress: '修复中',
  resolved: '已解决',
  closed: '已关闭',
};

export function RequirementDrawer({
  requirementId,
  developers,
  onClose,
  onOpenQueue,
  manager = false,
}: RequirementDrawerProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const activeRequirement = useRef(requirementId);
  const titleId = useId();
  const { data, isLoading, isError, error } = useRequirementTimeline(requirementId);

  const versions = useVersions(manager && requirementId !== null);
  const patchReq = usePatchRequirement();
  const createDefect = useCreateDefect();
  const patchDefect = usePatchDefectStatus();

  // Track which requirement ID has initialized the governance form + dirty flag so background
  // refetches never clobber unsaved user edits.
  const [hydratedReqId, setHydratedReqId] = useState<number | null>(null);
  const [baseline, setBaseline] = useState<RequirementDetailResponse>();
  const [isDirty, setIsDirty] = useState<boolean>(false);

  // Governance form state
  const [difficulty, setDifficulty] = useState<DifficultyTier | null>(null);
  const [stage, setStage] = useState<StageName>('new');
  const [ownerId, setOwnerId] = useState('');
  const [versionId, setVersionId] = useState('');
  const [codeReviewerId, setCodeReviewerId] = useState<string>('');
  const [crossTesterId, setCrossTesterId] = useState<string>('');
  const [plannedStart, setPlannedStart] = useState<string>('');
  const [plannedTest, setPlannedTest] = useState<string>('');
  const [actualTest, setActualTest] = useState('');
  const [actualTestEdited, setActualTestEdited] = useState(false);
  const [isBlocked, setIsBlocked] = useState<boolean>(false);
  const [blockerReason, setBlockerReason] = useState<string>('');
  const [blockerNextAction, setBlockerNextAction] = useState<string>('');
  const [blockerNextCheckDate, setBlockerNextCheckDate] = useState<string>('');
  const [note, setNote] = useState<string>('');
  const [saveMessage, setSaveMessage] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);

  // Defect form state (MUST reset completely whenever requirementId changes!)
  const [defectStage, setDefectStage] = useState<DefectStageFound>('uat_test');
  const [defectSeverity, setDefectSeverity] = useState<DefectSeverity>('P1');
  const [defectTitle, setDefectTitle] = useState<string>('');
  const [defectReporterId, setDefectReporterId] = useState<string>('');
  const [defectIsHotfix, setDefectIsHotfix] = useState<boolean>(false);
  const [defectError, setDefectError] = useState<string | null>(null);

  const req = data?.requirement;
  const missingDevPlan = req && STAGE_ORDER.indexOf(req.current_stage) >= STAGE_ORDER.indexOf('uat_test')
    ? '未记录' : '待排期';
  const draftTestDate = actualTest.slice(0, 10);
  const changedPlan = plannedTest !== (baseline?.planned_test_date ?? '');
  const draftDelta = changedPlan && draftTestDate && plannedTest && (!plannedStart || plannedStart <= plannedTest)
    ? (Date.parse(draftTestDate) - Date.parse(plannedTest)) / 86_400_000 : null;
  const tags = useRecordReworkTag();
  const [tagNote, setTagNote] = useState('');
  const [tagCode, setTagCode] = useState<ReworkTagCode>('cross_test');
  const [tagStatus, setTagStatus] = useState('');
  const selectedVersion = versions.data?.find((entry) => String(entry.id) === versionId);
  const usesCurrentVersion = req && versionId === String(req.version_id ?? '');
  const releaseCode = selectedVersion?.code ?? (usesCurrentVersion ? req.version_code : null);
  const releaseDate = selectedVersion
    ? selectedVersion.planned_release_date
    : usesCurrentVersion ? req.planned_release_date : null;

  const tagRecords = req?.rework_tag_records ?? [];
  const latestByTag = new Map(tagRecords.map((record) => [record.tag, record]));
  const saveTag = (undo?: ReworkTagRecord) => {
    if (!req || req.id !== requirementId || tags.isPending || patchReq.isPending) return;
    const rowVersion = req.row_version;
    if (rowVersion === null) return;
    setTagStatus('');
    tags.mutate(undo
      ? { id: req.id, recordId: undo.id, rowVersion }
      : { id: req.id, payload: { tag: tagCode, note: tagNote, expected_row_version: rowVersion } },
    { onSuccess: (updated) => {
      setBaseline((previous) => previous?.id === req.id && previous.row_version === rowVersion
        ? { ...previous, row_version: updated.row_version } : previous);
      if (activeRequirement.current === req.id) {
        if (!undo) setTagNote('');
        setTagStatus(undo ? '已撤销最新一条返工' : '已记录一次返工');
      }
    } });
  };

  // Hard reset ALL form & defect drafts immediately whenever target requirementId switches
  useEffect(() => {
    activeRequirement.current = requirementId;
    setHydratedReqId(null);
    setBaseline(undefined);
    setIsDirty(false);
    setNote('');
    setSaveMessage(null);
    setSaveError(null);
    setDefectStage('uat_test');
    setTagCode('cross_test');
    setTagNote('');
    setTagStatus('');
    setDefectSeverity('P1');
    setDefectTitle('');
    setDefectReporterId('');
    setDefectIsHotfix(false);
    setDefectError(null);
  }, [requirementId]);

  // Hydrate governance fields when the matching requirement loads (only if not dirty)
  useEffect(() => {
    if (!req || req.id !== requirementId) return;
    if (hydratedReqId === req.id && isDirty) return;

    setBaseline(req);
    setOwnerId(req.owner_id !== null ? String(req.owner_id) : '');
    setVersionId(req.version_id !== null ? String(req.version_id) : '');
    setDifficulty(req.difficulty);
    setStage(req.current_stage);
    setCodeReviewerId(req.code_reviewer_id ? String(req.code_reviewer_id) : '');
    setCrossTesterId(req.cross_tester_id ? String(req.cross_tester_id) : '');
    setPlannedStart(req.planned_start_date ?? '');
    setPlannedTest(req.planned_test_date ?? '');
    setActualTest(beijingInput(req.actual_test_at));
    setActualTestEdited(false);
    setIsBlocked(Boolean(req.is_blocked));
    setBlockerReason(req.blocker_reason ?? '');
    setBlockerNextAction(req.blocker_next_action ?? '');
    setBlockerNextCheckDate(req.blocker_next_check_date ?? '');
    if (hydratedReqId !== req.id) {
      setDefectReporterId(req.cross_tester_id ? String(req.cross_tester_id) : '');
      setHydratedReqId(req.id);
    }
  }, [req, requirementId, hydratedReqId, isDirty]);

  // Open/close native <dialog> top-layer modal via showModal()
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (requirementId !== null) {
      if (!dialog.open) {
        dialog.showModal();
      }
    } else if (dialog.open) {
      dialog.close();
    }
  }, [requirementId]);

  // Fallback for browsers without native <dialog closedby="any"> light-dismiss support
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || typeof HTMLDialogElement === 'undefined') return;
    if ('closedBy' in HTMLDialogElement.prototype) return;

    const isOutside = (e: PointerEvent) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };

    let pressedOutside = false;
    const onPointerDown = (e: PointerEvent) => {
      pressedOutside = isOutside(e);
    };
    const onPointerUp = (e: PointerEvent) => {
      if (pressedOutside && isOutside(e)) {
        dialog.close();
      }
      pressedOutside = false;
    };

    dialog.addEventListener('pointerdown', onPointerDown);
    dialog.addEventListener('pointerup', onPointerUp);
    return () => {
      dialog.removeEventListener('pointerdown', onPointerDown);
      dialog.removeEventListener('pointerup', onPointerUp);
    };
  }, []);

  const markDirty = () => {
    setIsDirty(true);
    setSaveMessage(null);
    setSaveError(null);
  };

  const handleSaveGovernance = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!requirementId || !baseline || baseline.id !== requirementId) return;
    setSaveMessage(null);
    setSaveError(null);

    // Build diff-only PATCH payload so unchanged current_stage is NEVER accidentally submitted
    const payload: RequirementPatchRequest = {
      expected_row_version: baseline.row_version ?? undefined,
    };
    let hasChanges = false;

    if (difficulty !== baseline.difficulty) {
      payload.difficulty = difficulty;
      hasChanges = true;
    }
    if (stage !== baseline.current_stage) {
      payload.current_stage = stage;
      payload.expected_stage = baseline.current_stage;
      hasChanges = true;
    }
    const nextOwner = ownerId ? Number(ownerId) : null;
    if (nextOwner !== baseline.owner_id) {
      payload.owner_id = nextOwner;
      hasChanges = true;
    }
    const nextVersion = versionId ? Number(versionId) : null;
    if (nextVersion !== baseline.version_id) {
      payload.version_id = nextVersion;
      hasChanges = true;
    }
    const nextReviewer = codeReviewerId ? Number(codeReviewerId) : null;
    if (nextReviewer !== (baseline.code_reviewer_id ?? null)) {
      payload.code_reviewer_id = nextReviewer;
      hasChanges = true;
    }
    const nextTester = crossTesterId ? Number(crossTesterId) : null;
    if (nextTester !== (baseline.cross_tester_id ?? null)) {
      payload.cross_tester_id = nextTester;
      hasChanges = true;
    }
    const nextStart = plannedStart || null;
    if (nextStart !== (baseline.planned_start_date ?? null)) {
      payload.planned_start_date = nextStart;
      hasChanges = true;
    }
    const nextTest = plannedTest || null;
    if (nextTest !== (baseline.planned_test_date ?? null)) {
      payload.planned_test_date = nextTest;
      hasChanges = true;
    }
    if (actualTestEdited && (actualTest === '' || actualTest !== beijingInput(baseline.actual_test_at))) {
      payload.actual_test_at = actualTest ? `${actualTest}+08:00` : null;
      hasChanges = true;
    }
    if (isBlocked !== Boolean(baseline.is_blocked)) {
      payload.is_blocked = isBlocked;
      hasChanges = true;
    }
    if (isBlocked) {
      const nextReason = blockerReason.trim() || null;
      if (nextReason !== (baseline.blocker_reason ?? null)) {
        payload.blocker_reason = nextReason;
        hasChanges = true;
      }
      const nextAction = blockerNextAction.trim() || null;
      if (nextAction !== (baseline.blocker_next_action ?? null)) {
        payload.blocker_next_action = nextAction;
        hasChanges = true;
      }
      const nextCheck = blockerNextCheckDate || null;
      if (nextCheck !== (baseline.blocker_next_check_date ?? null)) {
        payload.blocker_next_check_date = nextCheck;
        hasChanges = true;
      }
    }
    if (note.trim()) {
      payload.note = note.trim();
      hasChanges = true;
    }

    if (!hasChanges) {
      setSaveMessage('未检测到字段变更');
      return;
    }

    const targetId = requirementId;
    try {
      await patchReq.mutateAsync({ requirementId: targetId, payload });
      setNote('');
      setIsDirty(false);
      setSaveMessage('已保存并更新工作台与流转记录');
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : '保存治理变更失败');
    }
  };

  const handleCreateDefect = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!requirementId || defectTitle.trim().length < 2) return;
    setDefectError(null);
    const targetId = requirementId;
    try {
      await createDefect.mutateAsync({
        requirementId: targetId,
        payload: {
          stage_found: defectStage,
          severity: defectSeverity,
          title: defectTitle.trim(),
          reporter_id: defectReporterId ? Number(defectReporterId) : null,
          is_hotfix: defectIsHotfix,
        },
      });
      setDefectTitle('');
      setDefectIsHotfix(false);
    } catch (err) {
      setDefectError(err instanceof Error ? err.message : '登记缺陷失败');
    }
  };

  const handlePatchDefect = async (defectId: number, status: DefectStatus) => {
    if (!requirementId) return;
    setDefectError(null);
    try {
      await patchDefect.mutateAsync({
        requirementId,
        defectId,
        status,
      });
    } catch (err) {
      setDefectError(err instanceof Error ? err.message : '更新缺陷状态失败');
    }
  };

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      className="deveff-drawer text-ink"
      onClose={onClose}
      {...({ closedby: 'any' } as Record<string, string>)}
    >
      {/* Header */}
      <div className="flex items-start justify-between gap-3 border-b border-edge px-5 py-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs font-semibold text-ink-muted">
              {req?.external_id ?? '需求详情'}
            </span>
            {req?.version_code && (
              <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-700">
                {req.version_code}
              </span>
            )}
            {req && <StageBadge stage={req.current_stage} compact />}
            {req && (
              <DifficultyBadge difficulty={req.difficulty} xlWarning={req.xl_split_warning} />
            )}
          </div>
          <h1 id={titleId} className="mt-1.5 text-base font-semibold text-ink">
            {req ? req.title : isLoading ? '正在加载需求详情…' : '未选择需求'}
          </h1>
        </div>
        <button
          type="button"
          onClick={() => dialogRef.current?.close()}
          aria-label="关闭需求详情抽屉"
          className="rounded-lg p-1.5 text-ink-muted transition hover:bg-slate-100 hover:text-ink"
        >
          <X className="h-5 w-5" aria-hidden="true" />
        </button>
      </div>

      {/* Scrollable Body */}
      <div className="flex-1 space-y-6 overflow-y-auto px-5 py-4">
        {isError && (
          <div role="alert" className="rounded-lg bg-risk-bg p-3 text-xs text-risk-ink">
            加载失败：{error instanceof Error ? error.message : '未知错误'}
          </div>
        )}

        {req && data && baseline?.id === req.id && req.id === requirementId && (
          <>
            {isDirty && baseline && req.row_version !== baseline.row_version && (
              <div role="alert" className="rounded-lg bg-warn-bg p-3 text-sm text-warn-ink">
                该需求已被其他操作更新，请刷新比对后再保存。
                <button type="button" className="ml-2 underline"
                  onClick={() => {
                    if (window.confirm('放弃当前未保存的修改并重新载入？')) {
                      setNote('');
                      setSaveError(null);
                      setIsDirty(false);
                    }
                  }}>载入最新数据</button>
              </div>
            )}
            {manager && <RequirementMirrorPanel key={req.id} requirement={req}
              onOpenQueue={onOpenQueue && (() => {
                if (!isDirty || window.confirm('离开需求详情将丢失未保存修改，继续查看待合并项？')) {
                  onOpenQueue();
                }
              })} />}
            {/* Section 1: Shenbing Raw Summary */}
            <section className="space-y-2.5 rounded-xl border border-edge bg-slate-50/70 p-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-ink-muted">
                <span>
                  主开发：<strong className="text-ink">{req.owner_name ?? '未分配'}</strong> ·
                  当前停留{' '}
                  <strong className="tabular-nums">
                    {req.stage_dwell_workdays} 工作日 ({req.stage_dwell_hours}h)
                  </strong>
                </span>
                {req.source_url && (
                  <a
                    href={req.source_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-info-ink hover:underline"
                  >
                    <span>神兵原文</span>
                    <ExternalLink className="h-3 w-3" aria-hidden="true" />
                  </a>
                )}
              </div>
              <p className="text-xs leading-relaxed text-slate-700">
                {req.summary || '神兵未提供需求正文摘要。'}
              </p>

              {(req.is_blocked ||
                req.is_stalled ||
                req.repeat_reopen_review ||
                req.reopen_count > 0) && (
                <div className="flex flex-wrap gap-1.5 pt-1 text-[11px]">
                  {req.is_blocked && (
                    <span className="inline-flex items-center gap-1 rounded bg-slate-700 px-2 py-0.5 font-medium text-white">
                      <Pause className="h-3 w-3" aria-hidden="true" />
                      外部阻塞：{req.blocker_reason ?? '等待外部依赖'}
                    </span>
                  )}
                  {req.is_stalled && (
                    <span className="inline-flex items-center gap-1 rounded bg-warn-bg px-2 py-0.5 font-medium text-warn-ink">
                      <Clock className="h-3 w-3" aria-hidden="true" />
                      {req.stall_reason ?? '分阶段工作日停滞'}
                    </span>
                  )}
                  {req.repeat_reopen_review && (
                    <span className="inline-flex items-center gap-1 rounded bg-rose-600 px-2 py-0.5 font-medium text-white">
                      <RotateCcw className="h-3 w-3" aria-hidden="true" />
                      重复打回待复盘（24h 内 ≥ 2 次）
                    </span>
                  )}
                  {req.reopen_count > 0 && (
                    <span className="inline-flex items-center gap-1 rounded bg-risk-bg px-2 py-0.5 font-medium text-risk-ink">
                      <GitPullRequestDraft className="h-3 w-3" aria-hidden="true" />
                      累计打回返工 {req.reopen_count} 次
                    </span>
                  )}
                </div>
              )}
            </section>

            {/* Section 2: 1-Minute Difficulty Tagging, Blocker & Schedule Governance */}
            {manager ? <form onSubmit={handleSaveGovernance} className="space-y-4">
              <div className="flex items-center justify-between">
                <h2 className="text-xs font-semibold tracking-wide text-ink-muted uppercase">
                  五档难度评估、外部阻塞与排期治理
                </h2>
                {req.local_schedule_override && (
                  <span className="rounded bg-info-bg px-1.5 py-0.5 text-[10px] font-medium text-info-ink">
                    本地排期优先保护
                  </span>
                )}
              </div>

              <div className="space-y-2">
                <span className="block text-xs font-medium text-slate-700">开发难度档位</span>
                <div className="grid grid-cols-6 gap-1.5">
                  <button
                    type="button"
                    onClick={() => {
                      setDifficulty(null);
                      markDirty();
                    }}
                    aria-pressed={difficulty === null}
                    className={`rounded-lg border px-1.5 py-2 text-center transition ${
                      difficulty === null
                        ? 'border-slate-900 bg-action hover:bg-action-hover active:bg-action-pressed text-white'
                        : 'border-edge bg-white text-ink-muted hover:bg-slate-50'
                    }`}
                  >
                    <div className="text-xs font-semibold">未评估</div>
                    <div className="text-[10px] opacity-75">--</div>
                  </button>
                  {DIFFICULTY_TIERS.map((tier) => (
                    <button
                      key={tier}
                      type="button"
                      onClick={() => {
                        setDifficulty(tier);
                        markDirty();
                      }}
                      aria-pressed={difficulty === tier}
                      className={`rounded-lg border px-2 py-2 text-center transition ${
                        difficulty === tier
                          ? tier === 'XL'
                            ? 'border-orange-500 bg-orange-50 text-orange-900 ring-1 ring-orange-400'
                            : 'border-slate-900 bg-action hover:bg-action-hover active:bg-action-pressed text-white'
                          : 'border-edge bg-white text-slate-700 hover:bg-slate-50'
                      }`}
                    >
                      <div className="text-xs font-semibold">{tier}</div>
                      <div className="text-[10px] opacity-80 tabular-nums">
                        ×{DIFFICULTY_META[tier].weight}
                      </div>
                    </button>
                  ))}
                </div>
                <p className="text-[11px] text-ink-muted">
                  {difficulty
                    ? DIFFICULTY_META[difficulty].hint
                    : '尚未评估难度（默认不伪装为 S；建议在需求澄清出口统一确认）。'}
                </p>

                {difficulty === 'XL' && (
                  <div
                    role="alert"
                    className="flex items-start gap-2 rounded-lg border border-orange-300 bg-orange-50 px-3 py-2 text-xs text-orange-900"
                  >
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-orange-600" aria-hidden="true" />
                    <span>
                      <strong>XL 拆分建议：</strong>当前系数为 5.0，风险与回归面高，建议拆分为多个 S/M 子需求后再进入开发。
                    </span>
                  </div>
                )}
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block space-y-1 text-xs">
                  <span className="font-medium text-slate-700">主开发人</span>
                  <select className="w-full rounded-lg border border-control bg-white px-2.5 py-1.5"
                    value={ownerId} onChange={(event) => { setOwnerId(event.target.value); markDirty(); }}>
                    <option value="">待分配</option>
                    {developers.map((dev) => <option key={dev.id} value={dev.id}>{dev.name}</option>)}
                  </select>
                </label>
                <label className="block space-y-1 text-xs">
                  <span className="font-medium text-slate-700">所属版本</span>
                  <select className="w-full rounded-lg border border-control bg-white px-2.5 py-1.5"
                    value={versionId} onChange={(event) => { setVersionId(event.target.value); markDirty(); }}>
                    <option value="">暂不关联版本</option>
                    {baseline?.version_id && !(versions.data ?? []).some(
                      (version) => version.id === baseline.version_id && version.status !== 'released' && version.version_kind !== 'closed_backlog',
                    ) && (
                      <option value={baseline.version_id} disabled>{baseline.version_code}</option>
                    )}
                    {(versions.data ?? []).filter((version) => version.status !== 'released' && version.version_kind !== 'closed_backlog').map(
                      (version) => <option key={version.id} value={version.id}>{version.code} · {version.name}</option>,
                    )}
                  </select>
                </label>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <label className="block space-y-1 text-xs">
                  <span className="font-medium text-slate-700">当前阶段（人工留痕）</span>
                  <select
                    value={stage}
                    onChange={(e) => {
                      setStage(e.target.value as StageName);
                      markDirty();
                    }}
                    className="w-full rounded-lg border border-control bg-white px-2.5 py-1.5 text-xs text-ink"
                  >
                    {STAGE_ORDER.map((s) => (
                      <option key={s} value={s}>
                        {STAGE_LABELS[s]}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="block space-y-1 text-xs">
                  <span className="font-medium text-slate-700">代码评审人（CR）</span>
                  <select
                    value={codeReviewerId}
                    onChange={(e) => {
                      setCodeReviewerId(e.target.value);
                      markDirty();
                    }}
                    className="w-full rounded-lg border border-control bg-white px-2.5 py-1.5 text-xs text-ink"
                  >
                    <option value="">未指定</option>
                    {developers.map((dev) => (
                      <option key={dev.id} value={dev.id}>
                        {dev.name} ({dev.employee_id})
                      </option>
                    ))}
                  </select>
                </label>

                <label className="block space-y-1 text-xs">
                  <span className="font-medium text-slate-700">交叉测试人</span>
                  <select
                    value={crossTesterId}
                    onChange={(e) => {
                      setCrossTesterId(e.target.value);
                      markDirty();
                    }}
                    className="w-full rounded-lg border border-control bg-white px-2.5 py-1.5 text-xs text-ink"
                  >
                    <option value="">未指定</option>
                    {developers.map((dev) => (
                      <option key={dev.id} value={dev.id}>
                        {dev.name} ({dev.employee_id})
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <label className="block space-y-1 text-xs">
                  <span className="font-medium text-slate-700">计划开始</span>
                  <input
                    type="date"
                    value={plannedStart}
                    onChange={(e) => {
                      setPlannedStart(e.target.value);
                      markDirty();
                    }}
                    className="w-full rounded-lg border border-control bg-white px-2 py-1.5 text-xs"
                  />
                </label>
                <label className="block space-y-1 text-xs">
                  <span className="font-medium text-slate-700">计划提测</span>
                  <input
                    type="date"
                    value={plannedTest}
                    onChange={(e) => {
                      setPlannedTest(e.target.value);
                      markDirty();
                    }}
                    className="w-full rounded-lg border border-control bg-white px-2 py-1.5 text-xs"
                  />
                </label>
              </div>

              <div className="space-y-2 rounded-lg border border-edge p-3 text-xs">
                <label className="block space-y-1">
                  <span className="font-medium text-ink">首次实际提测时间（北京时间）</span>
                  <input type="datetime-local" step={1} value={actualTest}
                    onChange={(event) => {
                      setActualTest(event.target.value);
                      setActualTestEdited(true);
                      markDirty();
                    }}
                    className="block w-full rounded-lg border border-control bg-white px-2 py-1.5 sm:w-auto" />
                </label>
                <button type="button" className="text-info-ink underline" onClick={() => {
                  setActualTest('');
                  setActualTestEdited(true);
                  markDirty();
                }}>清空实际时间</button>
                <p className="text-ink-muted">修改影响首次提测与复盘。阶段和原流转记录沿用现有值。</p>
                {actualTestEdited && !actualTest && <p className="text-warn-ink">本次保存将明确留空。</p>}
                {draftTestDate && plannedStart && draftTestDate < plannedStart && (
                  <p className="text-warn-ink">实际提测早于计划开始，请核对时间。</p>
                )}
                {draftDelta !== null && <p className="text-info-ink">改期预览：{describeTestDelta(draftDelta)}</p>}
                {req.test_schedule && <TestScheduleBadge value={req.test_schedule} time seconds
                  stagePending={missingDevPlan === '待排期'} />}
                {req.initial_test_delta_days != null && (
                  <p className="text-ink-muted">初始计划 {req.initial_planned_test_date} · {describeTestDelta(req.initial_test_delta_days)}</p>
                )}
              </div>

              <VersionReleaseNote code={releaseCode} date={releaseDate} />

              {/* External blocker controls */}
              <div className="space-y-2.5 rounded-xl border border-edge bg-slate-50/70 p-3 text-xs">
                <div className="flex flex-wrap items-center gap-4">
                  <label className="inline-flex items-center gap-1.5 font-medium text-slate-800">
                    <input
                      type="checkbox"
                      checked={isBlocked}
                      onChange={(e) => {
                        setIsBlocked(e.target.checked);
                        markDirty();
                      }}
                      className="rounded border-control"
                    />
                    <span>标记「外部阻塞」（下次复查日前暂停停滞告警）</span>
                  </label>
                </div>

                {isBlocked && (
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                    <input
                      type="text"
                      value={blockerReason}
                      onChange={(e) => {
                        setBlockerReason(e.target.value);
                        markDirty();
                      }}
                      placeholder="阻塞原因（如：等业务/数仓口径确认）"
                      className="rounded-lg border border-control bg-white px-2.5 py-1.5 text-xs sm:col-span-2"
                    />
                    <input
                      type="date"
                      aria-label="下次复查日期"
                      value={blockerNextCheckDate}
                      onChange={(e) => {
                        setBlockerNextCheckDate(e.target.value);
                        markDirty();
                      }}
                      className="rounded-lg border border-control bg-white px-2 py-1.5 text-xs"
                    />
                    <input
                      type="text"
                      value={blockerNextAction}
                      onChange={(e) => {
                        setBlockerNextAction(e.target.value);
                        markDirty();
                      }}
                      placeholder="下一步跟进动作与责任人"
                      className="rounded-lg border border-control bg-white px-2.5 py-1.5 text-xs sm:col-span-3"
                    />
                  </div>
                )}
              </div>

              <label className="block space-y-1 text-xs">
                <span className="font-medium text-slate-700">状态修订备注（可选）</span>
                <input
                  type="text"
                  value={note}
                  onChange={(e) => {
                    setNote(e.target.value);
                    markDirty();
                  }}
                  placeholder="例如：交叉测试打回原因或排期调整说明"
                  className="w-full rounded-lg border border-control bg-white px-2.5 py-1.5 text-xs"
                />
              </label>

              {saveError && (
                <div
                  role="alert"
                  className="rounded-lg border border-risk-mark bg-risk-bg px-3 py-2 text-xs text-risk-ink"
                >
                  保存失败：{saveError}
                </div>
              )}

              <div className="flex items-center justify-between gap-3">
                <span aria-live="polite" className="text-xs text-success-ink">
                  {saveMessage ?? ''}
                </span>
                <button
                  type="submit"
                  disabled={patchReq.isPending || tags.isPending}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-action hover:bg-action-hover active:bg-action-pressed px-3.5 py-1.5 text-xs font-medium text-white transition disabled:opacity-60"
                >
                  <Save className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{patchReq.isPending ? '保存中…' : '保存治理变更'}</span>
                </button>
              </div>
            </form> : (
              <section aria-label="需求排期" className="grid gap-1 text-xs text-slate-700 sm:grid-cols-2">
                <p>所属版本：{req.version_code ?? '未分配'}</p>
                <p>难度：{req.difficulty ?? '未评估'}</p>
                <p>计划开始：{req.planned_start_date ?? missingDevPlan}</p>
                <p>计划提测：{req.planned_test_date ?? missingDevPlan}</p>
                <p>计划上线：{req.planned_release_date ?? '待排期'}</p>
                <p>评审：{req.code_reviewer_name ?? '未分配'} · 交叉测试：{req.cross_tester_name ?? '未分配'}</p>
                {req.test_schedule && (
                  <div className="sm:col-span-2">
                    <span className="mr-2 font-medium text-ink">首次提测（北京时间）</span>
                    <TestScheduleBadge value={req.test_schedule} time seconds stagePending={missingDevPlan === '待排期'} />
                    {req.initial_test_delta_days != null && <p className="text-ink-muted">
                      初始计划 {req.initial_planned_test_date} · {describeTestDelta(req.initial_test_delta_days)}
                    </p>}
                  </div>
                )}
              </section>
            )}

            <section aria-label="返工标签（快捷记录）" className="space-y-2 rounded-xl border border-edge bg-slate-50 p-3 text-xs">
              <h2 className="font-semibold text-ink">返工标签（快捷记录）</h2>
              {manager && <>
              <div className="flex flex-wrap gap-1.5">
                {(Object.keys(REWORK_TAGS) as ReworkTagCode[]).map((tag) => (
                  <button
                    type="button" key={tag} aria-pressed={tagCode === tag}
                    onClick={() => setTagCode(tag)}
                    className={`rounded-md border px-2 py-1.5 ${tagCode === tag
                      ? 'border-slate-800 bg-slate-800 text-white' : 'border-control bg-white text-slate-700'}`}
                  >
                    {REWORK_TAGS[tag]} ×{req?.rework_tag_counts?.[tag] ?? 0}
                  </button>
                ))}
              </div>
              <div className="flex flex-wrap gap-2">
                <input
                  aria-label="返工备注（选填）" placeholder="返工备注（选填）" maxLength={280}
                  value={tagNote} onChange={(event) => setTagNote(event.target.value)}
                  className="min-w-32 grow rounded-md border border-control bg-white px-2 py-1.5"
                />
                <button
                  type="button" disabled={tags.isPending || patchReq.isPending}
                  onClick={() => saveTag()}
                  className="rounded-md bg-action hover:bg-action-hover active:bg-action-pressed px-2.5 py-1.5 font-medium text-white disabled:opacity-50"
                >
                  + 记一次返工
                </button>
              </div>
              {tags.error && tags.variables?.id === requirementId
                && <p role="alert" className="text-risk-ink">{tags.error.message}</p>}
              {tagStatus && <p role="status" className="text-emerald-800">{tagStatus}</p>}
              </>}
              {tagRecords.length > 0 && (
                <ul className="max-h-44 space-y-1 overflow-y-auto">
                  {[...tagRecords].reverse().map((record) => (
                    <li key={record.id} className="flex flex-wrap items-center gap-x-2 border-t border-edge py-1.5">
                      <span className="font-medium">{REWORK_TAGS[record.tag]}</span>
                      <time dateTime={record.recorded_at}>
                        {new Date(record.recorded_at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' })}
                      </time>
                      {record.note && <span className="min-w-0 break-words text-ink-muted">{record.note}</span>}
                      {manager && latestByTag.get(record.tag)?.id === record.id && (
                        <button
                          type="button" disabled={tags.isPending || patchReq.isPending}
                          aria-label={`撤销最新一次${REWORK_TAGS[record.tag]}返工`}
                          onClick={() => saveTag(record)}
                          className="ml-auto px-1 text-slate-700 underline disabled:opacity-50"
                        >
                          −1 撤销
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </section>

            {/* Stage durations and append-only timeline */}
            <section className="space-y-3 border-t border-edge pt-4">
              <h2 className="text-xs font-semibold tracking-wide text-ink-muted uppercase">
                六阶段停留耗时与流转时间线（Append-Only）
              </h2>

              <div className="grid grid-cols-3 gap-1.5 text-center tabular-nums">
                {STAGE_ORDER.map((s) => (
                  <div
                    key={s}
                    className={`rounded-lg border px-1.5 py-2 ${
                      req.current_stage === s
                        ? 'border-slate-900 bg-action hover:bg-action-hover active:bg-action-pressed text-white'
                        : 'border-edge bg-slate-50 text-slate-700'
                    }`}
                  >
                    <div className="text-xs font-semibold">
                      {data.stage_durations_hours[s] ?? 0}h
                    </div>
                    <div className="mt-0.5 truncate text-[10px] opacity-80">
                      {STAGE_LABELS[s]}
                    </div>
                  </div>
                ))}
              </div>

              <ol className="space-y-2 border-l-2 border-edge pl-3.5">
                {data.events.map((ev) => {
                  const isReopen = ev.event_type === 'reopen';
                  return (
                    <li key={ev.id} className="relative text-xs">
                      <span
                        aria-hidden="true"
                        className={`absolute -left-[19px] top-1.5 h-2.5 w-2.5 rounded-full ring-2 ring-white ${
                          isReopen ? 'bg-risk-mark' : 'bg-slate-400'
                        }`}
                      />
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                            isReopen ? 'bg-risk-bg text-risk-ink' : 'bg-slate-100 text-slate-700'
                          }`}
                        >
                          {isReopen ? '打回返工' : ev.event_type}
                        </span>
                        <span className="font-medium text-slate-800">
                          {ev.from_stage
                            ? `${STAGE_LABELS[ev.from_stage as StageName] ?? ev.from_stage} → `
                            : ''}
                          {STAGE_LABELS[ev.to_stage as StageName] ?? ev.to_stage}
                        </span>
                        <span className="text-[10px] text-ink-muted">({ev.source})</span>
                        <span className="ml-auto font-mono text-[10px] text-ink-muted">
                          {new Date(ev.occurred_at).toLocaleString('zh-CN', {
                            month: '2-digit',
                            day: '2-digit',
                            hour: '2-digit',
                            minute: '2-digit',
                            hour12: false,
                          })}
                        </span>
                      </div>
                      {ev.note && <p className="mt-0.5 text-[11px] text-ink-muted">{ev.note}</p>}
                    </li>
                  );
                })}
              </ol>
            </section>

            {/* Section 4: Quality Defects & Hotfix Logger */}
            <section className="space-y-3 border-t border-edge pt-4">
              <div className="flex items-center justify-between">
                <h2 className="flex items-center gap-1.5 text-xs font-semibold tracking-wide text-ink-muted uppercase">
                  <Bug className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>返工与上线质量缺陷（{data.defects.length}）</span>
                </h2>
              </div>

              {manager && <form
                onSubmit={handleCreateDefect}
                className="space-y-2.5 rounded-xl border border-edge bg-slate-50/70 p-3"
              >
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                  <select
                    aria-label="缺陷发现阶段"
                    value={defectStage}
                    onChange={(e) => setDefectStage(e.target.value as DefectStageFound)}
                    className="rounded-lg border border-control bg-white px-2 py-1.5 text-xs"
                  >
                    {(Object.keys(DEFECT_STAGE_LABELS) as DefectStageFound[]).map((key) => (
                      <option key={key} value={key}>
                        {DEFECT_STAGE_LABELS[key]}
                      </option>
                    ))}
                  </select>

                  <select
                    aria-label="缺陷严重级别"
                    value={defectSeverity}
                    onChange={(e) => setDefectSeverity(e.target.value as DefectSeverity)}
                    className="rounded-lg border border-control bg-white px-2 py-1.5 text-xs"
                  >
                    {(['P0', 'P1', 'P2', 'P3'] as DefectSeverity[]).map((sev) => (
                      <option key={sev} value={sev}>
                        {sev}
                      </option>
                    ))}
                  </select>

                  <select
                    aria-label="缺陷发现人"
                    value={defectReporterId}
                    onChange={(e) => setDefectReporterId(e.target.value)}
                    className="col-span-2 rounded-lg border border-control bg-white px-2 py-1.5 text-xs sm:col-span-1"
                  >
                    <option value="">发现人（可选）</option>
                    {developers.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="flex gap-2">
                  <input
                    type="text"
                    required
                    minLength={2}
                    value={defectTitle}
                    onChange={(e) => setDefectTitle(e.target.value)}
                    placeholder="登记关键缺陷（优先 UAT / 生产逃逸与 P0/P1 阻断问题）"
                    className="flex-1 rounded-lg border border-control bg-white px-2.5 py-1.5 text-xs"
                  />
                  <button
                    type="submit"
                    disabled={createDefect.isPending}
                    className="shrink-0 rounded-lg bg-action px-3 py-1.5 text-xs font-medium text-white transition hover:bg-action-hover active:bg-action-pressed disabled:opacity-60"
                  >
                    登记缺陷
                  </button>
                </div>

                <label className="inline-flex items-center gap-1.5 text-xs text-slate-700">
                  <input
                    type="checkbox"
                    checked={defectIsHotfix}
                    onChange={(e) => setDefectIsHotfix(e.target.checked)}
                    className="rounded border-control"
                  />
                  <span>标记为生产热修关联缺陷（Hotfix，留存供 Phase 2 上线质量复盘）</span>
                </label>

                {defectError && (
                  <div role="alert" className="rounded bg-risk-bg px-2.5 py-1.5 text-xs text-risk-ink">
                    {defectError}
                  </div>
                )}
              </form>}

              <ul className="space-y-2">
                {data.defects.map((defect) => (
                  <li
                    key={defect.id}
                    className="flex items-start justify-between gap-2 rounded-lg border border-edge bg-white p-2.5 text-xs"
                  >
                    <div className="min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                            defect.severity === 'P0' || defect.severity === 'P1'
                              ? 'bg-risk-bg text-risk-ink'
                              : 'bg-slate-100 text-slate-700'
                          }`}
                        >
                          {defect.severity}
                        </span>
                        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-ink-muted">
                          {DEFECT_STAGE_LABELS[defect.stage_found] ?? defect.stage_found}
                        </span>
                        {defect.is_hotfix && (
                          <span className="rounded bg-rose-600 px-1.5 py-0.5 text-[10px] font-medium text-white">
                            Hotfix
                          </span>
                        )}
                        <span className="font-medium text-ink">{defect.title}</span>
                      </div>
                      <div className="text-[11px] text-ink-muted">
                        发现人：{defect.reporter_name ?? '未记录'} · 责任开发：
                        {defect.assignee_name ?? '未指定'}
                      </div>
                    </div>

                    {manager ? <select
                      aria-label={`更新缺陷 ${defect.title} 状态`}
                      value={defect.status}
                      disabled={patchDefect.isPending}
                      onChange={(e) =>
                        handlePatchDefect(defect.id, e.target.value as DefectStatus)
                      }
                      className="shrink-0 rounded border border-edge bg-slate-50 px-1.5 py-1 text-[11px] text-slate-700"
                    >
                      {(Object.keys(DEFECT_STATUS_LABELS) as DefectStatus[]).map((st) => (
                        <option key={st} value={st}>
                          {DEFECT_STATUS_LABELS[st]}
                        </option>
                      ))}
                    </select> : <span>{DEFECT_STATUS_LABELS[defect.status]}</span>}
                  </li>
                ))}
              </ul>
            </section>
          </>
        )}
      </div>
    </dialog>
  );
}
