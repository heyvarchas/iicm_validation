export function formatNumber(value: number): string {
  return new Intl.NumberFormat('en-IN').format(value);
}

export function formatTime(date: Date | null): string {
  if (!date) return '—';
  return date.toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

export function formatLatency(latencyMs: number | null): string {
  if (latencyMs === null || Number.isNaN(latencyMs)) return '—';
  return `${latencyMs.toFixed(1)} ms`;
}
