export function VersionReleaseNote({ code, date }: {
  code?: string | null;
  date?: string | null;
}) {
  const description = !code
    ? '未分配版本'
    : date ? `计划上线：${date}（随版本 ${code}）` : '待设置版本上线日（请在顶部版本卡设置）';
  return <p className="rounded-md bg-slate-100 px-2.5 py-1.5 text-xs text-slate-700">{description}</p>;
}
