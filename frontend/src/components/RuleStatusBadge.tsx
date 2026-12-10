import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  Eye,
  HelpCircle,
  SlidersHorizontal,
} from 'lucide-react';

import type { RuleStatus } from '../types/rules';

interface RuleStatusBadgeProps {
  status: RuleStatus;
  compact?: boolean;
}

const STATUS_META: Record<
  RuleStatus,
  {
    label: string;
    classes: string;
    Icon: typeof CheckCircle2;
  }
> = {
  allowed: {
    label: 'Allowed',
    classes: 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300',
    Icon: CheckCircle2,
  },
  prohibited: {
    label: 'Prohibited',
    classes: 'border-rose-500/35 bg-rose-500/10 text-rose-300',
    Icon: Ban,
  },
  conditional: {
    label: 'Conditional',
    classes: 'border-sky-500/35 bg-sky-500/10 text-sky-300',
    Icon: SlidersHorizontal,
  },
  unspecified: {
    label: 'Unspecified',
    classes: 'border-dashed border-slate-600 bg-slate-800/70 text-slate-300',
    Icon: HelpCircle,
  },
  ambiguous: {
    label: 'Ambiguous',
    classes: 'border-amber-500/45 bg-amber-500/15 text-amber-300',
    Icon: AlertTriangle,
  },
  requires_manual_review: {
    label: 'Manual Review',
    classes: 'border-orange-500/45 bg-orange-500/15 text-orange-300',
    Icon: Eye,
  },
};

export function RuleStatusBadge({ status, compact = false }: RuleStatusBadgeProps) {
  const { label, classes, Icon } = STATUS_META[status];
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border font-medium tracking-tight ${
        compact ? 'px-2 py-0.5 text-[11px]' : 'px-2.5 py-0.5 text-xs'
      } ${classes}`}
    >
      <Icon className="h-3 w-3 shrink-0" aria-hidden="true" />
      {label}
    </span>
  );
}
