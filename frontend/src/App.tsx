import { useCallback, useEffect, useRef, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BarChart3, KanbanSquare, Settings, UserRound } from 'lucide-react';
import { api, ApiError, listenForSessionRejection, resetBusinessRequests } from './api/client';
import type { SessionAccount } from './api/types';
import { AccountsPage, ChangePasswordForm, LoginForm } from './components/AccountForms';
import { InsightsPage } from './pages/InsightsPage';
import { WorkbenchPage } from './pages/WorkbenchPage';

type ActiveView = 'workbench' | 'insights' | 'accounts' | 'password';
type Workspace = { account: SessionAccount; client: QueryClient };

function Dashboard({ account, logout, changePassword, refresh }: {
  account: SessionAccount;
  logout: () => Promise<void>;
  changePassword: (current: string, password: string) => Promise<void>;
  refresh: () => void;
}) {
  const [view, setView] = useState<ActiveView>('workbench');
  const [logoutError, setLogoutError] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const manager = account.role === 'manager';
  const nav = [
    { id: 'workbench', icon: KanbanSquare, label: '视图 A · 管理与排期工作台' },
    { id: 'insights', icon: BarChart3, label: '视图 B · 效能与质量驾驶舱' },
    ...(manager ? [{ id: 'accounts', icon: Settings, label: '账号管理' }] : []),
  ] as const;

  async function signOut() {
    setLeaving(true);
    setLogoutError(false);
    try {
      await logout();
    } catch {
      setLogoutError(true);
    } finally {
      setLeaving(false);
    }
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <span className="text-sm font-semibold">DevEff Manager</span>
          <nav aria-label="主视图导航" className="flex flex-wrap items-center gap-1 rounded-lg bg-slate-100 p-1">
            {nav.map(({ id, icon: Icon, label }) => (
              <button key={id} type="button" aria-current={view === id ? 'page' : undefined}
                onClick={() => setView(id as ActiveView)}
                className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium ${view === id ? 'bg-white shadow-xs' : 'text-slate-600'}`}>
                <Icon className="h-3.5 w-3.5" aria-hidden />
                {label}
              </button>
            ))}
          </nav>
          <details className="relative">
            <summary aria-label="个人菜单" className="flex cursor-pointer items-center gap-1.5 rounded-md border border-slate-200 px-3 py-1.5 text-sm">
              <UserRound size={14} aria-hidden />
              {account.username} · {manager ? '管理员' : '成员'}
            </summary>
            <div className="absolute right-0 mt-1 grid min-w-32 gap-1 rounded-md border border-slate-200 bg-white p-2 text-left text-sm shadow-md">
              <button type="button" onClick={event => {
                event.currentTarget.closest('details')?.removeAttribute('open');
                setView('password');
              }}>修改密码</button>
              <button type="button" disabled={leaving} onClick={signOut}>退出登录</button>
            </div>
          </details>
        </div>
      </header>
      <main className="mx-auto max-w-[1440px] px-4 py-5 sm:px-6">
        {logoutError && <p role="alert">退出失败，请重试。</p>}
        {view === 'workbench' && <WorkbenchPage manager={manager} />}
        {view === 'insights' && <InsightsPage manager={manager} />}
        {view === 'accounts' && manager && <AccountsPage viewer={account} onViewerChanged={refresh} />}
        {view === 'password' && <ChangePasswordForm changePassword={changePassword} onCancel={() => setView('workbench')} />}
      </main>
    </div>
  );
}

export function App() {
  const current = useRef<Workspace | null>(undefined);
  const [workspace, setWorkspace] = useState<Workspace | null>();
  const [unavailable, setUnavailable] = useState(false);
  const verifier = useRef<AbortController | null>(null);
  const changingSession = useRef(false);

  const updateWorkspace = useCallback((account: SessionAccount | null | undefined, force = false) => {
    const old = current.current;
    if (account && old?.account.id === account.id && old.account.role === account.role && !force) {
      return;
    }
    resetBusinessRequests();
    if (old) {
      void old.client.cancelQueries();
      old.client.clear();
    }
    const next = account ? {
      account,
      client: new QueryClient({
        defaultOptions: { queries: { staleTime: 10_000, retry: false, refetchOnWindowFocus: false } },
      }),
    } : account;
    current.current = next;
    setWorkspace(next);
  }, []);

  const verify = useCallback(async (discardWorkspace = false) => {
    if (discardWorkspace) {
      updateWorkspace(undefined);
      setUnavailable(false);
    }
    if (changingSession.current) return;
    // A later focus or rejection may reflect a different browser session.
    verifier.current?.abort();
    const controller = new AbortController();
    verifier.current = controller;
    try {
      const account = await api.me(controller.signal);
      if (verifier.current !== controller) return;
      setUnavailable(false);
      updateWorkspace(account);
    } catch (error) {
      if (verifier.current !== controller) return;
      updateWorkspace(null);
      setUnavailable(!(error instanceof ApiError && error.status === 401));
    } finally {
      if (verifier.current === controller) verifier.current = null;
    }
  }, [updateWorkspace]);

  useEffect(() => {
    void verify();
    const unsubscribe = listenForSessionRejection(() => { void verify(true); });
    const onFocus = () => { void verify(); };
    const onVisibility = () => {
      if (document.visibilityState === 'visible') onFocus();
    };
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      verifier.current?.abort();
      verifier.current = null;
      unsubscribe();
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [verify]);

  async function changeSession(action: () => Promise<SessionAccount | null>) {
    if (changingSession.current) return;
    changingSession.current = true;
    verifier.current?.abort();
    verifier.current = null;
    try {
      const account = await action();
      updateWorkspace(account, true);
    } finally {
      changingSession.current = false;
      if (current.current === undefined) void verify();
    }
  }

  if (unavailable) {
    return <main className="p-6 text-sm"><p role="alert">无法核对工作台会话。</p>
      <button className="mt-2 underline" onClick={() => void verify()}>重新连接</button></main>;
  }
  if (workspace === undefined) return <p role="status" className="p-6">正在核对工作台会话…</p>;
  if (!workspace) return <LoginForm login={(username, password) => changeSession(() => api.login(username, password))} />;
  return (
    <QueryClientProvider client={workspace.client}>
      <Dashboard key={`${workspace.account.id}-${workspace.account.role}`} account={workspace.account}
        refresh={() => { void verify(true); }}
        logout={() => changeSession(async () => {
          try {
            await api.logout();
          } catch (error) {
            if (!(error instanceof ApiError && error.status === 401)) throw error;
          }
          return null;
        })}
        changePassword={(current, password) => changeSession(async () => {
          try {
            await api.changePassword(current, password);
          } catch (error) {
            if (!(error instanceof ApiError && error.status === 401)) throw error;
          }
          return null;
        })} />
    </QueryClientProvider>
  );
}

export default App;
