import { useState } from 'react';
import {
  AlertTriangle,
  Bot,
  Check,
  Copy,
  FileText,
  PlugZap,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Terminal,
} from 'lucide-react';
import {
  useAcpStatus,
  useAiReports,
  useGenerateAiReport,
  useWorkbenchSummary,
} from '../api/hooks';
import type {
  AiReportResponse,
  AiReportType,
  ReportStatus,
} from '../api/types';

const REPORT_TYPES: Array<{ value: AiReportType; label: string; desc: string }> = [
  { value: 'daily', label: '站会日报', desc: '当日真实流转、阻塞与 UAT 支持' },
  { value: 'weekly', label: '周期周报', desc: '近 7 天真实增量、版本风险与复盘' },
  { value: 'monthly', label: '月度总结', desc: '近 30 天吞吐变化与协同复盘' },
];

const REPORT_STATUS_BADGE: Record<ReportStatus, { label: string; cls: string }> = {
  completed: { label: 'ACP 润色完成', cls: 'bg-emerald-50 text-emerald-800 ring-emerald-200' },
  template_only: { label: '确定性模板版', cls: 'bg-sky-50 text-sky-800 ring-sky-200' },
  rejected_ethics: { label: '反异化拦截回退', cls: 'bg-rose-50 text-rose-800 ring-rose-200' },
  cancelled: { label: 'ACP 已取消（模板兜底）', cls: 'bg-amber-50 text-amber-800 ring-amber-200' },
  failed: { label: 'ACP 失败（模板兜底）', cls: 'bg-rose-50 text-rose-800 ring-rose-200' },
};

