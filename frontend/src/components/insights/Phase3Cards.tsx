import { Lock, Users2 } from 'lucide-react';

const CARDS = [
  {
    title: '管理者四维校准底稿',
    badge: '仅管理者（manager）',
    icon: Lock,
    description:
      '本平台严禁生成公开的个人效能排行榜或末位淘汰榜单。个人四维校准底稿由后端 manager 鉴权保护，仅用于一对一沟通与周期校准，并显性折算非编码协同贡献。',
  },
  {
    title: '季度匿名 DevEx 脉搏调查',
    badge: '严格匿名聚合',
    icon: Users2,
    description: '零个人标识、仅粗粒度日期，收集工具链摩擦与工作负荷反馈，避免度量脱离一线体验。',
  },
];

export function Phase3Cards() {
  return (
    <section aria-label="Phase 3 规划" className="grid grid-cols-1 gap-3 md:grid-cols-2">
      {CARDS.map(({ title, badge, icon: Icon, description }) => (
        <article key={title} className="rounded-xl border border-dashed border-slate-300 bg-slate-50 p-4">
          <div className="flex items-center justify-between gap-2">
            <h2 className="flex items-center gap-2 text-xs font-semibold text-slate-700">
              <Icon className="h-3.5 w-3.5" aria-hidden="true" />{title}
            </h2>
            <span className="rounded bg-slate-200 px-1.5 py-0.5 text-[10px] text-slate-700">Phase 3 · {badge}</span>
          </div>
          <p className="mt-2 text-[11px] leading-relaxed text-slate-500">{description}</p>
        </article>
      ))}
    </section>
  );
}
