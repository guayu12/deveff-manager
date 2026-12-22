import { useEffect, useId, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { LockKeyhole, ShieldCheck } from 'lucide-react';
import { api, ApiError } from '../../api/client';
import { useCalibration } from '../../api/hooks';
import type { DeveloperCalibrationProfile, InsightsQueryParams } from '../../api/types';
import { customRangeValid, toQueryParams, type FilterState } from './insightsFilters';
import { DIFFICULTY_LABELS, TAG_CODES, TAG_LABELS, formatPercent, issueNumber } from './insightsFormat';
import { Section, SubTitle } from './InsightsUi';

const empty = '样本不足 / 暂无数据';
const control = 'rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs hover:border-slate-500 disabled:opacity-50';
const panel = 'min-w-0 space-y-2 rounded-lg border border-slate-200 p-3 text-xs leading-5 text-slate-600 wrap-anywhere';

function Dimensions({ profile }: { profile: DeveloperCalibrationProfile }) {
  const { complexity_delivery: d, quality_rework: q, predictability: p, collaboration: c } = profile;
  const comparisons = [
    ['提测与初始基线', p.test_vs_baseline],
    ['提测与当前计划', p.test_vs_current_plan],
    ['交付与版本计划', p.release_vs_version_plan],
  ] as const;
  return (
    <div className="grid gap-3 tabular-nums lg:grid-cols-2">
      <article className={panel}>
        <SubTitle>复杂度加权交付</SubTitle>
        <p>完成 {d.completed_count} 项 · 当前未完成且未归档 {d.active_count} 项</p>
        <p>加权交付 <strong>{d.weighted_delivery ?? empty}</strong> · 已评估 {d.assessed_completed_count} 项 · 未评估 {d.unassessed_completed_count} 项不计权重</p>
        <div className="flex flex-wrap gap-1">
          {d.difficulty_breakdown.map(row => (
            <span key={row.tier} className="rounded bg-slate-100 px-2">{DIFFICULTY_LABELS[row.tier]} {row.count}</span>
          ))}
        </div>
        <p className="border-t border-slate-100 pt-2">L / XL 需求</p>
        {d.high_complexity_items.length === 0 && <p>暂无数据</p>}
        {d.high_complexity_items.map(i => (
          <p key={i.requirement_id}>{i.difficulty} · {issueNumber(i.external_id)} {i.title} · {i.version_code ?? '未分配'}</p>
        ))}
      </article>
      <article className={panel}>
        <SubTitle>工程质量与返工控制</SubTitle>
        <p>一次通过 <strong>{formatPercent(q.first_pass_rate, empty)}</strong>（{q.first_pass_count} / {q.completed_count}）· 周期内无打回且无返工标签</p>
        <p>打回 {q.reopen_events_count} · 线上逃逸 {q.prod_escaped_defects_count} · 热修 {q.hotfix_defects_count}</p>
        <p>返工标签 · {TAG_CODES.map(code => TAG_LABELS[code] + ' ' + q.rework_tag_counts[code]).join(' / ')}</p>
        <p className="border-t border-slate-100 pt-2">复盘事项（至多 10 项）</p>
        {!q.context_items.length && <p>暂无数据</p>}
        {q.context_items.map(i => (
          <p key={i.external_id}>{issueNumber(i.external_id)} {i.title} · {i.version_code ?? '未分配'}
            <br />打回 {i.reopen_count} / 返工标签 {i.rework_tags_total} / 线上逃逸 {i.prod_escaped_count} / 热修 {i.hotfix_count}</p>
        ))}
      </article>
      <article className={panel}>
        <SubTitle>交付节奏与可预测性</SubTitle>
        <p>按历史首次进入计算按时率 · 提测计划变更 {p.plan_changed_count} 项</p>
        {comparisons.map(([name, stat]) => (
          <div key={name} className="flex flex-wrap justify-between gap-1 border-t border-slate-100 pt-1">
            <span>{name}</span>
            <span>{formatPercent(stat.on_time_rate, empty)} · 按时 {stat.on_time_count} / 有效 {stat.sample_count} · 缺日期 {stat.missing_date_count}</span>
          </div>
        ))}
      </article>
      <article className={panel}>
        <SubTitle>非编码团队协同贡献</SubTitle>
        <p>已完成需求中参与评审 {c.reviewed_completed_count} 项 · 交叉测试 {c.cross_tested_completed_count} 项</p>
        <p>UAT 支持完成 {c.uat_support_resolved_count} 项 · 已完成预估工时 {c.uat_support_resolved_hours.toFixed(1)} h</p>
        <p className="border-t border-slate-100 pt-2">有效协同记录 {c.credits_count} 条 · 权重合计 {c.credits_weight_total}</p>
        {c.credits_by_type.map(t => <p key={t.credit_type}>{t.label} · {t.count} 条 · 权重 {t.weight_total}</p>)}
      </article>
    </div>
  );
}

function ExportActions({ userId, params, token, onDenied }: {
  userId: number; params: InsightsQueryParams; token?: string; onDenied: () => void;
}) {
  const [status, setStatus] = useState<'pending' | 'copied' | 'exported' | 'error'>();
  const active = useRef(false);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);

  async function output(copy: boolean) {
    setStatus('pending');
    try {
      const { markdown, filename } = await api.getCalibrationMarkdown(userId, params, token);
      if (!active.current) return;
      if (copy) {
        await navigator.clipboard.writeText(markdown);
      } else {
        const link = document.createElement('a');
        link.download = filename;
        link.href = URL.createObjectURL(new Blob([markdown], { type: 'text/markdown;charset=utf-8' }));
        try { link.click(); } finally { URL.revokeObjectURL(link.href); }
      }
      setStatus(copy ? 'copied' : 'exported');
    } catch (error) {
      if (!active.current) return;
      if (error instanceof ApiError && error.status === 403) onDenied();
      else setStatus('error');
    }
  }
  return (
    <>
      <button className={control} disabled={status === 'pending'} onClick={() => output(true)}>复制 1-on-1 底稿</button>
      <button className={control} disabled={status === 'pending'} onClick={() => output(false)}>导出 1-on-1 底稿 Markdown</button>
      {status === 'error' && <span role="alert">底稿操作失败，请重试</span>}
      {status && status !== 'error' && <span role="status">{{ pending: '正在准备…', copied: '已复制底稿', exported: '已导出底稿' }[status]}</span>}
    </>
  );
}

