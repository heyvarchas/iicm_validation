import type { LucideIcon } from 'lucide-react';

import { formatNumber } from '../utils/format';

interface StatCardProps {
  label: string;
  value: number;
  meta: string;
  icon: LucideIcon;
}

export function StatCard({ label, value, meta, icon: Icon }: StatCardProps) {
  return (
    <div className="rounded-lg border border-slate-800/90 bg-surface p-5 shadow-sm transition-colors hover:border-slate-700/90">
      <div className="flex items-start justify-between gap-3">
        <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
          {label}
        </p>
        <div className="rounded-md border border-slate-800 bg-elevated p-2 text-slate-300">
          <Icon className="h-4 w-4" aria-hidden="true" />
        </div>
      </div>
      <p className="mt-3 font-mono text-2xl font-semibold tracking-tight text-slate-100 tabular-nums">
        {formatNumber(value)}
      </p>
      <p className="mt-1.5 text-xs text-slate-500">{meta}</p>
    </div>
  );
}
