import { useState, type FormEvent } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Eye, EyeOff } from 'lucide-react';
import { api } from '../api/client';
import type { Account, AccountRole, SessionAccount } from '../api/types';

const field = 'w-full rounded-md border border-control bg-white px-3 py-2 text-sm';
const primary = 'rounded-md bg-action hover:bg-action-hover active:bg-action-pressed px-3 py-2 text-sm font-medium text-white disabled:opacity-50';
const secondary = 'rounded-md border border-control bg-white px-3 py-2 text-sm';
const panel = 'space-y-4 rounded-xl border border-edge bg-white p-5';

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : '操作失败，请重试';
}

function PasswordInput({ label, value, onChange, current = false, optional = false }: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  current?: boolean;
  optional?: boolean;
}) {
  const [visible, setVisible] = useState(false);
  const reveal = visible && Boolean(value);
  const Icon = reveal ? EyeOff : Eye;
  return (
    <div>
      <label className="block space-y-1 text-sm">
        <span>{label}</span>
        <input className={field + ' pr-10'} type={reveal ? 'text' : 'password'}
          autoComplete={current ? 'current-password' : 'new-password'}
          minLength={current ? undefined : 8} maxLength={256} required={!optional}
          value={value} onChange={event => {
            onChange(event.target.value);
            if (!event.target.value) setVisible(false);
          }} />
      </label>
      <div className="relative">
        <button type="button" className="absolute -top-9 right-1 rounded p-2 text-ink-muted disabled:opacity-40"
          aria-label={`${reveal ? '隐藏' : '显示'}${label}`} disabled={!value}
          onClick={() => setVisible(!visible)}>
          <Icon size={16} aria-hidden />
        </button>
      </div>
    </div>
  );
}

export function LoginForm({ login }: {
  login: (username: string, password: string) => Promise<void>;
}) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  async function submit(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    setError('');
    try {
      await login(username, password);
    } catch (issue) {
      setError(errorMessage(issue));
    } finally {
      setPassword('');
      setPending(false);
    }
  }

  return (
    <main className="grid min-h-screen place-items-center bg-slate-50 p-4 text-ink">
      <form aria-label="工作台登录" className={panel + ' w-full max-w-sm'} onSubmit={submit}>
        <div>
          <h1 className="text-xl font-semibold">DevEff Manager</h1>
          <p className="mt-1 text-sm text-ink-muted">登录研发工作台</p>
        </div>
        <label className="block space-y-1 text-sm">
          <span>用户名</span>
          <input className={field} autoComplete="username" required maxLength={64}
            value={username} onChange={event => setUsername(event.target.value)} />
        </label>
        <PasswordInput label="密码" value={password} onChange={setPassword} current />
        {error && <p role="alert" className="text-sm text-risk-ink">{error}</p>}
        <button className={primary + ' w-full'} disabled={pending}>{pending ? '登录中…' : '登录'}</button>
      </form>
    </main>
  );
}