export function CalibrationSection({ filters }: { filters: FilterState }) {
  const id = useId();
  const client = useQueryClient();
  const [auth, setAuth] = useState<{ attempt: number; token?: string }>({ attempt: 0 });
  const [draft, setDraft] = useState('');
  const [selected, setSelected] = useState<number>();
  const session = id + '-' + auth.attempt;
  const params = toQueryParams(filters);
  const valid = customRangeValid(filters);
  const query = useCalibration(params, session, auth.token, valid);
  const denied = query.error instanceof ApiError && query.error.status === 403;
  const profiles = query.data?.profiles ?? [];
  const profile = profiles.find(row => row.user_id === selected) ?? profiles[0];

  function changeAccess(token?: string) {
    client.removeQueries({ queryKey: ['insights', 'calibration', session] });
    setAuth({ attempt: auth.attempt + 1, token });
    setDraft('');
    setSelected(undefined);
  }

  return (
    <Section id="calibration-title" title="管理者四维校准底稿">
      <div className="flex flex-wrap items-center gap-2 rounded-lg bg-slate-50 p-3 text-xs text-slate-700">
        {denied ? <LockKeyhole size={16} aria-hidden /> : <ShieldCheck size={16} aria-hidden />}
        <p className="grow">仅供管理者开展 1-on-1 校准。严禁公开比较个人表现或用于末位淘汰。</p>
        {auth.token && <button className={control} onClick={() => changeAccess()}>重新锁定</button>}
      </div>
      {!valid ? <p role="status">请先选择有效周期</p> : denied ? (
        <form aria-labelledby="calibration-title" autoComplete="off" className="flex flex-wrap items-center gap-2 text-xs"
          onSubmit={event => { event.preventDefault(); if (draft.trim()) changeAccess(draft.trim()); }}>
          <label>已锁定 · 输入本地 DEVEFF_MANAGER_TOKEN 解锁
            <input type="password" autoComplete="off" className={control + ' ml-2 max-w-full'} value={draft}
              onChange={event => setDraft(event.target.value)} />
          </label>
          <button disabled={!draft.trim()} className={control}>解锁</button>
          {auth.token && <span role="alert" className="text-rose-700">令牌无效或已失效，请重新输入。</span>}
        </form>
      ) : query.isError ? (
        <p role="alert" className="text-xs text-rose-700">校准底稿加载失败 <button className={control} onClick={() => query.refetch()}>重试</button></p>
      ) : query.isPending ? <p role="status" className="text-xs">正在验证管理者权限…</p> : profile ? (
        <>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <label className="grow">成员（按工号）
              <select className={control + ' ml-2 max-w-full'} value={profile.user_id} onChange={event => setSelected(Number(event.target.value))}>
                {profiles.map(row => <option key={row.user_id} value={row.user_id}>{row.employee_id} · {row.name}</option>)}
              </select>
            </label>
            <ExportActions key={JSON.stringify([session, params, profile.user_id])} userId={profile.user_id}
              params={params} token={auth.token} onDenied={() => changeAccess()} />
          </div>
          <Dimensions profile={profile} />
        </>
      ) : <p role="status" className="text-xs">当前范围暂无成员</p>}
    </Section>
  );
}
