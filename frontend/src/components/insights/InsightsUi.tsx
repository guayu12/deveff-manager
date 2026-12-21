import type { ReactNode } from 'react';

export function Section({ id, title, hint, children }: {
  id: string;
  title: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
      <div>
        <h2 id={id} className="text-sm font-semibold text-slate-900">{title}</h2>
        {hint && <p className="mt-0.5 text-[11px] text-slate-500">{hint}</p>}
      </div>
      {children}
    </section>
  );
}

export function Kpi({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
      <div className="text-[11px] text-slate-500">{label}</div>
      <div className="mt-1 text-lg font-semibold text-slate-900">{value}</div>
      {sub && <div className="mt-0.5 text-[11px] text-slate-500">{sub}</div>}
    </div>
  );
}

export function SubTitle({ children }: { children: ReactNode }) {
  return <h3 className="text-xs font-semibold text-slate-700">{children}</h3>;
}

export function DataTable({ caption, head, children, empty }: {
  caption: string;
  head: ReactNode[];
  children: ReactNode;
  empty?: string;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-xs">
        <caption className="sr-only">{caption}</caption>
        <thead className="border-b border-slate-200 text-slate-500">
          <tr>{head.map((h, i) => <th key={i} scope="col" className="px-2 py-1.5 font-medium">{h}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-slate-100 text-slate-800">{children}</tbody>
      </table>
      {empty && <p className="px-2 py-2 text-xs text-slate-500">{empty}</p>}
    </div>
  );
}

export function Cell({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <td className={`px-2 py-1.5 ${className}`}>{children}</td>;
}

export function Bar({ ratio, label, className = 'bg-sky-500' }: {
  ratio: number;
  label: string;
  className?: string;
}) {
  return (
    <div role="img" aria-label={label} className="h-2 w-full overflow-hidden rounded bg-slate-100">
      <div className={`h-full ${className}`} style={{ width: `${Math.max(0, Math.min(1, ratio)) * 100}%` }} />
    </div>
  );
}