export function ChangePasswordForm({ changePassword, onCancel }: {
  changePassword: (current: string, password: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [current, setCurrent] = useState('');
  const [password, setPassword] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');

  async function submit(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    setError('');
    try {
      await changePassword(current, password);
    } catch (issue) {
      setError(errorMessage(issue));
    } finally {
      setCurrent('');
      setPassword('');
      setPending(false);
    }
  }

  return (
    <form aria-label="修改本人密码" className={panel + ' max-w-md'} onSubmit={submit}>
      <h1 className="text-lg font-semibold">修改本人密码</h1>
      <PasswordInput label="当前密码" current value={current} onChange={setCurrent} />
      <PasswordInput label="新密码" value={password} onChange={setPassword} />
      <p className="text-xs text-ink-muted">新密码至少 8 个字符。保存后请重新登录。</p>
      {error && <p role="alert" className="text-sm text-risk-ink">{error}</p>}
      <div className="flex gap-2">
        <button className={primary} disabled={pending}>保存密码</button>
        <button type="button" className={secondary} onClick={onCancel} disabled={pending}>取消</button>
      </div>
    </form>
  );
}

function AccountEditor({ account, onSaved, onCancel }: {
  account?: Account;
  onSaved: (saved: Account, changed: boolean) => Promise<void>;
  onCancel: () => void;
}) {
  const [username, setUsername] = useState(account?.username ?? '');
  const [role, setRole] = useState<AccountRole>(account?.role ?? 'member');
  const [active, setActive] = useState(account?.is_active ?? true);
  const [password, setPassword] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');

  async function submit(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    setError('');
    try {
      if (!account) {
        await onSaved(await api.createAccount({ username, role, password }), false);
        return;
      }
      const changes = {
        ...(role !== account.role ? { role } : {}),
        ...(active !== account.is_active ? { is_active: active } : {}),
        ...(password ? { password } : {}),
      };
      if (Object.keys(changes).length === 0) {
        await onSaved(account, false);
        return;
      }
      await onSaved(await api.patchAccount(account.id, changes), true);
    } catch (issue) {
      setError(errorMessage(issue));
    } finally {
      setPending(false);
    }
  }

  return (
    <form className={panel + ' max-w-md'} onSubmit={submit}>
      <h2 className="font-semibold">{account ? `编辑 ${account.username}` : '创建账号'}</h2>
      {!account && (
        <label className="block space-y-1 text-sm">
          <span>用户名</span>
          <input className={field} autoComplete="off" required maxLength={64}
            value={username} onChange={event => setUsername(event.target.value)} />
        </label>
      )}
      <label className="block space-y-1 text-sm">
        <span>角色</span>
        <select className={field} value={role} onChange={event => setRole(event.target.value as AccountRole)}>
          <option value="member">成员</option>
          <option value="manager">管理员</option>
        </select>
      </label>
      {account && (
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={active} onChange={event => setActive(event.target.checked)} />
          启用账号
        </label>
      )}
      <PasswordInput label={account ? '重设密码（选填）' : '初始密码'} value={password}
        onChange={setPassword} optional={Boolean(account)} />
      {error && <p role="alert" className="text-sm text-risk-ink">{error}</p>}
      <div className="flex gap-2">
        <button className={primary} disabled={pending}>保存账号</button>
        <button type="button" className={secondary} disabled={pending} onClick={onCancel}>取消</button>
      </div>
    </form>
  );
}

export function AccountsPage({ viewer, onViewerChanged }: {
  viewer: SessionAccount;
  onViewerChanged: () => void;
}) {
  const client = useQueryClient();
  const accounts = useQuery({ queryKey: ['accounts'], queryFn: api.listAccounts });
  const [editor, setEditor] = useState<Account | 'new'>();
  return (
    <section className="space-y-4">
      <div className="flex items-center justify-between gap-2">
        <h1 className="text-lg font-semibold">账号管理</h1>
        <button type="button" className={primary} onClick={() => setEditor('new')}>新建账号</button>
      </div>
      {editor && (
        <AccountEditor key={editor === 'new' ? 'new' : editor.id}
          account={editor === 'new' ? undefined : editor}
          onCancel={() => setEditor(undefined)}
          onSaved={async (saved, changed) => {
            setEditor(undefined);
            if (viewer.id === saved.id && changed) onViewerChanged();
            else await client.invalidateQueries({ queryKey: ['accounts'] });
          }} />
      )}
      {accounts.isPending && <p role="status">正在加载账号…</p>}
      {accounts.isError && <p role="alert">无法读取账号列表。</p>}
      {accounts.data && (
        <div className="overflow-auto rounded-xl border border-edge bg-white">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-100">
              <tr>{['用户名', '角色', '状态', '操作'].map(label => <th key={label} className="p-3">{label}</th>)}</tr>
            </thead>
            <tbody>
              {accounts.data.map(account => (
                <tr key={account.id} className="border-t border-slate-100">
                  <td className="p-3">{account.username}</td>
                  <td className="p-3">{account.role === 'manager' ? '管理员' : '成员'}</td>
                  <td className="p-3">{account.is_active ? '启用' : '停用'}</td>
                  <td className="p-3">
                    <button type="button" className={secondary} onClick={() => setEditor(account)}
                      aria-label={`编辑账号 ${account.username}`}>编辑</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
