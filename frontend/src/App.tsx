import { useState } from 'react';
import { BarChart3, Bot, KanbanSquare, ShieldCheck } from 'lucide-react';
import { AiAssistantPage } from './pages/AiAssistantPage';
import { InsightsPlaceholderPage } from './pages/InsightsPlaceholderPage';
import { WorkbenchPage } from './pages/WorkbenchPage';

type ActiveView = 'workbench' | 'ai' | 'insights';

export function App() {
  const [view, setView] = useState<ActiveView>('workbench');

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur-xs">
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-slate-900 text-xs font-bold text-white">
              DE
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-sm font-semibold tracking-tight text-slate-900">
                  DevEff Manager
                </span>
                <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">
                  Phase 1 Local MVP
                </span>
              </div>
              <p className="text-[11px] text-slate-500">
                六阶段研发协同 + UAT 支持 · SQLite WAL + MCP + OpenCode ACP
              </p>
            </div>
          </div>

          <nav aria-label="主视图导航" className="flex flex-wrap items-center gap-1 rounded-lg bg-slate-100 p-1">
            <button
              type="button"
              aria-current={view === 'workbench' ? 'page' : undefined}
              onClick={() => setView('workbench')}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition ${
                view === 'workbench'
                  ? 'bg-white text-slate-900 shadow-2xs'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              <KanbanSquare className="h-3.5 w-3.5" aria-hidden="true" />
              <span>视图 A · 管理与排期工作台</span>
            </button>
            <button
              type="button"
              aria-current={view === 'ai' ? 'page' : undefined}
              onClick={() => setView('ai')}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition ${
                view === 'ai'
                  ? 'bg-white text-slate-900 shadow-2xs'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              <Bot className="h-3.5 w-3.5" aria-hidden="true" />
              <span>AI 报告中心</span>
            </button>
            <button
              type="button"
              aria-current={view === 'insights' ? 'page' : undefined}
              onClick={() => setView('insights')}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition ${
                view === 'insights'
                  ? 'bg-white text-slate-900 shadow-2xs'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              <BarChart3 className="h-3.5 w-3.5" aria-hidden="true" />
              <span>视图 B · 效能与质量驾驶舱</span>
            </button>
          </nav>

          <div className="hidden items-center gap-1.5 text-[11px] text-slate-500 xl:flex">
            <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" aria-hidden="true" />
            <span>团队透明排期 · 无公开个人效能排行</span>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-[1440px] px-4 py-5 sm:px-6">
        {view === 'workbench' ? (
          <WorkbenchPage />
        ) : view === 'ai' ? (
          <AiAssistantPage />
        ) : (
          <InsightsPlaceholderPage />
        )}
      </main>
    </div>
  );
}

export default App;
