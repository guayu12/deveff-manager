import { useState } from 'react';
import { useDevExSummary, useSubmitDevExPulse } from '../../api/hooks';
import type { DevExDimensionSummary } from '../../api/types';
import { WorkbenchDialog } from '../WorkbenchDialog';
import { Bar, Section, SubTitle } from './InsightsUi';

const scores = [1, 2, 3, 4, 5];
const primary = 'rounded-md bg-slate-800 px-3 py-1.5 text-xs text-white hover:bg-slate-700 disabled:opacity-50';

function FeedbackDialog({ dimensions, close, submitted }: {
  dimensions: DevExDimensionSummary[];
  close: () => void;
  submitted: (quarter: string) => void;
}) {
  const mutation = useSubmitDevExPulse();
  return (
    <WorkbenchDialog title="匿名提交本季反馈" onClose={close} closeDisabled={mutation.isPending}>
      <p className="rounded-lg bg-teal-50 p-3 text-sm text-teal-900">
        问卷不记录用户、IP 或提交时刻，仅保留北京日期。建议会原文展示，请勿填写姓名、工号或其他可识别信息。
      </p>
      <form aria-label="本季研发体验反馈" autoComplete="off" className="space-y-4 text-sm" onSubmit={event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        const items = dimensions.map(({ dimension }) => ({
          dimension, score: Number(form.get(dimension)),
          comment: String(form.get(dimension + '-comment') ?? '').trim() || null,
        }));
        // Let the server resolve the current Beijing quarter even when viewing past results.
        mutation.mutate({ items }, { onSuccess: result => submitted(result.quarter) });
      }}>
        <p className="text-xs text-slate-600">请为每项评分。1 分表示体验很差，5 分表示体验很好。</p>
        {dimensions.map(({ dimension, label }) => (
          <fieldset key={dimension} disabled={mutation.isPending} className="space-y-2">
            <legend className="font-medium">{label}</legend>
            <div className="flex gap-1">
              {scores.map(score => (
                <label key={score} className="flex flex-1 cursor-pointer items-center justify-center gap-1 rounded-md border border-slate-200 py-2 text-xs has-checked:border-teal-600 has-checked:bg-teal-50">
                  <input type="radio" name={dimension} value={score} required className="accent-teal-700" />{score} 分
                </label>
              ))}
            </div>
            <textarea name={dimension + '-comment'} maxLength={500} rows={2} aria-label={label + '建议（选填）'}
              placeholder="建议（选填，最多 500 字）" className="w-full rounded-md border border-slate-300 p-2 text-xs" />
          </fieldset>
        ))}
        {mutation.error && <p role="alert" className="text-rose-700">未能确认提交结果，请检查连接及反馈内容。</p>}
        <button className={primary} disabled={mutation.isPending}>{mutation.isPending ? '正在提交…' : '确认匿名提交'}</button>
      </form>
    </WorkbenchDialog>
  );
}

function DimensionCard({ row, minimum }: { row: DevExDimensionSummary; minimum: number }) {
  const { label, response_count: count, score_distribution: distribution } = row;
  return (
    <article className="min-w-0 space-y-3 rounded-lg border border-slate-200 p-3 text-xs leading-5 text-slate-600">
      <SubTitle>{label}</SubTitle>
      {!row.meets_threshold || count < minimum || row.avg_score === null || !distribution ? (
        <>
          <progress aria-label={label + '反馈收集进度'} className="block h-2 w-full accent-teal-600" max={minimum} value={count} />
          <p>已收集 {count} / {minimum} 份，达到 {minimum} 份后展示匿名均值与建议（小样本隐私保护）</p>
        </>
      ) : (
        <>
          <p>均值 <strong className="text-lg text-slate-900">{row.avg_score.toFixed(2)}</strong> / 5 · {count} 份反馈</p>
          {scores.map(score => (
            <div key={score} className="flex items-center gap-2 whitespace-nowrap tabular-nums">
              <span>{score} 分</span>
              <Bar ratio={distribution[score] / count} label={score + ' 分 ' + distribution[score] + ' 份'} className="bg-teal-600" />
              <span>{distribution[score]} 份</span>
            </div>
          ))}
          <p className="border-t border-slate-100 pt-2 font-medium">匿名建议</p>
          <ul className="space-y-1">
            {row.comments.map((comment, i) => <li key={i} className="whitespace-pre-wrap rounded bg-slate-50 p-2 wrap-anywhere">{comment}</li>)}
          </ul>
          {!row.comments.length && <p>暂无建议</p>}
        </>
      )}
    </article>
  );
}

export function DevExPulseSection() {
  const [quarter, setQuarter] = useState<string>();
  const [dialog, setDialog] = useState(false);
  const [message, setMessage] = useState('');
  const query = useDevExSummary(quarter);
  const data = query.data;
  return (
    <Section id="devex-title" title="季度匿名 DevEx 脉搏调查" hint="仅按北京时间季度汇总，不受顶部周期或版本筛选影响。">
      {message && <p role="status" className="text-xs text-teal-800">{message}</p>}
      {query.isPending && <p role="status" className="text-xs">正在加载本季度反馈…</p>}
      {query.error && <p role="alert" className="text-xs text-rose-700">反馈摘要加载失败 <button onClick={() => query.refetch()}>重试</button></p>}
      {data && (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label className="text-xs">反馈季度
              <select value={data.quarter} className="ml-2 rounded-md border border-slate-300 bg-white px-2 py-1.5"
                onChange={event => { setQuarter(event.target.value); setMessage(''); }}>
                {data.available_quarters.map(q => <option key={q}>{q}</option>)}
              </select>
            </label>
            <button onClick={() => { setDialog(true); setMessage(''); }} className={primary}>匿名提交本季反馈</button>
          </div>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {data.dimensions.map(row => <DimensionCard key={row.dimension} row={row} minimum={data.min_anonymous_responses} />)}
          </div>
          {dialog && <FeedbackDialog dimensions={data.dimensions} close={() => setDialog(false)} submitted={q => {
            setDialog(false);
            setQuarter(undefined);
            setMessage(q + ' 匿名反馈已提交');
          }} />}
        </>
      )}
    </Section>
  );
}