export function AiAssistantPage() {
  const acpStatusQuery = useAcpStatus();
  const summaryQuery = useWorkbenchSummary();
  const reportsQuery = useAiReports();

  const reportMut = useGenerateAiReport();

  // Report generator UI state
  const [reportType, setReportType] = useState<AiReportType>('weekly');
  const [reportVersionId, setReportVersionId] = useState<string>('');
  const [dateFrom, setDateFrom] = useState<string>('');
  const [dateTo, setDateTo] = useState<string>('');
  const [includeUat, setIncludeUat] = useState<boolean>(true);
  const [useAiPolish, setUseAiPolish] = useState<boolean>(true);
  const [focusNotes, setFocusNotes] = useState<string>('');
  const [activeReport, setActiveReport] = useState<AiReportResponse | null>(null);
  const [copied, setCopied] = useState<boolean>(false);

  const displayedReport = activeReport ?? reportsQuery.data?.[0] ?? null;

  const handleGenerateReport = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const created = await reportMut.mutateAsync({
        report_type: reportType,
        version_id: reportVersionId ? Number(reportVersionId) : null,
        date_from: dateFrom || null,
        date_to: dateTo || null,
        include_uat_support: includeUat,
        use_ai_polish: useAiPolish,
        focus_notes: focusNotes.trim(),
      });
      setActiveReport(created);
    } catch {
      // Handled via reportMut.isError
    }
  };

  const handleCopyMarkdown = async () => {
    if (!displayedReport || !['completed', 'template_only'].includes(displayedReport.status)) return;
    try {
      await navigator.clipboard?.writeText(displayedReport.content_markdown);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard unavailable in headless/insecure context
    }
  };

  const acp = acpStatusQuery.data;

  return (
    <div className="space-y-5">
      {/* Top ACP Connection Banner */}
      <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <Bot className="h-5 w-5 text-slate-900" aria-hidden="true" />
              <h1 className="text-sm font-semibold text-slate-900">
                AI 报告中心 · OpenCode ACP
              </h1>
              <span
                className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-medium ${
                  acp?.reachable
                    ? 'bg-emerald-50 text-emerald-800 ring-1 ring-emerald-200'
                    : 'bg-amber-50 text-amber-800 ring-1 ring-amber-200'
                }`}
              >
                <PlugZap className="h-3 w-3" aria-hidden="true" />
                {acp
                  ? `${acp.mode} · ${acp.reachable ? 'ACP 就绪' : '未连接'}`
                  : '检测 ACP 状态中…'}
              </span>
            </div>

            <p className="text-xs text-slate-600">
              {acp?.message ??
                '通过标准 ACP (Agent Client Protocol, JSON-RPC 2.0 over stdio) 在独立沙箱目录对接本地 OpenCode。'}
            </p>

            <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-500">
              <span>协议版本：ACP v{acp?.protocol_version ?? 1}</span>
              <span>
                Agent：<strong>{acp?.agent_name ?? 'opencode'}</strong> {acp?.agent_version ?? ''}
              </span>
              <span className="inline-flex items-center gap-1">
                <Terminal className="h-3 w-3" aria-hidden="true" />
                Windows 诊断：<code className="rounded bg-slate-100 px-1">deveff.bat acp-check</code>{' '}
                / <code className="rounded bg-slate-100 px-1">bash scripts/deveff.sh acp-check</code>
              </span>
            </div>
          </div>

          <button
            type="button"
            onClick={() => acpStatusQuery.refetch()}
            disabled={acpStatusQuery.isFetching}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${acpStatusQuery.isFetching ? 'animate-spin' : ''}`}
              aria-hidden="true"
            />
            <span>检测 ACP 握手</span>
          </button>
        </div>
      </section>

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-2">
        {/* Card 2: Period-True Deterministic Template + Optional ACP Polish Reports */}
        <section className="flex flex-col rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="border-b border-slate-100 pb-3">
            <h2 className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
              <FileText className="h-4 w-4 text-emerald-600" aria-hidden="true" />
              <span>日报、周报与月报</span>
            </h2>
            <p className="mt-0.5 text-xs text-slate-500">
              报告采用北京时间周期发生增量与生成时刻风险快照，并显示团队并行未发布月版本数。
            </p>
          </div>

          <form onSubmit={handleGenerateReport} className="mt-4 space-y-3">
            <div className="grid grid-cols-3 gap-2">
              {REPORT_TYPES.map((rt) => (
                <button
                  key={rt.value}
                  type="button"
                  onClick={() => setReportType(rt.value)}
                  aria-pressed={reportType === rt.value}
                  className={`rounded-lg border p-2.5 text-left transition ${
                    reportType === rt.value
                      ? 'border-slate-900 bg-slate-900 text-white'
                      : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
                  }`}
                >
                  <div className="text-xs font-semibold">{rt.label}</div>
                  <div className="mt-0.5 text-[10px] opacity-80">{rt.desc}</div>
                </button>
              ))}
            </div>

            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              <label className="block space-y-1 text-xs">
                <span className="font-medium text-slate-700">聚焦版本（可选）</span>
                <select
                  value={reportVersionId}
                  onChange={(e) => setReportVersionId(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                >
                  <option value="">全部并行未发布版本</option>
                  {(summaryQuery.data?.unreleased_versions ?? []).map((v) => (
                    <option key={v.id} value={v.id}>
                      {v.code} · {v.name}
                    </option>
                  ))}
                </select>
              </label>

              <label className="block space-y-1 text-xs">
                <span className="font-medium text-slate-700">补充关注重点（可选）</span>
                <input
                  type="text"
                  value={focusNotes}
                  onChange={(e) => setFocusNotes(e.target.value)}
                  placeholder="例如：重点说明 v2.14 封板阻塞与风险"
                  className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                />
              </label>
            </div>

            <div className="grid grid-cols-2 gap-2.5">
              <label className="block space-y-1 text-xs">
                <span className="font-medium text-slate-700">统计起日（可选）</span>
                <input
                  type="date"
                  value={dateFrom}
                  onChange={(e) => setDateFrom(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                />
              </label>
              <label className="block space-y-1 text-xs">
                <span className="font-medium text-slate-700">统计止日（可选）</span>
                <input
                  type="date"
                  value={dateTo}
                  onChange={(e) => setDateTo(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                />
              </label>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-3">
                <label className="inline-flex items-center gap-1.5 text-xs text-slate-700">
                  <input
                    type="checkbox"
                    checked={includeUat}
                    onChange={(e) => setIncludeUat(e.target.checked)}
                    className="rounded border-slate-300"
                  />
                  <span>包含 UAT 支持汇总</span>
                </label>
                <label className="inline-flex items-center gap-1.5 text-xs text-slate-700">
                  <input
                    type="checkbox"
                    checked={useAiPolish}
                    onChange={(e) => setUseAiPolish(e.target.checked)}
                    className="rounded border-slate-300"
                  />
                  <span>由 OpenCode 润色</span>
                </label>
              </div>

              <button
                type="submit"
                disabled={reportMut.isPending}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-700 px-4 py-2 text-xs font-medium text-white hover:bg-emerald-800 disabled:opacity-60"
              >
                <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                <span>
                  {reportMut.isPending
                    ? '生成中…'
                    : useAiPolish
                      ? '生成模板并由 ACP 润色'
                      : '生成确定性模板报告'}
                </span>
              </button>
            </div>

            <div className="flex items-center gap-1.5 rounded-lg bg-emerald-50/70 px-3 py-1.5 text-[11px] text-emerald-900">
              <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-emerald-700" aria-hidden="true" />
              <span>反异化保护：上下文剥离个人姓名且服务端执行合规校验，严禁个人效能排名或末位点名。</span>
            </div>

            {reportMut.isError && (
              <div role="alert" className="rounded-lg bg-rose-50 p-2.5 text-xs text-rose-800">
                生成失败：{reportMut.error.message}
              </div>
            )}
          </form>

          {/* Generated Report Output + History */}
          {displayedReport && (
            <div className="mt-4 space-y-2 border-t border-slate-200 pt-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs font-semibold text-slate-900">
                    {displayedReport.title}
                  </span>
                  <span
                    className={`rounded-md px-1.5 py-0.5 text-[10px] font-medium ring-1 ${
                      REPORT_STATUS_BADGE[displayedReport.status]?.cls ??
                      'bg-slate-100 text-slate-700 ring-slate-200'
                    }`}
                  >
                    {REPORT_STATUS_BADGE[displayedReport.status]?.label ?? displayedReport.status}
                  </span>
                </div>
                <button
                  type="button"
                  disabled={!['completed', 'template_only'].includes(displayedReport.status)}
                  onClick={handleCopyMarkdown}
                  className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {copied ? (
                    <>
                      <Check className="h-3 w-3 text-emerald-600" aria-hidden="true" />
                      <span>已复制 Markdown</span>
                    </>
                  ) : (
                    <>
                      <Copy className="h-3 w-3" aria-hidden="true" />
                      <span>复制 Markdown</span>
                    </>
                  )}
                </button>
              </div>

              {displayedReport.error_message && (
                <div
                  role="alert"
                  className="flex items-start gap-1.5 rounded-lg border border-amber-200 bg-amber-50 p-2 text-[11px] text-amber-900"
                >
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600" aria-hidden="true" />
                  <span>{displayedReport.error_message}</span>
                </div>
              )}

              <pre className="max-h-80 overflow-y-auto whitespace-pre-wrap rounded-lg border border-slate-200 bg-slate-50 p-3 font-sans text-xs leading-relaxed text-slate-800">
                {displayedReport.content_markdown}
              </pre>
            </div>
          )}

          {(reportsQuery.data?.length ?? 0) > 1 && (
            <div className="mt-3 border-t border-slate-100 pt-3">
              <div className="mb-1.5 text-[11px] font-medium text-slate-500">历史报告</div>
              <div className="flex flex-wrap gap-1.5">
                {reportsQuery.data?.slice(0, 6).map((rep) => (
                  <button
                    key={rep.id}
                    type="button"
                    onClick={() => setActiveReport(rep)}
                    className={`rounded-md border px-2 py-1 text-[11px] ${
                      displayedReport?.id === rep.id
                        ? 'border-slate-900 bg-slate-900 text-white'
                        : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
                    }`}
                  >
                    {rep.title}
                  </button>
                ))}
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
