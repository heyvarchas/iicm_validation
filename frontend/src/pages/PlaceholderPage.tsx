import { FileText, History, Layers } from 'lucide-react';

import { NewSubmissionCard } from '../components/NewSubmissionCard';
import { StatusBadge } from '../components/StatusBadge';
import { SystemHealthPanel } from '../components/SystemHealthPanel';
import type { BackendHealthHookResult } from '../hooks/useBackendHealth';
import type { NavSectionId } from '../types/navigation';
import { COMPETITIONS } from '../utils/competitions';

interface PlaceholderPageProps {
  section: Exclude<NavSectionId, 'dashboard'>;
  backend: BackendHealthHookResult;
}

export function PlaceholderPage({ section, backend }: PlaceholderPageProps) {
  if (section === 'new-submission') {
    return (
      <div className="space-y-6">
        <div className="border-b border-slate-800/80 pb-5">
          <h1 className="text-2xl font-semibold tracking-tight text-slate-100">
            New Submission
          </h1>
          <p className="mt-1.5 text-sm text-slate-400">
            Prepare a competition submission bundle for the automated validation pipeline.
          </p>
        </div>

        <NewSubmissionCard />

        <section className="rounded-lg border border-slate-800/90 bg-surface p-6">
          <div className="flex items-center justify-between gap-3 border-b border-slate-800/80 pb-4">
            <div className="flex items-center gap-2">
              <Layers className="h-4 w-4 text-sky-400" aria-hidden="true" />
              <h2 className="text-sm font-semibold text-slate-100">
                Registered Digital Arts Cup Competitions (5)
              </h2>
            </div>
            <StatusBadge tone="development" label="Rule Profiles Planned" />
          </div>
          <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
            {COMPETITIONS.map((comp) => (
              <div
                key={comp.id}
                className="rounded-md border border-slate-800 bg-elevated/60 p-4"
              >
                <div className="flex items-center justify-between">
                  <span className="font-mono text-xs font-semibold text-sky-400">
                    {comp.shortCode}
                  </span>
                  <span className="text-[11px] text-slate-500">{comp.category}</span>
                </div>
                <p className="mt-1.5 text-sm font-medium text-slate-100">{comp.name}</p>
                <p className="mt-1 text-xs text-slate-400">{comp.description}</p>
              </div>
            ))}
          </div>
        </section>
      </div>
    );
  }

  if (section === 'settings') {
    return (
      <div className="space-y-6">
        <div className="border-b border-slate-800/80 pb-5">
          <h1 className="text-2xl font-semibold tracking-tight text-slate-100">
            Settings &amp; Runtime Diagnostics
          </h1>
          <p className="mt-1.5 text-sm text-slate-400">
            Live service health, environment telemetry, and competition configuration overview.
          </p>
        </div>

        <SystemHealthPanel backend={backend} />

        <section className="rounded-lg border border-slate-800/90 bg-surface p-6">
          <h2 className="text-sm font-semibold text-slate-100">
            Storage &amp; Pipeline Policy
          </h2>
          <dl className="mt-4 grid grid-cols-1 gap-4 text-xs sm:grid-cols-2">
            <div className="rounded-md border border-slate-800 bg-canvas/70 p-4">
              <dt className="font-mono uppercase tracking-wider text-slate-500">
                Original File Preservation
              </dt>
              <dd className="mt-1.5 text-slate-300">
                Raw uploads are isolated in <code className="text-sky-300">storage/uploads</code> and never overwritten by converted artifacts in <code className="text-sky-300">storage/processed</code>.
              </dd>
            </div>
            <div className="rounded-md border border-slate-800 bg-canvas/70 p-4">
              <dt className="font-mono uppercase tracking-wider text-slate-500">
                Access Model
              </dt>
              <dd className="mt-1.5 text-slate-300">
                Open internal TSG deployment without authentication or RBAC overhead. Services communicate strictly over internal Docker networking.
              </dd>
            </div>
          </dl>
        </section>
      </div>
    );
  }

  const isHistory = section === 'history';
  const Icon = isHistory ? History : FileText;

  return (
    <div className="space-y-6">
      <div className="border-b border-slate-800/80 pb-5">
        <h1 className="text-2xl font-semibold tracking-tight text-slate-100">
          {isHistory ? 'Submission History' : 'Audit Reports'}
        </h1>
        <p className="mt-1.5 text-sm text-slate-400">
          {isHistory
            ? 'Complete log of audited submissions, stage states, and immutable file-modification history.'
            : 'Consolidated per-submission audit reports across format, reference, and AI detection stages.'}
        </p>
      </div>

      <section className="flex flex-col items-center justify-center rounded-lg border border-dashed border-slate-800 bg-surface px-6 py-16 text-center">
        <div className="rounded-full border border-slate-800 bg-elevated p-3.5 text-slate-400">
          <Icon className="h-6 w-6" aria-hidden="true" />
        </div>
        <div className="mt-4">
          <StatusBadge tone="development" label="Scheduled for Upcoming Iterations" />
        </div>
        <h2 className="mt-3 text-base font-semibold text-slate-100">
          {isHistory
            ? 'No submissions indexed yet'
            : 'Consolidated report generator not yet active'}
        </h2>
        <p className="mt-1.5 max-w-md text-sm text-slate-400">
          {isHistory
            ? 'Submission ingestion, PostgreSQL persistence, and traceable file audit trails will be introduced starting in Itch 2.'
            : 'Exportable audit reports will populate here once pipeline stages 1–3 and reporting services are implemented.'}
        </p>
      </section>
    </div>
  );
}
