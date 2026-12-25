/**
 * StatusBadge — small colored dot + label for module status.
 */

import type { ModuleStatus } from '../types/protocol';

const STATUS_STYLES: Record<ModuleStatus, { dot: string; text: string; label: string }> = {
  ok: { dot: 'bg-emerald-400', text: 'text-emerald-400', label: 'OK' },
  error: { dot: 'bg-red-500', text: 'text-red-400', label: 'ERR' },
  disabled: { dot: 'bg-slate-500', text: 'text-slate-400', label: 'OFF' },
};

export default function StatusBadge({ status }: { status: ModuleStatus }) {
  const s = STATUS_STYLES[status] ?? STATUS_STYLES.disabled;
  return (
    <span className={`inline-flex items-center gap-1.5 text-[11px] font-mono ${s.text}`}>
      <span className={`w-2 h-2 rounded-full ${s.dot}`} />
      {s.label}
    </span>
  );
}
