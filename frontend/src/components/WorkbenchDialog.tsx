import { useEffect, useId, useRef, type ReactNode } from 'react';

export function WorkbenchDialog({ title, onClose, children, wide = false, closeDisabled = false }: {
  title: string;
  onClose: () => void;
  children: ReactNode;
  wide?: boolean;
  closeDisabled?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
    return () => { if (dialog?.open) dialog.close(); };
  }, []);
  return (
    <dialog
      ref={ref}
      aria-labelledby={id}
      aria-modal="true"
      onCancel={(event) => { event.preventDefault(); if (!closeDisabled) onClose(); }}
      className={`m-auto max-h-[88vh] w-[calc(100%-2rem)] overflow-auto rounded-xl border border-slate-200 bg-white p-0 text-slate-900 shadow-lg backdrop:bg-slate-900/40 ${wide ? 'max-w-4xl' : 'max-w-xl'}`}
    >
      <div className="flex items-center justify-between gap-4 border-b border-slate-200 px-5 py-4">
        <h2 id={id} className="text-base font-semibold">{title}</h2>
        <button type="button" disabled={closeDisabled} onClick={onClose} className="rounded border border-slate-200 px-2 py-1 text-sm disabled:opacity-50">关闭</button>
      </div>
      <div className="space-y-4 px-5 py-4">{children}</div>
    </dialog>
  );
}
