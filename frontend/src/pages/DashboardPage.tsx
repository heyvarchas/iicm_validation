import {
  AlertTriangle,
  FileBarChart2,
  Files,
  FolderCheck,
} from 'lucide-react';

import { CompetitionDetailsPanel } from '../components/CompetitionDetailsPanel';
import { NewSubmissionCard } from '../components/NewSubmissionCard';
import { PipelineOverview } from '../components/PipelineOverview';
import { StatCard } from '../components/StatCard';
import { StatusBadge } from '../components/StatusBadge';
import { SystemHealthPanel } from '../components/SystemHealthPanel';
import type { BackendHealthHookResult } from '../hooks/useBackendHealth';
import type { CompetitionsHookResult } from '../hooks/useCompetitions';
import { SAMPLE_DASHBOARD_METRICS } from '../utils/competitions';

interface DashboardPageProps {
  backend: BackendHealthHookResult;
  competitions: CompetitionsHookResult;
  onOpenEvidenceWorkspace?: () => void;
}

const METRIC_ICONS = {
  submissions: FolderCheck,
  files: Files,
  issues: AlertTriangle,
  reports: FileBarChart2,
} as const;

export function DashboardPage({
  backend,
  competitions,
  onOpenEvidenceWorkspace,
}: DashboardPageProps) {
  return (
    <div className="space-y-6">
      {/* Welcome Header */}
      <section className="flex flex-col gap-3 border-b border-slate-800/80 pb-6 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="font-mono text-xs uppercase tracking-widest text-sky-400">
            Inter IIT Cultural Meet 9.0 · Audit Operations
          </p>
          <h1 className="mt-1.5 text-2xl font-semibold tracking-tight text-slate-100 sm:text-3xl">
            TSG Submission Validator
          </h1>
          <p className="mt-2 max-w-2xl text-sm leading-relaxed text-slate-400">
            Automated submission auditing workspace for the Digital Arts Cup. Powered by the
            centralized official rulebook engine for verifiable compliance checks and future
            multi-stage audit pipelines.
          </p>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <span className="inline-flex items-center rounded-md border border-slate-800 bg-surface px-3 py-1.5 font-mono text-xs text-emerald-300">
            Stages 1, 2, 5, Compliance &amp; Evidence Active · Itch 7
          </span>
          {onOpenEvidenceWorkspace && (
            <button
              type="button"
              onClick={onOpenEvidenceWorkspace}
              className="inline-flex items-center gap-1.5 rounded-md border border-sky-500/45 bg-sky-500/15 px-3 py-1.5 text-xs font-medium text-sky-200 transition-colors hover:bg-sky-500/25"
            >
              <FolderCheck className="h-3.5 w-3.5" aria-hidden="true" />
              Organizer Evidence
            </button>
          )}
        </div>
      </section>

      {/* Dashboard KPI Metrics (Sample Data) */}
      <section aria-labelledby="metrics-heading" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="metrics-heading" className="text-sm font-semibold text-slate-200">
            Audit Overview
          </h2>
          <StatusBadge tone="sample" label="Sample Data · Placeholder Metrics" />
        </div>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {SAMPLE_DASHBOARD_METRICS.map((metric) => (
            <StatCard
              key={metric.id}
              label={metric.label}
              value={metric.value}
              meta={metric.meta}
              icon={METRIC_ICONS[metric.id]}
            />
          ))}
        </div>
      </section>

      {/* New Submission Entry Point (Dynamic Backend Selector) */}
      <NewSubmissionCard competitionsState={competitions} />

      {/* Live Rulebook-Derived Competition Details View */}
      <CompetitionDetailsPanel
        competition={competitions.selectedDetail}
        isLoading={competitions.isLoadingDetail || competitions.isLoadingList}
        error={competitions.detailError || competitions.listError}
        onRetry={competitions.reload}
      />

      {/* Three-Stage Processing Pipeline Overview */}
      <PipelineOverview />

      {/* Real-Time Backend & Dependency Health */}
      <SystemHealthPanel backend={backend} />
    </div>
  );
}
