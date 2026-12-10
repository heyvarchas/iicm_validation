import type { ConnectionState, HealthState } from '../types/health';

type BadgeTone = ConnectionState | HealthState | 'development' | 'sample';

interface StatusBadgeProps {
  tone: BadgeTone;
  label: string;
}

const TONE_STYLES: Record<BadgeTone, { wrapper: string; dot: string }> = {
  connected: {
    wrapper: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
    dot: 'bg-emerald-400',
  },
  healthy: {
    wrapper: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
    dot: 'bg-emerald-400',
  },
  degraded: {
    wrapper: 'border-amber-500/30 bg-amber-500/10 text-amber-300',
    dot: 'bg-amber-400',
  },
  development: {
    wrapper: 'border-amber-500/25 bg-amber-500/10 text-amber-300',
    dot: 'bg-amber-400',
  },
  offline: {
    wrapper: 'border-rose-500/30 bg-rose-500/10 text-rose-300',
    dot: 'bg-rose-400',
  },
  unhealthy: {
    wrapper: 'border-rose-500/30 bg-rose-500/10 text-rose-300',
    dot: 'bg-rose-400',
  },
  checking: {
    wrapper: 'border-slate-700 bg-slate-800/80 text-slate-300',
    dot: 'bg-slate-400',
  },
  sample: {
    wrapper: 'border-sky-500/25 bg-sky-500/10 text-sky-300',
    dot: 'bg-sky-400',
  },
};

export function StatusBadge({ tone, label }: StatusBadgeProps) {
  const styles = TONE_STYLES[tone];
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium tracking-tight ${styles.wrapper}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${styles.dot}`} />
      {label}
    </span>
  );
}
