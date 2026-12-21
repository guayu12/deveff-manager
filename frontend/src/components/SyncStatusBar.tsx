import { useState } from 'react';
import { AlertTriangle, CheckCircle2, Database, RefreshCw, ShieldAlert, Terminal } from 'lucide-react';
import type { SyncStatusResponse, TriggerableSyncMode } from '../api/types';

interface SyncStatusBarProps {
  syncStatus?: SyncStatusResponse;
  isLoading: boolean;
  isSyncing: boolean;
  syncError: string | null;
  onTriggerSync: (mode: TriggerableSyncMode, includeFinished?: boolean) => void;
  pendingCount?: number;
  onOpenQueue: () => void;
}

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '尚未同步';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).format(date);
}

export function SyncStatusBar({
  syncStatus,
  isLoading,
  isSyncing,
  syncError,
  onTriggerSync,
  pendingCount,
  onOpenQueue,
}: SyncStatusBarProps) {
  const [completedScope, setCompletedScope] = useState('configured');
  const includeFinished = completedScope === 'configured' ? undefined : completedScope === 'included';
  const latest = syncStatus?.latest_run;
  const authRequired = Boolean(syncStatus?.auth_required);
  const allowMock = Boolean(syncStatus?.allow_mock_write);
  const configured = syncStatus?.selector?.include_completed;
  const configuredLabel = configured == null
    ? '按配置（默认：仅未完成）'
    : configured ? '按配置（当前：包含已完成）' : '按配置（当前：仅未完成）';
  const configFile = syncStatus?.selector?.file;

  return (
    <section aria-label="神兵采集同步状态" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-xs">
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <div className="flex items-center gap-2 font-medium text-slate-800">
            {authRequired ? (
              <ShieldAlert className="h-4 w-4 text-rose-600" aria-hidden="true" />
            ) : latest?.status === 'success' ? (
              <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-hidden="true" />
            ) : latest?.status === 'partial' || latest?.status === 'empty' ? (
              <AlertTriangle className="h-4 w-4 text-amber-600" aria-hidden="true" />
            ) : (
              <Database className="h-4 w-4 text-slate-500" aria-hidden="true" />
            )}
            <span>神兵 MCP 采集状态</span>
          </div>

          <span className="hidden h-4 w-px bg-slate-200 sm:inline-block" aria-hidden="true" />

          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600 tabular-nums">
            <span>
              数据截至：
              <strong className="font-medium text-slate-900">
                {isLoading ? '加载中…' : formatDateTime(latest?.finished_at ?? latest?.started_at)}
              </strong>
            </span>
            {latest && (
              <>
                <span>
                  来源：
                  <code className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-700">
                    {latest.mode === 'mock' || latest.mode === 'playwright_mcp' ? latest.mode : '历史同步模式'}
                  </code>
                </span>
                <span>
                  {latest.mode === 'mock'
                    ? <span>演示需求 <strong>{latest.total_fetched}</strong> 条</span>
                    : <span>神兵镜像账本已更新 <strong>{latest.created_count + latest.updated_count}</strong> 条</span>}
                  {latest.unmapped_count > 0 && (
                    <span className="ml-1.5 rounded bg-amber-100 px-1.5 py-0.5 font-medium text-amber-900">
                      阶段待映射 {latest.unmapped_count}
                    </span>
                  )}
                  {latest.reopen_detected_count > 0 && (
                    <span className="ml-1.5 rounded bg-rose-50 px-1.5 py-0.5 font-medium text-rose-700">
                      观测打回 +{latest.reopen_detected_count}
                    </span>
                  )}
                </span>
              </>
            )}
            {syncStatus?.selector && (
              <span>{syncStatus.selector.file} · {syncStatus.selector.strategy ?? '策略未配置'}
                {syncStatus.selector.project_id && ` · 项目 ${syncStatus.selector.project_id}`}
              </span>
            )}
            {syncStatus && (
              <span>
                浏览器接入：
                <code className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-700">
                  {syncStatus.mcp_mode === 'extension'
                    ? 'extension (复用日常 Chrome)'
                    : syncStatus.mcp_mode}
                </code>
              </span>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button type="button" onClick={onOpenQueue}
            className={`rounded-lg border px-3 py-1.5 text-xs font-medium ${pendingCount ? 'border-amber-300 bg-amber-100 text-amber-950' : 'border-slate-300 text-slate-700'}`}>
            待合并确认{pendingCount === undefined ? '' : `（${pendingCount}）`}
          </button>
          <label className="inline-flex items-center gap-1.5 text-xs text-slate-700">
            完成项范围
            <select value={completedScope} onChange={(event) => setCompletedScope(event.target.value)}
              title={configFile
                ? `默认值来自 ${configFile} 的 api_fetch.include_completed`
                : '配置键 api_fetch.include_completed 未提供有效值时仅同步未完成项'}>
              <option value="configured">{configuredLabel}</option>
              <option value="included">包含已完成</option>
              <option value="excluded">仅未完成</option>
            </select>
          </label>
          {allowMock && (
            <button
              type="button"
              disabled={isSyncing}
              onClick={() => onTriggerSync('mock')}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Database className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{isSyncing ? '同步中…' : '载入 Mock（演示模式）'}</span>
            </button>
          )}
          <button
            type="button"
            disabled={isSyncing}
            onClick={() => onTriggerSync('playwright_mcp', includeFinished)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-60"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isSyncing ? 'animate-spin' : ''}`} aria-hidden="true" />
            <span>{isSyncing ? '正在同步…' : '同步神兵'}</span>
          </button>
        </div>
      </div>

      {authRequired && (
        <div
          role="alert"
          className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-rose-300 bg-rose-50 px-4 py-3 text-sm text-rose-900"
        >
          <div className="flex items-start gap-2.5">
            <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-rose-600" aria-hidden="true" />
            <div className="space-y-1">
              <p className="font-semibold">AUTH_REQUIRED · 内网神兵 SSO 登录态已失效</p>
              <p className="text-xs text-rose-800">
                {syncStatus?.auth_message ??
                  '采集器检测到页面跳转至企业 SSO 登录页，已立即中止同步。请在当前日常 Chrome 重新登录神兵，确认仅启用 1 个主力扩展后重试。'}
              </p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-rose-200 bg-white px-3 py-1.5 text-xs text-rose-900">
            <Terminal className="h-3.5 w-3.5 text-rose-600" aria-hidden="true" />
            <span>Windows CMD：</span>
            <code className="font-mono font-semibold">deveff.bat browser-login</code>
            <span className="text-rose-400">|</span>
            <span>Git Bash / macOS：</span>
            <code className="font-mono font-semibold">make browser-login</code>
          </div>
        </div>
      )}

      {(latest?.status === 'partial' || latest?.status === 'empty') && !authRequired && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl border border-amber-300 bg-amber-50 px-4 py-2.5 text-xs text-amber-900"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" aria-hidden="true" />
          <div>
            <span className="font-semibold">
              {latest.status === 'empty'
                ? '未提取到有效需求。'
                : '本次镜像同步部分完成，请核对未映射状态或分页。'}
            </span>
            <span>
              {latest.error_message ??
                '请检查登录态或页面筛选条件。'}
            </span>
          </div>
        </div>
      )}

      {latest?.status === 'failed' && !authRequired && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl border border-rose-300 bg-rose-50 px-4 py-2.5 text-xs text-rose-900"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" aria-hidden="true" />
          <div>
            <span className="font-semibold">上次采集失败（{latest.error_code ?? 'ERROR'}）：</span>
            <span>{latest.error_message ?? '请检查本地 @playwright/mcp 运行环境与选择器配置。'}</span>
          </div>
        </div>
      )}

      {syncError && (
        <div
          role="alert"
          className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-2 text-xs text-rose-800"
        >
          请求同步失败：{syncError}
        </div>
      )}
    </section>
  );
}
